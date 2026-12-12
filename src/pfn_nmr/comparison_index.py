"""Prepared group incidence for explicit class-versus-remainder tasks.

Building is an import/admin operation. Online operations read label-sized bitmaps,
never molecular records, structures, feature files, or all membership rows.
"""
from __future__ import annotations

import json

from .features import canonical_hash

VERSION = 'class-comparison-groups-v1'
REMAINDER = '__pfn_scope_remainder__'


def schema(db):
    db.executescript('''
        CREATE TABLE IF NOT EXISTS comparison_groups (
            block_id TEXT NOT NULL REFERENCES blocks(block_id), label_code INTEGER NOT NULL,
            role TEXT NOT NULL, bits BLOB NOT NULL, PRIMARY KEY(block_id,label_code,role));
        CREATE TABLE IF NOT EXISTS comparison_indexes (
            block_id TEXT PRIMARY KEY REFERENCES blocks(block_id), version TEXT NOT NULL,
            index_hash TEXT NOT NULL, groups_hash TEXT NOT NULL);
    ''')
    for table in ('blocks', 'members', 'vocabulary', 'comparison_groups'):
        for operation in ('INSERT', 'UPDATE', 'DELETE'):
            row = 'OLD' if operation == 'DELETE' else 'NEW'
            db.execute(f'''CREATE TRIGGER IF NOT EXISTS invalidate_comparison_{table}_{operation}
                AFTER {operation} ON {table} BEGIN
                DELETE FROM comparison_indexes WHERE block_id={row}.block_id; END''')
        db.execute(f'''CREATE TRIGGER IF NOT EXISTS invalidate_comparison_{table}_moved
            AFTER UPDATE ON {table} BEGIN
            DELETE FROM comparison_indexes WHERE block_id=OLD.block_id; END''')


def publish(db, block, members):
    """Called only while explicitly preparing a source index, in its transaction."""
    groups = {g: i for i, g in enumerate(sorted({r['group_id'] for r in members}))}
    masks = {}
    for row in members:
        key = (row['label_code'], row['role'])
        masks[key] = masks.get(key, 0) | (1 << groups[row['group_id']])
    block_id = block['block_id']
    db.execute('DELETE FROM comparison_groups WHERE block_id=?', (block_id,))
    db.executemany('INSERT INTO comparison_groups VALUES (?,?,?,?)', [
        (block_id, code, role, bits.to_bytes((bits.bit_length()+7)//8, 'little'))
        for (code, role), bits in masks.items()])
    db.execute('INSERT OR REPLACE INTO comparison_indexes VALUES (?,?,?,?)', (
        block_id, VERSION, json.loads(block['manifest_json'])['index_hash'],
        canonical_hash(sorted(groups))))


def ready(db, block):
    from .corpus_tasks import external, comparison_ready
    binding=external(block)
    if binding:return comparison_ready(binding)
    row = db.execute('SELECT * FROM comparison_indexes WHERE block_id=?', (block['block_id'],)).fetchone()
    return bool(row and row['version'] == VERSION and
                row['index_hash'] == json.loads(block['manifest_json'])['index_hash'])


def report(store, owner, specification):
    projection = specification['projection']
    domain = projection['domain']
    source = store.target_report(owner, specification['block_id'], domain)
    outputs = specification['targets']
    rows = {role: dict.fromkeys(outputs, 0) for role in source['rows']}
    groups = {role: dict.fromkeys(outputs, 0) for role in source['groups']}
    masks = {role: dict.fromkeys(outputs, 0) for role in source['groups']}
    with store.connect() as db:
        block = store._block(db, owner, specification['block_id'])
        prepared = ready(db, block)
        if prepared and source['index']['ready']:
            slots = ','.join('?' for _ in domain)
            from .corpus_tasks import external,comparison_incidence
            corpus=external(block)
            incidences = comparison_incidence(corpus,domain) if corpus else db.execute(f'''SELECT v.class_id,g.role,g.bits FROM vocabulary v
                JOIN comparison_groups g ON g.block_id=v.block_id AND g.label_code=v.code
                WHERE v.block_id=? AND v.class_id IN ({slots})''', (block['block_id'], *domain)).fetchall()
            output_for = {c: target for target, classes in projection['groups'].items() for c in classes}
            for row in incidences:
                masks[row['role']][output_for[row['class_id']]] |= int.from_bytes(row['bits'], 'little')
    for role in rows:
        for target, classes in projection['groups'].items():
            rows[role][target] = sum(source['rows'][role][c] for c in classes)
            groups[role][target] = masks[role][target].bit_count()
    # A structure carrying conflicting output labels is not valid supervision.
    conflicts = {}
    for role, targets in masks.items():
        seen = conflict = 0
        for bits in targets.values():
            conflict |= seen & bits
            seen |= bits
        conflicts[role] = conflict.bit_count()
    index = dict(source['index'])
    if not prepared:
        index.update(ready=False, status='build_required', reason='比较任务的结构组索引尚未准备，请先离线准备；在线不会扫描参考库')
    missing = [c for c in outputs if not rows['context'][c]] if index['ready'] else []
    # Connectivity groups deliberately discard stereo/isotopes. Distinct source
    # records in one group may carry different authoritative labels. They remain
    # separate supervision rows; the group constrains role leakage, not y.
    # Preserve the historical stricter policy for already saved definitions.
    row_labels = projection.get('supervision_policy') == 'source_record_labels_v1'
    blocked = any(conflicts.values()) and not row_labels
    return {**source, 'rows': rows, 'groups': groups, 'index': index,
            'context_ready': index['ready'] and not missing and not blocked,
            'missing_context_classes': missing, 'conflicting_groups': conflicts,
            'comparison': projection, 'source_support': source,
            'comparison_reason': '相同结构组具有互相冲突的输出标签，请先处理源标注' if blocked else ''}


def create(store, *, owner, block_id, focus, domain, source_binding):
    if (not isinstance(focus, list) or not isinstance(domain, list) or
        not 1 <= len(focus) < len(domain) <= 584 or
        any(not isinstance(c, str) or not c for c in [*focus, *domain]) or
        len(set(focus)) != len(focus) or len(set(domain)) != len(domain) or
        not set(focus) <= set(domain) or REMAINDER in domain):
        raise ValueError('请选择至少一个目标及明确的其余类别；比较范围必须包含全部目标')
    source = store.target_report(owner, block_id, domain)
    if not source['index']['ready']:
        raise ValueError(source['index']['reason'])
    groups = {c: [c] for c in focus}
    groups[REMAINDER] = [c for c in domain if c not in focus]
    with store.connect() as db:
        block = store._block(db, owner, block_id)
        if block['entity'] != 'molecule':
            raise ValueError('类别比较目前仅适用于分子级单标签任务')
        if not ready(db, block):
            raise ValueError('比较任务的结构组索引尚未准备，请先离线准备；在线不会扫描参考库')
        spec = {'block_id': block_id, 'schema_hash': block['schema_hash'], 'entity': block['entity'],
                'targets': [*focus, REMAINDER], 'outside_policy': 'explicit_remainder', 'target_kind': 'single_label',
                'projection': {'version': VERSION, 'focus': focus, 'domain': domain, 'groups': groups,
                               'source_binding': source_binding, 'context_limit_unit': 'output_class'}}
        from .corpus_tasks import external
        if external(block):
            spec['projection']['supervision_policy'] = 'source_record_labels_v1'
        task_id = canonical_hash({'owner': owner, **spec})
    checked = report(store, owner, spec)
    if checked['comparison_reason']:
        raise ValueError(checked['comparison_reason'])
    with store.connect() as db:
        db.execute('INSERT OR IGNORE INTO tasks VALUES (?,?,?,?)',
                   (task_id, owner, block_id, json.dumps(spec, ensure_ascii=False)))
    return task_id
