"""Build a reference index joining frozen carbon centers to Mnova observations."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import zlib

import numpy as np

from .coconut_build import BuildLease
from .coconut_prepared import PreparedAnnotations
from .coconut_store import CoconutCatalog,readonly
from .features import canonical_hash,encode_observed_record
from .atomic import schema_hash
from .atomic_contract import make_contract
from .context_policy import allocate_rows
from .corpus_tasks import ROLE,REVERSE_ROLE

SYSTEM = 'carbon148_generated'
FORMAT = 'pfn-corpus-atomic-centers-v1'
SPLIT = 'structure_v1'


def directory(catalog):
    return catalog.root/'prepared/atomic_centers_v1'


def prepare(catalog):
    source = PreparedAnnotations(catalog,SYSTEM)
    root = directory(catalog)
    root.mkdir(parents=True,exist_ok=True)
    target = root/'manifest.json'
    binding = {'corpus_revision':catalog.revision,'annotation_revision':source.manifest['revision'],'split':SPLIT}
    source_path = source.root/'index.sqlite'
    stat = source_path.stat()
    binding['annotation_artifact'] = [stat.st_size,stat.st_mtime_ns]
    with BuildLease(root):
        if target.is_file():
            published = json.loads(target.read_text('utf-8'))
            if published['binding'] not in (binding,{k:v for k,v in binding.items() if k!='annotation_artifact'}):
                raise ValueError('逐碳中心索引与当前标注版本不同')
            return published
        definitions = {v['code']:v for v in source.manifest['contract']['definitions']}
        build(root,source,catalog,definitions)
        with readonly(root/'index.sqlite') as db:
            counts = [list(r) for r in db.execute('SELECT * FROM support ORDER BY code,role')]
        value = {'format':FORMAT,'status':'ready','binding':binding,'support':counts,
                 'revision':canonical_hash([FORMAT,binding,counts])}
        tmp = root/'manifest.tmp'
        tmp.write_text(json.dumps(value,indent=2),'utf-8')
        tmp.replace(target)
        return value


def build(root,source,catalog,definitions):
    after_path = root/'index.sqlite'
    with closing(sqlite3.connect(after_path.as_uri(),uri=True,timeout=60)) as db, readonly(catalog.root/'catalog.sqlite') as corpus, readonly(source.root/'index.sqlite') as annotations:
        db.executescript("""CREATE TABLE IF NOT EXISTS centers(code INTEGER,role TEXT,row_id INTEGER,atom INTEGER,
            PRIMARY KEY(code,role,row_id,atom)) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS progress(last_row INTEGER PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS support(code INTEGER,role TEXT,rows INTEGER,groups INTEGER,
            PRIMARY KEY(code,role)) WITHOUT ROWID;""")
        after = db.execute('SELECT COALESCE(MAX(last_row),-1) FROM progress').fetchone()[0]
        while True:
            rows = corpus.execute("""SELECT c.row_id,r.role,s.carbon_data,s.proton_data FROM compounds c
                CROSS JOIN roles r ON r.row_id=c.row_id AND r.split_version=?
                CROSS JOIN spectra s ON s.row_id=c.row_id AND s.variant='default'
                WHERE c.row_id>? AND c.default_mask=15 AND r.role IN ('train','validation','test')
                ORDER BY c.row_id LIMIT 4096""",(SPLIT,after)).fetchall()
            if not rows:
                break
            eligible = {}
            for row,role,carbon,proton in rows:
                types = {int(atom):int(kind) for atom,_,kind in np.frombuffer(carbon,dtype='<f8').reshape(-1,3)}
                linked = Counter(map(int,np.frombuffer(proton,dtype='<f8').reshape(-1,2)[:,1]))
                eligible[row] = (role,{atom:kind for atom,kind in types.items() if kind>=0 and linked[atom]==kind})
            last = rows[-1][0]
            def members():
                for row,code,packed in annotations.execute('SELECT row_id,code,detail_z FROM members INDEXED BY members_row WHERE row_id>? AND row_id<=?',(after,last)):
                    if row not in eligible:
                        continue
                    role, types = eligible[row]
                    hydrogen = definitions[code]['hydrogen_count']
                    for hit in json.loads(zlib.decompress(packed))['occurrences']:
                        atom = hit['center']
                        if types.get(atom)==hydrogen:
                            yield code,role,row,atom
            with db:
                db.executemany('INSERT INTO centers VALUES (?,?,?,?)',members())
                db.execute('DELETE FROM progress')
                db.execute('INSERT INTO progress VALUES (?)',(last,))
            after = last
            if len(rows)<4096 or after//4096 % 10 == 0:
                print(f'atomic centers checked through row {after}',flush=True)
        refresh_support(db,corpus)
        if db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
            raise ValueError('逐碳中心索引校验失败')


def refresh_support(db,corpus):
    # Read the role table once in source order. Dense integer group IDs
    # make each category aggregation sequential over the local center index.
    source = corpus.execute("SELECT row_id,group_id FROM roles WHERE split_version=? ORDER BY row_id",(SPLIT,)).fetchall()
    assignments, identifiers = {}, {}
    for row,group in source:
        assignments[row] = identifiers.setdefault(group,len(identifiers))
    lookup = np.full(max(assignments,default=-1)+1,-1,dtype=np.int32)
    for row,group in assignments.items():
        lookup[row] = group
    counts = []
    for code,role in db.execute('SELECT DISTINCT code,role FROM centers').fetchall():
        rows = np.fromiter((r[0] for r in db.execute('SELECT row_id FROM centers WHERE code=? AND role=?',(code,role))),
                           dtype=np.int64)
        groups = lookup[rows]
        if np.any(groups<0):
            raise ValueError('逐碳参考缺少来源角色')
        counts.append((code,role,len(rows),int(np.count_nonzero(np.bincount(groups)))))
    with db:
        db.execute('DELETE FROM support')
        db.executemany('INSERT INTO support VALUES (?,?,?,?)',counts)


def installed(app,catalog):
    root = directory(catalog)
    path = root/'manifest.json'
    if not path.is_file():
        return {}
    published = json.loads(path.read_text('utf-8'))
    if published['format'] != FORMAT or published['binding']['corpus_revision'] != catalog.revision:
        raise ValueError('逐碳参考来源不一致')
    revision = published['binding']['annotation_revision']
    annotations = PreparedAnnotations(catalog,SYSTEM,revision=revision)
    counts = defaultdict(list)
    for code,role,rows,groups in published['support']:
        counts[code].append((REVERSE_ROLE[role],rows,groups))
    output = {}
    schema = schema_hash(catalog.protocol)
    for h in range(4):
        definitions = sorted((v for v in annotations.manifest['contract']['definitions'] if v['hydrogen_count']==h),
                             key=lambda v:v['definition']['local_environment'])
        contract = make_contract(h,[v['definition'] for v in definitions],revision)
        classes = contract['classes']
        codes = dict(zip(classes,[d['code'] for d in definitions],strict=True))
        support = [(i,role,rows,groups) for i,code in enumerate(codes.values()) for role,rows,groups in counts[code]]
        rows = sum(r[2] for r in support)
        binding = {'catalog_root':str(catalog.root),'index_root':str(root),'index_revision':published['revision'],
                   'index_stamp':app.store._file_stamp(root/'index.sqlite'),'base_protocol_hash':catalog.manifest['protocol_hash'],
                   'corpus_revision':catalog.revision,'space':SYSTEM,'scope':'','variant':'full','hydrogen_count':h,
                   'codes':codes,'annotation_revision':revision,'annotation_root':str(annotations.root),
                   'annotation_stamp':app.store._file_stamp(annotations.root/'index.sqlite')}
        descriptor = {'owner':'local','snapshot':catalog.revision,'entity':'carbon_resonance','schema_hash':schema,
                      'shape':[rows,5324],'corpus_task_binding':binding,'index_hash':canonical_hash(binding),
                      'provenance':{'source_kind':'predicted','base_protocol_hash':binding['base_protocol_hash'],'atomic_task':contract}}
        block = canonical_hash({**descriptor,'matrix_sha256':catalog.revision})
        with app.store.connect() as db:
            if not db.execute('SELECT 1 FROM blocks WHERE block_id=?',(block,)).fetchone():
                db.execute('INSERT INTO blocks VALUES (?,?,?,?,?,?,?,?,?,?)',
                           (block,'local',catalog.revision,schema,'carbon_resonance','external-corpus-atomic',
                            catalog.revision,rows,5324,json.dumps(descriptor,ensure_ascii=False)))
                db.executemany('INSERT INTO vocabulary VALUES (?,?,?)',[(block,i,t) for i,t in enumerate(classes)])
                db.executemany('INSERT INTO target_support VALUES (?,?,?,?,?)',[(block,*r) for r in support])
        task = app.store.create_subset(owner='local',block_id=block,targets=classes)
        case = f'carbon_CH{h}_corpus_'+published['revision'][:12]
        output[case] = {'block_id':block,'task_id':task,'classes':classes,'title':['CH₀','CH','CH₂','CH₃'][h],
                        'entity':'carbon_resonance','source_kind':'predicted','target_kind':'single_label',
                        'registry_revision':published['revision'],
                        'reference_profile':{'profile_kind':'corpus_indexed_v1','base_case':f'carbon_CH{h}'},
                        'corpus_task':{'space':SYSTEM,'scope':'','family':'carbon','hydrogen_count':h,
                            'revision':published['revision'],'corpus_revision':catalog.revision,'annotation_revision':revision}}
    return output


def ready(store,binding):
    published = json.loads((Path(binding['index_root'])/'manifest.json').read_text('utf-8'))
    annotation_stamp=store._file_stamp(Path(binding['annotation_root'])/'index.sqlite')
    return annotation_stamp==binding['annotation_stamp'] and published['format']==FORMAT and published['status']=='ready' and (
        published['revision'],published['binding']['corpus_revision'],published['binding']['annotation_revision']
    )==(binding['index_revision'],binding['corpus_revision'],binding['annotation_revision'])


def selected(specification,role,limit,binding):
    targets = specification['targets']
    source_role = ROLE[role]
    records = []
    with readonly(Path(binding['index_root'])/'index.sqlite') as db:
        db.execute('ATTACH DATABASE ? AS corpus',((Path(binding['catalog_root'])/'catalog.sqlite').as_uri()+'?mode=ro',))
        available = {}
        for target in targets:
            item = db.execute('SELECT rows FROM support WHERE code=? AND role=?',(binding['codes'][target],source_role)).fetchone()
            available[target] = item[0] if item else 0
        allocation = allocate_rows(available,limit) if role=='context' else None
        for target in targets:
            quota = allocation['counts'][target] if allocation else available[target]
            if not quota:
                continue
            rows = db.execute('''SELECT i.row_id,i.atom,c.source_id,r.group_id FROM centers i
                CROSS JOIN corpus.compounds c ON c.row_id=i.row_id
                CROSS JOIN corpus.roles r ON r.row_id=i.row_id AND r.split_version=?
                WHERE i.code=? AND i.role=? ORDER BY i.row_id,i.atom LIMIT ?''',(SPLIT,binding['codes'][target],source_role,quota))
            records.extend(dict(row_number=row,atom=atom,parent_id=identity,sample_id=f'{identity}:C{atom}',
                                group_id=group,class_id=target,role=role) for row,atom,identity,group in rows)
    records.sort(key=lambda r:(r['row_number'],r['atom']))
    return records,available,allocation


def features(catalog,records):
    matrix = np.empty((len(records),5324),dtype=np.float32)
    indexed = defaultdict(list)
    for i,record in enumerate(records):
        indexed[record['row_number']].append((i,record['atom']))
    start,stop = catalog.protocol['summary_block'][3:5]
    with readonly(catalog.root/'catalog.sqlite') as db:
        parents = list(indexed)
        for offset in range(0,len(parents),400):
            page = parents[offset:offset+400]
            sql = "SELECT row_id,carbon_data,proton_data FROM spectra WHERE variant='default' AND row_id IN ("+','.join('?' for _ in page)+')'
            for row,carbon,proton in db.execute(sql,page):
                carbons = np.frombuffer(carbon,dtype='<f8').reshape(-1,3)
                protons = np.frombuffer(proton,dtype='<f8').reshape(-1,2)
                for i,atom in indexed.pop(row):
                    center = carbons[:,0]==atom
                    attached = protons[:,1]==atom
                    if center.sum()!=1 or attached.sum()!=int(carbons[center,2].item()):
                        raise ValueError('逐碳中心与原谱映射不一致')
                    occupancy = encode_observed_record({'carbon_rows':carbons[center],'proton_rows':protons[attached]},catalog.protocol)>0
                    occupancy[start:stop] = False
                    matrix[i,:2662] = occupancy
                    matrix[i,2662:] = encode_observed_record({'carbon_rows':carbons[~center],'proton_rows':protons[~attached]},catalog.protocol)
    if indexed:
        raise ValueError('逐碳参考谱缺失')
    return matrix


def references(app,scope,*,limit=24,offset=0,identity=None,search='',parents=None):
    binding = app.corpus_reference_binding(scope)
    catalog = app.corpus.catalog()
    from .corpus_tasks import _attach_corpus
    source = "centers i CROSS JOIN corpus.compounds c ON c.row_id=i.row_id" if identity is None else (
        "corpus.compounds c CROSS JOIN centers i ON i.row_id=c.row_id")
    filters = ["i.code=?","i.role='train'"]
    args = [binding['codes'][scope['label']]]
    if identity is not None:
        filters.append('c.source_id=?')
        args.append(identity)
    if parents is not None:
        if not parents:
            return []
        filters.append('i.row_id IN ('+','.join('?' for _ in parents)+')')
        args.extend(parents)
    if search:
        filters.append('instr(lower(c.source_id),lower(?))>0')
        args.append(search)
    sql = " FROM "+source+' WHERE '+' AND '.join(filters)
    annotation = PreparedAnnotations(catalog,SYSTEM,revision=binding['annotation_revision'])
    code = binding['codes'][scope['label']]
    with readonly(Path(binding['index_root'])/'index.sqlite') as db:
        _attach_corpus(db,binding)
        db.execute('ATTACH DATABASE ? AS annotation',((annotation.root/'index.sqlite').as_uri()+'?mode=ro',))
        rows = db.execute('SELECT DISTINCT c.row_id,c.source_id,c.smiles,c.carbon_count'+sql+
                          ' ORDER BY c.row_id LIMIT ? OFFSET ?',(*args,limit,offset)).fetchall()
        output = []
        for row,sample,smiles,carbon_count in rows:
            centers={r[0] for r in db.execute("SELECT atom FROM centers WHERE code=? AND role='train' AND row_id=?",(code,row))}
            payload = db.execute('SELECT detail_z FROM annotation.members WHERE code=? AND row_id=?',(code,row)).fetchone()[0]
            hits = [{'atom_ids':hit['atoms'],'bond_ids':hit['bonds']} for hit in json.loads(zlib.decompress(payload))['occurrences']
                    if hit['center'] in centers]
            carbon,proton = db.execute("SELECT carbon_data,proton_data FROM corpus.spectra WHERE row_id=? AND variant='default'",(row,)).fetchone()
            output.append({'carbon_rows':np.frombuffer(carbon,dtype='<f8').reshape(-1,3).tolist(),
                           'proton_rows':np.frombuffer(proton,dtype='<f8').reshape(-1,2).tolist(),
                           'sample_id':sample,'row_id':row,'canonical_smiles':smiles,'canonical_isomeric_smiles':smiles,
                           'role':'context','source_kind':'predicted','source':'COCONUT / Mnova default',
                           'carbon_count':carbon_count,'hits':hits})
    return output


def reference_count(app,scope,search=''):
    binding = app.corpus_reference_binding(scope)
    with readonly(Path(binding['index_root'])/'index.sqlite') as db:
        code=binding['codes'][scope['label']]
        if search:
            from .corpus_tasks import _attach_corpus
            _attach_corpus(db,binding)
            return db.execute("SELECT COUNT(DISTINCT i.row_id) FROM centers i CROSS JOIN corpus.compounds c ON c.row_id=i.row_id "
                              "WHERE i.code=? AND i.role='train' AND instr(lower(c.source_id),lower(?))>0",(code,search)).fetchone()[0]
        return db.execute("SELECT COUNT(DISTINCT row_id) FROM centers WHERE code=? AND role='train'",(code,)).fetchone()[0]


def candidate_positions(app,case,targets,job):
    specs = app.store.task('local',job['task_id'])
    rows, positions = {}, defaultdict(dict)
    if not targets:
        return rows,positions,positions
    quotas = {}
    scope = app.reference_target(case,targets[0]['target'])
    binding = app.corpus_reference_binding(scope)
    for item in targets:
        target=item['target']
        with readonly(Path(binding['index_root'])/'index.sqlite') as db:
            found=db.execute("SELECT rows FROM support WHERE code=? AND role='train'",(binding['codes'][target],)).fetchone()
        count = found[0] if found else 0
        quota = job.get('context_per_class') or count
        quotas[target] = min(quota,count)
    for item in targets:
        target=item['target']
        scope=app.reference_target(case,target)
        count=quotas[target]
        item.update(eligible=count,searchable=0,binding=app.carbon_index_binding(scope,target,atomic=True))
        if count>512:
            item['unavailable']='本次入模中心超过在线覆盖预算。'
            continue
        if not count:
            continue
        refs,_,_=selected({**specs,'targets':[target]},'context',count,binding)
        parents=sorted({r['row_number'] for r in refs})
        for record in references(app,scope,limit=-1,parents=parents):
            rows[record['sample_id']]=record
            positions[record['sample_id']][target]=record['hits']
    return rows,positions,positions


def example(app,entry,targets):
    from .corpus_tasks import external
    with app.store.connect() as db:
        binding=external(app.store._block(db,'local',entry['block_id']))
    catalog=app.corpus.catalog()
    with readonly(Path(binding['index_root'])/'index.sqlite') as db:
        for target in targets:
            found=db.execute("SELECT row_id,atom FROM centers WHERE code=? AND role='test' LIMIT 1",
                             (binding['codes'][target],)).fetchone()
            if found:
                row,atom=found
                observed=catalog.observations(row)
                return {'mode':'query','records':[{'sample_id':catalog.compound(row)['source_id'],
                    'carbon_rows':[[int(i),s,int(h)] for i,s,h in observed['carbon_rows']],
                    'proton_rows':[[s,int(i)] for s,i in observed['proton_rows']],
                    'target_resonance_ids':[atom]}],'source_domain':'Mnova default · 留出流程示例'}
    raise ValueError('当前类别没有逐碳留出示例，请输入自己的NMR')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--catalog',type=Path,required=True)
    args = parser.parse_args()
    catalog = CoconutCatalog(args.catalog)
    try:
        print(json.dumps(prepare(catalog),ensure_ascii=False,indent=2))
    finally:
        catalog.close()


if __name__ == '__main__':
    main()
