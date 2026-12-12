"""Owned precomputed task runner; existing labels, external X, no raw encoder."""
from __future__ import annotations
import argparse
import gc
import hashlib
import importlib.metadata
import json
from pathlib import Path

from .worker_progress import publish as publish_progress
import time
import numpy as np
from .features import canonical_hash
from .matrix_features import MatrixFeatures
from .matrix_model import MatrixSession
from . import matrix_exchange as exchange
from .store import LocalFeatureStore,file_hash
from .model import process_peak_bytes
from .model_registry import ModelRegistry,OFFICIAL_ID
from .specialists import contract,compatible
from .calibration import CalibrationStates,metrics,predict_logits,convert_logits
from .decisions import ThresholdStates,binary_metrics

IMPLEMENTATION_SHA=file_hash(Path(__file__))


def validate_model(root,binding,request,feature):
    path=(root/binding['manifest_path']).resolve()
    if not path.is_relative_to((root/'configs/models').resolve()) or file_hash(path)!=binding['manifest_sha256']:
        raise ValueError('模型manifest与本次运行绑定不一致')
    value=json.loads(path.read_text(encoding='utf-8'))
    checkpoint=ModelRegistry.resolve_checkpoint_path(root,binding['checkpoint_path'])
    if value['model_id']!=binding['model_id'] or value['checkpoint']['sha256']!=binding['expected_sha256'] or value['checkpoint']['project_relative_path']!=binding['checkpoint_path'] or checkpoint.stat().st_size!=value['checkpoint']['byte_size']:
        raise ValueError('模型权重与本次运行绑定不一致')
    if importlib.metadata.version('tabpfn')!=value['tabpfn_package'] or importlib.metadata.version('torch').split('+')[0]!=value['torch_package']:
        raise ValueError('模型依赖与已登记版本不一致')
    if binding['model_id']!=OFFICIAL_ID:
        policy=contract(value)
        if binding.get('compatibility')!=policy or binding.get('weight_kind')!=value['provenance']['kind']:raise ValueError('微调模型兼容声明与运行不一致')
        compatible(policy,case=request['case'],entity=feature['exchange']['schema']['entity'],targets=request['targets'],
                   target_kind=request['target_kind'],schema_hash=canonical_hash(feature['exchange']['schema']),
                   protocol_hash=feature['protocol_sha256'],variant='full',comparison=request.get('comparison',False))
    return checkpoint


def run(args,*,sessions=None,application_started=None):
    started=application_started or time.perf_counter();args.output.mkdir(parents=True,exist_ok=True)
    def progress(stage,**extra):
        value={'stage':stage,'elapsed_seconds':time.perf_counter()-started,**extra}
        publish_progress(args.output,value)
    progress('checking')
    root=args.store.resolve().parents[1];folder=args.output.parent
    request=json.loads(args.request.read_text(encoding='utf-8'));job=json.loads((folder/'job.json').read_text(encoding='utf-8'))
    if job.get('matrix_request_sha256')!=canonical_hash(request):raise ValueError('预计算运行配置校验失败')
    for name,digest in request['expected_code'].items():
        if file_hash(Path(__file__).parent/name)!=digest:raise ValueError('预计算执行代码已变化，请创建新运行')
    store=LocalFeatureStore(args.store);features=MatrixFeatures(store);feature=features.get('local',request['feature_set_id'])
    features.check_source('local',{'block_id':feature['source']['block_id']},feature)
    checkpoint=validate_model(root,job['model_binding'],request,feature)
    protocol=features.model_protocol(feature)
    query=None
    if request['mode']=='query':
        query=exchange.unpack((folder/'query.pfnmatrix').read_bytes())
        if query['bundle_sha256']!=request['query_bundle_sha256'] or query['manifest']['kind']!='query' or query['protocol_sha256']!=feature['protocol_sha256']:
            raise ValueError('未知特征与本次参考列定义或转换状态不一致')
    result_columns=[];states=[];fingerprints=[];all_metrics={};thresholds={};calibrations={};expected_ids=None;parent_ids=[]
    preparation_seconds=0.;predict_seconds=0.;mask_values={}
    for index,item in enumerate(request['items']):
        extra={'target_index':index+1,'target_total':len(request['items']),'target_id':item['id']}
        progress('reading_features',**extra)
        specification=store.task('local',item['task_id'])
        if canonical_hash(specification)!=item['task_specification_sha256']:raise ValueError('标签任务与已确认配置不一致')
        context=features.batch('local',item['task_id'],'context',feature,request['context_per_class'])
        if canonical_hash(context['sample_ids'])!=item['prepared']['context_ids_hash']:raise ValueError('实际Context实体与准备状态不一致')
        if feature['exchange']['transform']['fit_policy']=='context' and feature['exchange']['transform']['fit_context_ids']!=context['sample_ids']:
            raise ValueError('外部特征声明的拟合Context与本次实际Context不一致')
        progress('preparing_model',**extra)
        options={'checkpoint':checkpoint,'threads':2,'estimators':request['estimators'],'class_strategy':request['class_strategy'],
                 'code_rows':request['code_rows'],'model_binding':job['model_binding'],
                 'progress':lambda done,total,status:progress('predicting',code_rows_completed=done,code_rows_total=total,row_status=status,**extra)}
        if sessions is None:
            session=MatrixSession(**options).prepare(context=context,protocol=protocol)
            preparation_seconds+=session.prepare_seconds_excluding_imports
        else:
            session,event=sessions.acquire(owner='local',namespace='matrix:'+item['task_id'],context=context,protocol=protocol,**options)
            preparation_seconds+=event['prepare_seconds']
        state=session.state.manifest()
        if state['mask_sha256']!=item['prepared']['mask_sha256'] or state['retained_columns']!=item['prepared']['retained_columns']:
            raise ValueError('实际Context筛列状态与检查结果不一致')
        states.append(state);fingerprints.append(session.fingerprint);mask_values[str(index)]=session.state.mask
        if query is not None:
            ids=query['manifest']['row_ids'];matrix=query['matrix'];parent_ids=query['manifest']['parent_ids'];truth=None
        else:
            evaluation=features.batch('local',item['task_id'],'evaluation',feature)
            ids=evaluation['sample_ids'];matrix=evaluation['X'];truth=evaluation['y']
            if request['target_kind']=='multilabel':
                # Independent targets can have unknown truth for different rows.
                ids=request['evaluation_ids'];matrix=features.matrix('local',feature,ids)
                truth={key:int(y) for key,y in zip(evaluation['sample_ids'],evaluation['y'])}
            parent_ids=evaluation['groups'] if request['entity']=='carbon_resonance' else ids
        if not len(ids):raise ValueError('没有可预测的特征行')
        if expected_ids is not None and ids!=expected_ids:raise ValueError('独立目标的预测实体顺序不一致')
        expected_ids=list(ids)
        calibration=None
        if request['probability_method']=='official_temperature':
            progress('calibrating',**extra)
            calibration=CalibrationStates(store).fit_or_load('local',item['task_id'],session,context,
                batch_loader=lambda:features.batch('local',item['task_id'],'calibration',feature))
            calibrations[item['id']]=calibration
        decision=request.get('decision')
        if decision:
            if decision['method']=='fixed':thresholds[item['id']]={'threshold':decision['threshold'],'status':'fixed_by_user','reuse':'not_fitted'}
            elif item['matrix_calibration_eligible']:
                thresholds[item['id']]=ThresholdStates(store).fit_or_load('local',item['task_id'],session,context,decision,IMPLEMENTATION_SHA,
                    batch_loader=lambda:features.batch('local',item['task_id'],'calibration',feature))
            else:thresholds[item['id']]={'threshold':.5,'status':'fallback_insufficient_matrix_support','reuse':'not_fitted'}
        progress('predicting',**extra);t=time.perf_counter()
        if calibration:
            logits=predict_logits(session,matrix);raw=convert_logits(session,logits,calibration['default_temperature']);values=convert_logits(session,logits,calibration['temperature'])
        else:values=session.predict(matrix,schema_hash=context['schema_hash']);raw=values
        predict_seconds+=time.perf_counter()-t
        if request['target_kind']=='multilabel':
            positive=values[:,1];result_columns.append(positive)
            if truth is not None:
                known=np.array([key in truth for key in ids],dtype=bool);actual=np.array([truth[key] for key in ids if key in truth],dtype=int)
                all_metrics[item['id']]={'known_rows':int(known.sum()),'unknown_rows':int((~known).sum())}
                if len(actual):
                    all_metrics[item['id']].update(metrics(actual,np.column_stack((1-positive[known],positive[known])),['absent','present']))
                    if decision:all_metrics[item['id']]['decision_comparison']={'fixed_0_5':binary_metrics(actual,positive[known],.5),'selected':binary_metrics(actual,positive[known],thresholds[item['id']]['threshold'])}
        else:
            result_columns=values;raw_columns=raw
            if truth is not None:
                all_metrics=metrics(truth,values,session.classes)
                if calibration:all_metrics['comparison']={'raw':metrics(truth,raw,session.classes),'selected':metrics(truth,values,session.classes)}
        model_manifest=session.model_manifest;del session;gc.collect()
    probabilities=np.column_stack(result_columns) if request['target_kind']=='multilabel' else result_columns
    raw_probabilities=probabilities if request['target_kind']=='multilabel' else raw_columns
    arrays={'sample_ids':np.array(expected_ids),'parent_ids':np.array(parent_ids),'classes':np.array(request['targets']),
            'probabilities':probabilities,'raw_probabilities':raw_probabilities}
    if thresholds:arrays['decisions']=(probabilities>=np.array([thresholds[t]['threshold'] for t in request['targets']])).astype(np.int8)
    progress('saving');np.savez_compressed(args.output/'predictions.npz',**arrays);np.savez_compressed(args.output/'feature_masks.npz',**mask_values)
    result={'status':'passed','input_kind':'precomputed','mode':request['mode'],'target_kind':request['target_kind'],'classes':request['targets'],
            'rows':len(expected_ids),'matrix_request_sha256':canonical_hash(request),'feature_set_id':feature['id'],
            'feature_schema_sha256':canonical_hash(feature['exchange']['schema']),'external_state_sha256':canonical_hash(feature['exchange']['transform']),
            'external_computation':'declared_by_uploader','raw_nmr_encoder':False,'feature_states':states,'model':model_manifest,
            'execution_fingerprint':canonical_hash({'request':canonical_hash(request),'sessions':fingerprints,'worker':IMPLEMENTATION_SHA}),
            'thresholds':thresholds,'calibration':calibrations,'probability_method':request['probability_method'],
            'evaluation':all_metrics if request['mode']=='evaluation' else None,
            'timings':{'prepare_seconds_excluding_heavy_imports':preparation_seconds,'predict_seconds':predict_seconds,'application_seconds_including_imports':time.perf_counter()-started},
            'process_peak_working_set_bytes':process_peak_bytes(),'scope':'Precomputed feature inference, not verification of external feature computation or identification of the unknown molecule.'}
    (args.output/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8');progress('complete')


def build_parser():
    parser=argparse.ArgumentParser();parser.add_argument('--store',type=Path,required=True);parser.add_argument('--output',type=Path,required=True);parser.add_argument('--request',type=Path,required=True)
    return parser
