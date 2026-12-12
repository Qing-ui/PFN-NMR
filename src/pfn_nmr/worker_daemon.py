"""Serial owned model worker. EOF on the owning control pipe ends the process."""
from __future__ import annotations

import argparse
import importlib
import json
import os
import queue
import re
import sys
import threading
import time
import traceback
import uuid
from pathlib import Path


class RoutedLog:
    def __init__(self, fallback):self.target=fallback
    def write(self,value):return self.target.write(value)
    def flush(self):return self.target.flush()
    def isatty(self):return False
    @property
    def encoding(self):return 'utf-8'


def control_chunks():
    # Keep the control observer nonblocking during native DLL initialization.
    # A blocked reader reproduced a NumPy import hang on this Windows runtime.
    if os.name=='nt':
        import ctypes
        import msvcrt
        from ctypes import wintypes
        read=ctypes.windll.kernel32.ReadFile
        read.argtypes=[wintypes.HANDLE,wintypes.LPVOID,wintypes.DWORD,ctypes.POINTER(wintypes.DWORD),wintypes.LPVOID]
        read.restype=wintypes.BOOL
        peek=ctypes.windll.kernel32.PeekNamedPipe
        peek.argtypes=[wintypes.HANDLE,wintypes.LPVOID,wintypes.DWORD,wintypes.LPVOID,ctypes.POINTER(wintypes.DWORD),wintypes.LPVOID]
        peek.restype=wintypes.BOOL
        handle=wintypes.HANDLE(msvcrt.get_osfhandle(sys.stdin.fileno()))
        buffer=ctypes.create_string_buffer(4096);count=wintypes.DWORD();available=wintypes.DWORD()
        while peek(handle,None,0,None,ctypes.byref(available),None):
            if not available.value:time.sleep(.05);continue
            if not read(handle,buffer,min(len(buffer),available.value),ctypes.byref(count),None) or not count.value:return
            yield buffer.raw[:count.value]
    else:
        while chunk:=os.read(sys.stdin.fileno(),4096):yield chunk


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--root',type=Path,required=True);initial=parser.parse_args()
    root=initial.root.resolve();control=sys.stdout;incoming=queue.Queue();worker_id=uuid.uuid4().hex
    def receive():
        try:
            pending=b''
            for chunk in control_chunks():
                pending+=chunk
                if len(pending)>65536:os._exit(74)
                while b'\n' in pending:
                    line,pending=pending.split(b'\n',1)
                    incoming.put(json.loads(line.decode('utf-8')))
        finally:
            # The read end is owned only by this worker; the service's death closes
            # the write end even while native model code is still computing.
            os._exit(74)
    threading.Thread(target=receive,name='pfn-owner-pipe',daemon=True).start()
    fallback_path=root/'storage/runtime-worker.log';fallback_path.parent.mkdir(parents=True,exist_ok=True)
    with fallback_path.open('a',encoding='utf-8',buffering=1) as fallback:
        routed=RoutedLog(fallback);sys.stdout=routed;sys.stderr=routed
        control.write(json.dumps({'event':'ready','worker_id':worker_id,'pid':os.getpid()})+'\n');control.flush()
        from .worker_runtime import implementation_binding,settings
        cache=None
        while True:
            request=incoming.get();started=time.perf_counter();job_id=request.get('job_id')
            folder=None;ok=False;error='';retire=False;runtime={}
            try:
                if not isinstance(job_id,str) or not re.fullmatch('[0-9a-f]{32}',job_id):raise ValueError('Invalid owned Job ID')
                module_name=request.get('module')
                if module_name not in ('pfn_nmr.run_task','pfn_nmr.run_open_task'):raise ValueError('Unregistered worker module')
                options=settings(request['settings'])
                binding=implementation_binding(root)
                if request['implementation_binding']!=binding:raise ValueError('Worker implementation changed before dispatch')
                folder=(root/'storage/jobs'/job_id).resolve()
                if not folder.is_relative_to(root/'storage/jobs'):raise ValueError('Job path escapes workspace')
                folder.mkdir(parents=True,exist_ok=True)
                with (folder/'worker.log').open('w',encoding='utf-8',buffering=1) as log:
                    routed.target=log
                    print('worker: importing registered task',flush=True)
                    # Imports, including native model imports, belong to this Job.
                    from .session_cache import PreparedSessions,current_memory_bytes
                    from .inference_device import run_on_device
                    from .worker_progress import publish
                    module=importlib.import_module(module_name)
                    print('worker: task module ready',flush=True)
                    argv=request.get('argv')
                    if not isinstance(argv,list) or len(argv)>64 or any(not isinstance(v,str) or len(v)>2048 for v in argv):raise ValueError('Invalid worker arguments')
                    args=module.build_parser().parse_args(argv)
                    if args.output.resolve()!=folder/'output' or args.store.resolve()!=root/'storage/local' or args.protocol.resolve()!=root/'configs/features/historical_2662.json':
                        raise ValueError('Worker arguments do not match the owned workspace')
                    if getattr(args,'owner','local')!='local':raise ValueError('Worker owner mismatch')
                    if (args.output/'result.json').exists() or (args.output/'failure.json').exists():raise ValueError('Refusing to overwrite an existing Job output')
                    if args.query_json and args.query_json.resolve()!=folder/'query.json':raise ValueError('Query path mismatch')
                    if getattr(args,'feature_recipe',None) and args.feature_recipe.resolve()!=folder/'feature_recipe.json':raise ValueError('Feature recipe path mismatch')
                    if getattr(args,'model_binding',None) and args.model_binding.resolve()!=folder/'model_binding.json':raise ValueError('Model binding path mismatch')
                    if cache is None:cache=PreparedSessions(capacity=options['context_capacity'] if options['keep_alive'] else 0)
                    cache.begin_job()
                    compute=run_on_device(lambda:module.run(args,sessions=cache,application_started=started),cache,
                        lambda:publish(args.output,{'stage':'retrying_cpu','elapsed_seconds':time.perf_counter()-started}))
                    if implementation_binding(root)!=binding:raise ValueError('Implementation changed during model execution')
                    try:memory=current_memory_bytes()
                    except OSError:memory=None
                    retire='fallback_from' in compute or not options['keep_alive'] or memory is None or memory>options['memory_mib']*1048576
                    runtime={'mode':'retained_worker' if options['keep_alive'] else 'isolated_worker','worker_id':worker_id,'pid':os.getpid(),'implementation_binding':binding,
                        'context_cache':cache.report(),'compute':compute,'idle_memory_bytes':memory,'memory_mib':options['memory_mib'],
                        'retired_after_job':retire,'job_seconds_including_dispatch':time.perf_counter()-started}
                    (args.output/'runtime.json').write_text(json.dumps(runtime,ensure_ascii=False,indent=2),encoding='utf-8')
                    ok=True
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
