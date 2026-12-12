"""Prepare and index explicitly assigned private carbon references once."""
from collections import Counter, defaultdict
import json
from pathlib import Path

import numpy as np
from rdkit import Chem, rdBase

from . import atomic, atomic_reference
from .atomic_contract import make_contract, parse_environment
from .features import canonical_hash
from .store import file_hash

ASSIGNMENT = 'smiles_atom_map_v1'
IMPLEMENTATION = file_hash(Path(__file__))


def install(store):
    with store.connect() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS private_carbon_builds(
            build_id TEXT PRIMARY KEY, owner TEXT NOT NULL, entry_json TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS private_carbon_centers(
            block_id TEXT NOT NULL, center_id TEXT NOT NULL, parent_id TEXT NOT NULL,
            target TEXT NOT NULL, peak_id INTEGER NOT NULL, role TEXT NOT NULL,
            carbon_count INTEGER NOT NULL, hit_json TEXT NOT NULL,
            PRIMARY KEY(block_id,center_id)) WITHOUT ROWID;
        CREATE INDEX IF NOT EXISTS private_carbon_pool ON private_carbon_centers
            (block_id,role,target,parent_id,peak_id);
        """)


def contract(root, h):
    path = root / 'configs' / 'libraries' / f'historical_CH{h}.json'
    value = json.loads(path.read_text('utf-8'))
    return make_contract(h, value if h == 3 else value['definitions'], file_hash(path))


def project(records, vocabulary):
    """Use the same first-shell rule as the frozen system reference."""
    h = vocabulary['hydrogen_count']
    signatures = {}
    for target, definition in zip(vocabulary['classes'], vocabulary['definitions'], strict=True):
        center, neighbors = parse_environment(definition['local_environment'])
        signatures[center, tuple(sorted(neighbors))] = target
    stats = dict.fromkeys(('centers','outside_vocabulary','incomplete_protons','unknown_carbon_type'), 0)
    for record in records:
        mol = Chem.MolFromSmiles(record['canonical_smiles'])
        atoms = {}
        for atom in mol.GetAtoms():
            tag = atom.GetAtomMapNum()
            if tag:
                if tag in atoms:
                    raise ValueError(f"SMILES 原子映射号重复：{record['sample_id']} · {tag}")
                atoms[tag] = atom
        positions = {hit['atom_ids'][0]: (target,hit) for target,hits in
                     atomic_reference._positions(mol,signatures).items() for hit in hits}
        hydrogen = Counter(int(row[1]) for row in record['proton_rows'])
        carbon_count = sum(a.GetAtomicNum() == 6 for a in mol.GetAtoms())
        centers = []
        for peak, _, observed_h in record['carbon_rows']:
            peak = int(peak)
            atom = atoms.get(peak)
            if atom is None or atom.GetAtomicNum() != 6:
                raise ValueError(f"碳峰 ID 没有对应的 SMILES 碳原子映射号：{record['sample_id']} · {peak}")
            actual_h = atom.GetTotalNumHs(includeNeighbors=True)
            if observed_h != -1 and observed_h != actual_h:
                raise ValueError(f"碳峰类型与对应的 SMILES 碳原子不一致：{record['sample_id']} · {peak}")
            if actual_h != h:
                continue
            if observed_h == -1:
                stats['unknown_carbon_type'] += 1
                continue
            if hydrogen[peak] != h:
                stats['incomplete_protons'] += 1
                continue
            matched = positions.get(atom.GetIdx())
            if matched is None:
                stats['outside_vocabulary'] += 1
                continue
            target,hit = matched
            stats['centers'] += 1
            centers.append((f"{record['sample_id']}:C{peak}", target, peak, carbon_count, hit))
        if centers:
            yield record, centers, stats
    # Report excluded centers even if the final records contained no eligible peak.
    yield None, [], stats


def _encode(projected, size, protocol, h):
    matrix = np.empty((size,5324), dtype=np.float32)
    batch, expected, offset = [], [], 0

    def flush():
        nonlocal offset
        if batch:
            ids, values, _ = atomic.encode_atomic_records(batch,protocol,h)
            if ids != expected:
                raise ValueError('逐碳参考特征与峰 ID 不一致')
            matrix[offset:offset+len(ids)] = values
            offset += len(ids)
            batch.clear()
            expected.clear()

    for record, centers in projected:
        for i in range(0,len(centers),128):
            chunk = centers[i:i+128]
            if len(expected)+len(chunk)>128:
                flush()
            batch.append({**{k:record[k] for k in ('sample_id','carbon_rows','proton_rows')},
                          'target_resonance_ids':[center[2] for center in chunk]})
            expected.extend(center[0] for center in chunk)
    flush()
    return matrix


def prepare(app, owner, request):
    allowed = {'snapshot_id','hydrogen_count','assignment','title'}
    if set(request)-allowed or request.get('assignment') != ASSIGNMENT:
        raise ValueError('请选择使用 SMILES 原子映射号作为碳峰 ID')
    h, title = request.get('hydrogen_count'), request.get('title')
    if type(h) is not int or not 0<=h<=3 or title is not None and not isinstance(title,str):
        raise ValueError('请选择 CH₀、CH、CH₂ 或 CH₃')
    snapshot = app.snapshots.get(owner,request.get('snapshot_id'))
    if snapshot.get('archive_reference'):
        raise ValueError('请选择自己导入的带原子映射的参考库')
    snapshot_id = snapshot['snapshot_id']
    vocabulary = contract(app.root,h)
    binding = {'owner':owner,'snapshot':snapshot_id,'assignment':ASSIGNMENT,
               'atomic_task':vocabulary,'base_protocol_hash':canonical_hash(app.protocol),
               'encoder':atomic.IMPLEMENTATION_SHA,'rule':atomic_reference.IMPLEMENTATION_SHA,
               'implementation':IMPLEMENTATION,'rdkit':rdBase.rdkitVersion}
    build_id = canonical_hash(binding)
    store = app.store
    install(store)
    with store.connect() as db:
        cached = db.execute('SELECT entry_json FROM private_carbon_builds WHERE build_id=? AND owner=?',
                            (build_id,owner)).fetchone()
    if cached:
        entry = json.loads(cached[0])
        store.require_ready(owner,entry['block_id'])
        with store.connect() as db:
            count = db.execute('SELECT COUNT(*) FROM private_carbon_centers WHERE block_id=?',
                               (entry['block_id'],)).fetchone()[0]
        if count != entry['private_carbon']['centers']:
            raise ValueError('逐碳参考索引不完整，请重新准备参考版本')
        reused = True
    else:
        projected, index, group_rows, support = [], [], [], Counter()
        for record, centers, stats in project(app.snapshots.records(owner,snapshot_id),vocabulary):
            if record is None:
                break
            projected.append((record,centers))
            for center, target, peak, count, hit in centers:
                index.append((center,record['sample_id'],target,peak,record['role'],count,json.dumps(hit,separators=(',',':'))))
                group_rows.append(record['group'])
                if record['role']=='context':
                    support[target] += 1
        classes = [target for target in vocabulary['classes'] if support[target]]
        if len(classes)<2:
            raise ValueError('逐碳分类需要至少两个有 Context 峰的环境；当前可用环境：'+str(len(classes)))
        block = store.register(owner=owner,snapshot=snapshot_id,schema_hash=atomic.schema_hash(app.protocol),
            entity='carbon_resonance',matrix=_encode(projected,len(index),app.protocol,h),
            sample_ids=[r[0] for r in index],groups=group_rows,roles=[r[4] for r in index],
            labels=[r[2] for r in index],vocabulary=vocabulary['classes'],
            provenance={**binding,'source_kind':snapshot['source_kind'],'positions_sha256':canonical_hash(index)})
        task = store.create_subset(owner=owner,block_id=block,targets=classes)
        entry = {'snapshot_id':snapshot_id,'source_kind':snapshot['source_kind'],'block_id':block,'task_id':task,
                 'classes':classes,'entity':'carbon_resonance','target_kind':'single_label',
                 'asset_kind':'private_carbon','private_carbon':{'build_id':build_id,'hydrogen_count':h,**stats}}
        with store.connect() as db:
            db.executemany('INSERT OR IGNORE INTO private_carbon_centers VALUES (?,?,?,?,?,?,?,?)',
                           ((block,*row) for row in index))
            db.execute('INSERT OR IGNORE INTO private_carbon_builds VALUES (?,?,?)',
                       (build_id,owner,json.dumps(entry,ensure_ascii=False)))
        reused = False
    entry['title'] = (title or '').strip()[:100] or f"{snapshot['name']} · CH{h}"
    entry['compilation_id'] = canonical_hash({'owner':owner,**entry})
    with store.connect() as db:
        db.execute('INSERT OR IGNORE INTO compiled_tasks VALUES (?,?,?,?)',
                   (entry['compilation_id'],owner,snapshot_id,json.dumps(entry,ensure_ascii=False)))
    return entry,reused


def _parents(app, entry, index, *, by_center=False):
    index = list(index)
    if not index:
        return []
    records = {r['sample_id']:r for r in app.snapshots.records('local',entry['snapshot_id'],
               sample_ids=sorted({r['parent_id'] for r in index}))}
    result = {}
    for row in index:
        parent = records[row['parent_id']]
        if parent['role'] != row['role']:
            raise ValueError('参考谱和逐碳索引的数据角色不一致')
        identity = row['center_id'] if by_center else row['parent_id']
        record = result.setdefault(identity,{**parent,'sample_id':identity,'source_kind':entry['source_kind'],
                                     'carbon_count':row['carbon_count'],'hits':[]})
        record['hits'].append({**json.loads(row['hit_json']),'target_resonance_id':row['peak_id']})
    return list(result.values())


def _pool(scope, search='', identity=None):
    sql = "block_id=? AND role='context' AND target=?"
    args = [scope['block'],scope['label']]
    if identity is not None:
        sql += ' AND parent_id=?'
        args.append(identity)
    if search:
        sql += ' AND instr(lower(parent_id),lower(?))>0'
        args.append(search)
    return sql, args


def references(app, scope, *, limit=24, offset=0, identity=None, search=''):
    sql,args = _pool(scope,search,identity)
    with app.store.connect() as db:
        ids = [r[0] for r in db.execute(f'SELECT DISTINCT parent_id FROM private_carbon_centers WHERE {sql} '
               'ORDER BY parent_id LIMIT ? OFFSET ?',(*args,limit,offset))]
        if not ids:
            return []
        marks = ','.join('?' for _ in ids)
        rows = db.execute(f'SELECT * FROM private_carbon_centers WHERE {sql} AND parent_id IN ({marks}) '
                          'ORDER BY parent_id,peak_id',(*args,*ids)).fetchall()
    return _parents(app,scope['entry'],rows)


def reference_count(app,scope,search=''):
    sql,args = _pool(scope,search)
    with app.store.connect() as db:
        return db.execute(f'SELECT COUNT(DISTINCT parent_id) FROM private_carbon_centers WHERE {sql}',args).fetchone()[0]


def _centers(app,block,ids):
    rows = []
    with app.store.connect() as db:
        for i in range(0,len(ids),500):
            chunk = ids[i:i+500]
            marks = ','.join('?' for _ in chunk)
            rows.extend(db.execute(f'SELECT * FROM private_carbon_centers WHERE block_id=? AND center_id IN ({marks})',
                                   (block,*chunk)).fetchall())
    return rows


def context_records(app,scope,ids):
    return _parents(app,scope['entry'],_centers(app,scope['block'],ids),by_center=True)


def candidate_positions(app,case,targets,job):
    entry = app.catalog[case]
    _,block,selected,_ = app.store._selected_records('local',job['task_id'],'context',job['context_per_class'])
    labels = {i['target'] for i in targets}
    ids = [r['sample_id'] for r in selected if r['class_id'] in labels]
    rows = _centers(app,block['block_id'],ids)
    if len(rows)!=len(ids):
        raise ValueError('入模碳峰的归属索引不完整')
    positions = defaultdict(lambda:defaultdict(list))
    for row in rows:
        positions[row['parent_id']][row['target']].append(json.loads(row['hit_json']))
    counts = Counter(r['target'] for r in rows)
    for item in targets:
        scope = app.reference_target(case,item['target'])
        item.update(eligible=counts[item['target']],searchable=0,
                    binding=app.carbon_index_binding(scope,item['target'],atomic=True))
    records = {r['sample_id']:r for r in _parents(app,entry,rows)}
    return records,positions,positions


def example(app,entry,targets):
    with app.store.connect() as db:
        for target in targets:
            row = db.execute("SELECT * FROM private_carbon_centers WHERE block_id=? AND role='evaluation' AND target=? "
                             'ORDER BY parent_id,peak_id LIMIT 1',(entry['block_id'],target)).fetchone()
            if row is not None:
                break
        else:
            raise ValueError('当前类别没有逐碳留出示例，请输入自己的NMR')
    record = _parents(app,entry,[row])[0]
    return {'mode':'query','records':[{**{k:record[k] for k in ('sample_id','carbon_rows','proton_rows')},
            'target_resonance_ids':[row['peak_id']]}],'source_domain':'留出示例'}
