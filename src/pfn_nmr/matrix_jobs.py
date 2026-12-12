"""Precomputed workflow integrated with the owned serial Job queue."""
import copy
import importlib.metadata
import json
import os
from pathlib import Path
import sys
import time
import uuid
import numpy as np
from .features import canonical_hash
from .matrix_features import MatrixFeatures
from .matrix_runtime import MatrixWorkerRuntime
from .matrix_exchange import sha,protocol,MAX_QUERY_ROWS
from .model_registry import OFFICIAL_ID
from .specialists import compatible
from .decisions import configuration as decision_configuration
from .source_archives import atomic
from .store import file_hash
from .calibration import MAX_ROWS as CALIBRATION_LIMIT
from .decisions import MAX_ROWS as THRESHOLD_LIMIT

TERMINAL={'succeeded','failed','cancelled','interrupted'}
CODE=['matrix_jobs.py','matrix_plans.py','matrix_features.py','matrix_exchange.py','matrix_model.py','run_matrix_task.py','matrix_runtime.py','matrix_worker_daemon.py','inference_device.py',
      'features.py','store.py','context_policy.py','model.py','session_cache.py','worker_runtime.py','worker_daemon.py','model_registry.py','specialists.py','calibration.py','decisions.py','manyclass.py']


class MatrixWorkflows:
    def __init__(self,app):
        self.app=app;self.features=MatrixFeatures(app.store);self.runtime=MatrixWorkerRuntime(app.root)

    def configuration(self,body):
        allowed={'case','targets','feature_set_id','query_upload_id','mode','model_id','estimators','class_strategy','code_rows','context_per_class','probability_method','decision','title','request_key','plan_ref'}
        if not isinstance(body,dict) or set(body)-allowed:raise ValueError('预计算分析只接受明确任务、特征与执行设置')
        value={'mode':'query','model_id':OFFICIAL_ID,'estimators':1,'class_strategy':'native','code_rows':8,'context_per_class':0,'probability_method':'raw',**body}
        if not isinstance(value.get('case'),str):raise ValueError('请选择已登记的化学任务')
        entry=self.app.catalog.get(value.get('case'))
        if entry is None:raise ValueError('请选择已登记的化学任务')
        multi=entry.get('target_kind')=='multilabel';targets=value.get('targets')
        if not isinstance(targets,list) or any(not isinstance(t,str) for t in targets) or len(set(targets))!=len(targets) or not (1 if multi else 2)<=len(targets)<=(16 if multi else 584) or not set(targets)<=set(entry['classes']):
            raise ValueError('请选择当前任务的有效目标，单标签至少两类')
        if entry.get('comparison') and targets!=entry['classes']:raise ValueError('比较任务的输出已经冻结，请另建比较范围')
        if value['mode'] not in ('query','evaluation') or value['class_strategy'] not in ('native','manyclass') or multi and value['class_strategy']!='native':raise ValueError('预计算运行模式或类别策略无效')
        if len(targets)>160 and value['class_strategy']!='manyclass':raise ValueError('超过160类，需要明确选择官方ManyClass')
        for key,choices in [('estimators',(1,2,4,8,10)),('code_rows',(4,8,16))]:
            if type(value[key]) is not int or value[key] not in choices:raise ValueError('预计算资源设置超出本机范围')
        from .context_policy import validate_limit
        validate_limit(value['context_per_class'])
        if value['probability_method'] not in ('raw','official_temperature') or value['probability_method']!='raw' and (multi or len(targets)>160):
            raise ValueError('当前温度校准只支持原生分子或逐碳单标签路径')
        if value.get('decision') and not multi:raise ValueError('结构判定线只用于独立结构事件')
        decision=decision_configuration(value.get('decision'))
        if decision:value['decision']=decision
        else:value.pop('decision',None)
        if not isinstance(value['model_id'],str):raise ValueError('模型ID无效')
        return value,entry

    def feature_source(self, value, entry):
        feature = self.features.get('local', value.get('feature_set_id'))
        self.features.check_source('local', entry, feature)
        return feature

    def model_binding(self, value, entry, feature):
        model = self.app.models.require_ready(value['model_id'])
        if value['model_id'] != OFFICIAL_ID:
            schema = feature['exchange']['schema']
            compatible(model['compatibility'], case=value['case'], entity=schema['entity'], targets=value['targets'],
                       target_kind=entry.get('target_kind', 'single_label'), schema_hash=canonical_hash(schema),
                       protocol_hash=feature['protocol_sha256'], variant='full', comparison=bool(entry.get('comparison')))
        if len(value['targets']) > 160:
            info = next((m for m in self.app.models.snapshot()['models'] if m['model_id'] == value['model_id']), {})
            if not info.get('manyclass_ready'):
                raise ValueError('当前ManyClass扩展尚未通过依赖校验')
        return model

    @staticmethod
    def expected_code():
        return {name: file_hash(Path(__file__).parent / name) for name in CODE}

    def material(self,body,*,reference_only=False):
        value,entry=self.configuration(body)
        f=self.feature_source(value,entry)
        selection=self.app.selection(value)
        if not selection['ready']:raise ValueError(selection['reason'])
        multi=entry.get('target_kind')=='multilabel'
        tasks=[(t,entry['binary_tasks'][t]['task_id']) for t in value['targets']] if multi else [(value['case'],entry['task_id'] if entry.get('comparison') else self.app.store.create_subset(owner='local',block_id=entry['block_id'],targets=value['targets']))]
        items=[];evaluation_ids=[];seen=set();calibration_ready=True
        for target,task_id in tasks:
            prepared=self.features.prepare('local',task_id,f,value['context_per_class'])
            spec=self.app.store.task('local',task_id)
            _,calibration,_=self.features.role_members('local',task_id,'calibration',f)
            _,evaluation,_=self.features.role_members('local',task_id,'evaluation',f)
            counts={c:len({r['group_id'] for r in calibration if r['class_id']==c}) for c in spec['targets']}
            eligible=all(n>=2 for n in counts.values())
            budget=THRESHOLD_LIMIT if multi else CALIBRATION_LIMIT
            if (value.get('decision',{}).get('method')=='official' or value['probability_method']=='official_temperature') and len(calibration)>budget:
                raise ValueError('矩阵校准行超过本机预算，请明确减少校准参考')
            if value['probability_method']=='official_temperature' and not eligible:calibration_ready=False
            for row in evaluation:
                if row['sample_id'] not in seen:seen.add(row['sample_id']);evaluation_ids.append(row['sample_id'])
            items.append({'id':target,'task_id':task_id,'task_specification_sha256':canonical_hash(spec),
                          'prepared':{k:prepared[k] for k in ('context_ids_hash','context_rows','mask_sha256','raw_columns','retained_columns')},
                          'context_preparation_reused':prepared['reused'],'matrix_calibration_eligible':eligible,
                          'calibration_rows':len(calibration),'calibration_groups':counts,'evaluation_rows':len(evaluation)})
        if multi:
            with self.app.store.connect() as db:
                source_rows=[]
                for start in range(0,len(f['exchange']['row_ids']),200):
                    keys=f['exchange']['row_ids'][start:start+200];marks=','.join('?' for _ in keys)
                    source_rows.extend(dict(r) for r in db.execute('SELECT sample_id,row_number FROM members WHERE block_id=? AND role=? AND sample_id IN ('+marks+')',(f['source']['block_id'],'evaluation',*keys)))
            evaluation_ids=[r['sample_id'] for r in sorted(source_rows,key=lambda r:r['row_number'])]
        if not calibration_ready:raise ValueError('预计算校准特征不足，每个输出类别至少需要两个独立Calibration结构组')
        query=None
        if value['mode']=='query' and not reference_only:
            query=self.features.staged('local',value.get('query_upload_id'))
            if query['manifest']['kind']!='query' or query['protocol_sha256']!=f['protocol_sha256']:
                raise ValueError('未知特征包与参考的有序列或转换状态不一致')
            row_ids=query['manifest']['row_ids']
        else:row_ids=evaluation_ids if value['mode']=='evaluation' else []
        if not row_ids and (value['mode']=='evaluation' or not reference_only):raise ValueError('当前特征集没有可用的预测或评估行')
        model=None;blockers=[]
        try:
            model=self.model_binding(value,entry,f)
        except ValueError as error:model=None;blockers.append(str(error))
        result={'case':value['case'],'targets':value['targets'],'feature_set_id':f['id'],'target_kind':'multilabel' if multi else 'single_label',
                'entity':f['exchange']['schema']['entity'],'mode':value['mode'],'estimators':value['estimators'],'class_strategy':value['class_strategy'],
                'code_rows':value['code_rows'],'context_per_class':value['context_per_class'],'probability_method':value['probability_method'],
                'items':items,'evaluation_ids':evaluation_ids,'query_bundle_sha256':query['bundle_sha256'] if query else None,
                'comparison':bool(entry.get('comparison')),'expected_code':self.expected_code()}
        if value.get('decision'):result['decision']=value['decision']
        preview={'ready':not blockers,'input_ready':not reference_only,'model_ready':model is not None,'blockers':blockers,
                 'input_count':len(row_ids),'row_ids':row_ids,'feature_set':self.features.summary(f),
                 'targets':value['targets'],'items':items,'target_kind':result['target_kind'],'entity':result['entity'],
                 'external_computation':'declared_by_uploader','raw_nmr_encoder':False}
        if value.get('plan_ref') is not None:
            from .matrix_plans import check_reference
            preview['saved_plan']=check_reference(self,value,result,preview,model)
            result['plan_ref']={k:preview['saved_plan'][k] for k in ('id','revision')}
        return value,result,preview,query,model

    def preview(self,body):return self.material(body)[2]

    def submit(self,body):
        key=body.get('request_key')
        if not isinstance(key,str) or not 1<=len(key)<=100:raise ValueError('运行请求标识无效')
        digest=canonical_hash({k:v for k,v in body.items() if k!='request_key'})
        def existing():
            for j in self.app.jobs.values():
                if j.get('input_kind')=='precomputed' and j.get('request_key')==key:
                    if j.get('request_digest')!=digest:raise ValueError('同一运行请求的配置不同，请重新检查')
                    return self.app.public_job(j)
        with self.app.lock:
            previous=existing()
            if previous:return previous
        value,request,preview,query,model=self.material(body)
        if not preview['ready']:raise ValueError('；'.join(preview['blockers']))
        with self.app.lock:
            previous=existing()
            if previous:return previous
            if self.app.fragment_preparations.active() or self.app.task_preparations.active():raise ValueError('正在准备参考索引，请结束后再运行模型')
            job_id=uuid.uuid4().hex;folder=self.app.jobs_root/job_id;folder.mkdir()
            job={'id':job_id,'status':'queued','created_at':time.time(),'input_kind':'precomputed','request_schema_version':3,
                 'request_key':key,'request_digest':digest,'title':str(value.get('title') or '预计算特征分析')[:100],
                 'case':value['case'],'task_id':request['items'][0]['task_id'],'targets':value['targets'],'mode':value['mode'],
                 'input_count':preview['input_count'],'target_kind':request['target_kind'],'entity':request['entity'],'model_id':value['model_id'],
                 'model_binding':model,'feature_set_id':value['feature_set_id'],'matrix_request_sha256':canonical_hash(request),
                 'estimators':value['estimators'],'class_strategy':value['class_strategy'],'code_rows':value['code_rows'],
                 'context_per_class':value['context_per_class'],'probability_method':value['probability_method'],'variant':'precomputed_all'}
            if value.get('decision'):job['decision']=value['decision']
            if 'saved_plan' in preview:
                job.update(plan_ref=request['plan_ref'],saved_plan=preview['saved_plan'])
            atomic(folder/'matrix_request.json',json.dumps(request,ensure_ascii=False).encode('utf-8'))
            if query:atomic(folder/'query.pfnmatrix',query['bundle'])
            self.app.jobs[job_id]=job;self.app.save(job);self.app.executor.submit(self.execute,job_id)
            return self.app.public_job(job)

    def execute(self,job_id):
        job=self.app.jobs[job_id];folder=self.app.jobs_root/job_id;processes=[]
        try:
            if job['status']=='cancelled':return
            if job.get('plan_ref'):
                from .matrix_plans import check_dispatch
                check_dispatch(self,job,folder/'matrix_request.json')
            self.app.runtime.release()
            self.app.models.resolve_binding(job['model_binding'])
            command=[sys.executable,'-m','pfn_nmr.run_matrix_task','--store',str(self.app.store.root),'--output',str(folder/'output'),'--request',str(folder/'matrix_request.json')]
            environment={**os.environ,'PYTHONPATH':str(Path(__file__).resolve().parents[1]),'PYTHONUTF8':'1','TABPFN_DISABLE_TELEMETRY':'1',
                         'HF_HUB_OFFLINE':'1','HF_HUB_DISABLE_TELEMETRY':'1','OMP_NUM_THREADS':'2','MKL_NUM_THREADS':'2'}
            def on_start(process,reused):
                with self.app.lock:
                    if job['status']=='cancelled':raise ValueError('Job cancelled before dispatch')
                    processes.append(process);self.app.processes[job_id]=process
                    job.update(status='running',started_at=time.time(),runtime={'mode':'matrix_retained_worker','pid':process.pid,'worker_reused':reused});self.app.save(job)
            runtime=self.runtime.run(job_id,command,environment,on_start)
            with self.app.lock:
                if job['status']=='cancelling':
                    if processes:processes[0].wait(timeout=10)
                    job['status']='cancelled'
                else:
                    if not (folder/'output/result.json').exists():raise ValueError('矩阵工作进程没有发布结果')
                    job['matrix_artifacts']={name:file_hash(folder/'output'/name) for name in ('result.json','predictions.npz','feature_masks.npz')}
                    self.result(job_id,_publishing=True)
                    job['status']='succeeded'
                job.update(runtime=runtime,finished_at=time.time());self.app.save(job)
        except BaseException as error:
            with self.app.lock:
                if job['status'] in ('cancelling','cancelled'):
                    if processes and processes[0].poll() is None:processes[0].terminate();processes[0].wait(timeout=10)
                    job.update(status='cancelled',finished_at=time.time())
                else:job.update(status='failed',error=str(error),finished_at=time.time())
                self.app.save(job)
        finally:
            with self.app.lock:self.app.processes.pop(job_id,None)

    def result(self,job_id,*,_publishing=False):
        with self.app.lock:job=copy.deepcopy(self.app.jobs[job_id])
        if job.get('input_kind')!='precomputed' or job['status'] not in (('running',) if _publishing else ('succeeded',)):raise ValueError('该预计算运行尚未成功完成')
        folder=self.app.jobs_root/job_id;request=json.loads((folder/'matrix_request.json').read_text(encoding='utf-8'))
        if any(file_hash(folder/'output'/name)!=digest for name,digest in job.get('matrix_artifacts',{}).items()) or set(job.get('matrix_artifacts',{}))!={'result.json','predictions.npz','feature_masks.npz'}:
            raise ValueError('预计算结果工件内容校验失败')
        result=json.loads((folder/'output/result.json').read_text(encoding='utf-8'))
        if canonical_hash(request)!=job['matrix_request_sha256'] or result.get('matrix_request_sha256')!=job['matrix_request_sha256'] or result.get('classes')!=job['targets'] or result.get('feature_set_id')!=job['feature_set_id']:
            raise ValueError('预计算结果与原运行配置不一致')
        if request.get('plan_ref')!=job.get('plan_ref'):
            raise ValueError('预计算运行与保存的方案版本不一致')
        feature=self.features.get('local',job['feature_set_id'])
        if result.get('feature_schema_sha256')!=canonical_hash(feature['exchange']['schema']) or result.get('external_state_sha256')!=canonical_hash(feature['exchange']['transform']):raise ValueError('结果的特征列或转换状态与原运行不一致')
        with np.load(folder/'output/predictions.npz',allow_pickle=False) as arrays:
            ids=arrays['sample_ids'].tolist();parents=arrays['parent_ids'].tolist();classes=arrays['classes'].tolist();p=arrays['probabilities'].copy();raw=arrays['raw_probabilities'].copy()
            decisions=arrays['decisions'].tolist() if 'decisions' in arrays else None
        if classes!=job['targets'] or p.shape!=(job['input_count'],len(classes)) or raw.shape!=p.shape or len(ids)!=len(set(ids)) or len(parents)!=len(ids) or not np.isfinite(p).all() or not np.isfinite(raw).all() or (p<0).any() or (p>1).any() or (raw<0).any() or (raw>1).any():
            raise ValueError('预计算概率、实体或目标列未对齐')
        if request['mode']=='query':
            from .matrix_exchange import unpack
            q=unpack((folder/'query.pfnmatrix').read_bytes())
            if q['bundle_sha256']!=request['query_bundle_sha256'] or ids!=q['manifest']['row_ids'] or parents!=q['manifest']['parent_ids']:raise ValueError('未知特征实体与原提交不一致')
        elif ids!=request['evaluation_ids']:raise ValueError('评估特征实体与原运行不一致')
        elif parents!=ids and request['entity']=='molecule':raise ValueError('分子评估行与样品未对齐')
        if request['target_kind']!='multilabel' and (not np.allclose(p.sum(axis=1),1,atol=1e-5) or not np.allclose(raw.sum(axis=1),1,atol=1e-5)):raise ValueError('单标签概率未按完整目标归一')
        states=result.get('feature_states',[])
        if len(states)!=len(request['items']):raise ValueError('预计算筛列状态数量不一致')
        with np.load(folder/'output/feature_masks.npz',allow_pickle=False) as masks:
            if set(masks.files)!={str(i) for i in range(len(states))}:raise ValueError('预计算筛列工件未对齐')
            for i,(state,item) in enumerate(zip(states,request['items'])):
                mask=masks[str(i)]
                if mask.dtype!=bool or mask.shape!=(item['prepared']['raw_columns'],) or sha(mask.tobytes())!=item['prepared']['mask_sha256'] or int(mask.sum())!=item['prepared']['retained_columns'] or any(state.get(k)!=item['prepared'][k] for k in ('context_ids_hash','raw_columns','retained_columns','mask_sha256')):
                    raise ValueError('预计算Context筛列与原运行不一致')
        if request.get('decision'):
            thresholds=result.get('thresholds',{})
            if set(thresholds)!=set(classes):raise ValueError('预计算结构判定线未对齐')
            lines=np.array([thresholds[t]['threshold'] for t in classes])
            if not np.isfinite(lines).all() or (lines<0).any() or (lines>1).any() or decisions is None or not np.array_equal(np.asarray(decisions),(p>=lines).astype(np.int8)):
                raise ValueError('预计算结构判定与概率不一致')
        elif decisions is not None:raise ValueError('未选择结构判定却返回判定结果')
        if result.get('model',{}).get('binding')!=job['model_binding']:raise ValueError('预计算结果的模型与原运行不一致')
        return {'job':self.app.public_job(job),'result':result,'row_ids':ids,'parent_ids':parents,'classes':classes,
                'probabilities':p.tolist(),'raw_probabilities':raw.tolist(),'decisions':decisions,'feature_set':self.features.summary(feature)}
