"""Prepare the 412 fixed binary tasks over one published molecular corpus."""
from __future__ import annotations

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3

import numpy as np

from .coconut_build import BuildLease
from .coconut_prepared import PreparedAnnotations
from .coconut_store import CoconutCatalog, VARIANT_BITS, readonly
from .context_policy import allocate_rows
from .corpus_tasks import ROLE, REVERSE_ROLE
from .features import canonical_hash

SYSTEM = 'fragment412_generated'
FORMAT = 'pfn-corpus-fragment-context-v1'
SPLIT = 'structure_v1'
PANEL_SIZE = 256
SIGNS = ['absent', 'present']


def directory(catalog):
    return catalog.root / 'prepared/fragment_context_v1'


def manifest(root):
    value = json.loads((Path(root) / 'manifest.json').read_text('utf-8'))
    if value.get('format') != FORMAT or value.get('status') != 'ready':
        raise ValueError('全库片段参考索引尚未发布')
    return value


def panel(labels, groups):
    """Select a reproducible holdout panel with two-sided fragment coverage."""
    if len(groups) <= PANEL_SIZE:
        return np.arange(len(groups))
    order = np.random.default_rng(412).permutation(len(groups))
    signs = np.concatenate((labels, ~labels), axis=1)
    selected = np.zeros(len(groups), dtype=bool)
    used = np.zeros(int(groups.max()) + 1, dtype=bool)
    counts = np.zeros(signs.shape[1], dtype=np.int32)
    remaining = np.ones(len(groups), dtype=bool)
    for col in np.argsort(signs.sum(axis=0), kind='stable'):
        for index in order[signs[order, col] & remaining[order]]:
            if counts[col] >= 12 or selected.sum() >= PANEL_SIZE:
                break
            if used[groups[index]]:
                continue
            selected[index] = True
            remaining[index] = False
            used[groups[index]] = True
            counts += signs[index]
    for index in order[~selected[order]]:
        if selected.sum() >= PANEL_SIZE:
            break
        if not used[groups[index]]:
            selected[index] = True
            used[groups[index]] = True
    return np.flatnonzero(selected)


def prepare(catalog):
    """Index and count existing labels. No SDF, graph, raw spectrum, or X reads."""
    annotations = PreparedAnnotations(catalog, SYSTEM)
    root = directory(catalog)
    root.mkdir(parents=True, exist_ok=True)
    binding = {'corpus_revision':catalog.revision,'annotation_revision':annotations.manifest['revision'],
               'split_version':SPLIT,'panel_size':PANEL_SIZE,'variants':VARIANT_BITS}
    with BuildLease(root):
        if (root / 'manifest.json').is_file():
            value = manifest(root)
            if value['binding'] != binding:
                raise ValueError('已有片段参考与当前数据版本不一致')
            return value
        with readonly(annotations.root / 'index.sqlite') as labels:
            labels.execute('ATTACH DATABASE ? AS corpus', ((catalog.root / 'catalog.sqlite').as_uri() + '?mode=ro',))
            source_rows = labels.execute("""SELECT r.row_id,r.role,c.default_mask,r.group_id
                FROM corpus.roles r CROSS JOIN records a ON a.row_id=r.row_id
                CROSS JOIN corpus.compounds c ON c.row_id=r.row_id
                WHERE r.split_version=? AND a.status IN ('matched','no_named_target')
                ORDER BY r.row_id""", (SPLIT,)).fetchall()
            definitions = [(r['code'],r['label_id']) for r in labels.execute('SELECT code,label_id FROM vocabulary ORDER BY code')]
            idx = np.asarray([r[0] for r in source_rows], dtype=np.int64)
            modes = np.asarray([r[2] for r in source_rows], dtype=np.uint8)
            roles = np.asarray([r[1] for r in source_rows])
            group_names, groups = np.unique([r[3] for r in source_rows], return_inverse=True)
            lookup = np.full(int(idx[-1]) + 1,-1,dtype=np.int32)
            lookup[idx] = np.arange(len(idx))
            presence = np.zeros((len(idx),len(definitions)),dtype=bool)
            for column,(code,_) in enumerate(definitions):
                rows = np.asarray(labels.execute('SELECT row_id FROM members WHERE code=?',(code,)).fetchall(),dtype=np.int64).ravel()
                positions = lookup[rows]
                presence[positions[positions >= 0],column] = True
        positions = {}
        for role in ROLE.values():
            for variant,bits in VARIANT_BITS.items():
                eligible = np.flatnonzero((roles == role) & ((modes & bits) == bits))
                if role != 'train':
                    eligible = eligible[panel(presence[eligible], groups[eligible])]
                positions[role,variant] = eligible
        index = root / 'index.sqlite'
        with closing(sqlite3.connect(index)) as db, db:
            db.executescript("""DROP TABLE IF EXISTS eligible; DROP TABLE IF EXISTS support;
                CREATE TABLE eligible(role TEXT,variant TEXT,row_id INTEGER,group_id TEXT,
                    PRIMARY KEY(role,variant,row_id)) WITHOUT ROWID;
                CREATE TABLE support(target TEXT,role TEXT,variant TEXT,sign TEXT,rows INTEGER,groups INTEGER,
                    PRIMARY KEY(target,role,variant,sign)) WITHOUT ROWID;""")
            support = []
            for (role,variant), eligible in positions.items():
                db.executemany('INSERT INTO eligible VALUES (?,?,?,?)',
                    ((role,variant,int(idx[pos]),str(group_names[groups[pos]])) for pos in eligible))
                subset = presence[eligible].T.copy()
                eligible_groups = groups[eligible]
                for (_,target), present in zip(definitions,subset,strict=True):
                    positive = int(present.sum())
                    for sign,mask,count in (('present',present,positive),('absent',~present,len(present)-positive)):
                        support.append((target,role,variant,sign,count,int(np.count_nonzero(np.bincount(eligible_groups[mask])))))
            db.executemany('INSERT INTO support VALUES (?,?,?,?,?,?)',support)
            db.commit()
            if db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise ValueError('片段参考索引校验失败')
        value = {'format':FORMAT,'status':'ready','binding':binding,
                 'counts':{f'{r}/{v}':len(rows) for (r,v),rows in positions.items()},
                 'revision':canonical_hash([FORMAT,binding,support])}
        temporary = root / 'manifest.tmp'
        temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2),'utf-8')
        temporary.replace(root / 'manifest.json')
        return value


def ready(store, binding):
    published = manifest(binding['index_root'])
    return (
        published['revision'] == binding['index_revision']
        and published['binding']['corpus_revision'] == binding['corpus_revision']
        and store._file_stamp(Path(binding['annotation_root']) / 'index.sqlite') == binding['annotation_stamp']
    )


def register(db, catalog, target, variant, published, counts, shared):
    root = directory(catalog)
    binding = {'catalog_root':str(catalog.root),'index_root':str(root),'space':SYSTEM,'scope':'',
               'target':target,'variant':variant,'index_revision':published['revision'],
               'corpus_revision':catalog.revision,'base_protocol_hash':catalog.manifest['protocol_hash'],
               **shared}
    descriptor = {'owner':'local','snapshot':catalog.revision,'entity':'molecule','schema_hash':binding['base_protocol_hash'],
                  'corpus_task_binding':binding,'index_hash':canonical_hash(binding),
                  'provenance':{'base_protocol_hash':binding['base_protocol_hash'],'source_kind':'predicted','corpus_task_binding':binding}}
    block = canonical_hash(descriptor)
    if not db.execute('SELECT 1 FROM blocks WHERE block_id=?',(block,)).fetchone():
        db.execute('INSERT INTO blocks VALUES (?,?,?,?,?,?,?,?,?,?)',
            (block,'local',catalog.revision,binding['base_protocol_hash'],'molecule','external-corpus-fragment',
             catalog.revision,sum(r['rows'] for r in counts),2662,json.dumps(descriptor,ensure_ascii=False)))
        db.executemany('INSERT INTO vocabulary VALUES (?,?,?)',[(block,i,sign) for i,sign in enumerate(SIGNS)])
        db.executemany('INSERT INTO target_support VALUES (?,?,?,?,?)',
            [(block,SIGNS.index(r['sign']),REVERSE_ROLE[r['role']],r['rows'],r['groups']) for r in counts])
    specification = {'block_id':block,'schema_hash':binding['base_protocol_hash'],'entity':'molecule',
                     'targets':SIGNS,'outside_policy':'exclude','target_kind':'single_label'}
    task = canonical_hash({'owner':'local',**specification})
    db.execute('INSERT OR IGNORE INTO tasks VALUES (?,?,?,?)',(task,'local',block,json.dumps(specification)))
    rows = {role:{sign:0 for sign in SIGNS} for role in ROLE}
    groups = {role:{sign:0 for sign in SIGNS} for role in ROLE}
    for item in counts:
        role,sign = REVERSE_ROLE[item['role']],item['sign']
        rows[role][sign],groups[role][sign] = item['rows'],item['groups']
    return {'block_id':block,'task_id':task,'preflight':{'rows':rows,'groups':groups,
            'context_ready':all(rows['context'].values())}}


def entry(app, catalog):
    from .fragment_index import definition
    root = directory(catalog)
    published = manifest(root)
    annotations = PreparedAnnotations(catalog,SYSTEM,revision=published['binding']['annotation_revision'])
    if published['binding']['corpus_revision'] != catalog.revision:
        raise ValueError('全库片段参考版本不一致')
    definitions = {item['label_id']:definition(item['definition']) for item in annotations.manifest['contract']['definitions']}
    with readonly(root / 'index.sqlite') as db:
        counts = {}
        for row in db.execute('SELECT * FROM support'):
            counts.setdefault((row['variant'],row['target']),[]).append(row)
    shared = {'annotation_root':str(annotations.root),'annotation_revision':annotations.manifest['revision'],
              'annotation_stamp':app.store._file_stamp(annotations.root/'index.sqlite'),
              'index_stamp':app.store._file_stamp(root/'index.sqlite')}
    variants = {}
    with app.store.connect() as db:
        for variant in VARIANT_BITS:
            variants[variant] = {target:{**register(db,catalog,target,variant,published,counts[variant,target],shared),
                                         'definition':rule} for target,rule in definitions.items()}
    full = variants['full']
    first = next(iter(full.values()))
    identity = published['revision']
    return 'fragment_corpus_' + identity[:16], {
        'title':'联合片段','asset_kind':'frozen_fragment412','snapshot_id':catalog.revision,
        'source_kind':'predicted','source_block_id':first['block_id'],'block_id':first['block_id'],
        'entity':'molecule','target_kind':'multilabel','classes':list(definitions),
        'binary_tasks':full,'fragment_variants':variants,'registry_revision':identity,
        'fragment_preparation':{'context_supported_targets':sum(v['preflight']['context_ready'] for v in full.values()),
            'default_targets':['F001','F003'],'independent_holdout':True,'reference_scope':'full_corpus',
            'max_targets_per_run':16,'original_benchmark_split':False},
        'reference_profile':{'profile_kind':'corpus_indexed_v1','space':'fragment'},
        'corpus_task':{'space':SYSTEM,'family':'fragment','scope':'','revision':identity,'corpus_revision':catalog.revision,'annotation_revision':annotations.manifest['revision']},
        'preflight':{'total_rows':totals(published,'full'),'calibration_fitted':False,'evaluation_performed':False}}


def totals(published, variant):
    return {role:published['counts'][f'{source_role}/{variant}'] for role,source_role in ROLE.items()}


def selected(specification, role, limit, binding):
    with readonly(Path(binding['index_root']) / 'index.sqlite') as db:
        db.execute('ATTACH DATABASE ? AS annotation',((Path(binding['annotation_root']) / 'index.sqlite').as_uri()+'?mode=ro',))
        target, source_role, variant = binding['target'], ROLE[role], binding['variant']
        code, = db.execute('SELECT code FROM annotation.vocabulary WHERE label_id=?',(target,)).fetchone()
        available = dict(db.execute('SELECT sign,rows FROM support WHERE target=? AND role=? AND variant=?',(target,source_role,variant)))
        allocation = allocate_rows(available,limit) if role == 'context' else None
        records = []
        for sign in specification['targets']:
            quota = allocation['counts'][sign] if allocation else available[sign]
            if not quota:
                continue
            if sign == 'present' and role == 'context':
                query = """SELECT m.row_id,e.group_id FROM annotation.members m CROSS JOIN eligible e
                    ON e.row_id=m.row_id AND e.role=? AND e.variant=? WHERE m.code=? ORDER BY m.row_id LIMIT ?"""
            else:
                condition = '' if sign == 'present' else 'NOT '
                query = f"""SELECT e.row_id,e.group_id FROM eligible e WHERE e.role=? AND e.variant=? AND {condition}EXISTS
                    (SELECT 1 FROM annotation.members m WHERE m.code=? AND m.row_id=e.row_id)
                    ORDER BY e.row_id LIMIT ?"""
            rows = list(db.execute(query,(source_role,variant,code,quota)))
            if len(rows) != quota:
                raise ValueError('全库片段取数与已发布支持数不一致')
            records.extend({'row_number':row,'group_id':group,'class_id':sign,'role':role} for row,group in rows)
    records.sort(key=lambda r:r['row_number'])
    return records,available,allocation


def items(entry, variant):
    variants = entry.get('fragment_variants')
    if variants is None:
        return entry['binary_tasks']
    if variant not in variants:
        raise ValueError('未知参考谱模态')
    return variants[variant]


def _reference_query(db,binding,role='context',ids=None,search='',spectra=False):
    db.execute('ATTACH DATABASE ? AS annotation',((Path(binding['annotation_root'])/'index.sqlite').as_uri()+'?mode=ro',))
    db.execute('ATTACH DATABASE ? AS corpus',((Path(binding['catalog_root'])/'catalog.sqlite').as_uri()+'?mode=ro',))
    code, = db.execute('SELECT code FROM annotation.vocabulary WHERE label_id=?',(binding['target'],)).fetchone()
    params = [ROLE[role],binding['variant'],code]
    if ids is None:
        source = """annotation.members m
            CROSS JOIN eligible e ON e.row_id=m.row_id AND e.role=? AND e.variant=?
            CROSS JOIN corpus.compounds c ON c.row_id=m.row_id"""
    else:
        source = """corpus.compounds c CROSS JOIN eligible e ON e.row_id=c.row_id AND e.role=? AND e.variant=?
            CROSS JOIN annotation.members m ON m.row_id=c.row_id"""
    if spectra:
        source += " CROSS JOIN corpus.spectra s ON s.row_id=m.row_id AND s.variant='default'"
    sql = f' FROM {source} WHERE m.code=?'
    if ids is not None:
        sql += ' AND c.source_id IN ('+','.join('?' for _ in ids)+')'
        params.extend(ids)
    if search:
        sql += ' AND instr(lower(c.source_id),lower(?))>0'
        params.append(search)
    return sql,params


def reference_count(binding,search=''):
    with readonly(Path(binding['index_root'])/'index.sqlite') as db:
        if not search:
            row = db.execute("SELECT rows FROM support WHERE target=? AND role='train' AND variant=? AND sign='present'",
                             (binding['target'],binding['variant'])).fetchone()
            return row[0] if row else 0
        sql,params = _reference_query(db,binding,search=search)
        return db.execute('SELECT COUNT(*)'+sql,params).fetchone()[0]


def reference_rows(binding, *, role='context', ids=None, limit=24, offset=0, search='', observations=True):
    if ids is not None and not ids:
        return []
    with readonly(Path(binding['index_root'])/'index.sqlite') as db:
        sql,params = _reference_query(db,binding,role,ids,search,spectra=observations)
        columns = 'm.row_id,c.source_id,c.smiles,e.group_id,c.heavy_atom_count'
        if observations:
            columns += ',s.carbon_data,s.proton_data'
        rows = db.execute('SELECT '+columns+sql+' ORDER BY m.row_id LIMIT ? OFFSET ?',(*params,limit,offset)).fetchall()
    result = []
    for row in rows:
        observed = {'carbon_rows':np.frombuffer(row['carbon_data'],dtype='<f8').reshape(-1,3).tolist(),
                    'proton_rows':np.frombuffer(row['proton_data'],dtype='<f8').reshape(-1,2).tolist()} if observations else {}
        result.append({**{k:observed[k] for k in ('carbon_rows','proton_rows') if k in observed},
            'sample_id':row['source_id'],'canonical_smiles':row['smiles'],'canonical_isomeric_smiles':row['smiles'],
            'role':role,'group':row['group_id'],'source_kind':'predicted','source':'COCONUT / Mnova default',
            'row_id':row['row_id'],'heavy_atom_count':row['heavy_atom_count']})
    return result


def known_occurrences(binding, rows, targets):
    import zlib
    if not rows or not targets:
        return
    with readonly(Path(binding['annotation_root'])/'index.sqlite') as db:
        for start in range(0,len(rows),256):
            page = rows[start:start+256]
            sql = '''SELECT m.row_id,v.label_id,m.detail_z FROM members m
                CROSS JOIN vocabulary v ON v.code=m.code
                WHERE m.row_id IN ('''+','.join('?' for _ in page)+''')
                AND v.label_id IN ('''+','.join('?' for _ in targets)+')'
            for row,target,detail in db.execute(sql,(*page,*targets)):
                hits = json.loads(zlib.decompress(detail))['occurrences']
                yield row,target,[{'atom_ids':h['atoms'],'bond_ids':h['bonds']} for h in hits]


def role_batch(store, block_id, role, *, features=True):
    from .corpus_tasks import external
    store.require_ready('local',block_id)
    with store.connect() as db:
        binding = external(store._block(db,'local',block_id))
    catalog = CoconutCatalog(binding['catalog_root'])
    try:
        with readonly(Path(binding['index_root'])/'index.sqlite') as db:
            db.execute('ATTACH DATABASE ? AS corpus',((catalog.root/'catalog.sqlite').as_uri()+'?mode=ro',))
            rows = db.execute('''SELECT e.row_id,c.source_id,e.group_id FROM eligible e
                CROSS JOIN corpus.compounds c ON c.row_id=e.row_id
                WHERE e.role=? AND e.variant=? ORDER BY e.row_id''',(ROLE[role],binding['variant'])).fetchall()
        row_ids, sample_ids, groups = map(list,zip(*rows)) if rows else ([],[],[])
        result = {'row_numbers':row_ids,'sample_ids':sample_ids,'groups':groups,'role':role}
        if features:
            result['X'] = catalog.features(row_ids,variant='full',require_eligible=False)
        return result
    finally:
        catalog.close()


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
