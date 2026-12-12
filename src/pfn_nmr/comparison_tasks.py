"""Immutable, owner-scoped comparison definitions over an existing label index."""
from __future__ import annotations

import json

from .comparison_index import REMAINDER, create
from .features import canonical_hash


def binding(case, entry):
    return {'case': case, 'revision': entry.get('registry_revision') or entry.get('compilation_id'),
            'block_id': entry['block_id'], 'classes_sha256': canonical_hash(entry['classes'])}


def resolve(store, owner, case):
    with store.connect() as db:
        row = db.execute('SELECT entry_json,entry_hash FROM comparison_scopes WHERE owner=? AND case_id=?', (owner, case)).fetchone()
    if row is None:
        raise PermissionError('比较任务不在当前工作区')
    entry = json.loads(row[0])
    if canonical_hash(entry) != row['entry_hash']:
        raise ValueError('比较任务来源摘要不符')
    definition = entry['comparison']
    if case != 'comparison.' + canonical_hash({'owner': owner, **definition}):
        raise ValueError('比较任务定义摘要不符')
    spec = store.task(owner, entry['task_id'])
    if (entry['classes'] != spec['targets'] or entry['block_id'] != spec['block_id'] or
        definition['focus'] != spec['projection']['focus'] or definition['domain'] != spec['projection']['domain'] or
        definition['source'] != spec['projection']['source_binding'] or entry['title'] != definition['title']):
        raise ValueError('比较任务与冻结标签定义不一致')
    return entry


class ComparisonTasks:
    def __init__(self, store):
        self.store = store
        with store.connect() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS comparison_scopes (
                case_id TEXT PRIMARY KEY, owner TEXT NOT NULL, entry_json TEXT NOT NULL, entry_hash TEXT NOT NULL)''')

    def create(self, owner, catalog, request):
        if not isinstance(request, dict) or set(request) - {'source_case', 'focus', 'domain', 'title'}:
            raise ValueError('比较任务只接受源任务、目标、比较范围和名称')
        source_case = request.get('source_case')
        if not isinstance(source_case, str) or source_case not in catalog:
            raise ValueError('请选择已登记的源任务')
        source = catalog[source_case]
        if source.get('comparison') or source.get('target_kind', 'single_label') != 'single_label' or source.get('entity', 'molecule') != 'molecule' or source_case == 'carbon_CH3':
            raise ValueError('请选择原始的分子级单标签任务定义比较范围')
        focus, domain = request.get('focus'), request.get('domain')
        if (not isinstance(domain, list) or any(not isinstance(c, str) for c in domain) or
            not set(domain) <= set(source['classes'])):
            raise ValueError('比较范围只能使用源任务中已登记的已知类别')
        title = request.get('title')
        if not isinstance(title, str) or not title.strip() or len(title) > 100:
            raise ValueError('请输入1至100字的任务名称')
        # Domain order is authoritative source order, never incidental click order.
        domain = [c for c in source['classes'] if c in domain] if len(set(domain)) == len(domain) else domain
        source_binding = binding(source_case, source)
        task_id = create(self.store, owner=owner, block_id=source['block_id'], focus=focus,
                         domain=domain, source_binding=source_binding)
        corpus_tasks={}
        if source.get('corpus_task'):
            for variant,block_id in source['corpus_task']['blocks'].items():
                corpus_tasks[variant]=create(self.store,owner=owner,block_id=block_id,focus=focus,domain=domain,source_binding=source_binding)
        definition = {'source': source_binding, 'focus': focus, 'domain': domain, 'title': title.strip(),
                      'context_policy':'rows_per_output_class_v2'}
        if source.get('corpus_task'):
            definition['supervision_policy'] = 'source_record_labels_v1'
        case = 'comparison.' + canonical_hash({'owner': owner, **definition})
        spec = self.store.task(owner, task_id)
        entry = {**source, 'title': title.strip(), 'classes': spec['targets'], 'task_id': task_id,
                 'comparison': definition, 'outside_policy': 'explicit_remainder', 'registry_revision': case[11:]}
        if corpus_tasks:entry['corpus_task']={**source['corpus_task'],'comparison_tasks':corpus_tasks}
        with self.store.connect() as db:
            db.execute('INSERT OR IGNORE INTO comparison_scopes VALUES (?,?,?,?)',
                       (case, owner, json.dumps(entry, ensure_ascii=False), canonical_hash(entry)))
        return case, resolve(self.store, owner, case)

    def load(self, owner, catalog):
        with self.store.connect() as db:
            cases = [r[0] for r in db.execute('SELECT case_id FROM comparison_scopes WHERE owner=? ORDER BY rowid', (owner,))]
        result, warnings = {}, []
        for case in cases:
            try:
                entry = resolve(self.store, owner, case)
                origin = entry['comparison']['source']['case']
                if origin not in catalog or entry['comparison']['source'] != binding(origin, catalog[origin]):
                    raise ValueError('比较任务的源版本不可用')
                result[case] = entry
            except (ValueError, PermissionError, KeyError, TypeError) as error:
                warnings.append({'source': case, 'message': str(error)})
        return result, warnings
