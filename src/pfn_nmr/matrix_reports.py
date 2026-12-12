"""Read completed feature predictions into the shared offline report renderer."""
from copy import deepcopy
import json
from pathlib import Path
import zipfile

from rdkit import rdBase

from .features import canonical_hash
from .matrix_documents import job_input
from .matrix_exchange import MAX_BUNDLE
from .matrix_features import source_binding
from .report_documents import IMPLEMENTATION_SHA, MAX_BYTES
from .store import file_hash


RENDERER_SHA = file_hash(Path(__file__))
ARCHIVE_LIMIT = 64 * 1024 * 1024
ARTIFACTS = {'result.json', 'predictions.npz', 'feature_masks.npz'}


def bounded_artifacts(folder, job):
    if set(job.get('matrix_artifacts', {})) != ARTIFACTS:
        raise ValueError('预计算结果工件内容校验失败')
    for name in ARTIFACTS:
        path = folder / 'output' / name
        if path.stat().st_size > ARCHIVE_LIMIT:
            raise ValueError('报告原结果超出读取预算')
        if path.suffix == '.npz':
            with zipfile.ZipFile(path) as archive:
                items = archive.infolist()
                if len(items) > 16 or len({item.filename for item in items}) != len(items):
                    raise ValueError('报告原结果超出读取预算')
                if sum(item.file_size for item in items) > ARCHIVE_LIMIT:
                    raise ValueError('报告原结果超出读取预算')
    if (folder / 'matrix_request.json').stat().st_size > MAX_BYTES:
        raise ValueError('报告原结果超出读取预算')
    if job['mode'] == 'query' and (folder / 'query.pfnmatrix').stat().st_size > MAX_BUNDLE:
        raise ValueError('报告输入快照超出读取预算')


def report_tasks(app, owner, entry, request):
    definitions = {}
    tasks = {}
    binary = request['target_kind'] == 'multilabel'
    for item in request['items']:
        specification = app.store.task(owner, item['task_id'])
        if canonical_hash(specification) != item['task_specification_sha256']:
            raise ValueError('报告标签任务与原运行不一致')
        if binary:
            target = item['id']
            current = entry.get('binary_tasks', {}).get(target, {})
            if current.get('task_id') != item['task_id'] or current.get('block_id') != specification['block_id']:
                raise ValueError('报告标签任务与原运行不一致')
            with app.store.connect() as db:
                block = app.store._block(db, owner, specification['block_id'])
            provenance = json.loads(block['manifest_json'])['provenance']
            definition = current['definition']
            if definition.get('revision') != provenance.get('target_revision'):
                raise ValueError('报告标签任务与原运行不一致')
            definitions[target] = definition
            tasks[target] = {'task_id': item['task_id']}
    if binary and list(tasks) != request['targets']:
        raise ValueError('报告标签任务与原运行不一致')
    return definitions, tasks


def selected_rows(value, indices):
    result = value['result']
    classes = value['classes']
    binary = result['target_kind'] == 'multilabel'
    rows = []
    for index in indices:
        probabilities = value['probabilities'][index]
        raw = value['raw_probabilities'][index]
        decisions = value['decisions'][index] if value['decisions'] is not None else None
        order = range(len(classes)) if binary else sorted(range(len(classes)), key=lambda i: (-probabilities[i], i))[:3]
        candidates = []
        for position in order:
            candidate = {'id': classes[position], 'index': position, 'probability': probabilities[position]}
            if decisions is not None:
                candidate['decision'] = decisions[position]
            if result.get('calibration'):
                candidate['raw_probability'] = raw[position]
            candidates.append(candidate)
        rows.append({'index': index, 'sample_id': value['row_ids'][index], 'parent_sample_id': value['parent_ids'][index],
                     'candidates': candidates, 'mapping': None, 'record': None, 'all_probabilities': probabilities,
                     'all_raw_probabilities': raw, 'all_decisions': decisions})
    return rows


def capture_matrix_report(renderer, owner, job_id, options):
    app = renderer.app
    with app.lock:
        job = deepcopy(app.jobs[job_id])
    if owner != 'local' or job.get('owner', 'local') != owner:
        raise PermissionError('报告运行不存在或不属于当前工作区')
    if options['observations'] != 'none' or options['review_id']:
        raise ValueError('预计算报告按特征行导出，请选择特征来源和原运行判定')
    count = job['input_count']
    if options['row'] >= count:
        raise ValueError('报告样品序号超出本次结果范围')
    if options['scope'] == 'all' and count > 128:
        raise ValueError('单份报告最多128个预测条目，请选择当前样品或使用完整CSV')
    folder = app.jobs_root / job_id
    bounded_artifacts(folder, job)
    request_file_sha = file_hash(folder / 'matrix_request.json')
    value = app.result(job_id)
    original = value['result']
    metadata = job_input(app, job_id)
    request = metadata['request']
    if request.get('plan_ref') != job.get('plan_ref'):
        raise ValueError('预计算运行与保存的方案版本不一致')
    atomic = request['entity'] == 'carbon_resonance'
    entry = app.catalog.get(job['case'], {})
    if not entry and not atomic:
        raise ValueError('报告任务来源当前不可用，请核对项目资产')
    feature = app.matrix_workflows.features.get(owner, job['feature_set_id'])
    if options['references'] and not atomic and source_binding(app.store, owner, entry) != feature['source']:
        raise ValueError('报告参考来源与原运行不一致')
    definitions, tasks = report_tasks(app, owner, entry, request)
    binary = original['target_kind'] == 'multilabel'
    result = {**original, 'definitions': definitions, 'calibration_fitted': bool(original.get('calibration')),
              'specification': {'entity': request['entity'], 'binary_tasks': tasks},
              'feature_state': original['feature_states'][0],
              'binary_feature_states': original['feature_states'] if binary else []}
    indices = range(count) if options['scope'] == 'all' else [options['row']]
    rows = selected_rows(value, indices)
    wanted = {candidate['id'] for row in rows for candidate in row['candidates']}
    targets = [target for target in value['classes'] if target in wanted]
    figures, context, atomic_sha = renderer._figures(owner, job, result, entry, targets, options, atomic)

    # The report ID describes a single capture of the verified, completed run.
    with app.lock:
        unchanged = app.jobs[job_id] == job
    if (not unchanged or file_hash(folder / 'matrix_request.json') != request_file_sha
            or any(file_hash(folder / 'output' / name) != digest for name, digest in job['matrix_artifacts'].items())):
        raise ValueError('报告读取期间原结果发生变化，请重新打开运行')
    query_sha = request['query_bundle_sha256']
    if query_sha is not None and file_hash(folder / 'query.pfnmatrix') != query_sha:
        raise ValueError('报告读取期间原结果发生变化，请重新打开运行')
    source = {'job_id': job_id, 'case': job['case'], 'mode': job['mode'], 'input_kind': 'precomputed',
              'job_metadata_sha256': canonical_hash(job), 'matrix_request_sha256': job['matrix_request_sha256'],
              'matrix_request_file_sha256': request_file_sha,
              'artifacts': job['matrix_artifacts'], 'execution_fingerprint': original.get('execution_fingerprint'),
              'query_bundle_sha256': query_sha, 'reference_binding': feature['source'],
              'reference_bundle_sha256': feature['bundle_sha256'], 'task_metadata_sha256': canonical_hash(entry),
              'plan_ref': job.get('plan_ref'), 'renderer_sha256': IMPLEMENTATION_SHA, 'matrix_adapter_sha256': RENDERER_SHA,
              'rdkit_renderer': rdBase.rdkitVersion, 'atomic_contract_sha256': atomic_sha,
              'reference_members': {target: {k: v for k, v in item.items() if k != 'record'} for target, item in context.items()},
              'model_display_label': renderer.model_display_label(job, original, options['locale'])}
    transform = metadata['transform']
    matrix = {'feature_set': {k: v for k, v in metadata['feature_set'].items() if k != 'ready'},
              'schema': metadata['schema'],
              'transform': {k: transform[k] for k in ('producer', 'version', 'fit_policy', 'code_sha256', 'environment_sha256')},
              'state_sha256': original['external_state_sha256']}
    manifest = {'format': 'PFN-NMR-analysis-report', 'version': 2, 'source': source, 'options': options,
                'classes': value['classes'], 'matrix': matrix, 'executed_model': original['model'],
                'saved_plan': job.get('saved_plan'), 'feature_states': original['feature_states'],
                'calibration': original.get('calibration'), 'thresholds': original.get('thresholds'),
                'evaluation': original.get('evaluation') if job['mode'] == 'evaluation' else None,
                'definitions': definitions,
                'selected_predictions': [{k: row[k] for k in ('index', 'sample_id', 'parent_sample_id', 'all_probabilities',
                                                               'all_raw_probabilities', 'all_decisions')} for row in rows],
                'rendered_figures_sha256': {key: canonical_hash(figure) for key, figure in figures.items()}}
    manifest['report_id'] = canonical_hash(manifest)
    if len(json.dumps(manifest, ensure_ascii=False).encode()) > MAX_BYTES:
        raise ValueError('报告内容超过32 MB，请改用摘要或分样品导出')
    return {'job': job, 'result': result, 'entry': entry, 'rows': rows, 'figures': figures, 'context': context,
            'thresholds': {target: item['threshold'] for target, item in original.get('thresholds', {}).items()},
            'review': None, 'manifest': manifest, 'atomic': atomic, 'matrix': matrix}
