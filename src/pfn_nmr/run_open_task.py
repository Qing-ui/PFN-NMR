"""Execute a locked structural-event plan through explicit independent binaries."""
from __future__ import annotations

import argparse
import gc
import json
import re
import time
import traceback
from pathlib import Path

from .worker_progress import publish as publish_progress

STARTED = time.perf_counter()

import numpy as np

from .features import canonical_hash, encode_query_records
from .checkpoint_identity import EXPECTED_WEIGHT_SHA
from .model import TabPFN3Session, VerifiedCheckpoint, process_peak_bytes
from .store import LocalFeatureStore, file_hash
from .decisions import configuration as decision_configuration, ThresholdStates, binary_metrics, aggregate

WORKER_IMPLEMENTATION_SHA = file_hash(Path(__file__))


def run(args, *, sessions=None, application_started=None):
    run_started=time.perf_counter() if application_started is None else application_started
    if not re.fullmatch(r"[0-9a-f]{64}",args.plan_id):
        raise ValueError("Invalid immutable plan ID")
    args.output.mkdir(parents=True,exist_ok=True)
    def progress(stage,**extra):
        value={"stage":stage,"elapsed_seconds":time.perf_counter()-run_started,**extra}
        publish_progress(args.output,value)
    progress("checking")
    store=LocalFeatureStore(args.store)
    plan=json.loads((store.root/"plans"/(args.plan_id+".json")).read_text(encoding="utf-8"))
    if canonical_hash(plan)!=args.plan_id or plan["owner"]!="local":
        raise ValueError("Plan fingerprint or scope mismatch")
    if args.variant!=plan["variant"] or args.estimators!=plan["estimators"] or plan["device"] not in ('auto','cpu'):
        raise ValueError("Runtime options do not match the locked structural plan")
    from .context_policy import validate_limit
    context_limit=validate_limit(plan.get('context_per_class',0))
    decision=decision_configuration(plan.get('decision'))
    protocol=json.loads(args.protocol.read_text(encoding="utf-8"))
    store.require_ready("local",plan["source_block_id"])
    from . import feature_recipes, corpus_fragments, corpus_custom
    from .corpus_tasks import external
    with store.connect() as db:
        source_binding=external(store._block(db,'local',plan['source_block_id']))
    corpus=bool(source_binding and source_binding.get('space') in (corpus_fragments.SYSTEM,corpus_custom.SYSTEM))
    if corpus and plan.get('corpus_fragment_revision')!=source_binding['index_revision']:
        raise ValueError('片段运行与全库索引版本不一致')
    recipe=feature_recipes.configuration(plan.get('feature_recipe'));pool=None;feature_states={}
    encoding_key=None;encoding_passes=0
    is_query=bool(args.query_json);prediction_records=None
    if any(i.get('reference_policy')==corpus_custom.PREDICTION_ONLY for i in plan['binary_tasks'].values()) and (
            not is_query or decision and decision['method']=='official'):
        raise ValueError(corpus_custom.PREDICTION_ONLY_MESSAGE)
    if recipe:
        from .structural_features import StructuralRecordPool,StructuralFeatureSource,result_mode,MODE
        from .adaptive_reference import AdaptiveFeatureStates
        mode=result_mode(recipe)
        if not getattr(args,'feature_recipe',None) or feature_recipes.configuration(json.loads(args.feature_recipe.read_text(encoding='utf-8')))!=recipe or args.reference_case!=plan.get('reference_case'):
            raise ValueError('结构运行参数与锁定的分箱配置不符')
        if not corpus:
            pool=StructuralRecordPool(store,'local',args.reference_case,compilation_id=plan.get('reference_compilation_id'))
            if pool.block_id!=plan['source_block_id'] or pool.entry['snapshot_id']!=plan['snapshot_id'] or any(plan['binary_tasks'][r]!=pool.entry['binary_tasks'].get(r) for r in plan['targets']):raise ValueError('结构运行计划与已构建源版本不符')
        feature_cache=AdaptiveFeatureStates(store)
    elif getattr(args,'feature_recipe',None):raise ValueError('原结构运行计划未声明分箱配置')
    query=None
    if args.query_json:
        prediction_records=json.loads(args.query_json.read_text(encoding="utf-8"))
        if not recipe:ids,query=encode_query_records(prediction_records,protocol)
    probabilities, fingerprints, states, audits, metrics = [], [], [], [], {}
    predict_seconds,prepare_seconds,threshold_seconds=0.,0.,0.
    thresholds={}
    threshold_states=ThresholdStates(store) if decision and decision['method']=='official' else None
    if not is_query:
        if recipe and not corpus:prediction_records=pool.observations(pool.role_batch('evaluation'))
        else:
            all_evaluation=(corpus_fragments.role_batch(store,plan['source_block_id'],'evaluation',features=not recipe)
                            if corpus else store.role_rows('local',plan['source_block_id'],'evaluation'))
            if recipe:
                from .adaptive_reference import ReferenceFeatureSource
                first=plan['binary_tasks'][plan['targets'][0]]
                prediction_records=ReferenceFeatureSource(store,args.protocol.resolve().parents[2],'local',args.reference_case,first['task_id']).records(all_evaluation)
            else:
                matrix,ids=all_evaluation['X'],all_evaluation['sample_ids']
    expected_ids=None
    binding=None
    if getattr(args,'model_binding',None):
        binding=json.loads(args.model_binding.read_text(encoding='utf-8'))
        if not isinstance(binding,dict) or not binding:
            raise ValueError('微调模型绑定与登记manifest不一致')
    verified_checkpoint=None
    if len(plan['targets'])>16:
        verified_checkpoint=VerifiedCheckpoint(args.checkpoint,binding['expected_sha256'] if binding else EXPECTED_WEIGHT_SHA)
    for i,revision in enumerate(plan["targets"]):
        item=plan["binary_tasks"][revision]
        model_binding=None
        if binding:
            from .specialists import validate_worker_binding
            model_binding=validate_worker_binding(args.protocol.resolve().parents[2],binding,
                store.task('local',item['task_id']),protocol,args.variant,args.checkpoint,feature_recipe=recipe,
                fragment_plan=(plan['targets'],item['definition']))
        options={'model_binding':model_binding} if model_binding else {}
        if verified_checkpoint:
            verified_checkpoint.check(args.checkpoint,binding['expected_sha256'] if binding else EXPECTED_WEIGHT_SHA)
            options['verified_checkpoint']=verified_checkpoint
        audits.append(store.require_ready("local",item["block_id"]))
        extra={"target_index":i+1,"target_total":len(plan["targets"]),"target_id":item["definition"]["id"]}
        if corpus:
            with store.connect() as db:
                source=external(store._block(db,'local',item['block_id']))
            keys=('corpus_revision','index_revision','index_root','index_stamp','variant','base_protocol_hash','catalog_root')
            if (not source or source.get('target')!=revision or any(source[k]!=source_binding[k] for k in keys)
                    or store.task('local',item['task_id'])['block_id']!=item['block_id']):
                raise ValueError('独立片段与任务参考绑定不一致')
        if recipe:
            if corpus:
                from .adaptive_reference import ReferenceFeatureSource
                feature_source=ReferenceFeatureSource(store,args.protocol.resolve().parents[2],'local',args.reference_case,item['task_id'])
                feature_source.binding.update(target_revision=revision,snapshot_id=plan['snapshot_id'],source_block_id=plan['source_block_id'])
            else:
                feature_source=StructuralFeatureSource(pool,revision)
            progress('encoding_features',**extra)
            context,target_protocol,event=feature_cache.prepare(feature_source,item['task_id'],recipe,context_limit)
            digest=context['schema_hash']
            feature_states[revision]={'protocol':target_protocol,'protocol_sha256':digest,'context_cache':event,'source':feature_source.binding}
            key=MODE if mode==MODE else digest
            if encoding_key!=key:
                ids,matrix=feature_recipes.transform(prediction_records,target_protocol)
                encoding_key=key;encoding_passes+=1
        else:context=store.batch("local",item["task_id"],"context",context_limit);target_protocol=protocol
        if not is_query:
            # Labels only: the shared Evaluation X was read once above. No
            # repeated full matrix gather for every independent target.
            spec,_,known_rows,_=store._selected_records('local',item['task_id'],'evaluation')
            truth={r['sample_id']:spec['targets'].index(r['class_id']) for r in known_rows}
        elif not recipe:
            matrix=query
        if not len(matrix):
            raise ValueError("No prediction rows")
        if expected_ids is not None and ids!=expected_ids:
            raise ValueError("Structural event columns have different sample order")
        expected_ids=list(ids)
        progress("preparing_model",**extra)
        if sessions is None:
            session=TabPFN3Session(checkpoint=args.checkpoint,threads=args.threads,estimators=args.estimators,**options)
            session.prepare(context=context,protocol=target_protocol,variant=args.variant)
            prepare_seconds+=session.prepare_seconds_excluding_imports
        else:
            session,event=sessions.acquire(owner='local',namespace=item['task_id'],checkpoint=args.checkpoint,context=context,protocol=target_protocol,
                variant=args.variant,threads=args.threads,estimators=args.estimators,**options)
            prepare_seconds+=event['prepare_seconds']
        if decision:
            if decision['method']=='official':
                progress('thresholding',**extra)
                started=time.perf_counter()
                thresholds[revision]=threshold_states.fit_or_load('local',item['task_id'],session,context,decision,WORKER_IMPLEMENTATION_SHA,
                    batch_loader=(lambda:feature_source.transform_batch(item['task_id'],'calibration',target_protocol)) if recipe else None)
                threshold_seconds+=time.perf_counter()-started
            else:
                thresholds[revision]={'threshold':decision['threshold'],'status':'fixed_by_user','reuse':'not_fitted'}
        progress("predicting",**extra)
        t=time.perf_counter()
        positive=session.predict(matrix,schema_hash=context["schema_hash"])[:,1]
        predict_seconds+=time.perf_counter()-t
        probabilities.append(positive)
        fingerprints.append(session.fingerprint)
        states.append(session.state.manifest())
        model_manifest=session.model_manifest
        if not is_query:
            from sklearn.metrics import log_loss, brier_score_loss
            known=np.array([sample in truth for sample in ids],dtype=bool)
            actual=np.array([truth[sample] for sample in ids if sample in truth],dtype=int)
            metrics[revision]={"known_rows":int(known.sum()),"unknown_rows":int((~known).sum()),
                "log_loss":float(log_loss(actual,np.column_stack((1-positive[known],positive[known])),labels=[0,1])) if known.any() else None,
                "brier":float(brier_score_loss(actual,positive[known])) if known.any() else None}
            if decision:
                metrics[revision]['decision_comparison']={
                    'fixed_0_5':binary_metrics(actual,positive[known],.5),
                    'selected':binary_metrics(actual,positive[known],thresholds[revision]['threshold'])}
        del session
        gc.collect()
    values=np.column_stack(probabilities)
    if not np.isfinite(values).all() or (values<0).any() or (values>1).any():
        raise ValueError("Invalid independent target probabilities")
    progress("saving")
    extra_arrays={}
    if decision:
        extra_arrays['decisions']=(values>=np.array([thresholds[r]['threshold'] for r in plan['targets']])).astype(np.int8)
    np.savez_compressed(args.output/"predictions.npz",sample_ids=np.array(ids),classes=np.array(plan["targets"]),probabilities=values,**extra_arrays)
    result={"status":"passed","mode":"raw_nmr_query" if is_query else "heldout_integration_check",
        "task_id":args.plan_id,"target_kind":"multilabel","implementation":"independent_binary_tasks",
        "classes":plan["targets"],"definitions":{r:plan["binary_tasks"][r]["definition"] for r in plan["targets"]},
        "rows":len(ids),"specification":plan,"raw_probabilities":True,"calibration_fitted":False,"decision_policy":"probabilities_only",
        "execution_fingerprint":canonical_hash({"plan":args.plan_id,"sessions":fingerprints,"worker_sha256":WORKER_IMPLEMENTATION_SHA}),
        "worker_sha256":WORKER_IMPLEMENTATION_SHA,"binary_session_fingerprints":fingerprints,
        "model":model_manifest,"source_audit":audits,"feature_state":states[0],"binary_feature_states":states,
        "timings":{"prepare_seconds_excluding_heavy_imports":prepare_seconds,"first_predict_seconds":predict_seconds,
            "application_seconds_including_imports":time.perf_counter()-run_started},"process_peak_working_set_bytes":process_peak_bytes(),
        "scope":"explicit new structural events; independent binaries, not historical joint412 reproduction"}
    if recipe:
        encoding={'role':'query' if is_query else 'evaluation','rows':len(ids),'encoded_once':encoding_passes==1}
        if mode!=MODE:encoding['passes']=encoding_passes
        result['feature_recipe']={'mode':mode,'configuration':recipe,'per_target':feature_states,
            'query_refit':False,'runtime_full_scan':False,'prediction_encoding':encoding}
    if metrics:
        valid=[m["brier"] for m in metrics.values() if m["brier"] is not None]
        result["evaluation"]={"per_target":metrics,"mean_brier":float(np.mean(valid)) if valid else None}
        if decision:
            result['evaluation']['decision_comparison']={key:aggregate([m['decision_comparison'][key] for m in metrics.values()]) for key in ('fixed_0_5','selected')}
    if decision:
        result.update(decision_policy=decision['method'],decisions={'configuration':decision,'per_target':thresholds},
            threshold_fitted=any(s.get('calibration_metrics') is not None for s in thresholds.values()))
        result['timings']['threshold_seconds']=threshold_seconds
    (args.output/"result.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    progress("complete")


def build_parser():
    parser=argparse.ArgumentParser()
    parser.add_argument("--store",type=Path,required=True)
    parser.add_argument("--plan-id",required=True)
    parser.add_argument("--protocol",type=Path,required=True)
    parser.add_argument("--checkpoint",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--query-json",type=Path)
    parser.add_argument("--threads",type=int,default=2)
    parser.add_argument("--estimators",type=int,default=1)
    parser.add_argument("--variant",default="full")
    parser.add_argument('--model-binding',type=Path)
    parser.add_argument('--feature-recipe',type=Path)
    parser.add_argument('--reference-case')
    return parser


def main():
    parser=build_parser()
    args=parser.parse_args()
    if (args.output/"result.json").exists() or (args.output/"failure.json").exists():
        parser.error("Use a new output directory")
    try:
        run(args,application_started=STARTED)
    except Exception as error:
        args.output.mkdir(parents=True,exist_ok=True)
        (args.output/"failure.json").write_text(json.dumps({"status":"failed","error":str(error),"traceback":traceback.format_exc()},ensure_ascii=False,indent=2),encoding="utf-8")
        raise


if __name__=="__main__":
    main()
