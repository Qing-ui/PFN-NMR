"""Metadata-only task views over the published corpus; X stays in shared CSR.

prepare() is an explicit installation step. All request/worker paths only read
the resulting ordered member and support indexes, never source chemistry.
"""
from __future__ import annotations

import argparse
import json
import random
import sqlite3
from pathlib import Path

import numpy as np

from .coconut_store import CoconutCatalog, readonly, VARIANT_BITS
from .coconut_prepared import PreparedAnnotations
from .features import canonical_hash
from .context_policy import allocate_rows

FORMAT = 'pfn-corpus-task-views-v2'
ROLE = {'context': 'train', 'calibration': 'validation', 'evaluation': 'test'}
REVERSE_ROLE = {v:k for k,v in ROLE.items()}


def directory(catalog):
    return catalog.root / 'prepared/task_context_v2'


def prepare(catalog):
    """Join existing labels/roles offline; no graph, spectrum or X evaluation."""
    from .coconut_build import BuildLease
    root = catalog.root / 'prepared/task_context_v1'
    root.mkdir(parents=True, exist_ok=True)
    skeleton = PreparedAnnotations(catalog, 'skeleton583_generated')
    binding = {'corpus_revision': catalog.revision,
               'skeleton_revision': skeleton.manifest['revision'], 'split_version': 'structure_v1'}
    published = root/'manifest.json'
    with BuildLease(root):
        if published.is_file():
            old = json.loads(published.read_text('utf-8'))
            if old['binding'] != binding:
                raise ValueError('Task index belongs to another annotation revision')
            return old
        db = sqlite3.connect((root/'index.sqlite').resolve().as_uri(), uri=True, timeout=60)
        try:
            db.execute('ATTACH DATABASE ? AS corpus', ((catalog.root/'catalog.sqlite').as_uri()+'?mode=ro',))
            db.execute('ATTACH DATABASE ? AS generated', ((skeleton.root/'index.sqlite').as_uri()+'?mode=ro',))
            db.execute('ATTACH DATABASE ? AS lookup', ((catalog.root/'prepared/reference_rows/index.sqlite').as_uri()+'?mode=ro',))
            db.executescript('''
                DROP TABLE IF EXISTS main.members; DROP TABLE IF EXISTS main.support; DROP TABLE IF EXISTS main.vocabulary;
                CREATE TABLE vocabulary(space TEXT,code INTEGER,class_id TEXT,parent_id TEXT,smiles TEXT,
                    PRIMARY KEY(space,class_id),UNIQUE(space,code));
                CREATE TABLE members(space TEXT,scope TEXT,class_id TEXT,role TEXT,row_id INTEGER,group_id TEXT,mask INTEGER,
                    PRIMARY KEY(space,scope,class_id,role,row_id)) WITHOUT ROWID;
                CREATE INDEX member_identity ON members(space,scope,row_id,class_id,role);
                CREATE TABLE support(space TEXT,scope TEXT,class_id TEXT,role TEXT,variant TEXT,rows INTEGER,groups INTEGER,
                    PRIMARY KEY(space,scope,class_id,role,variant)) WITHOUT ROWID;
                CREATE TEMP TABLE base_rows(row_id INTEGER PRIMARY KEY,role TEXT,group_id TEXT,mask INTEGER);
            ''')
            # Compact eligibility covers every source row. Only exceptional
            # non-full rows need their stored mask from the main directory.
            db.execute('''INSERT INTO base_rows SELECT r.row_id,r.role,g.group_id,
                CASE WHEN r.full=1 THEN 15 ELSE c.default_mask END
                FROM lookup.role_rows r CROSS JOIN corpus.roles g
                ON g.row_id=r.row_id AND g.split_version=r.split_version
                LEFT JOIN corpus.compounds c ON c.row_id=r.row_id AND r.full=0
                WHERE r.split_version=?''', (binding['split_version'],))
            db.execute("INSERT INTO vocabulary SELECT label_system,code,label_id,parent_id,NULL FROM corpus.vocabulary WHERE label_system IN ('broad8','fine63')")
            db.execute("INSERT INTO vocabulary SELECT 'skeleton584',code+1,label_id,NULL,smiles FROM generated.vocabulary")
            db.execute("INSERT INTO vocabulary VALUES ('skeleton584',0,'OTHER',NULL,NULL)")
            db.execute('''INSERT INTO members SELECT l.label_system,'',l.label_id,b.role,l.row_id,b.group_id,b.mask
                FROM corpus.labels l CROSS JOIN base_rows b ON b.row_id=l.row_id
                WHERE l.label_system IN ('broad8','fine63')''')
            db.execute('''INSERT INTO members SELECT 'skeleton584','',v.label_id,b.role,m.row_id,b.group_id,b.mask
                FROM generated.members m CROSS JOIN generated.vocabulary v ON v.code=m.code
                CROSS JOIN generated.records p ON p.row_id=m.row_id AND p.status='matched'
                CROSS JOIN base_rows b ON b.row_id=m.row_id''')
            # OTHER is explicit historical supervision. A newly named or
            # ambiguous structure must never be inferred to belong to OTHER.
            db.execute('''INSERT INTO members SELECT 'skeleton584','','OTHER',b.role,l.row_id,b.group_id,b.mask
                FROM corpus.labels l CROSS JOIN base_rows b ON b.row_id=l.row_id
                WHERE l.label_system='skeleton584' AND l.label_id='OTHER'
                AND NOT EXISTS(SELECT 1 FROM generated.members m WHERE m.row_id=l.row_id)''')
            # Fine-class parents are the frozen mapping. Skeleton scopes use
            # actual co-labelled molecules, not a guess from a skeleton name.
            db.execute('''INSERT INTO members SELECT m.space,v.parent_id,m.class_id,m.role,m.row_id,m.group_id,m.mask
                FROM members m CROSS JOIN vocabulary v ON v.space=m.space AND v.class_id=m.class_id
                WHERE m.space='fine63' AND m.scope='' AND v.parent_id IS NOT NULL AND v.parent_id!='' ''')
            db.execute('''INSERT INTO members SELECT m.space,l.label_id,m.class_id,m.role,m.row_id,m.group_id,m.mask
                FROM members m CROSS JOIN corpus.labels l ON l.row_id=m.row_id AND l.label_system='broad8'
                WHERE m.space='skeleton584' AND m.scope='' ''')
            for variant, bits in VARIANT_BITS.items():
                db.execute('''INSERT INTO support SELECT space,scope,class_id,role,?,COUNT(*),COUNT(DISTINCT group_id)
                    FROM members WHERE (mask & ?)=? GROUP BY space,scope,class_id,role''', (variant,bits,bits))
            db.execute('ANALYZE main')
            db.commit()
            check=db.execute('PRAGMA integrity_check').fetchone()[0]
            if check!='ok':raise ValueError(check)
            counts={space:db.execute("SELECT COUNT(*) FROM members WHERE space=? AND scope=''",(space,)).fetchone()[0]
                    for space in ('broad8','fine63','skeleton584')}
            value={'format':FORMAT,'status':'ready','binding':binding,
                   'revision':canonical_hash({'format':FORMAT,**binding,'counts':counts}),
                   'counts':counts,'source_graph_reads':0,'feature_copies':0}
            temporary=published.with_suffix('.tmp')
            temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
            temporary.replace(published)
            return value
        finally:
            db.close()


def read_manifest(root):
    value=json.loads((Path(root)/'manifest.json').read_text('utf-8'))
    if value.get('format')!=FORMAT or value.get('status')!='ready':
        raise ValueError('全库任务成员索引尚未发布')
    return value


def anchor_historical_roles(catalog, project_root):
    """Publish a new split view anchored to installed 584 reference roles.

    Existing source/Job splits stay immutable. Whole source structure groups
    follow an anchor; no group can straddle roles in this new task revision.
    Frozen labels disambiguate only already-known multi-assignment records.
    """
    from .coconut_build import BuildLease
    from .store import file_hash
    original=Path(project_root)/'data/historical584_20261101/records.sqlite'
    root=directory(catalog);root.mkdir(parents=True,exist_ok=True)
    previous=catalog.root/'prepared/task_context_v1'
    legacy=json.loads((previous/'manifest.json').read_text('utf-8'))
    binding={**legacy['binding'],'role_policy':'frozen584_context_groups_then_structure_v1',
             'frozen584_sha256':file_hash(original),'split_version':'corpus_task_context_v2'}
    with BuildLease(root):
        published=root/'manifest.json'
        if published.is_file():
            value=read_manifest(root)
            if value['binding']!=binding:raise ValueError('Frozen role anchors changed')
            return value
        db=sqlite3.connect((root/'index.sqlite').as_uri(),uri=True,timeout=60)
        try:
            with readonly(previous/'index.sqlite') as old:old.backup(db)
            db.execute('ATTACH DATABASE ? AS corpus',((catalog.root/'catalog.sqlite').as_uri()+'?mode=ro',))
            db.execute('ATTACH DATABASE ? AS frozen',(original.resolve().as_uri()+'?mode=ro',))
            skeleton=PreparedAnnotations(catalog,'skeleton583_generated')
            db.execute('ATTACH DATABASE ? AS generated',((skeleton.root/'index.sqlite').as_uri()+'?mode=ro',))
            db.executescript('''CREATE TEMP TABLE anchors(group_id TEXT PRIMARY KEY,role TEXT);
                CREATE TEMP TABLE anchor_rows AS SELECT c.row_id,r.group_id,f.label,
                CASE f.role WHEN 'context' THEN 'train' WHEN 'calibration' THEN 'validation'
                WHEN 'evaluation' THEN 'test' END AS role
                FROM frozen.records f CROSS JOIN corpus.compounds c ON c.source_id=f.sample_id
                CROSS JOIN corpus.roles r ON r.row_id=c.row_id AND r.split_version='structure_v1';''')
            # The old record split and the new source connectivity grouping
            # differ. This explicitly new task split keeps an entire group in
            # Context when it contains original Context, removing its other
            # records from this revision's Calibration. Original task splits
            # are untouched and their benchmark scores cannot be reused.
            db.execute('''INSERT INTO anchors SELECT group_id,CASE
                WHEN SUM(role='test')>0 THEN 'test' WHEN SUM(role='train')>0 THEN 'train'
                ELSE 'validation' END FROM anchor_rows GROUP BY group_id''')
            # A previously supplied exact class remains independent evidence
            # when that class is among the generated possibilities.
            db.execute('''INSERT OR IGNORE INTO members SELECT 'skeleton584','',v.label_id,a.role,
                a.row_id,a.group_id,c.default_mask FROM anchor_rows a
                CROSS JOIN generated.members m ON m.row_id=a.row_id
                CROSS JOIN generated.vocabulary v ON v.code=m.code AND v.label_id=a.label
                CROSS JOIN corpus.compounds c ON c.row_id=a.row_id
                WHERE NOT EXISTS(SELECT 1 FROM members existing WHERE existing.space='skeleton584'
                    AND existing.scope='' AND existing.class_id=v.label_id AND existing.row_id=a.row_id)''')
            db.execute('CREATE INDEX IF NOT EXISTS member_groups ON members(group_id)')
            db.execute('''UPDATE members SET role=(SELECT a.role FROM anchors a WHERE a.group_id=members.group_id)
                WHERE group_id IN (SELECT group_id FROM anchors)''')
            db.execute('''INSERT OR IGNORE INTO members SELECT m.space,l.label_id,m.class_id,m.role,m.row_id,m.group_id,m.mask
                FROM members m CROSS JOIN corpus.labels l ON l.row_id=m.row_id AND l.label_system='broad8'
                WHERE m.space='skeleton584' AND m.scope='' ''')
            db.execute('DELETE FROM support')
            for variant,bits in VARIANT_BITS.items():
                db.execute('''INSERT INTO support SELECT space,scope,class_id,role,?,COUNT(*),COUNT(DISTINCT group_id)
                    FROM members WHERE (mask & ?)=? GROUP BY space,scope,class_id,role''',(variant,bits,bits))
            if db.execute('SELECT group_id FROM members GROUP BY group_id HAVING COUNT(DISTINCT role)>1 LIMIT 1').fetchone():
                raise ValueError('同一结构组跨Context／校准／评估')
            db.execute('ANALYZE main');db.commit()
            if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise ValueError('Task view integrity failed')
            counts={s:db.execute("SELECT COUNT(*) FROM members WHERE space=? AND scope=''",(s,)).fetchone()[0] for s in ('broad8','fine63','skeleton584')}
            value={'format':FORMAT,'status':'ready','binding':binding,'counts':counts,
                   'revision':canonical_hash({'format':FORMAT,**binding,'counts':counts}),
                   'source_graph_reads':0,'feature_copies':0,'anchored_groups':db.execute('SELECT COUNT(*) FROM anchors').fetchone()[0]}
            temporary=published.with_suffix('.tmp');temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8');temporary.replace(published)
            return value
        finally:db.close()


def external(block):
    return json.loads(block['manifest_json']).get('corpus_task_binding')


def prepare_group_index(catalog):
    """Prepare comparison group bitmaps once, without visiting source graphs."""
    from .coconut_build import BuildLease
    from .store import LocalFeatureStore
    root=directory(catalog);manifest=read_manifest(root);published=root/'groups.json'
    with BuildLease(root):
        if published.is_file():
            value=json.loads(published.read_text('utf-8'))
            if value['revision']!=manifest['revision']:raise ValueError('Comparison bitmap version changed')
            return value
        with readonly(root/'index.sqlite') as source:
            codes={r[0]:i for i,r in enumerate(source.execute('SELECT DISTINCT group_id FROM members ORDER BY group_id'))}
            width=(len(codes)+7)//8;masks={}
            for r in source.execute('SELECT space,scope,class_id,role,group_id,mask FROM members'):
                code=codes[r['group_id']]
                for variant,bits in VARIANT_BITS.items():
                    if r['mask']&bits!=bits:continue
                    key=(r['space'],r['scope'],r['class_id'],r['role'],variant)
                    if key not in masks:masks[key]=bytearray(width)
                    masks[key][code//8]|=1<<(code%8)
        path=root/'groups.sqlite';db=sqlite3.connect(path)
        try:
            db.execute('CREATE TABLE IF NOT EXISTS groups(space TEXT,scope TEXT,class_id TEXT,role TEXT,variant TEXT,bits BLOB,PRIMARY KEY(space,scope,class_id,role,variant)) WITHOUT ROWID')
            db.execute('DELETE FROM groups')
            db.executemany('INSERT INTO groups VALUES (?,?,?,?,?,?)',[( *key,bytes(bits).rstrip(b'\0')) for key,bits in masks.items()])
            db.commit()
        finally:db.close()
        value={'revision':manifest['revision'],'groups':len(codes),'stamp':LocalFeatureStore._file_stamp(path)}
        temporary=published.with_suffix('.tmp');temporary.write_text(json.dumps(value),encoding='utf-8');temporary.replace(published)
        return value


def comparison_ready(binding):
    from .store import LocalFeatureStore
    root=Path(binding['index_root'])
    if binding.get('taxonomy_members'):
        try:return binding['index_stamp']==LocalFeatureStore._file_stamp(root/'index.sqlite')
        except OSError:return False
    try:
        value=json.loads((root/'groups.json').read_text('utf-8'))
        return value['revision']==binding['index_revision'] and value['stamp']==LocalFeatureStore._file_stamp(root/'groups.sqlite')
    except (OSError,ValueError,KeyError):return False


def comparison_incidence(binding, domain):
    if binding.get('taxonomy_members'):
        from .corpus_taxonomy import support
        with readonly(Path(binding['index_root'])/'index.sqlite') as db:
            masks=support(db,{c:binding['taxonomy_members'][c] for c in domain},
                          binding['variant'],include_incidence=True)
        return [{'class_id':target,'role':REVERSE_ROLE[role],'bits':bits.to_bytes((bits.bit_length()+7)//8,'little')}
                for target,roles in masks.items() for role,bits in roles.items()]
    with readonly(Path(binding['index_root'])/'groups.sqlite') as db:
        slots=','.join('?' for _ in domain)
        return [{'class_id':r['class_id'],'role':REVERSE_ROLE[r['role']],'bits':r['bits']} for r in db.execute(
            'SELECT class_id,role,bits FROM groups WHERE space=? AND scope=? AND variant=? AND class_id IN ('+slots+')',
            (binding['space'],binding['scope'],binding['variant'],*domain))]


def readiness(store, block, binding):
    try:
        if binding.get('space')=='carbon148_generated':
            from .corpus_atomic import ready as atomic_ready
            ready=atomic_ready(store,binding)
        elif binding.get('rule_root'):
            from .corpus_custom import ready as custom_ready
            ready=custom_ready(store,binding)
        elif binding.get('target'):
            from .corpus_fragments import ready as fragment_ready
            ready=fragment_ready(store,binding)
        elif binding.get('taxonomy_members'):
            from .corpus_taxonomy import manifest as taxonomy_manifest
            ready=taxonomy_manifest(Path(binding['index_root']),binding['corpus_revision'])['revision']==binding['index_revision']
        else:
            manifest=read_manifest(binding['index_root'])
            ready=manifest['revision']==binding['index_revision'] and manifest['binding']['corpus_revision']==binding['corpus_revision']
        # The installed immutable source revision is checked without hashing
        # gigabytes on the request path.
        source=json.loads((Path(binding['catalog_root'])/'manifest.json').read_text('utf-8'))
        ready=ready and source['revision']==binding['corpus_revision'] and source['protocol_hash']==binding['base_protocol_hash']
        ready=ready and store._file_stamp(Path(binding['index_root'])/'index.sqlite')==binding['index_stamp']
    except (OSError,ValueError,KeyError):ready=False
    return {'ready':ready,'status':'ready' if ready else 'version_mismatch',
            'reason':'' if ready else '全库任务索引或特征版本已变化，请重新选择当前数据库',
            'block_id':block['block_id'],'schema_hash':block['schema_hash'],'columns':block['columns'],
            'matrix_sha256':block['matrix_sha256'],'index_version':FORMAT,
            'validation':'published_corpus_and_task_revisions','verified_at':None,
            'runtime_full_scan':False,'runtime_structure_matching':False}


def register(store, catalog, space, *, scope='', variant='full'):
    """Register only a small immutable descriptor, vocabulary and support."""
    manifest=read_manifest(directory(catalog))
    if manifest['binding']['corpus_revision']!=catalog.revision or variant not in VARIANT_BITS:
        raise ValueError('全库任务绑定无效')
    binding={'catalog_root':str(catalog.root),'index_root':str(directory(catalog)),
             'index_revision':manifest['revision'],'corpus_revision':catalog.revision,
             'base_protocol_hash':catalog.manifest['protocol_hash'],'space':space,'scope':scope,'variant':variant}
    binding['index_stamp']=store._file_stamp(directory(catalog)/'index.sqlite')
    if space=='skeleton584' and scope.startswith('np:'):
        from .corpus_taxonomy import browse_path
        predicates, parameters = browse_path(catalog, scope)
        binding.update(scope='', taxonomy_scope=scope, taxonomy_predicates=predicates,
                       taxonomy_parameters=parameters)
    with readonly(directory(catalog)/'index.sqlite') as source:
        vocabulary=[dict(r) for r in source.execute('SELECT * FROM vocabulary WHERE space=? ORDER BY code',(space,))]
        support=(scaffold_scope_support(catalog, scope, variant) if binding.get('taxonomy_scope') else
                 [dict(r) for r in source.execute('SELECT * FROM support WHERE space=? AND scope=? AND variant=?',(space,scope,variant))])
    if scope:
        active={s['class_id'] for s in support if s['role']=='train' and s['rows']}
        vocabulary=[v for v in vocabulary if v['class_id'] in active]
    if len(vocabulary)<2:raise ValueError('当前大类范围没有至少两种可比较的骨架／细类')
    targets=[v['class_id'] for v in vocabulary]
    descriptor={'owner':'local','snapshot':catalog.revision,'entity':'molecule','schema_hash':binding['base_protocol_hash'],
                'corpus_task_binding':binding,'index_hash':canonical_hash(binding),
                'provenance':{'base_protocol_hash':binding['base_protocol_hash'],'source_kind':'predicted','corpus_task_binding':binding}}
    block_id=canonical_hash(descriptor)
    with store.connect() as db:
        if not db.execute('SELECT 1 FROM blocks WHERE block_id=?',(block_id,)).fetchone():
            db.execute('INSERT INTO blocks VALUES (?,?,?,?,?,?,?,?,?,?)',
                (block_id,'local',catalog.revision,binding['base_protocol_hash'],'molecule','external-corpus',
                 catalog.revision,sum(s['rows'] for s in support),2662,json.dumps(descriptor,ensure_ascii=False)))
            db.executemany('INSERT INTO vocabulary VALUES (?,?,?)',[(block_id,i,t) for i,t in enumerate(targets)])
            codes={t:i for i,t in enumerate(targets)}
            db.executemany('INSERT INTO target_support VALUES (?,?,?,?,?)',
                [(block_id,codes[s['class_id']],REVERSE_ROLE[s['role']],s['rows'],s['groups'])
                 for s in support if s['class_id'] in codes and s['role'] in REVERSE_ROLE])
    return {'block_id':block_id,'task_id':store.create_subset(owner='local',block_id=block_id,targets=targets),
            'classes':targets,'vocabulary':vocabulary,'binding':binding}


def scaffold_scope_support(catalog, scope, variant):
    from . import corpus_taxonomy as tax

    root = tax.directory(catalog)
    nodes = tax.manifest(root, catalog.revision)['nodes']
    if scope not in nodes:
        raise ValueError('未知骨架分类范围')
    signatures = nodes[scope]['signatures']
    placeholders = ','.join('?' for _ in signatures)
    bits = VARIANT_BITS[variant]
    with readonly(directory(catalog)/'index.sqlite') as db:
        db.execute('ATTACH DATABASE ? AS taxonomy', ((root/'index.sqlite').as_uri()+'?mode=ro',))
        return [dict(row) for row in db.execute(
            """SELECT m.class_id,m.role,COUNT(*) AS rows,COUNT(DISTINCT m.group_id) AS groups
               FROM taxonomy.buckets b CROSS JOIN taxonomy.tax_members t ON t.bucket=b.id
               CROSS JOIN members m INDEXED BY member_identity ON m.row_id=t.row_id
               WHERE m.space='skeleton584' AND m.scope='' AND m.class_id<>'OTHER'
               AND b.signature IN (""" + placeholders + """) AND (m.mask & ?)=?
               GROUP BY m.class_id,m.role""", (*signatures,bits,bits))]


def _scoped_scaffold_records(binding, specification, role, limit):
    seed = int(canonical_hash([binding['index_revision'], binding['taxonomy_scope'],
                               binding['variant'], specification['targets'], role])[:13], 16)
    rng = random.Random(seed)
    with readonly(Path(binding['index_root'])/'index.sqlite') as db:
        _attach_corpus(db,binding)
        rows = {}
        for target in specification['targets']:
            sql, params = _reference_query(binding, target, role=role)
            rows[target] = db.execute('SELECT m.row_id,m.group_id'+sql+' ORDER BY m.row_id', params).fetchall()
    available = {target: len(values) for target, values in rows.items()}
    allocation = allocate_rows(available, limit) if role=='context' else None
    records = []
    for target, values in rows.items():
        quota = allocation['counts'][target] if allocation else len(values)
        selected = rng.sample(values, quota) if quota < len(values) else values
        records.extend({'row_number':row['row_id'], 'group_id':row['group_id'],
                        'class_id':target, 'role':role} for row in selected)
    return records, available, allocation, seed


def selected_records(store, specification, block, role, limit):
    binding=external(block)
    check=readiness(store,block,binding)
    if not check['ready']:raise ValueError(check['reason'])
    atomic=block['entity']=='carbon_resonance'
    seed=None
    if binding.get('taxonomy_members'):
        from .corpus_taxonomy import selected
        records,available,allocation,seed=selected(specification,role,limit,binding)
    elif binding.get('taxonomy_scope'):
        records,available,allocation,seed=_scoped_scaffold_records(binding,specification,role,limit)
    elif atomic:
        from .corpus_atomic import selected
        records,available,allocation=selected(specification,role,limit,binding)
    elif binding.get('rule_root'):
        from .corpus_custom import selected
        records,available,allocation=selected(specification,role,limit,binding)
    elif binding.get('target'):
        from .corpus_fragments import selected
        records,available,allocation=selected(specification,role,limit,binding)
    else:
        bits=VARIANT_BITS[binding['variant']]
        targets=specification['targets']
        projection=specification.get('projection')
        output_groups=projection['groups'] if projection else {t:[t] for t in targets}
        with readonly(Path(binding['index_root'])/'index.sqlite') as db:
            available={t:0 for t in targets}
            for t,labels in output_groups.items():
                for label in labels:
                    row=db.execute('SELECT rows FROM support WHERE space=? AND scope=? AND variant=? AND role=? AND class_id=?',
                        (binding['space'],binding['scope'],binding['variant'],ROLE[role],label)).fetchone()
                    available[t]+=row[0] if row else 0
            allocation=allocate_rows(available,limit) if role=='context' else None
            records=[]
            for t,labels in output_groups.items():
                quota=allocation['counts'][t] if allocation else available[t]
                records.extend({'row_number':r['row_id'],'group_id':r['group_id'],'class_id':t,'role':role}
                    for r in db.execute('''SELECT row_id,group_id FROM members WHERE space=? AND scope=? AND class_id IN ('''+','.join('?' for _ in labels)+''')
                        AND role=? AND (mask & ?)=? ORDER BY row_id LIMIT ?''',
                        (binding['space'],binding['scope'],*labels,ROLE[role],bits,bits,quota)))
    records.sort(key=lambda r:r['row_number'])
    ids=[r['row_number'] for r in records]
    if atomic:
        if len({(r['row_number'],r['atom']) for r in records})!=len(records):
            raise ValueError('互斥逐碳任务包含重复中心归属')
    else:
        if len(ids)!=len(set(ids)):raise ValueError('互斥任务包含重复归属，不能作为单标签上下文')
        identities={}
        with readonly(Path(binding['catalog_root'])/'catalog.sqlite') as db:
            for start in range(0,len(ids),400):
                part=ids[start:start+400]
                identities.update(db.execute('SELECT row_id,source_id FROM compounds WHERE row_id IN ('+','.join('?' for _ in part)+')',part))
        for record in records:record['sample_id']=identities[record['row_number']]
    selection={'policy':'indexed_uniform_sample_v1' if seed is not None else 'corpus_index_rows_v1',
               'per_class_limit':limit or None,'seed':seed,
               'eligible_rows':sum(available.values()),'selected_rows':len(records),
               'members_sha256':canonical_hash([r['sample_id'] for r in records]),
               'corpus_revision':binding['corpus_revision'],'index_revision':binding['index_revision']}
    if allocation:selection.update(execution_budget=allocation,limit_unit='output_class')
    return specification,block,records,selection


def batch(store, specification, block, records, selection, role):
    binding=external(block)
    catalog=CoconutCatalog(binding['catalog_root'])
    try:
        ids=[r['row_number'] for r in records]
        if block['entity']=='carbon_resonance':
            from .corpus_atomic import features
            matrix=features(catalog,records)
        else:
            matrix=catalog.features(ids,variant='full',require_eligible=False)
        return {'X':matrix,
                'y':np.asarray([specification['targets'].index(r['class_id']) for r in records],dtype=np.int32),
                'sample_ids':[r['sample_id'] for r in records],'groups':[r['group_id'] for r in records],
                'classes':specification['targets'],'row_numbers':np.asarray(ids,dtype=np.int64),
                'schema_hash':block['schema_hash'],'base_protocol_hash':binding['base_protocol_hash'],
                'context_selection':selection if role=='context' else None}
    finally:catalog.close()


def entry(app, space, scope=''):
    if space not in ('skeleton584','broad8','fine63'):raise ValueError('未知全库任务')
    catalog=app.corpus.catalog()
    taxonomy_scope = space=='skeleton584' and scope.startswith('np:')
    if taxonomy_scope:
        from .corpus_taxonomy import directory as taxonomy_directory, manifest as taxonomy_manifest
        nodes = taxonomy_manifest(taxonomy_directory(catalog), catalog.revision)['nodes']
        if scope not in nodes:raise ValueError('未知骨架分类范围')
        variants={}
        for variant in VARIANT_BITS:
            try:
                variants[variant]=register(app.store,catalog,space,scope=scope,variant=variant)
            except ValueError as error:
                if variant=='full' or str(error)!='当前大类范围没有至少两种可比较的骨架／细类':
                    raise
    else:
        with readonly(directory(catalog)/'index.sqlite') as db:
            if scope and not db.execute("SELECT 1 FROM vocabulary WHERE space='broad8' AND class_id=?",(scope,)).fetchone():
                raise ValueError('未知大类范围')
        variants={v:register(app.store,catalog,space,scope=scope,variant=v) for v in VARIANT_BITS}
    base=variants['full']
    family={'skeleton584':'skeleton','broad8':'broad','fine63':'fine'}[space]
    identity=canonical_hash({'space':space,'scope':scope,'revision':base['binding']['index_revision']})
    case=family+'_corpus_'+identity[:16]
    title={'skeleton584':'骨架','broad8':'天然产物大类','fine63':'天然产物细类'}[space]
    if scope:
        from .service import TAXONOMY_LABELS
        title=(nodes[scope]['zh'] if taxonomy_scope else TAXONOMY_LABELS.get(scope,scope))+' · '+title
    result={k:base[k] for k in ('block_id','task_id','classes')}
    result.update(entity='molecule',target_kind='single_label',title=title,source_kind='predicted',
        corpus_task={'space':space,'scope':scope,'revision':base['binding']['index_revision'],
                     'corpus_revision':catalog.revision,'blocks':{v:b['block_id'] for v,b in variants.items()},'family':family},
        reference_profile={'profile_kind':'corpus_indexed_v1','space':family},
        registry_revision=identity,preflight=app.store.preflight('local',base['task_id']))
    if space in ('broad8','fine63'):result['asset_kind']='frozen_taxonomy8_63'
    return case,result


def installed_entries(app):
    """Read published metadata only. Missing preparation is never auto-run."""
    try:catalog=app.corpus.catalog()
    except (ValueError,OSError):return {}
    if not (directory(catalog)/'manifest.json').is_file():return {}
    definitions=[{'space':s,'scope':''} for s in ('skeleton584','broad8','fine63')]
    path=app.store.root/'corpus-scopes.json'
    if path.is_file():definitions.extend(json.loads(path.read_text('utf-8')))
    values={}
    for definition in definitions:
        case,value=entry(app,**definition)
        values[case]=value
    from . import corpus_atomic, corpus_fragments, corpus_taxonomy
    values.update(corpus_taxonomy.installed(app,catalog))
    values.update(corpus_atomic.installed(app,catalog))
    if (corpus_fragments.directory(catalog)/'manifest.json').is_file():
        case,value=corpus_fragments.entry(app,catalog)
        values[case]=value
    return values


def create_scope(app, body):
    if not isinstance(body,dict) or set(body)!={'space','scope'}:raise ValueError('大类范围参数无效')
    case,value=entry(app,body['space'],body['scope'])
    with app.lock:
        app.catalog[case]=value
        path=app.store.root/'corpus-scopes.json'
        values=json.loads(path.read_text('utf-8')) if path.is_file() else []
        if body not in values:
            values.append(body)
            from .service import atomic_json
            atomic_json(path,values)
    return {'case':case}


def _reference_query(binding, target, *, role='context', ids=None, search='', spectra=False):
    bits = VARIANT_BITS[binding['variant']]
    if binding.get('taxonomy_members'):
        signatures=binding['taxonomy_members'][target]
        slots=','.join('?' for _ in signatures)
        params=[*signatures,bits,bits]
        source=("buckets b CROSS JOIN tax_members m ON m.bucket=b.id CROSS JOIN corpus.compounds c ON c.row_id=m.row_id"
                if ids is None else
                "corpus.compounds c CROSS JOIN buckets b CROSS JOIN tax_members m ON m.bucket=b.id AND m.row_id=c.row_id")
        if spectra:source+=" CROSS JOIN corpus.spectra s ON s.row_id=m.row_id AND s.variant='default'"
        sql=f" FROM {source} WHERE b.signature IN ({slots}) AND (b.mask & ?)=?"
        if role is not None:
            sql+=' AND b.role=?'
            params.append(ROLE[role])
        if ids is not None:
            sql+=' AND c.source_id IN ('+','.join('?' for _ in ids)+')'
            params.extend(ids)
        if search:
            sql+=' AND instr(lower(c.source_id),lower(?))>0'
            params.append(search)
        return sql,params
    params = [binding['space'],binding['scope'],target,bits,bits]
    if ids is None:
        source = "members m CROSS JOIN corpus.compounds c ON c.row_id=m.row_id"
    else:
        source = "corpus.compounds c CROSS JOIN members m ON m.row_id=c.row_id"
    if spectra:
        source += " CROSS JOIN corpus.spectra s ON s.row_id=m.row_id AND s.variant='default'"
    sql = f""" FROM {source}
        WHERE m.space=? AND m.scope=? AND m.class_id=? AND (m.mask & ?)=?"""
    if role is not None:
        sql += ' AND m.role=?'
        params.append(ROLE[role])
    if binding.get('taxonomy_scope'):
        sql += ' AND ' + ' AND '.join(binding['taxonomy_predicates'])
        params.extend(binding['taxonomy_parameters'])
    if ids is not None:
        sql += ' AND c.source_id IN ('+','.join('?' for _ in ids)+')'
        params.extend(ids)
    if search:
        sql += ' AND instr(lower(c.source_id),lower(?))>0'
        params.append(search)
    return sql,params


def _attach_corpus(db,binding):
    db.execute('ATTACH DATABASE ? AS corpus',((Path(binding['catalog_root'])/'catalog.sqlite').as_uri()+'?mode=ro',))


def reference_count(binding,target,search=''):
    if binding.get('rule_root'):
        from .corpus_custom import reference_count as count
        return count(binding,search)
    if binding.get('target'):
        from .corpus_fragments import reference_count as count
        return count(binding,search)
    with readonly(Path(binding['index_root'])/'index.sqlite') as db:
        if not search and binding.get('taxonomy_members'):
            from .corpus_taxonomy import buckets
            return sum(r['rows'] for r in buckets(db,binding['taxonomy_members'][target],VARIANT_BITS[binding['variant']],ROLE['context']))
        if not search and not binding.get('taxonomy_scope'):
            row = db.execute('SELECT rows FROM support WHERE space=? AND scope=? AND class_id=? AND role=? AND variant=?',
                (binding['space'],binding['scope'],target,ROLE['context'],binding['variant'])).fetchone()
            return row[0] if row else 0
        _attach_corpus(db,binding)
        sql,params = _reference_query(binding,target,search=search)
        return db.execute('SELECT COUNT(*)'+sql,params).fetchone()[0]


def reference_spectra(binding,target):
    """Fetch one eligible category's stored carbon vectors using its member key."""
    with readonly(Path(binding['index_root'])/'index.sqlite') as db:
        _attach_corpus(db,binding)
        sql,params = _reference_query(binding,target,spectra=True)
        for identity,packed in db.execute('SELECT c.source_id,s.carbon_data'+sql+' ORDER BY m.row_id',params):
            peaks = np.frombuffer(packed,dtype='<f8').reshape(-1,3)[:,1]
            if len(peaks):
                yield identity,np.sort(peaks)


def records(app, binding, *, target=None, ids=None, limit=6, offset=0, search='', role='context', observations=True):
    """Read exact indexed members; structures are for rendering, never labelling."""
    if binding.get('target'):
        if binding.get('rule_root'):
            from .corpus_custom import reference_rows
        else:
            from .corpus_fragments import reference_rows
        if target != 'present':
            raise ValueError('片段参考展示仅用于已标记阳性')
        return reference_rows(binding,role=role,ids=ids,limit=limit,offset=offset,
                              search=search,observations=observations)
    if ids is not None and not ids:
        return []
    with readonly(Path(binding['index_root'])/'index.sqlite') as db:
        _attach_corpus(db,binding)
        sql,params = _reference_query(binding,target,role=role,ids=ids,search=search,spectra=observations)
        columns = 'm.row_id,c.source_id,c.smiles,'+("'np-group-'||m.group_no AS group_id" if binding.get('taxonomy_members') else 'm.group_id')
        if observations:
            columns += ',s.carbon_data,s.proton_data'
        order='b.id,m.position' if binding.get('taxonomy_members') and ids is None else 'm.row_id'
        rows = db.execute('SELECT '+columns+sql+' ORDER BY '+order+' LIMIT ? OFFSET ?',(*params,limit,offset)).fetchall()
    values = []
    for row in rows:
        record = dict(sample_id=row['source_id'],canonical_smiles=row['smiles'],canonical_isomeric_smiles=row['smiles'],
                      role=role,group=row['group_id'],source_kind='predicted',source='COCONUT / Mnova default',row_id=row['row_id'])
        if observations:
            record.update(carbon_rows=np.frombuffer(row['carbon_data'],dtype='<f8').reshape(-1,3).tolist(),
                          proton_rows=np.frombuffer(row['proton_data'],dtype='<f8').reshape(-1,2).tolist())
        values.append(record)
    return values


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--catalog',type=Path,required=True)
    parser.add_argument('--project-root',type=Path)
    args=parser.parse_args()
    catalog=CoconutCatalog(args.catalog)
    try:
        value=prepare(catalog)
        if args.project_root:
            value=anchor_historical_roles(catalog,args.project_root)
            prepare_group_index(catalog)
        print(json.dumps(value,ensure_ascii=False))
    finally:catalog.close()


if __name__=='__main__':main()
