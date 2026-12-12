"""Bind reusable matrix configurations to existing plan revisions."""
import json
import re

from .features import canonical_hash
from .decisions import configuration as decision_configuration


KIND = 'precomputed'
FIELDS = {'case', 'targets', 'feature_set_id', 'mode', 'model_id', 'estimators',
          'class_strategy', 'code_rows', 'context_per_class', 'probability_method'}


def configuration_from_run(value):
    configuration = {key: value[key] for key in FIELDS}
    configuration['input_kind'] = KIND
    if value.get('decision'):
        configuration['decision'] = value['decision']
    return configuration


def run_configuration(configuration):
    return {key: value for key, value in configuration.items() if key != 'input_kind'}


def validate_configuration(configuration):
    if not isinstance(configuration, dict) or set(configuration) - {'decision'} != FIELDS | {'input_kind'}:
        raise ValueError('矩阵方案只保存参考特征与分析设置')
    feature_id = configuration['feature_set_id']
    if configuration['input_kind'] != KIND or not isinstance(feature_id, str) or not re.fullmatch('[a-f0-9]{64}', feature_id):
        raise ValueError('请选择要绑定的参考特征版本')


def normalize_configuration(configuration):
    validate_configuration(configuration)
    normalized = dict(configuration)
    decision = decision_configuration(normalized.pop('decision', None))
    if decision:
        normalized['decision'] = decision
    return normalized


def task_bindings(request):
    return [{key: item[key] for key in ('id', 'task_id', 'task_specification_sha256', 'prepared',
                                        'matrix_calibration_eligible', 'calibration_rows', 'calibration_groups', 'evaluation_rows')}
            for item in request['items']]


def bindings(workflow, request, preview, model):
    feature = workflow.features.get('local', request['feature_set_id'])
    return {
        'source': feature['source'],
        'feature_set': preview['feature_set'],
        'model': model,
        'expected_code': request['expected_code'],
        'contexts': task_bindings(request),
        'evaluation_ids_sha256': canonical_hash(request['evaluation_ids']),
    }


def prepare(workflow, configuration):
    validate_configuration(configuration)
    value, request, preview, _, model = workflow.material(run_configuration(configuration), reference_only=True)
    return configuration_from_run(value), bindings(workflow, request, preview, model)


def describe(workflow, plan):
    stored = plan['bindings']
    readiness = {'ready': False, 'data_ready': False, 'model_ready': False,
                 'source_available': False, 'source_matches': False, 'runtime_full_scan': False,
                 'context_rows': sum(item['prepared']['context_rows'] for item in stored['contexts']),
                 'model_count': len(stored['contexts']), 'blockers': []}
    blockers = readiness['blockers']
    try:
        value, entry = workflow.configuration(run_configuration(plan['configuration']))
        readiness['source_available'] = True
        feature = workflow.feature_source(value, entry)
        readiness['source_matches'] = feature['source'] == stored['source']
        if not readiness['source_matches']:
            raise ValueError('参考任务版本已变化，请确认后保存新版本')
        for item in stored['contexts']:
            spec = workflow.app.store.task('local', item['task_id'])
            workflow.app.store.require_ready('local', spec['block_id'])
            if canonical_hash(spec) != item['task_specification_sha256']:
                raise ValueError('矩阵方案的标签任务已变化，请保存新版本')
        readiness['data_ready'] = True
        try:
            model = workflow.model_binding(value, entry, feature)
            readiness['model_ready'] = True
            if model != stored['model']:
                blockers.append('模型版本已变化，请确认后保存新版本')
        except (ValueError, OSError) as error:
            blockers.append(str(error))
        if stored['model'] is None:
            blockers.append('此版本尚未绑定已校验模型，请就绪后保存新版本')
        if workflow.expected_code() != stored['expected_code']:
            blockers.append('特征或推理实现已变化，请确认后保存新版本')
    except (ValueError, KeyError, OSError, PermissionError) as error:
        blockers.append(str(error))
    readiness['ready'] = not blockers
    return {**plan, 'readiness': readiness}


def get(workflow, reference):
    if not isinstance(reference, dict) or set(reference) != {'id', 'revision'}:
        raise ValueError('保存方案引用无效')
    if any(not isinstance(reference[k], str) or not re.fullmatch(pattern, reference[k])
           for k, pattern in [('id', '[a-f0-9]{32}'), ('revision', '[a-f0-9]{64}')]):
        raise ValueError('保存方案引用无效')
    plan = workflow.app.saved_plans.get('local', reference['id'], reference['revision'])
    if plan['configuration'].get('input_kind') != KIND:
        raise ValueError('当前设置与所引方案版本不同，请另存方案或移除旧引用')
    return plan


def check_reference(workflow, value, request, preview, model):
    plan = get(workflow, value['plan_ref'])
    if plan['configuration'] != configuration_from_run(value):
        raise ValueError('当前设置与所引方案版本不同，请另存方案或移除旧引用')
    if model is None or plan['bindings'] != bindings(workflow, request, preview, model):
        raise ValueError('矩阵方案的参考、特征或模型绑定已变化，请确认后保存新版本')
    return {key: plan[key] for key in ('id', 'revision', 'name', 'number')}


def check_dispatch(workflow, job, path):
    request = json.loads(path.read_text(encoding='utf-8'))
    if canonical_hash(request) != job['matrix_request_sha256'] or request.get('plan_ref') != job['plan_ref']:
        raise ValueError('预计算运行与保存的方案版本不一致')
    plan = get(workflow, job['plan_ref'])
    stored = plan['bindings']
    if (plan['configuration'] != configuration_from_run(job) or stored['model'] != job['model_binding']
            or stored['expected_code'] != request['expected_code'] or stored['contexts'] != task_bindings(request)
            or stored['evaluation_ids_sha256'] != canonical_hash(request['evaluation_ids'])):
        raise ValueError('预计算运行与保存的方案版本不一致')
    readiness = describe(workflow, plan)['readiness']
    if not readiness['ready']:
        raise ValueError('；'.join(readiness['blockers']))
