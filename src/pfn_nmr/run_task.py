"""Read a persisted local task, prepare Context, then predict heldout or raw NMR."""
from __future__ import annotations

import argparse
import json
import time
import traceback
from pathlib import Path

from .worker_progress import publish as publish_progress

APPLICATION_STARTED = time.perf_counter()

import numpy as np

from .features import canonical_hash, encode_query_records
from .model import TabPFN3Session, process_peak_bytes
from .store import LocalFeatureStore
from .atomic import encode_atomic_records, schema_hash as atomic_schema_hash, manifest as atomic_manifest
from .atomic_contract import task_contract as carbon_task_contract
from .calibration import CalibrationStates, METHOD, eligibility, method_name, predict_logits, convert_logits, metrics


def run(args, *, sessions=None, application_started=None):
    run_started=time.perf_counter() if application_started is None else application_started
    args.output.mkdir(parents=True, exist_ok=True)
    def progress(stage, **details):
        value = {"stage": stage, "elapsed_seconds": time.perf_counter() - run_started, **details}
        publish_progress(args.output,value)
    progress("checking")
    reference_started=time.perf_counter()
    store = LocalFeatureStore(args.store)
    specification = store.task(args.owner, args.task_id)
    audit = store.require_ready(args.owner, specification["block_id"])
    preflight = store.preflight(args.owner, args.task_id)
    method = method_name(getattr(args, 'probability_method', 'raw'))
    if method == METHOD:
        available = eligibility(preflight, specification['targets'])
        if not available['available']:
            raise ValueError('；'.join(available['reasons']))
    if not preflight["context_ready"]:
        raise ValueError("Selected classes lack Context: " + str(preflight["missing_context_classes"]))
    selection=store.context_selection(args.owner,args.task_id,args.context_per_class)
    protocol = json.loads(args.protocol.read_text(encoding="utf-8"))
    model_binding = None
    if getattr(args,'model_binding',None):
        from .specialists import validate_worker_binding
        model_binding=validate_worker_binding(args.protocol.resolve().parents[2],json.loads(args.model_binding.read_text(encoding='utf-8')),
            specification,protocol,args.variant,args.checkpoint,feature_recipe=getattr(args,'feature_recipe',None))
    atomic=carbon_task_contract(store,args.owner,specification,protocol) if specification["entity"]=="carbon_resonance" else None
    adaptive_state=None;adaptive_source=None
    if getattr(args,'feature_recipe',None):
        from . import feature_recipes as adaptive_features
        from .adaptive_reference import AdaptiveFeatureStates,ReferenceFeatureSource
        root=args.protocol.resolve().parents[2]
        if store.root!=(root/'storage/local').resolve():raise ValueError('Dynamic feature source must belong to this workspace')
        config=adaptive_features.configuration(json.loads(args.feature_recipe.read_text(encoding='utf-8')))
        if len(specification['targets'])>160 and config['kind']!='manual_bins_v1':raise ValueError('动态特征的ManyClass路径尚未完成验证')
        adaptive_source=ReferenceFeatureSource(store,root,args.owner,args.reference_case,args.task_id)
        progress('encoding_features' if config['kind']=='manual_bins_v1' else 'fitting_features')
        context,protocol,adaptive_state=AdaptiveFeatureStates(store).prepare(adaptive_source,args.task_id,config,args.context_per_class)
    else:
        context = store.batch(args.owner, args.task_id, "context", args.context_per_class)
    reference_seconds=time.perf_counter()-reference_started
    session = TabPFN3Session(checkpoint=args.checkpoint, threads=args.threads, estimators=args.estimators,
        class_strategy=args.class_strategy, code_rows=args.code_rows,
        **({'model_binding':model_binding} if model_binding else {}),
        progress=lambda completed,total,status:progress("predicting",code_rows_completed=completed,code_rows_total=total,row_status=status)) if sessions is None else None
    if args.query_json:
        encoding_started=time.perf_counter()
        records = json.loads(args.query_json.read_text(encoding="utf-8"))
        row_mapping=None
        if adaptive_source:
            ids,matrix=adaptive_features.transform(records,protocol);mode='raw_adaptive_nmr_query'
        elif specification['entity']=='carbon_resonance' and specification['schema_hash']==atomic_schema_hash(protocol):
            ids,matrix,row_mapping=encode_atomic_records(records,protocol,atomic["hydrogen_count"])
            mode='raw_atomic_nmr_query'
        elif specification['entity']=='molecule' and specification['schema_hash']==canonical_hash(protocol):
            ids, matrix = encode_query_records(records, protocol)
            mode = "raw_nmr_query"
        else:
            raise ValueError("Raw Query encoder has not been validated for this task schema/entity")
        query_encoding_seconds=time.perf_counter()-encoding_started
    else:
        evaluation = adaptive_source.transform_batch(args.task_id,'evaluation',protocol) if adaptive_source else store.batch(args.owner, args.task_id, "evaluation")
        matrix, ids = evaluation["X"], evaluation["sample_ids"]
        mode = "heldout_integration_check"
    if len(matrix) == 0:
        raise ValueError("No prediction rows")
    progress("preparing_model")
    if sessions is None:
        session.prepare(context=context, protocol=protocol, variant=args.variant)
        preparation=session.prepare_seconds_excluding_imports
    else:
        session,event=sessions.acquire(owner=args.owner,namespace=args.task_id,checkpoint=args.checkpoint,context=context,protocol=protocol,
            variant=args.variant,threads=args.threads,estimators=args.estimators,class_strategy=args.class_strategy,code_rows=args.code_rows,
            **({'model_binding':model_binding} if model_binding else {}),
            progress=lambda completed,total,status:progress("predicting",code_rows_completed=completed,code_rows_total=total,row_status=status))
        preparation=event['prepare_seconds']
    calibration = None
    calibration_seconds = None
    if method == METHOD:
        progress('calibrating')
        calibration_started = time.perf_counter()
        calibration = CalibrationStates(store).fit_or_load(args.owner, args.task_id, session, context,
            batch_loader=(lambda:adaptive_source.transform_batch(args.task_id,'calibration',protocol)) if adaptive_source else None)
        calibration_seconds = time.perf_counter() - calibration_started
    progress("predicting")
    t = time.perf_counter()
    if calibration:
        logits = predict_logits(session, matrix)
        raw_probabilities = convert_logits(session, logits, calibration['default_temperature'])
        probabilities = convert_logits(session, logits, calibration['temperature'])
    else:
        probabilities = session.predict(matrix, schema_hash=context["schema_hash"])
        raw_probabilities = probabilities
    first_seconds = time.perf_counter() - t
    repeat_seconds = None
    if args.repeat:
        t = time.perf_counter()
        again = convert_logits(session, predict_logits(session, matrix), calibration['temperature']) if calibration else session.predict(matrix, schema_hash=context["schema_hash"])
        repeat_seconds = time.perf_counter() - t
        if not np.allclose(probabilities, again, rtol=1e-5, atol=1e-6):
            raise ValueError("Repeated inference differs with a locked Context")
    progress("saving")
    np.savez_compressed(args.output / "predictions.npz", sample_ids=np.array(ids),
        classes=np.array(session.classes), probabilities=probabilities, raw_probabilities=raw_probabilities)
    np.save(args.output / "feature_mask.npy", session.state.mask)
    result = {"status": "passed", "mode": mode, "task_id": args.task_id,
        "execution_fingerprint": session.fingerprint, "specification": specification,
        "source_audit": audit, "preflight": preflight, "rows": len(matrix),
        "classes": session.classes, "feature_state": session.state.manifest(),
        "model": session.model_manifest,
        "context_selection":context["context_selection"],
        "raw_probabilities": calibration is None, "calibration_fitted": calibration is not None,
        "probability_method": method, "calibration": calibration,
        "timings": {"prepare_seconds_excluding_heavy_imports": preparation,
                    "reference_read_seconds":reference_seconds,
                    "query_encoding_seconds":query_encoding_seconds if args.query_json else None,
                    "first_predict_seconds": first_seconds, "repeat_predict_seconds": repeat_seconds,
                    "calibration_seconds": calibration_seconds,
                    "application_seconds_including_imports": time.perf_counter() - run_started},
        "process_peak_working_set_bytes": process_peak_bytes(),
        "scope": "local prediction with declared class vocabulary and Context selection; not a historical benchmark reproduction"}
    if args.query_json and mode=='raw_atomic_nmr_query':
        encoder=atomic_manifest(atomic["hydrogen_count"],atomic if atomic["version"]!="legacy-ch3-installed-v1" else None)
        result.update(query_row_mapping=row_mapping,query_encoder=encoder,
            context_session_fingerprint=session.fingerprint,
            execution_fingerprint=canonical_hash({'context_session':session.fingerprint,'atomic_query_encoder':encoder}))
    if adaptive_state:
        result['feature_recipe']={'configuration':protocol['configuration'],'protocol':protocol,
            'protocol_sha256':canonical_hash(protocol),'context_cache':adaptive_state,
            'source':adaptive_source.binding,'query_refit':False,'runtime_full_scan':False}
    if calibration:
        result['base_execution_fingerprint'] = result['execution_fingerprint']
        result['execution_fingerprint'] = canonical_hash({'base_execution': result['base_execution_fingerprint'],
            'calibration_artifact': calibration['artifact_id'], 'probability_method': method})
    if not args.query_json:
        result['evaluation'] = metrics(evaluation['y'], probabilities, session.classes)
        if calibration:
            result['evaluation']['comparison'] = {'raw': metrics(evaluation['y'], raw_probabilities, session.classes),
                'selected': metrics(evaluation['y'], probabilities, session.classes),
                'selection_role': 'calibration', 'scoring_role': 'evaluation'}
    (args.output / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    progress("complete")
    print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)


def build_parser():
    parser = argparse.ArgumentParser()
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--owner", default="local")
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--protocol", type=Path, required=True)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--query-json", type=Path)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--estimators", type=int, default=1)
    parser.add_argument("--variant", default="full")
    parser.add_argument("--class-strategy", choices=("native","manyclass"), default="native")
    parser.add_argument("--code-rows", type=int, default=8)
    parser.add_argument("--context-per-class", type=int, default=0)
    parser.add_argument("--repeat", action="store_true")
    parser.add_argument('--probability-method', choices=('raw', METHOD), default='raw')
    parser.add_argument('--feature-recipe',type=Path)
    parser.add_argument('--reference-case')
    parser.add_argument('--model-binding',type=Path)
    return parser


def main():
    parser=build_parser()
    args = parser.parse_args()
    if (args.output / "result.json").exists() or (args.output / "failure.json").exists():
        parser.error("Output already contains a run; choose a new output directory")
    try:
        run(args,application_started=APPLICATION_STARTED)
    except Exception as exc:
        args.output.mkdir(parents=True, exist_ok=True)
        (args.output / "failure.json").write_text(json.dumps({"status": "failed", "error": str(exc),
            "traceback": traceback.format_exc()}, ensure_ascii=False, indent=2), encoding="utf-8")
        raise


if __name__ == "__main__":
    main()
