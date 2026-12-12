"""Five historical task families; definitions are separate from installed assets.

This catalog reads bootstrap metadata only. It never builds labels, loads X,
or decides that a planned model is callable.
"""

FAMILIES = (
    ('skeleton', '骨架', (('skeleton584', '584 · 含 OTHER', 584), ('skeleton583', '583 · 不含 OTHER', 583))),
    ('broad', '大类', (('broad8', '8 大类', 8),)),
    ('fine', '细类', (('fine63', '63 细类', 63),)),
    ('fragment', '联合片段', (('fragment412', '412 片段 · 联合多标签', 412),)),
    ('carbon', '逐碳环境', (('carbon_CH0', 'CH₀', 80), ('carbon_CH1', 'CH₁', 44),
                           ('carbon_CH2', 'CH₂', 17), ('carbon_CH3', 'CH₃', 7))),
)


def fixed_tasks(datasets):
    by_id = {d['id']: d for d in datasets}
    result = []
    for family_id, label, definitions in FAMILIES:
        variants = []
        for case, title, count in definitions:
            source = by_id.get(case)
            taxonomy = next((d for d in datasets
                if family_id in {'broad','fine'} and (d.get('corpus_task') or {}).get('taxonomy_definition',{}).get('preset')==family_id),None)
            if family_id in {'skeleton','broad','fine','fragment'}:
                installed=next((d for d in datasets if (d.get('corpus_task') or {}).get('family')==family_id
                    and not d['corpus_task']['scope'] and len(d['classes'])==count
                    and d['preflight']['context_ready']),None)
                if installed:source,case=installed,installed['id']
            if taxonomy:
                source,case,count=taxonomy,taxonomy['id'],len(taxonomy['classes'])
                if family_id=='broad' and count==7:title='7 大类'
            if family_id == 'carbon':
                expanded = next((d for d in datasets
                                 if (d.get('reference_profile') or {}).get('base_case') == case
                                 and (d.get('reference_profile') or {}).get('profile_kind') == 'carbon_frozen_context50_v1'
                                 and len(d['classes']) == count and d['preflight']['context_ready']), None)
                corpus_carbon=next((d for d in datasets if (d.get('corpus_task') or {}).get('family')=='carbon'
                                    and (d.get('reference_profile') or {}).get('base_case')==case
                                    and len(d['classes'])==count and d['preflight']['context_ready']),None)
                installed=corpus_carbon or expanded
                if installed:
                    source, case = installed, installed['id']
            exact = bool(source and len(source['classes']) == count)
            context_ready = bool(exact and source['preflight'].get('context_ready'))
            fragments = source.get('fragment_preparation') or {} if exact else {}
            profile = source.get('reference_profile') or {} if exact else {}
            scope = ('absent' if not exact else 'validation_sample'
                     if fragments and not source.get('corpus_task') or profile and profile.get('profile_kind') not in {'carbon_frozen_context50_v1','corpus_indexed_v1'}
                     else 'registered')
            variants.append({'case': case, 'label': title, 'expected_classes': count,
                             'registered': exact, 'context_ready': context_ready,
                             'selectable_targets': fragments.get('context_supported_targets', 0), 'reference_scope': scope})
        ready = [v for v in variants if v['context_ready'] or v['selectable_targets']>0]
        # The expanded local reference registrations are the current default
        # when they exist.  They are the same five task families with a larger
        # prepared reference pool; they must not be presented as a new task.
        preferred = None
        if family_id in {'broad', 'fine'}:
            preferred = next((d['id'] for d in datasets
                              if (d.get('reference_profile') or {}).get('profile_kind') == 'specialist_expanded_local_v1'
                              and (d.get('reference_profile') or {}).get('space') == family_id
                              and len(d.get('classes', ())) == definitions[0][2]), None)
        elif family_id == 'fragment':
            balanced = [d for d in datasets
                        if (d.get('fragment_preparation') or {}).get('context_per_sign') == 24
                        and len(d.get('classes', ())) == definitions[0][2]]
            preferred = next((d['id'] for d in balanced if d['fragment_preparation'].get('independent_holdout')),
                             balanced[0]['id'] if balanced else None)
        corpus = next((d for d in datasets if family_id!='carbon' and (d.get('corpus_task') or {}).get('family')==family_id
                       and not d['corpus_task']['scope'] and d['preflight']['context_ready']),None)
        native = next((d['id'] for d in datasets if family_id in {'broad','fine'}
            and (d.get('corpus_task') or {}).get('taxonomy_definition',{}).get('preset')==family_id),None)
        default_case = native or (corpus['id'] if corpus else preferred or (ready[0]['case'] if ready else None))
        result.append({'id': family_id, 'label': label, 'variants': variants,
                       'default_case': default_case,
                       'status': 'available' if all(v['context_ready'] for v in variants) else 'partial' if ready else 'unavailable'})
    return result


def planned_model_pool(models=None):
    # Slot roles remain unspecified. Original-weight placeholders are registered
    # separately and must never be reported as completed fine-tuning.
    result = {'general': 'official_tabpfn3', 'specialists': [
        {'slot': 'M'+str(i), 'status': 'planned', 'task_bindings': None, 'feature_protocol': None}
        for i in (1, 2, 3)]}
    if models is not None:
        for slot in result['specialists']:
            registered=[m for m in models if m.get('specialist_slot')==slot['slot']]
            if registered:
                slot.update(status='original_placeholder' if all(m.get('provenance',{}).get('kind')=='original_placeholder' for m in registered) else 'registered',
                    models=[{'model_id':m['model_id'],'ready':bool(m.get('ready')),'weight_kind':m.get('provenance',{}).get('kind')} for m in registered])
    if models is not None:
        deployed={m.get('deployment',{}).get('role'):m for m in models if m.get('deployment',{}).get('role')}
        if 'general' in deployed:
            result['general']=deployed['general']['model_id']
            result['official_base']='official_tabpfn3'
        for slot,role in zip(result['specialists'],('taxonomy','fragment','carbon'),strict=True):
            if role in deployed:
                model=deployed[role]
                slot.update(status='ready' if model.get('ready') else model['status'],
                            task_bindings=model['compatibility'].get('context_contracts'),
                            feature_protocol='declared_fixed_protocol',models=[{
                                'model_id':model['model_id'],'ready':bool(model.get('ready')),'weight_kind':'fine_tuned'}])
    return result
