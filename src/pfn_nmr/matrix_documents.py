"""Data-only templates and exports for the precomputed workflow."""
import csv
import io
import json
from .matrix_features import source_binding
from .matrix_exchange import sha


def template(app,body):
    if not isinstance(body,dict) or set(body)-{'case','targets','context_per_class'}:raise ValueError('特征模板只接受任务和Context范围')
    case=body.get('case');entry=app.catalog.get(case)
    if entry is None:raise ValueError('请选择已登记的化学任务')
    targets=body.get('targets');multi=entry.get('target_kind')=='multilabel'
    if not isinstance(targets,list) or not targets or len(set(targets))!=len(targets) or any(not isinstance(t,str) or t not in entry['classes'] for t in targets):raise ValueError('模板目标不属于当前任务')
    if not (1 if multi else 2)<=len(targets)<=(16 if multi else 584):raise ValueError('模板目标数量超出范围')
    limit=body.get('context_per_class',0)
    from .context_policy import validate_limit
    validate_limit(limit)
    source=source_binding(app.store,'local',entry)
    with app.store.connect() as db:
        rows=[dict(r) for r in db.execute('SELECT sample_id,group_id,role,row_number FROM members WHERE block_id=? ORDER BY row_number LIMIT 5001',(source['block_id'],))]
    if len(rows)>5000:raise ValueError('参考超过本机特征模板预算')
    tasks=[(t,entry['binary_tasks'][t]['task_id']) for t in targets] if multi else [(case,entry['task_id'] if entry.get('comparison') else app.store.create_subset(owner='local',block_id=entry['block_id'],targets=targets))]
    contexts=[]
    for target,task in tasks:
        _,_,selected,_=app.store._selected_records('local',task,'context',limit)
        contexts.append({'target':target,'ordered_context_ids':[r['sample_id'] for r in selected]})
    return {'contract':'matrix_reference_template_v1','case':case,'targets':targets,'entity':source['entity'],'source':source,
            'rows':rows,'contexts':contexts,'raw_columns_limit':4096,'effective_columns_limit':2000,
            'instructions':'Join reference vectors by sample_id. Keep labels and structures outside X. Fixed transforms declare no fitted IDs; a fitted transform must name the exact ordered Context IDs. Query uses identical schema and frozen transform. Atomic Query parent_ids are user sample identifiers, not true structure atom IDs.'}


def job_input(app,job_id):
    job=app.jobs[job_id];folder=app.jobs_root/job_id
    request=json.loads((folder/'matrix_request.json').read_text(encoding='utf-8'))
    from .features import canonical_hash
    if canonical_hash(request)!=job['matrix_request_sha256']:raise ValueError('预计算运行配置校验失败')
    feature=app.matrix_workflows.features.get('local',job['feature_set_id'])
    return {'input_kind':'precomputed','job_id':job_id,'request':request,'feature_set':app.matrix_workflows.features.summary(feature),
            'schema':feature['exchange']['schema'],'transform':feature['exchange']['transform']}


def query_bundle(app,job_id):
    value=job_input(app,job_id)
    if value['request']['mode']!='query':raise ValueError('评估运行没有未知特征包')
    data=(app.jobs_root/job_id/'query.pfnmatrix').read_bytes()
    if sha(data)!=value['request']['query_bundle_sha256']:raise ValueError('未知特征包内容校验失败')
    return data


def csv_result(value):
    stream=io.StringIO(newline='');writer=csv.writer(stream)
    def safe(v):
        v=str(v)
        return "'"+v if v.lstrip()[:1] in ('=','+','-','@') else v
    classes=value['classes'];decision=value['decisions']
    writer.writerow(['sample_id','parent_sample_id',*[safe('probability:'+t) for t in classes],*[safe('raw_probability:'+t) for t in classes],
                     *([safe('decision:'+t) for t in classes] if decision is not None else [])])
    for i,row in enumerate(value['row_ids']):
        writer.writerow([safe(row),safe(value['parent_ids'][i]),*value['probabilities'][i],*value['raw_probabilities'][i],*(decision[i] if decision is not None else [])])
    return '\ufeff'+stream.getvalue()
