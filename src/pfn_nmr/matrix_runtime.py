"""Matrix worker transport; preserve the old daemon used by frozen NMR plans."""
import json
import os
import queue
import subprocess
import sys
import threading
import time
from .worker_runtime import LocalWorkerRuntime,WorkerStopped,implementation_binding


class MatrixWorkerRuntime(LocalWorkerRuntime):
    def run(self,job_id,command,environment,on_start):
        with self.lock:
            if self.closed or self.active:raise WorkerStopped('本机矩阵工作进程不可用或正忙')
            binding=implementation_binding(self.root)
            if self.process and (self.process.poll() is not None or self.binding!=binding):self._stop()
            reused=bool(self.process)
            if not self.process:
                self.responses=queue.Queue();log=self.root/'storage/matrix-runtime-native.log';log.parent.mkdir(parents=True,exist_ok=True)
                self.stderr_log=log.open('ab')
                try:
                    self.process=subprocess.Popen([sys.executable,'-m','pfn_nmr.matrix_worker_daemon','--root',str(self.root)],cwd=self.root,env=environment,
                        stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=self.stderr_log,text=True,encoding='utf-8',bufsize=1,
                        creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
                except BaseException:self._stop();raise
                self.binding=binding;threading.Thread(target=self._read,args=(self.process,self.responses),daemon=True).start()
            process=self.process;responses=self.responses;self.active=job_id
        try:
            on_start(process,reused)
            process.stdin.write(json.dumps({'job_id':job_id,'argv':command[3:],'module':command[2],
                'settings':self.settings,'implementation_binding':binding})+'\n');process.stdin.flush()
            while True:
                try:response=responses.get(timeout=.2)
                except queue.Empty:
                    if process.poll() is not None:raise WorkerStopped('本机矩阵模型进程已退出')
                    continue
                if response.get('event')=='ready':continue
                if response.get('event')!='finished' or response.get('job_id')!=job_id:raise WorkerStopped('矩阵工作进程响应不完整')
                if not response.get('ok'):raise WorkerStopped(response.get('error','矩阵模型运行失败'))
                report={**response['runtime'],'worker_reused':reused}
                with self.lock:
                    self.last_report=report;self.last_used=time.monotonic()
                    if response.get('retire'):self._stop()
                return report
        except BaseException:
            with self.lock:self._stop()
            raise
        finally:
            with self.lock:self.active=None;self.last_used=time.monotonic()
