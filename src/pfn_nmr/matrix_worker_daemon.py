"""Whitelisted matrix worker, sharing the proven owner-pipe control reader."""
import argparse
import json
import os
from pathlib import Path
import queue
import re
import sys
import threading
import time
import traceback
import uuid
from .worker_daemon import control_chunks,RoutedLog


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--root',type=Path,required=True);root=parser.parse_args().root.resolve()
    control=sys.stdout;incoming=queue.Queue();worker_id=uuid.uuid4().hex
    def receive():
        try:
            pending=b''
            for chunk in control_chunks():
                pending+=chunk
                if len(pending)>65536:os._exit(74)
                while b'\n' in pending:
                    line,pending=pending.split(b'\n',1);incoming.put(json.loads(line.decode('utf-8')))
        finally:os._exit(74)
    threading.Thread(target=receive,daemon=True,name='pfn-matrix-owner-pipe').start()
    fallback_path=root/'storage/matrix-runtime-worker.log';fallback_path.parent.mkdir(parents=True,exist_ok=True)
    with fallback_path.open('a',encoding='utf-8',buffering=1) as fallback:
        routed=RoutedLog(fallback);sys.stdout=routed;sys.stderr=routed
        control.write(json.dumps({'event':'ready','worker_id':worker_id,'pid':os.getpid()})+'\n');control.flush()
        from .worker_runtime import implementation_binding,settings
        cache=None
        while True:
            request=incoming.get();started=time.perf_counter();folder=None;ok=False;error='';retire=False;runtime={};job_id=request.get('job_id')
            try:
                if not isinstance(job_id,str) or not re.fullmatch('[a-f0-9]{32}',job_id) or request.get('module')!='pfn_nmr.run_matrix_task':
                    raise ValueError('Invalid owned matrix worker request')
                options=settings(request['settings']);binding=implementation_binding(root)
                if request['implementation_binding']!=binding:raise ValueError('Matrix worker implementation changed before dispatch')
                folder=(root/'storage/jobs'/job_id).resolve()
                if not folder.is_relative_to(root/'storage/jobs'):raise ValueError('Matrix job path escapes workspace')
                folder.mkdir(parents=True,exist_ok=True)
                with (folder/'worker.log').open('w',encoding='utf-8',buffering=1) as log:
                    routed.target=log
                    from . import run_matrix_task
                    from .matrix_model import MatrixSession
                    from .session_cache import PreparedSessions,current_memory_bytes
                    from .inference_device import run_on_device
                    from .worker_progress import publish
                    argv=request.get('argv')
                    if not isinstance(argv,list) or len(argv)>32 or any(not isinstance(v,str) or len(v)>2048 for v in argv):raise ValueError('Invalid matrix worker arguments')
                    args=run_matrix_task.build_parser().parse_args(argv)
                    if args.store.resolve()!=root/'storage/local' or args.output.resolve()!=folder/'output' or args.request.resolve()!=folder/'matrix_request.json':
                        raise ValueError('Matrix worker paths do not match the owned Job')
                    if (args.output/'result.json').exists() or (args.output/'failure.json').exists():raise ValueError('Refusing to overwrite an existing matrix Job')
                    if cache is None:cache=PreparedSessions(capacity=options['context_capacity'] if options['keep_alive'] else 0,factory=MatrixSession)
                    cache.begin_job()
                    compute=run_on_device(lambda:run_matrix_task.run(args,sessions=cache,application_started=started),cache,
                        lambda:publish(args.output,{'stage':'retrying_cpu','elapsed_seconds':time.perf_counter()-started}))
                    if implementation_binding(root)!=binding:raise ValueError('Implementation changed during matrix execution')
                    try:memory=current_memory_bytes()
                    except OSError:memory=None
                    retire='fallback_from' in compute or not options['keep_alive'] or memory is None or memory>options['memory_mib']*1048576
                    runtime={'mode':'matrix_retained_worker' if options['keep_alive'] else 'matrix_isolated_worker','worker_id':worker_id,'pid':os.getpid(),
                             'implementation_binding':binding,'context_cache':cache.report(),'compute':compute,'idle_memory_bytes':memory,'memory_mib':options['memory_mib'],
                             'retired_after_job':retire,'job_seconds_including_dispatch':time.perf_counter()-started}
                    (args.output/'runtime.json').write_text(json.dumps(runtime,ensure_ascii=False,indent=2),encoding='utf-8');ok=True
            except BaseException as exc:
                error=str(exc) or type(exc).__name__;retire=True
                if folder:
                    output=folder/'output';output.mkdir(parents=True,exist_ok=True)
                    (output/'failure.json').write_text(json.dumps({'status':'failed','error':error,'traceback':traceback.format_exc()},ensure_ascii=False,indent=2),encoding='utf-8')
                if cache:cache.clear()
            finally:routed.target=fallback
            control.write(json.dumps({'event':'finished','job_id':job_id,'ok':ok,'error':error,'runtime':runtime,'retire':retire})+'\n');control.flush()
            if retire:return


if __name__=='__main__':main()
