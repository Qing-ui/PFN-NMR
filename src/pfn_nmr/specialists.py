"""Data-only contract for standard, context-based TabPFN V3 fine-tuned exports.

This is not a loader for arbitrary torch modules, fixed heads, or fitted pickle
estimators. The registered upstream V3 loader is the only executable adapter.
"""
from __future__ import annotations

import re
from pathlib import Path

from .features import VARIANTS
from .checkpoint_identity import EXPECTED_WEIGHT_SHA

ADAPTER='tabpfn_v3_context_checkpoint_v1'


def contract(manifest):
    if (manifest.get('adapter') != ADAPTER or manifest.get('model_version') != 'V3' or
        manifest.get('context_required') is not True or manifest.get('native_single_label_class_limit') != 160 or
        manifest.get('tabpfn_package') != '8.0.8' or manifest.get('torch_package') != '2.8.0'):
        raise ValueError('微调模型需要标准TabPFN V3 Context checkpoint及固定依赖契约')
    if manifest.get('provenance',{}).get('kind')=='original_placeholder':
        if (manifest.get('checkpoint',{}).get('sha256')!=EXPECTED_WEIGHT_SHA or
            manifest.get('compatibility')!={'inherit_official_v3':True} or manifest.get('specialist_slot') not in ('M1','M2','M3')):
            raise ValueError('原始权重占位必须明确声明槽位并绑定原始V3权重')
        return manifest['compatibility']
    value=manifest.get('compatibility')
    if isinstance(value,dict) and set(value)=={'context_contracts'}:
        contexts=value['context_contracts']
        if not isinstance(contexts,list) or not 1<=len(contexts)<=3:
            raise ValueError('模型需要明确的实体与特征兼容契约')
        identities=[]
        for context in contexts:
            validate_context_contract(context)
            identities.append((context['entity'],context['target_kind']))
        if len(set(identities))!=len(identities):
            raise ValueError('模型的实体兼容契约重复')
    elif isinstance(value,dict) and set(value)=={'case_contracts'}:
        cases=value['case_contracts']
        if not isinstance(cases,dict) or not cases:
            raise ValueError('微调模型需要至少一个任务的兼容契约')
        for case, case_contract in cases.items():
            validate_case_contract(case_contract)
            if case_contract['cases']!=[case]:
                raise ValueError('微调模型的兼容契约与任务名称不一致')
    else:
        validate_case_contract(value)
    checkpoint=manifest.get('checkpoint')
    if not isinstance(checkpoint,dict) or not isinstance(checkpoint.get('sha256'),str) or not re.fullmatch('[a-f0-9]{64}',checkpoint['sha256']):
        raise ValueError('微调权重SHA256无效')
    if not isinstance(checkpoint.get('project_relative_path'),str) or 'v3' not in Path(checkpoint['project_relative_path']).name:
        raise ValueError('微调权重文件名须包含v3，以匹配固定上游的版本识别规则')
    if checkpoint['sha256']==EXPECTED_WEIGHT_SHA:
        raise ValueError('官方原始权重不能改名登记为已微调模型')
    provenance=manifest.get('provenance')
    if not isinstance(provenance,dict) or provenance.get('kind')!='fine_tuned' or not isinstance(provenance.get('training_run'),str) or not provenance['training_run'].strip():
        raise ValueError('微调模型必须提供实际训练来源标识')
    slot=manifest.get('specialist_slot')
    if slot is not None and slot not in ('M1','M2','M3'):raise ValueError('专业模型槽位只支持M1、M2、M3，任务职责由manifest明确声明')
    return value


def validate_case_contract(value):
    required={'cases','entity','target_kind','feature_schema_sha256','feature_protocol_sha256','variants','classes','class_policy','preprocessing','manyclass'}
    if not isinstance(value,dict) or set(value)!=required:
        raise ValueError('微调模型必须声明完整任务、词表、特征和预处理兼容契约')
    for key in ('cases','variants','classes'):
        if not isinstance(value[key],list) or not value[key] or any(not isinstance(x,str) or not x for x in value[key]) or len(set(value[key]))!=len(value[key]):
            raise ValueError('微调模型的任务、特征变体及词表必须为明确且不重复的列表')
    if (not set(value['variants'])<=set(VARIANTS) or value['entity'] not in ('molecule','carbon_resonance') or
        value['target_kind'] not in ('single_label','multilabel') or value['class_policy'] not in ('exact','subset') or
        value['preprocessing']!='context_mask_v1' or type(value['manyclass']) is not bool or not 2<=len(value['classes'])<=584):
        raise ValueError('该微调模型契约尚不支持；固定输出头、上传加载器和联合多标签须另行适配')
    if value['target_kind']=='multilabel' and (
        value['entity']!='molecule' or value['manyclass'] or len(value['classes'])>412 or
        not all(re.fullmatch(r'F[0-9]{3}', label) and 1<=int(label[1:])<=412 for label in value['classes']) or
        not all(case=='fragment412' or re.fullmatch(r'custom\.[a-f0-9]{64}|fragment_corpus_[a-f0-9]{16}',case) for case in value['cases'])
    ):
        raise ValueError('该微调模型契约尚不支持；固定输出头、上传加载器和联合多标签须另行适配')
    for key in ('feature_schema_sha256','feature_protocol_sha256'):
        if not isinstance(value[key],str) or not re.fullmatch('[a-f0-9]{64}',value[key]):raise ValueError('微调模型缺少精确特征摘要')


def validate_context_contract(value):
    required={'entity','target_kind','feature_schema_sha256','feature_protocol_sha256',
              'variants','preprocessing','manyclass'}
    if not isinstance(value,dict) or set(value)!=required:
        raise ValueError('模型需要明确的实体与特征兼容契约')
    if (value['entity'],value['target_kind']) not in {
            ('molecule','single_label'),('molecule','multilabel'),('carbon_resonance','single_label')}:
        raise ValueError('模型实体或任务类型不支持')
    variants=value['variants']
    if (not isinstance(variants,list) or not variants or any(not isinstance(v,str) for v in variants)
            or len(set(variants))!=len(variants) or not set(variants)<=set(VARIANTS)
            or value['preprocessing']!='context_mask_v1' or type(value['manyclass']) is not bool
            or value['target_kind']=='multilabel' and value['manyclass']):
        raise ValueError('模型特征变体或预处理契约无效')
    for key in ('feature_schema_sha256','feature_protocol_sha256'):
        if not isinstance(value[key],str) or not re.fullmatch('[a-f0-9]{64}',value[key]):
            raise ValueError('微调模型缺少精确特征摘要')


def allows_manyclass(value):
    if value.get('inherit_official_v3'):
        return True
    if 'context_contracts' in value:
        return any(context['manyclass'] for context in value['context_contracts'])
    if 'case_contracts' in value:
        return any(case['manyclass'] for case in value['case_contracts'].values())
    return value['manyclass']


def case_contract(value, case, *, entity=None, target_kind=None):
    if 'context_contracts' in value:
        return next((c for c in value['context_contracts'] if c['entity']==entity and c['target_kind']==target_kind),None)
    if 'case_contracts' in value:
        return value['case_contracts'].get(case)
    return value if case in value.get('cases', ()) else None


def compatible(value, *, case, entity, targets, target_kind, schema_hash, protocol_hash, variant, feature_recipe=None, comparison=False):
    if value.get('inherit_official_v3') is True:return
    contextual='context_contracts' in value
    value=case_contract(value,case,entity=entity,target_kind=target_kind)
    if value is None or entity!=value['entity'] or target_kind!=value['target_kind'] or comparison and not contextual:
        raise ValueError('所选微调模型未声明兼容此任务；请明确选择其他模型')
    if feature_recipe or schema_hash!=value['feature_schema_sha256'] or protocol_hash!=value['feature_protocol_sha256'] or variant not in value['variants']:
        raise ValueError('所选微调模型与当前特征协议或变体不兼容')
    if not contextual and (value['class_policy']=='exact' and targets!=value['classes'] or not set(targets)<=set(value['classes'])):
        raise ValueError('所选微调模型与当前输出词表不兼容')
    if target_kind=='single_label' and len(targets)>160 and not value['manyclass']:
        raise ValueError('所选微调模型尚未声明ManyClass兼容性')


def validate_worker_binding(root, binding, specification, protocol, variant, checkpoint, *, feature_recipe=None, fragment_plan=None):
    """Recheck an owned job's manifest and scientific contract before loading."""
    import json
    from .features import canonical_hash
    from .model_registry import ModelRegistry
    from .store import file_hash
    manifest_path=(root/binding['manifest_path']).resolve()
    if not manifest_path.is_relative_to((root/'configs/models').resolve()) or file_hash(manifest_path)!=binding['manifest_sha256']:
        raise ValueError('微调模型manifest与运行绑定不一致')
    manifest=json.loads(manifest_path.read_text(encoding='utf-8'))
    value=contract(manifest)
    path=ModelRegistry.resolve_checkpoint_path(root,manifest['checkpoint']['project_relative_path'])
    if (path!=checkpoint.resolve() or binding.get('expected_sha256')!=manifest['checkpoint']['sha256'] or
        binding.get('model_id')!=manifest['model_id'] or binding.get('compatibility')!=value or
        binding.get('weight_kind')!=manifest['provenance']['kind'] or binding.get('adapter')!=manifest['adapter'] or
        binding.get('checkpoint_path')!=manifest['checkpoint']['project_relative_path'] or path.stat().st_size!=manifest['checkpoint']['byte_size']):
        raise ValueError('微调权重与运行绑定不一致')
    target_kind,targets=specification['target_kind'],specification['targets']
    selected=case_contract(value,binding.get('task_case'),entity=specification['entity'],
                           target_kind='multilabel' if fragment_plan else target_kind)
    if selected and selected['target_kind']=='multilabel':
        if fragment_plan is None or target_kind!='single_label' or targets!=['absent','present']:
            raise ValueError('所选微调模型未声明兼容此任务；请明确选择其他模型')
        from .fragment_index import validate_definition
        targets,definition=fragment_plan
        if 'context_contracts' not in value:
            validate_definition(definition)
        if not isinstance(definition,dict) or not {definition.get('id'),definition.get('revision')} & set(targets):
            raise ValueError('所选微调模型与当前输出词表不兼容')
        target_kind='multilabel'
    compatible(value,case=binding.get('task_case'),entity=specification['entity'],targets=targets,
        target_kind=target_kind,schema_hash=specification['schema_hash'],protocol_hash=canonical_hash(protocol),
        variant=variant,feature_recipe=feature_recipe,comparison=bool(specification.get('projection')))
    return {**binding,'weight_kind':manifest['provenance']['kind']}
