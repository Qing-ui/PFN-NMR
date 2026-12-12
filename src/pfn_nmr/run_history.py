"""Bounded views of local Job metadata; never reads spectra, X, or results.

Job JSON and Workbench's owned in-memory metadata remain authoritative. This
module does not create a second mutable source of scientific execution state.
"""
from __future__ import annotations

import math

STATUSES=('queued','running','cancelling','succeeded','failed','cancelled','interrupted')


def timestamp(value):
    return value if type(value) in (int,float) and math.isfinite(value) and value>=0 else None


def model_id(job):
    binding=job.get('model_binding') if isinstance(job.get('model_binding'),dict) else {}
    value=job.get('model_id') or binding.get('model_id')
    return value if isinstance(value,str) and value else None


def page(jobs, catalog, models, *, query='', status='', case='', model='', missing_model=False, limit=25, offset=0):
    for value,maximum in [(query,120),(status,24),(case,128),(model,100)]:
        if not isinstance(value,str) or len(value)>maximum:raise ValueError('运行记录筛选字段无效或过长')
    if status and status not in STATUSES:raise ValueError('运行状态筛选无效')
    if type(missing_model) is not bool or missing_model and model:raise ValueError('模型筛选不能同时指定模型与未登记记录')
    if type(limit) is not int or not 1<=limit<=100 or type(offset) is not int or not 0<=offset<=1000000:
        raise ValueError('运行记录分页参数无效')
    registered={m['model_id']:m for m in models}
    cases={};identities=set();counts=dict.fromkeys(STATUSES,0);selected=[]
    needle=query.strip().casefold()
    for job in jobs:
        source_id=job.get('case','');source=catalog.get(source_id,{})
        title=job.get('title') if isinstance(job.get('title'),str) else ''
        mid=model_id(job)
        if isinstance(source_id,str) and source_id:
            cases[source_id]={'id':source_id,'title':source.get('title') or source_id,'custom':bool(source.get('snapshot_id') or source.get('comparison'))}
        identities.add(mid)
        if job['status'] in counts:counts[job['status']]+=1
        if status and job['status']!=status or case and source_id!=case:continue
        if model and mid!=model or missing_model and mid is not None:continue
        if needle and needle not in ' '.join(str(x) for x in (title,job['id'],source_id,source.get('title',''),mid or '',registered.get(mid,{}).get('label',''))).casefold():continue
        selected.append(job)
    selected.sort(key=lambda j:(timestamp(j.get('created_at')) or -1,j['id']),reverse=True)
    total=len(selected)
    offset=min(offset,((total-1)//limit)*limit) if total else 0
    items=[]
    for job in selected[offset:offset+limit]:
        start,finish=timestamp(job.get('started_at')),timestamp(job.get('finished_at'))
        binding=job.get('model_binding') if isinstance(job.get('model_binding'),dict) else {}
        decision=job.get('decision') if isinstance(job.get('decision'),dict) else {}
        runtime=job.get('runtime')
        items.append({k:job.get(k) for k in ('id','title','case','status','mode','created_at','started_at','finished_at','input_count','target_kind','probability_method','input_kind')})
        items[-1].update(model_id=model_id(job),weight_kind=binding.get('weight_kind'),
            target_count=len(job['targets']) if isinstance(job.get('targets'),list) else None,
            entity='carbon_resonance' if job.get('case')=='carbon_CH3' else catalog.get(job.get('case'),{}).get('entity','molecule'),
            duration_seconds=finish-start if start is not None and finish is not None and finish>=start else None,
            created_at=timestamp(job.get('created_at')),
            target_kind=job.get('target_kind') or catalog.get(job.get('case'),{}).get('target_kind','single_label'),
            input_count=job.get('input_count') if type(job.get('input_count')) is int and job['input_count']>=0 else None,
            decision_method=decision.get('method'),compute=runtime.get('compute') if isinstance(runtime,dict) else None)
    return {'items':items,'total':total,'total_all':len(jobs),'offset':offset,'limit':limit,'status_counts':counts,
        'filters':{'cases':sorted(cases.values(),key=lambda d:d['id']),
            'models':[{'id':mid,'label':registered.get(mid,{}).get('label') or mid,'specialist_slot':registered.get(mid,{}).get('specialist_slot'),
                       'weight_kind':registered.get(mid,{}).get('provenance',{}).get('kind')} for mid in sorted(i for i in identities if i)],
            'has_unregistered_model':None in identities},
        'source':'owned_job_metadata','reads_nmr':False,'reads_feature_matrices':False,'reads_prediction_artifacts':False}
