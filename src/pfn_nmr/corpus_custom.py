"""Compile user structural rules against the installed corpus once per rule."""
from __future__ import annotations

from contextlib import closing
from types import SimpleNamespace
import json
from pathlib import Path
import sqlite3
import zlib

from rdkit import Chem,rdBase

from . import corpus_fragments as fragments,corpus_murcko,corpus_rule_support,scaffolds
from .corpus_murcko import shape_with_source_ids
from .chemistry import query_from_definition,rule_identity,MATCHER_IMPLEMENTATION_SHA
from .coconut_build import BuildLease
from .coconut_prepared import PreparedAnnotations
from .coconut_store import readonly,VARIANT_BITS
from .context_policy import allocate_rows
from .corpus_tasks import ROLE
from .features import canonical_hash

SYSTEM = 'corpus_user_structure'
FORMAT = 'pfn-corpus-user-rule-v1'
PREDICTION_ONLY = 'expanded_positive_context_v1'
PREDICTION_ONLY_MESSAGE = '部分骨架只在原留出集有参考。此任务仅可预测，不能校准或评估。'


def prediction_only(entry,targets,variant):
    return any(item.get('reference_policy')==PREDICTION_ONLY for target,item in
               entry.get('fragment_variants',{}).get(variant,{}).items() if target in targets)


def snapshot(catalog):
    root = fragments.directory(catalog)
    if not (root/'manifest.json').is_file():
        return None
    source = fragments.manifest(root)
    identity = canonical_hash([SYSTEM,catalog.revision,source['revision']])
    return {'snapshot_id':identity,'name':'COCONUT / Mnova default','source_kind':'predicted',
            'report':{'valid_rows':catalog.manifest['records'],'counts':fragments.totals(source,'full'),'label_fields':[]},
            'corpus':True}


def rule_root(catalog,definition):
    binding = [FORMAT,catalog.revision,fragments.manifest(fragments.directory(catalog))['revision'],
               rule_identity(definition),MATCHER_IMPLEMENTATION_SHA,rdBase.rdkitVersion]
    if definition['matching']==scaffolds.MATCHING and (receipt:=corpus_murcko.receipt(catalog)):
        binding.extend([receipt['revision'],PREDICTION_ONLY])
    digest = canonical_hash(binding)
    return catalog.root/'prepared/user_rules'/digest


def cached_rule(root):
    target=root/'manifest.json'
    if not target.is_file():
        return None
    value=json.loads(target.read_text('utf-8'))
    stamp=(root/'index.sqlite').stat()
    if value['format']!=FORMAT or value['revision']!=root.name or value['stamp']!=[stamp.st_size,stamp.st_mtime_ns]:
        raise ValueError('自定义结构索引文件已变化')
    return value


def prepare_murcko_rule(catalog,root,definition,progress):
    source_path=fragments.directory(catalog)/'index.sqlite'
    database=root/'index.sqlite'
    with closing(sqlite3.connect(database.as_uri(),uri=True)) as db:
        db.executescript("""CREATE TABLE IF NOT EXISTS labels(row_id INTEGER PRIMARY KEY,sign INTEGER,hit BLOB);
            CREATE TABLE IF NOT EXISTS extra_context(row_id INTEGER PRIMARY KEY,group_id TEXT NOT NULL,mask INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS support(role TEXT,variant TEXT,sign TEXT,rows INTEGER,groups INTEGER,
            PRIMARY KEY(role,variant,sign));""")
        progress('matching',completed=0,total=catalog.manifest['records'],target_id=definition['id'])
        with db:
            db.execute('DELETE FROM labels')
            db.executemany('INSERT INTO labels VALUES (?,?,?)',corpus_murcko.labels(catalog,definition['scaffold']['canonical_smiles']))
        db.execute('CREATE INDEX IF NOT EXISTS label_sign ON labels(sign,row_id)')
        db.execute('ATTACH DATABASE ? AS pool',(source_path.as_uri()+'?mode=ro',))
        aggregate_support(db,catalog)
        prediction_only_variants=expanded_support(db,catalog)
        stats=[list(r) for r in db.execute('SELECT * FROM support ORDER BY role,variant,sign')]
    progress('matching',completed=catalog.manifest['records'],total=catalog.manifest['records'],target_id=definition['id'])
    return publish_rule(catalog,root,stats,prediction_only_variants=prediction_only_variants)


def expanded_support(db,catalog):
    missing={variant for variant in VARIANT_BITS if dict(db.execute(
        "SELECT sign,rows FROM support WHERE role='train' AND variant=?",(variant,)))['present']==0}
    with db:
        db.execute('DELETE FROM extra_context')
    if not missing:
        return []
    db.execute('ATTACH DATABASE ? AS corpus',((catalog.root/'catalog.sqlite').as_uri()+'?mode=ro',))
    accepted=[]
    with db:
        # Exact positives in the source heldout partition become prediction
        # references only. This task exposes no heldout panel for those modes.
        db.execute("""INSERT INTO extra_context SELECT l.row_id,r.group_id,c.default_mask
            FROM labels l CROSS JOIN corpus.roles r ON r.row_id=l.row_id AND r.split_version=?
            CROSS JOIN corpus.compounds c ON c.row_id=l.row_id
            WHERE l.sign=1 AND r.role IN ('validation','test') AND c.default_mask!=0""",(fragments.SPLIT,))
        for variant,bits in VARIANT_BITS.items():
            if variant not in missing:
                continue
            rows,groups=db.execute("SELECT COUNT(*),COUNT(DISTINCT group_id) FROM extra_context WHERE (mask & ?)=?",(bits,bits)).fetchone()
            if rows:
                db.execute("UPDATE support SET rows=?,groups=? WHERE role='train' AND variant=? AND sign='present'",(rows,groups,variant))
                db.execute("UPDATE support SET rows=0,groups=0 WHERE role!='train' AND variant=?",(variant,))
                accepted.append(variant)
    return accepted


def publish_rule(catalog,root,stats,**extra):
    stamp=(root/'index.sqlite').stat()
    value={'format':FORMAT,'revision':root.name,'corpus_revision':catalog.revision,'support':stats,
           'stamp':[stamp.st_size,stamp.st_mtime_ns],**extra}
    tmp=root/'manifest.tmp'
    tmp.write_text(json.dumps(value),'utf-8')
    tmp.replace(root/'manifest.json')
    return value


def evaluate(query,molecule,definition,scaffold=None):
    if definition['matching']==scaffolds.MATCHING:
        hit=scaffolds.evidence(scaffolds.extract(molecule),scaffold)
        return hit
    chirality=definition['use_chirality']
    seen = molecule.GetSubstructMatches(query,uniquify=True,useChirality=chirality,maxMatches=1001)
    if not seen and chirality:
        from .chemistry import matches
        return matches(molecule,definition)
    hits=[]
    for atoms in seen[:1000]:
        bonds=[molecule.GetBondBetweenAtoms(atoms[b.GetBeginAtomIdx()],atoms[b.GetEndAtomIdx()]).GetIdx() for b in query.GetBonds()]
        hits.append({'atom_ids':list(atoms),'bond_ids':bonds})
    return {'known':True,'matches':hits,'truncated':len(seen)>1000}


def matching_pages(pool,candidates,after,total,*,all_known):
    """Use row lookups for proved-complete sources, preserving fallback audit."""
    if all_known:
        start=int(candidates.searchsorted(after,side='right'))
        for offset in range(start,len(candidates),400):
            page=candidates[offset:offset+400].tolist()
            yield page[-1],page,[],min(offset+400,len(candidates)),len(candidates)
        return
    prefilter=set(candidates.tolist())
    while rows:=pool.execute("""SELECT c.row_id,c.parse_status,a.status FROM corpus.compounds c
                LEFT JOIN flags.records a ON a.row_id=c.row_id WHERE c.row_id>? AND c.default_mask!=0
                ORDER BY c.row_id LIMIT 2048""",(after,)).fetchall():
        ids=[r[0] for r in rows if r[0] in prefilter]
        unknown=[(row,-1,None) for row,status,annotation in rows if row not in prefilter
                 and (annotation not in ('matched','no_named_target') or status!='ok')]
        after=rows[-1][0]
        yield after,ids,unknown,after+1,total


def prepare_rule(catalog,definition,progress):
    root = rule_root(catalog,definition)
    root.mkdir(parents=True,exist_ok=True)
    query = query_from_definition(definition)
    scaffold = definition.get('scaffold')
    # Chirality uncertainty and disconnected SMARTS retain the same matching
    # semantics as the private structure compiler.
    explicit_h = any(a.GetAtomicNum()==1 for a in query.GetAtoms())
    source_path = fragments.directory(catalog)/'index.sqlite'
    with BuildLease(root):
        if value:=cached_rule(root):
            return value
        if scaffold:
            if not corpus_murcko.receipt(catalog):
                raise ValueError('系统库精确骨架索引尚未准备完成')
            return prepare_murcko_rule(catalog,root,definition,progress)
        candidates=catalog.fingerprint_candidates(Chem.MolToSmarts(query))
        with closing(sqlite3.connect((root/'index.sqlite').as_uri(),uri=True)) as db, readonly(source_path) as pool:
            db.executescript("""CREATE TABLE IF NOT EXISTS labels(row_id INTEGER PRIMARY KEY,sign INTEGER,hit BLOB);
                CREATE TABLE IF NOT EXISTS progress(last INTEGER);
                CREATE TABLE IF NOT EXISTS support(role TEXT,variant TEXT,sign TEXT,rows INTEGER,groups INTEGER,
                PRIMARY KEY(role,variant,sign));""")
            pool.execute('ATTACH DATABASE ? AS corpus',((catalog.root/'catalog.sqlite').as_uri()+'?mode=ro',))
            known=PreparedAnnotations(catalog,fragments.SYSTEM)
            statuses=known.manifest.get('statuses',{})
            total=catalog.manifest['records']
            audit=(corpus_rule_support.receipt(catalog) or {}).get('parse_audit')
            all_known=(audit is not None and not set(audit['eligible_statuses'])-{'ok'} and
                       sum(statuses.get(s,0) for s in ('matched','no_named_target'))==total)
            if not all_known:
                pool.execute('ATTACH DATABASE ? AS flags',((known.root/'index.sqlite').as_uri()+'?mode=ro',))
            after=db.execute('SELECT COALESCE(MAX(last),-1) FROM progress').fetchone()[0]
            for after,ids,labels,completed,expected in matching_pages(pool,candidates,after,total,all_known=all_known):
                for start in range(0,len(ids),400):
                    page=ids[start:start+400]
                    sql='SELECT row_id,graph_z FROM corpus.compounds WHERE default_mask!=0 AND row_id IN ('+','.join('?' for _ in page)+')'
                    for row,graph in pool.execute(sql,page):
                        try:
                            if graph is None:
                                raise ValueError('invalid_reference')
                            original=Chem.Mol(zlib.decompress(graph))
                            Chem.SanitizeMol(original)
                            mol=original if explicit_h else shape_with_source_ids(original)
                            hit=evaluate(query,mol,definition)
                            for match in hit['matches']:
                                if not explicit_h:
                                    match['atom_ids']=[mol.GetAtomWithIdx(j).GetIntProp('_pfn_source') for j in match['atom_ids']]
                                    match['bond_ids']=[mol.GetBondWithIdx(j).GetIntProp('_pfn_source') for j in match['bond_ids']]
                            if hit['matches']:
                                labels.append((row,1,zlib.compress(json.dumps(hit,separators=(',',':')).encode(),1)))
                            elif not hit['known']:
                                labels.append((row,-1,None))
                        except (RuntimeError,ValueError):
                            labels.append((row,-1,None))
                with db:
                    db.executemany('INSERT INTO labels VALUES (?,?,?)',labels)
                    db.execute('DELETE FROM progress')
                    db.execute('INSERT INTO progress VALUES (?)',(after,))
                progress('matching',completed=completed,total=expected,target_id=definition['id'])
            db.execute('CREATE INDEX IF NOT EXISTS label_sign ON labels(sign,row_id)')
            db.execute('ATTACH DATABASE ? AS pool',(source_path.as_uri()+'?mode=ro',))
            aggregate_support(db,catalog)
            stats=[list(r) for r in db.execute('SELECT * FROM support ORDER BY role,variant,sign')]
        return publish_rule(catalog,root,stats)


def aggregate_support(db,catalog):
    counts=corpus_rule_support.calculate(catalog,db)
    if counts is None:
        counts=scan_support(db,catalog.manifest['records'])
    with db:
        db.execute('DELETE FROM support')
        db.executemany('INSERT INTO support VALUES (?,?,?,?,?)',counts)


def scan_support(db,record_count):
    import numpy as np
    labels=np.zeros(record_count,dtype=np.int8)
    for row,sign in db.execute('SELECT row_id,sign FROM labels'):
        labels[row]=sign
    output=[]
    groups={}
    for role in ROLE.values():
        for variant in VARIANT_BITS:
            group_ids,signs=[],[]
            for row,group in db.execute('SELECT row_id,group_id FROM pool.eligible WHERE role=? AND variant=?',(role,variant)):
                group_ids.append(groups.setdefault(group,len(groups)))
                signs.append(labels[row])
            group_ids=np.asarray(group_ids,dtype=np.int64)
            signs=np.asarray(signs,dtype=np.int8)
            for code,name in ((0,'absent'),(1,'present'),(-1,'unknown')):
                include=signs==code
                output.append((role,variant,name,int(include.sum()),int(np.count_nonzero(np.bincount(group_ids[include])))))
    return output


def ready(store,binding):
    root=Path(binding['rule_root'])
    value=json.loads((root/'manifest.json').read_text('utf-8'))
    stamp=(root/'index.sqlite').stat()
    return (value['format']==FORMAT and value['revision']==binding['rule_revision']
            and value['corpus_revision']==binding['corpus_revision'] and value['stamp']==[stamp.st_size,stamp.st_mtime_ns]
            and fragments.manifest(binding['index_root'])['revision']==binding['index_revision'])


def compile_rules(store,catalog,snapshot_id,definition_list,title,progress,frozen=(),*,publication=None,cached_only=False):
    root=fragments.directory(catalog)
    published=fragments.manifest(root)
    if snapshot(catalog)['snapshot_id']!=snapshot_id:
        raise ValueError('系统参考版本已变化')
    if cached_only:
        prepared={d['revision']:cached_rule(rule_root(catalog,d)) for d in definition_list}
        if not all(prepared.values()):
            raise ValueError('部分结构需要后台准备，请重新构建任务')
    else:
        prepared={d['revision']:prepare_rule(catalog,d,progress) for d in definition_list}
    frozen_case=fragments.entry(SimpleNamespace(store=store),catalog)[1] if frozen else None
    variants={}
    with store.connect() as db:
        for variant in VARIANT_BITS:
            tasks={}
            for d in definition_list:
                key=d['revision']
                rule=prepared[key]
                count=[dict(role=role,variant=v,sign=sign,rows=rows,groups=groups)
                       for role,v,sign,rows,groups in rule['support'] if v==variant and sign!='unknown']
                shared={'space':SYSTEM,'rule_root':str(rule_root(catalog,d)),'rule_revision':rule['revision'],
                        'index_stamp':store._file_stamp(root/'index.sqlite')}
                if variant in rule.get('prediction_only_variants',[]):
                    shared['reference_policy']=PREDICTION_ONLY
                unknown={role:sum(rows for role_name,v,sign,rows,_ in rule['support'] if role_name==origin and v==variant and sign=='unknown')
                         for role,origin in ROLE.items()}
                tasks[key]={**fragments.register(db,catalog,key,variant,published,count,shared),'definition':d,'unknown_rows':unknown,
                            **({'reference_policy':PREDICTION_ONLY} if shared.get('reference_policy') else {})}
            if frozen:
                tasks.update((t,frozen_case['fragment_variants'][variant][t]) for t in frozen)
            variants[variant]=tasks
    items=variants['full']
    source=next(iter(items.values()))['block_id']
    entry={'title':title,'snapshot_id':snapshot_id,'asset_kind':'corpus_user_structure','entity':'molecule',
           'block_id':source,'source_block_id':source,'target_kind':'multilabel','classes':list(items),
           'source_kind':'predicted','binary_tasks':items,'fragment_variants':variants,
           'corpus_task':{'space':SYSTEM,'scope':'','family':'custom','corpus_revision':catalog.revision,'revision':published['revision']},
           'preflight':{'total_rows':fragments.totals(published,'full'),
                        'context_ready':all(t['preflight']['context_ready'] for t in items.values()),
                        'calibration_fitted':False,'evaluation_performed':False}}
    identity=canonical_hash({'owner':'local',**entry})
    entry['compilation_id']=identity
    with store.connect() as db:
        ensure_table(db)
        db.execute('INSERT OR IGNORE INTO corpus_compiled_tasks VALUES (?,?,?,?)',
                   (identity,'local',snapshot_id,json.dumps(entry,ensure_ascii=False)))
        if publication is not None:
            request_id,source_hash=publication
            db.execute('INSERT INTO corpus_compilation_receipts VALUES (?,?,?,?)',
                       ('local',request_id,source_hash,identity))
    return entry


def ensure_table(db):
    db.execute('''CREATE TABLE IF NOT EXISTS corpus_compiled_tasks (
        compilation_id TEXT PRIMARY KEY,owner TEXT NOT NULL,snapshot_id TEXT NOT NULL,entry_json TEXT NOT NULL)''')
    db.execute('''CREATE TABLE IF NOT EXISTS corpus_compilation_receipts (
        owner TEXT NOT NULL,request_id TEXT NOT NULL,source_hash TEXT NOT NULL,compilation_id TEXT NOT NULL,
        PRIMARY KEY(owner,request_id))''')


def compiled_entries(store,owner='local'):
    with store.connect() as db:
        ensure_table(db)
        rows=db.execute('SELECT compilation_id,entry_json FROM corpus_compiled_tasks WHERE owner=?',(owner,)).fetchall()
    output={}
    for key,payload in rows:
        entry=json.loads(payload)
        descriptor={k:v for k,v in entry.items() if k!='compilation_id'}
        if entry.get('compilation_id')!=key or canonical_hash({'owner':owner,**descriptor})!=key:
            raise ValueError('总库自定义任务摘要不一致')
        output['custom.'+key]=entry
    return output


def selected(specification,role,limit,binding):
    root=Path(binding['rule_root'])
    value=json.loads((root/'manifest.json').read_text('utf-8'))
    source_role,variant=ROLE[role],binding['variant']
    available={sign:0 for sign in fragments.SIGNS}
    available.update((s,rows) for r,v,s,rows,_ in value['support']
                     if r==source_role and v==variant and s in available)
    allocation=allocate_rows(available,limit) if role=='context' else None
    records=[]
    with readonly(root/'index.sqlite') as db:
        db.execute('ATTACH DATABASE ? AS pool',((Path(binding['index_root'])/'index.sqlite').as_uri()+'?mode=ro',))
        for sign in specification['targets']:
            quota=allocation['counts'][sign] if allocation else available[sign]
            if not quota:
                continue
            if sign=='present':
                if binding.get('reference_policy')==PREDICTION_ONLY:
                    bits=VARIANT_BITS[variant]
                    rows=db.execute('SELECT row_id,group_id FROM extra_context WHERE (mask & ?)=? ORDER BY row_id LIMIT ?',(bits,bits,quota))
                else:
                    sql="""SELECT l.row_id,e.group_id FROM labels l CROSS JOIN pool.eligible e
                          ON e.row_id=l.row_id AND e.role=? AND e.variant=? WHERE l.sign=1 ORDER BY l.row_id LIMIT ?"""
                    rows=db.execute(sql,(source_role,variant,quota))
            else:
                sql="""SELECT e.row_id,e.group_id FROM pool.eligible e LEFT JOIN labels l USING(row_id)
                      WHERE e.role=? AND e.variant=? AND l.row_id IS NULL ORDER BY e.row_id LIMIT ?"""
                rows=db.execute(sql,(source_role,variant,quota))
            records.extend(dict(row_number=row,group_id=group,class_id=sign,role=role)
                           for row,group in rows)
    records.sort(key=lambda item:item['row_number'])
    return records,available,allocation


def _reference_sql(db,binding,*,role='context',ids=None,search='',spectra=False):
    db.execute('ATTACH DATABASE ? AS pool',((Path(binding['index_root'])/'index.sqlite').as_uri()+'?mode=ro',))
    from .corpus_tasks import _attach_corpus
    _attach_corpus(db,binding)
    if binding.get('reference_policy')==PREDICTION_ONLY:
        bits=VARIANT_BITS[binding['variant']]
        condition='extra_context e ON e.row_id=l.row_id AND (e.mask & ?)=?' + ('' if role=='context' else ' AND 0')
        params=[bits,bits]
    else:
        condition='pool.eligible e ON e.row_id=l.row_id AND e.role=? AND e.variant=?'
        params=[ROLE[role],binding['variant']]
    if ids is None:
        joins=("labels l CROSS JOIN "+condition+" CROSS JOIN corpus.compounds c ON c.row_id=l.row_id")
    else:
        joins=("corpus.compounds c CROSS JOIN labels l ON l.row_id=c.row_id "
               "CROSS JOIN "+condition)
    if spectra:
        joins += " CROSS JOIN corpus.spectra s ON s.row_id=l.row_id AND s.variant='default'"
    sql=' FROM '+joins+' WHERE l.sign=1'
    if ids is not None:
        sql += ' AND c.source_id IN ('+','.join('?' for _ in ids)+')'
        params.extend(ids)
    if search:
        sql += ' AND instr(lower(c.source_id),lower(?))>0'
        params.append(search)
    return sql,params


def reference_count(binding,search=''):
    with readonly(Path(binding['rule_root'])/'index.sqlite') as db:
        if not search:
            item=db.execute("SELECT rows FROM support WHERE role='train' AND variant=? AND sign='present'",(binding['variant'],)).fetchone()
            return item[0] if item else 0
        sql,params=_reference_sql(db,binding,search=search)
        return db.execute('SELECT COUNT(*)'+sql,params).fetchone()[0]


def reference_rows(binding,*,role='context',ids=None,limit=24,offset=0,search='',observations=True):
    import numpy as np
    if ids is not None and not ids:
        return []
    with readonly(Path(binding['rule_root'])/'index.sqlite') as db:
        sql,params=_reference_sql(db,binding,role=role,ids=ids,search=search,spectra=observations)
        columns='l.row_id,c.source_id,c.smiles,e.group_id,c.heavy_atom_count'
        if observations:
            columns += ',s.carbon_data,s.proton_data'
        data=db.execute('SELECT '+columns+sql+' ORDER BY l.row_id LIMIT ? OFFSET ?',(*params,limit,offset)).fetchall()
    rows=[]
    for row in data:
        item=dict(sample_id=row['source_id'],row_id=row['row_id'],canonical_smiles=row['smiles'],role=role,
                  group=row['group_id'],source_kind='predicted',heavy_atom_count=row['heavy_atom_count'])
        if observations:
            item.update(carbon_rows=np.frombuffer(row['carbon_data'],dtype='<f8').reshape(-1,3).tolist(),
                        proton_rows=np.frombuffer(row['proton_data'],dtype='<f8').reshape(-1,2).tolist())
        rows.append(item)
    return rows


def occurrences(binding,row_id):
    with readonly(Path(binding['rule_root'])/'index.sqlite') as db:
        row=db.execute('SELECT hit FROM labels WHERE row_id=? AND sign=1',(row_id,)).fetchone()
    if not row:
        return {'known':False,'matches':[],'truncated':False}
    return json.loads(zlib.decompress(row[0]))
