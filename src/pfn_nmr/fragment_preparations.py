"""Owned background preparation jobs for the built-in frozen fragment rules.

Only trusted package code runs. Uploaded Python is never accepted or imported.
The parent keeps a control pipe open; its EOF ends the preparation worker.
"""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import sys
import threading
import time

from rdkit import rdBase
from .features import canonical_hash
from .fragment_index import PREPARER_SHA
from . import fragment_rules
from .store import file_hash

TERMINAL={'succeeded','failed','cancelled','interrupted'}
CODE_BINDING={name:file_hash(Path(__file__).with_name(name)) for name in
              ['fragment_preparations.py','fragment_index.py','fragment_rules.py','store.py','datasets.py','features.py']}
LIMITS={'seconds':600,'matched_positions':250000,'python_heap_mib':512}


def write_json(path,value):
    path=Path(path);temporary=path.with_suffix('.tmp')
    with temporary.open('w',encoding='utf-8',newline='\n') as stream:
        json.dump(value,stream,ensure_ascii=False,separators=(',',':'));stream.flush();os.fsync(stream.fileno())
    try:
        for attempt in range(8):
            try:os.replace(temporary,path);break
            except PermissionError:
                if attempt==7:raise
                time.sleep(.01*(attempt+1))
    finally:temporary.unlink(missing_ok=True)


def read_json(path):
    for attempt in range(8):
        try:
            with Path(path).open('rb') as stream:raw=stream.read(131073)
            break
        except PermissionError:
            if attempt==7:raise
            time.sleep(.01*(attempt+1))
    if len(raw)>131072:raise ValueError('准备任务记录超过读取预算')
    return json.loads(raw)


def process_identity(pid,expected=None,terminate=False):
    """Return true only for the same live process instance; never kill a reused PID."""
    if not pid:return False,None
    if os.name=='nt':
        import ctypes
        from ctypes import wintypes
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];kernel.OpenProcess.restype=wintypes.HANDLE
        kernel.GetProcessTimes.argtypes=[wintypes.HANDLE,*([ctypes.POINTER(wintypes.FILETIME)]*4)]
        kernel.WaitForSingleObject.argtypes=[wintypes.HANDLE,wintypes.DWORD];kernel.WaitForSingleObject.restype=wintypes.DWORD
        kernel.CloseHandle.argtypes=[wintypes.HANDLE]
        kernel.TerminateProcess.argtypes=[wintypes.HANDLE,wintypes.UINT]
        handle=kernel.OpenProcess(0x100000|0x1000|(1 if terminate else 0),False,int(pid))
        if not handle:return (False,None) if ctypes.get_last_error()==87 else (None,None)
        try:
            created,exited,kernel_time,user_time=(wintypes.FILETIME() for _ in range(4))
            if not kernel.GetProcessTimes(handle,*[ctypes.byref(v) for v in (created,exited,kernel_time,user_time)]):return None,None
            token=str((created.dwHighDateTime<<32)|created.dwLowDateTime)
            if expected is not None and token!=expected:return False,token
            waited=kernel.WaitForSingleObject(handle,0)
            alive=True if waited==258 else False if waited==0 else None
            if terminate and alive and expected is not None:
                if not kernel.TerminateProcess(handle,1):raise OSError('无法停止所属准备进程')
            return alive,token
        finally:kernel.CloseHandle(handle)
    try:
        text=Path(f'/proc/{int(pid)}/stat').read_text();token=text[text.rfind(')')+2:].split()[19]
    except FileNotFoundError:return False,None
    except OSError:return None,None
    if expected is not None and token!=expected:return False,token
    if terminate and expected is not None:os.kill(int(pid),signal.SIGTERM)
    return True,token


class PreparationBusy(ValueError):pass


class FragmentPreparations:
    storage_name='fragment-preparations'
    request_table='fragment_preparation_requests'
    worker_module='pfn_nmr.fragment_preparations'

    def __init__(self,root,store,snapshots,index,busy,publish):
        self.root,self.store,self.snapshots,self.index=Path(root).resolve(),store,snapshots,index
        self.busy,self.publish=busy,publish
        self.folder=self.root/'storage'/self.storage_name;self.folder.mkdir(parents=True,exist_ok=True)
        self.lock=threading.RLock();self.jobs={};self.processes={};self.threads=[];self.closing=False;self.warnings=[]
        with store.connect() as db:
            db.execute(f'''CREATE TABLE IF NOT EXISTS {self.request_table} (
                owner TEXT NOT NULL,request_key TEXT NOT NULL,request_hash TEXT NOT NULL,job_id TEXT NOT NULL,
                PRIMARY KEY(owner,request_key))''')
        for path in self.folder.glob('*/job.json'):
            try:
                job=read_json(path)
                if job.get('id')!=path.parent.name or not re.fullmatch('[a-f0-9]{32}',job['id']) or job.get('owner')!='local':raise ValueError('准备记录身份无效')
                if job['status'] not in TERMINAL|{'queued','running','cancelling'}:raise ValueError('准备状态无效')
                self.jobs[job['id']]=job
            except (ValueError,OSError,KeyError,TypeError) as error:
                self.warnings.append({'source':path.relative_to(self.root).as_posix(),'message':str(error)})
        for job in list(self.jobs.values()):
            if job['status'] not in TERMINAL:self._watch(job,None)

    def capture(self,owner,snapshot_id):
        if not isinstance(snapshot_id,str) or not re.fullmatch('[a-f0-9]{64}',snapshot_id):raise ValueError('参考快照标识无效')
        snapshot=self.snapshots.get(owner,snapshot_id);block_id=snapshot['block_id'];self.store.require_ready(owner,block_id)
        with self.store.connect() as db:
            block=self.store._block(db,owner,block_id)
            record_index=db.execute('SELECT content_hash FROM reference_record_indexes WHERE block_id=?',(block_id,)).fetchone()
        if block['entity']!='molecule' or not record_index or not 2<=block['rows']<=5000:raise ValueError('请选择2至5000条已索引的已知分子参考')
        # Exactly the scientific binding used by the existing explicit preparer.
        binding={'source_block_id':block_id,'source_record_index':record_index[0],'snapshot_id':snapshot_id,
                 'rules':fragment_rules.IMPLEMENTATION_SHA256,'vocabulary':fragment_rules.VOCABULARY_SHA256,
                 'preparer':PREPARER_SHA,'rdkit':rdBase.rdkitVersion}
        return {'snapshot_id':snapshot_id,'snapshot_name':str(snapshot.get('name','')),'rows':block['rows'],
                'roles':snapshot['report']['counts'],'binding':binding,'binding_hash':canonical_hash(binding),'code':CODE_BINDING}

    def _folder(self,job):return self.folder/job['id']
    def _save(self,job):write_json(self._folder(job)/'job.json',job)
    def _get(self,owner,job_id):
        job=self.jobs.get(job_id)
        if job is None or job.get('owner')!=owner:raise PermissionError('准备记录不存在或不属于当前工作区')
        return job
    def active(self):
        with self.lock:return any(j['status'] not in TERMINAL for j in self.jobs.values())

    def normalize_request(self,body):
        if not isinstance(body,dict) or set(body)!={'snapshot_id','request_key'}:raise ValueError('准备请求只接受参考快照和请求标识')
        return {'snapshot_id':body['snapshot_id']}

    def capture_request(self,owner,configuration):return self.capture(owner,configuration['snapshot_id'])

    def completion(self,entry):return {'supported':entry['fragment_preparation']['context_supported_targets']}

    def start(self,owner,body):
        configuration=self.normalize_request(body)
        key=body['request_key']
        if not isinstance(key,str) or not 1<=len(key)<=100:raise ValueError('准备请求标识无效')
        digest=canonical_hash(configuration)
        with self.lock:
            with self.store.connect() as db:
                old=db.execute(f'SELECT * FROM {self.request_table} WHERE owner=? AND request_key=?',(owner,key)).fetchone()
            if old:
                if old['request_hash']!=digest:raise ValueError('同一准备请求对应不同参考，请保留原记录并重新发起')
                return self.get(owner,old['job_id'])
            if self.closing or self.active() or self.busy():raise PreparationBusy('已有计算正在进行，请完成或取消后再准备参考')
            source=self.capture_request(owner,configuration);job_id=secrets.token_hex(16)
            job={'id':job_id,'owner':owner,'snapshot_id':body['snapshot_id'],'source':source,'status':'queued','created_at':time.time(),
                 'limits':LIMITS,'request_hash':digest,'cancel_requested':False,'configuration':configuration}
            directory=self._folder(job);directory.mkdir();self._save(job)
            with self.store.connect() as db:db.execute(f'INSERT INTO {self.request_table} VALUES (?,?,?,?)',(owner,key,digest,job_id))
            self.jobs[job_id]=job;environment=os.environ.copy();environment['PYTHONPATH']=str(Path(__file__).resolve().parents[1]);environment['PYTHONUTF8']='1'
            process=None
            try:
                with (directory/'worker.log').open('wb') as log:
                    process=subprocess.Popen([sys.executable,'-B','-m',self.worker_module,'--root',str(self.root),'--run',job_id],
                        cwd=self.root,env=environment,stdin=subprocess.PIPE,stdout=log,stderr=subprocess.STDOUT,
                        creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
                alive,token=process_identity(process.pid)
                if alive is not True or token is None:raise ValueError('无法确认准备进程身份')
                job.update(status='running',pid=process.pid,process_token=token,started_at=time.time());self.processes[job_id]=process;self._save(job)
                process.stdin.write(b'GO\n');process.stdin.flush()
                self._watch(job,process)
            except Exception as error:
                if process:
                    if process.poll() is None:process.terminate()
                    process.wait(timeout=5)
                    if process.stdin:process.stdin.close()
                self.processes.pop(job_id,None)
                job.update(status='failed',error=str(error),finished_at=time.time());self._save(job)
            return self.get(owner,job_id)

    def _published(self,job):
        source=job['source']
        if source['code']!=CODE_BINDING:raise ValueError('准备代码版本已变化，请重新发起明确的新准备')
        if self.capture(job['owner'],job['snapshot_id'])!=source:raise ValueError('参考源在准备前已变化，请重新打开参考后准备')
        with self.store.connect() as db:
            row=db.execute('''SELECT c.entry_json FROM fragment_preparations p JOIN compiled_tasks c
                ON p.compilation_id=c.compilation_id AND p.owner=c.owner
                WHERE p.owner=? AND p.snapshot_id=? AND p.binding_hash=?''',(job['owner'],job['snapshot_id'],source['binding_hash'])).fetchone()
        if not row:return None
        entry=json.loads(row[0]);self.index.validate_entry(job['owner'],entry)
        for item in entry['binary_tasks'].values():self.store.require_ready(job['owner'],item['block_id'])
        return entry

    def _watch(self,job,process):
        thread=threading.Thread(target=self._observe,args=(job,process),daemon=True,name='fragment-preparation-'+job['id'][:8])
        self.threads.append(thread);thread.start()

    def _observe(self,job,process):
        try:
            remaining=max(0,job['limits']['seconds']-(time.time()-job.get('started_at',job['created_at'])))
            deadline=time.monotonic()+remaining
            while True:
                try:alive=process.poll() is None if process else process_identity(job.get('pid'),job.get('process_token'))[0]
                except (OSError,ValueError):alive=None
                if alive is False:break
                if time.monotonic()>deadline:
                    with self.lock:
                        job['budget_exceeded']=True
                        try:
                            if process and process.poll() is None:process.terminate()
                            elif job.get('process_token'):process_identity(job.get('pid'),job['process_token'],terminate=True)
                        except OSError:pass  # Keep monitoring until actual exit can be confirmed.
                time.sleep(.2)
            entry=self._published(job)
            # Publish the case before success is observable, outside the manager lock.
            case=self.publish(entry) if entry else None
            with self.lock:
                if entry:
                    job.update(status='succeeded',case=case,compilation_id=entry['compilation_id'],**self.completion(entry))
                    if job['cancel_requested']:job['notice']='索引已保存，取消请求晚于保存完成'
                elif job.get('budget_exceeded'):job.update(status='failed',error='参考准备超过时间预算，请缩小参考范围后重试')
                elif job['cancel_requested']:job['status']='cancelled'
                elif self.closing or process is None:job.update(status='interrupted',error='上次准备进程已结束，原参考保留；可明确重新准备')
                else:
                    failure=self._folder(job)/'failure.json'
                    message=read_json(failure).get('error') if failure.exists() else '参考准备进程已退出，请查看准备记录后重试'
                    job.update(status='failed',error=message)
                job['finished_at']=time.time();self._save(job)
        except Exception as error:
            with self.lock:job.update(status='failed',error=str(error),finished_at=time.time());self._save(job)
        finally:
            if process and process.stdin:process.stdin.close()
            with self.lock:self.processes.pop(job['id'],None)

    def get(self,owner,job_id):
        with self.lock:
            job=self._get(owner,job_id);public={k:v for k,v in job.items() if k not in ('owner','pid','process_token','source')}
            public.update(snapshot_name=job['source']['snapshot_name'],rows=job['source']['rows'],roles=job['source']['roles'])
            path=self._folder(job)/'progress.json'
            if path.exists():public['progress']=read_json(path)
            return public

    def list(self,owner,snapshot_id):
        if not isinstance(snapshot_id,str) or not re.fullmatch('[a-f0-9]{64}',snapshot_id):raise ValueError('参考快照标识无效')
        self.snapshots.get(owner,snapshot_id)
        return self._list_jobs(owner,snapshot_id)

    def _list_jobs(self,owner,snapshot_id):
        model_busy=bool(self.busy())
        with self.lock:
            jobs=sorted((j for j in self.jobs.values() if j['owner']==owner and j['snapshot_id']==snapshot_id),key=lambda j:j['created_at'],reverse=True)[:20]
            active=next((j for j in self.jobs.values() if j['owner']==owner and j['status'] not in TERMINAL),None)
            return {'items':[self.get(owner,j['id']) for j in jobs],'active':self.active(),
                    'active_job':self.get(owner,active['id']) if active else None,'model_busy':model_busy}

    def cancel(self,owner,job_id):
        with self.lock:
            job=self._get(owner,job_id)
            if job['status'] in TERMINAL:return self.get(owner,job_id)
            job.update(status='cancelling',cancel_requested=True);self._save(job)
            process=self.processes.get(job_id)
            if process and process.poll() is None:process.terminate()
            elif job.get('process_token'):process_identity(job.get('pid'),job['process_token'],terminate=True)
            return self.get(owner,job_id)

    def close(self):
        self.closing=True
        for process in list(self.processes.values()):
            if process.stdin:process.stdin.close()
            if process.poll() is None:process.terminate()
        for thread in self.threads:thread.join(timeout=5)


def run_worker(root,job_id):
    import tracemalloc
    from .datasets import DatasetSnapshots
    from .fragment_index import FragmentIndex
    from .store import LocalFeatureStore
    if not re.fullmatch('[a-f0-9]{32}',job_id):raise ValueError('准备任务标识无效')
    folder=root/'storage/fragment-preparations'/job_id
    # No scientific work before the parent has persisted the exact process identity.
    if sys.stdin.buffer.readline()!=b'GO\n':return
    job=read_json(folder/'job.json')
    def on_eof():
        sys.stdin.buffer.read();os._exit(73)
    threading.Thread(target=on_eof,daemon=True).start()
    progress=lambda **values:write_json(folder/'progress.json',values)
    try:
        if job['id']!=job_id or job['owner']!='local' or job['source']['code']!=CODE_BINDING:raise ValueError('准备代码版本已变化，请重新发起明确的新准备')
        store=LocalFeatureStore(root/'storage/local');protocol=json.loads((root/'configs/features/historical_2662.json').read_text(encoding='utf-8'))
        snapshots=DatasetSnapshots(store,protocol);index=FragmentIndex(store,snapshots,root)
        # Recheck the captured source without creating another job manager.
        probe=object.__new__(FragmentPreparations);probe.snapshots=snapshots;probe.store=store
        if probe.capture('local',job['snapshot_id'])!=job['source']:raise ValueError('参考源在准备前已变化，请重新打开参考后准备')
        tracemalloc.start();counts={'references':0,'positions':0,'columns':0}
        original_label=fragment_rules.FrozenFragment412Rules.label_reference;original_register=store.register_labels
        def label(rule,record):
            result=original_label(rule,record);counts['references']+=1
            counts['positions']+=sum(len(hits) for hits in result['occurrences'].values())
            if counts['positions']>job['limits']['matched_positions'] or tracemalloc.get_traced_memory()[0]>job['limits']['python_heap_mib']*1048576:
                raise ValueError('参考准备超过位置或Python内存预算，请缩小参考范围')
            progress(stage='labeling',completed=counts['references'],total=job['source']['rows'])
            return result
        def register(**values):
            result=original_register(**values);counts['columns']+=1
            if tracemalloc.get_traced_memory()[0]>job['limits']['python_heap_mib']*1048576:raise ValueError('参考准备超过位置或Python内存预算，请缩小参考范围')
            progress(stage='indexing',completed=counts['columns'],total=412)
            return result
        fragment_rules.FrozenFragment412Rules.label_reference=label;store.register_labels=register
        progress(stage='checking',completed=0,total=job['source']['rows'])
        result=index.prepare('local',job['snapshot_id']);progress(stage='complete',completed=412,total=412,reused=result['reused'])
    except Exception as error:
        write_json(folder/'failure.json',{'error':str(error)[:1000]});raise


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--root',type=Path,required=True);parser.add_argument('--run',required=True);args=parser.parse_args()
    run_worker(args.root.resolve(),args.run)

if __name__=='__main__':main()
