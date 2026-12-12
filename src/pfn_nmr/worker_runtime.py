"""Owned serial worker transport, retirement and explicit local retention settings."""
from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

DEFAULT_SETTINGS={'keep_alive':True,'idle_seconds':90,'memory_mib':1536,'context_capacity':2}


def settings(value):
    if not isinstance(value,dict) or set(value)!=set(DEFAULT_SETTINGS):raise ValueError('运行设置字段不完整')
    if type(value['keep_alive']) is not bool:raise ValueError('保留进程设置无效')
    for key,lo,hi in [('idle_seconds',15,600),('memory_mib',1024,4096),('context_capacity',0,4)]:
        if type(value[key]) is not int or not lo<=value[key]<=hi:raise ValueError('运行设置数值超出范围：'+key)
    return dict(value)


def implementation_binding(root):
    folder=Path(root)/'src/pfn_nmr'
    if not folder.is_dir():folder=Path(__file__).resolve().parent
    versions={}
    for name in ('tabpfn','tabpfn-extensions','torch','numpy','scikit-learn','scipy'):
        try:versions[name]=importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:versions[name]=None
    code=b''.join(p.name.encode()+b'\0'+p.read_bytes() for p in sorted(folder.glob('*.py')))
    return hashlib.sha256(code+json.dumps(versions,sort_keys=True).encode()).hexdigest()


class RuntimeBusy(ValueError):
    pass


class WorkerStopped(RuntimeError):
    pass


class LocalWorkerRuntime:
    def __init__(self, root):
        self.root=Path(root).resolve();self.lock=threading.RLock();self.process=None;self.active=None
        self.last_used=0.;self.last_report=None;self.binding=None;self.responses=None;self.closed=False;self.stderr_log=None
        self.path=self.root/'storage/runtime-settings.json';self.warning=''
        try:self.settings=settings(json.loads(self.path.read_text(encoding='utf-8')))
        except FileNotFoundError:self.settings=dict(DEFAULT_SETTINGS)
        except (ValueError,OSError):
            self.settings={**DEFAULT_SETTINGS,'keep_alive':False};self.warning='本机运行设置无法读取，暂按独立进程运行；可重新保存设置。'
        self.stop_event=threading.Event()
        self.reaper=threading.Thread(target=self._reap,name='pfn-idle-worker',daemon=True);self.reaper.start()

    def _stop(self):
        process=self.process
        self.process=None;self.binding=None;self.last_report=None
        if process:
            if process.poll() is None:
                process.terminate()
                try:process.wait(timeout=5)
                except subprocess.TimeoutExpired:process.kill();process.wait(timeout=5)
            for stream in (process.stdin,process.stdout):
                if stream:
                    try:stream.close()
                    except OSError:pass
        if self.stderr_log:self.stderr_log.close();self.stderr_log=None

    def _reap(self):
        while not self.stop_event.wait(1):
            with self.lock:
                if not self.active and self.process and (self.process.poll() is not None or time.monotonic()-self.last_used>=self.settings['idle_seconds']):self._stop()

    def snapshot(self):
        with self.lock:
            alive=bool(self.process and self.process.poll() is None)
            return {'settings':dict(self.settings),'warning':self.warning,'state':'running' if self.active else 'ready' if alive else 'released',
                'pid':self.process.pid if alive else None,'active_job':self.active,
                'last_report':self.last_report if alive else None}

    def configure(self, value):
        value=settings(value)
        with self.lock:
            if self.active:raise RuntimeBusy('当前有运行中的模型，请完成或取消后再改运行设置')
            self._stop();self.path.parent.mkdir(parents=True,exist_ok=True)
            fd,name=tempfile.mkstemp(dir=self.path.parent,prefix='runtime-',suffix='.tmp')
            try:
                with os.fdopen(fd,'w',encoding='utf-8') as stream:json.dump(value,stream)
                os.replace(name,self.path)
            finally:Path(name).unlink(missing_ok=True)
            self.settings=value;self.warning=''
        return self.snapshot()

    def release(self):
        with self.lock:
            if self.active:raise RuntimeBusy('模型正在运行；释放空闲进程不能取消当前任务')
            self._stop()
        return self.snapshot()

    @staticmethod
    def _read(process,responses):
        try:
            for line in process.stdout:
                if len(line)>1048576:raise ValueError('Worker control message exceeds budget')
                responses.put(json.loads(line))
        except (ValueError,OSError) as error:responses.put({'event':'transport_error','error':str(error)})
        finally:responses.put({'event':'closed'})

    def run(self, job_id, command, environment, on_start):
        with self.lock:
            if self.closed or self.active:raise WorkerStopped('本机工作进程不可用或正忙')
            binding=implementation_binding(self.root)
            if self.process and (self.process.poll() is not None or self.binding!=binding):self._stop()
            reused=bool(self.process)
            if not self.process:
                self.responses=queue.Queue()
                log=self.root/'storage/runtime-native.log';log.parent.mkdir(parents=True,exist_ok=True)
                self.stderr_log=log.open('ab')
                try:
                    self.process=subprocess.Popen([sys.executable,'-m','pfn_nmr.worker_daemon','--root',str(self.root)],cwd=self.root,env=environment,
                        stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=self.stderr_log,text=True,encoding='utf-8',bufsize=1,
                        creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
                except BaseException:self._stop();raise
                self.binding=binding
                threading.Thread(target=self._read,args=(self.process,self.responses),daemon=True).start()
            process=self.process;responses=self.responses;self.active=job_id
        try:
            on_start(process,reused)
            process.stdin.write(json.dumps({'job_id':job_id,'argv':command[3:],'module':command[2],
                'settings':self.settings,'implementation_binding':binding})+'\n');process.stdin.flush()
            while True:
                try:response=responses.get(timeout=.2)
                except queue.Empty:
                    if process.poll() is not None:raise WorkerStopped('本机模型进程已退出')
                    continue
                if response.get('event')=='ready':continue
                if response.get('event')!='finished' or response.get('job_id')!=job_id:raise WorkerStopped('本机工作进程响应不完整')
                if not response.get('ok'):raise WorkerStopped(response.get('error','模型运行失败'))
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

    def close(self):
        self.stop_event.set()
        with self.lock:self.closed=True;self._stop()
        self.reaper.join(timeout=2)
