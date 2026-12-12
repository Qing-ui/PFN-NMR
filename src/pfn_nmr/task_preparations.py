"""Trusted cancellable preparation of ordinary/mixed structural tasks.

The existing scientific compiler is delegated unchanged. Cache preview reads
only metadata; progress wrappers count actual work in the child process.
"""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
from rdkit import rdBase
from .features import canonical_hash
from .store import file_hash
from .fragment_preparations import FragmentPreparations,read_json,write_json
from .compiler import COMPILER_IMPLEMENTATION_SHA
from .chemistry import MATCHER_IMPLEMENTATION_SHA,rule_identity
from .structural_index import IMPLEMENTATION_SHA as INDEX_SHA
from . import corpus_custom
from .corpus_access import CorpusAccess

CODE_BINDING={name:file_hash(Path(__file__).with_name(name)) for name in ['task_preparations.py','fragment_preparations.py',
    'compiler.py','structural_index.py','reference_structures.py','scaffold_keys.py','chemistry.py','scaffolds.py','fragment_index.py','fragment_rules.py','store.py','datasets.py','features.py',
    'corpus_rule_support.py','corpus_murcko.py']}

class TaskPreparations(FragmentPreparations):
    storage_name='task-preparations'
    request_table='task_preparation_requests'
    worker_module='pfn_nmr.task_preparations'

    def __init__(self,root,store,snapshots,compiler,busy,publish):
        self.compiler=compiler
        super().__init__(root,store,snapshots,compiler.structural_index,busy,publish)

    def normalize_request(self,body):
        allowed={'snapshot_id','title','target_revisions','prepared_fragments','request_key'}
        if not isinstance(body,dict) or set(body)-allowed or not {'snapshot_id','title','request_key'}<=set(body):raise ValueError('任务准备只接受明确参考、名称和结构目标')
        if not isinstance(body['snapshot_id'],str) or not re.fullmatch('[a-f0-9]{64}',body['snapshot_id']):raise ValueError('参考快照标识无效')
        if not isinstance(body['title'],str) or not 1<=len(body['title'].strip())<=100:raise ValueError('任务名称需为1至100字')
        refs=body.get('target_revisions',[]);frozen=body.get('prepared_fragments')
        if not isinstance(refs,list) or any(not isinstance(r,str) or not re.fullmatch('[a-f0-9]{64}',r) for r in refs) or len(set(refs))!=len(refs):raise ValueError('请选择不同的普通结构规则版本')
        count=0
        if frozen is not None:
            if not isinstance(frozen,dict) or set(frozen)!={'compilation_id','targets'} or not isinstance(frozen['compilation_id'],str) or not re.fullmatch('[a-f0-9]{64}',frozen['compilation_id']):raise ValueError('原412引用需要明确的索引版本与目标')
            targets=frozen['targets']
            if not isinstance(targets,list) or any(not isinstance(t,str) or not re.fullmatch('F[0-9]{3}',t) for t in targets) or len(set(targets))!=len(targets) or not targets:raise ValueError('请选择互不重复的原412片段')
            count=len(targets)
        if not 1<=len(refs)+count<=16:raise ValueError('当前一次开放任务可选择1至16个不同结构目标，按目标串行执行')
        return {'snapshot_id':body['snapshot_id'],'title':body['title'],'target_revisions':list(refs),**({'prepared_fragments':frozen} if frozen is not None else {})}

    def corpus_request(self,owner,configuration):
        try:
            catalog = CorpusAccess(self.root).catalog()
            snapshot = corpus_custom.snapshot(catalog)
        except (OSError,ValueError):
            return None
        if not snapshot or configuration['snapshot_id']!=snapshot['snapshot_id']:
            return None
        definitions=[self.compiler.library.get(owner,r) for r in configuration['target_revisions']]
        if any(d['matching']=='ring_safe_induced_fragment_v1' for d in definitions):
            raise ValueError('原412片段必须引用系统片段索引')
        if len({canonical_hash(rule_identity(d)) for d in definitions})!=len(definitions):
            raise ValueError('所选目标含相同匹配规则的多个版本，请保留一个')
        frozen=configuration.get('prepared_fragments')
        if frozen:
            from . import corpus_fragments
            if frozen['compilation_id']!=snapshot['snapshot_id']:
                raise ValueError('原412归属与系统参考不一致')
            catalog_definitions=corpus_fragments.entry(self,catalog)[1]['binary_tasks']
            if not set(frozen['targets'])<=set(catalog_definitions):
                raise ValueError('所选目标不在原412词表中')
            frozen=[catalog_definitions[t]['definition'] for t in frozen['targets']]
        return catalog,snapshot,definitions,frozen or []

    def capture_request(self,owner,configuration):
        corpus = self.corpus_request(owner,configuration)
        if corpus:
            catalog,snapshot,definitions,frozen=corpus
            return {'corpus':True,'snapshot_id':snapshot['snapshot_id'],'snapshot_name':snapshot['name'],
                    'rows':snapshot['report']['valid_rows'],'roles':snapshot['report']['counts'],
                    'definitions':[{**{k:d[k] for k in ('id','owner','revision','alias','matching')},
                                    'definition_sha256':canonical_hash(d)} for d in [*definitions,*frozen]],
                    'rules':{d['revision']:str(corpus_custom.rule_root(catalog,d)) for d in definitions},
                    'frozen_items':[d['id'] for d in frozen],
                    'configuration_hash':canonical_hash(configuration),'code':CODE_BINDING,
                    'corpus_code':file_hash(Path(corpus_custom.__file__))}
        snapshot,source=self.index.source(owner,configuration['snapshot_id'])
        definitions=[self.compiler.library.get(owner,r) for r in configuration['target_revisions']]
        if any(d['matching']=='ring_safe_induced_fragment_v1' for d in definitions):raise ValueError('原412目标必须引用当前参考已准备的片段索引')
        if len({canonical_hash(rule_identity(d)) for d in definitions})!=len(definitions):raise ValueError('所选目标含相同匹配规则的多个版本，请保留一个')
        bindings={d['revision']:{**source,'target_revision':d['revision'],'matcher':MATCHER_IMPLEMENTATION_SHA,'implementation':INDEX_SHA,'rdkit':rdBase.rdkitVersion} for d in definitions}
        frozen=self.index.fragments(owner,configuration['snapshot_id'],configuration['prepared_fragments']) if configuration.get('prepared_fragments') else {}
        definitions.extend(item['definition'] for item in frozen.values())
        with self.store.connect() as db:rows=self.store._block(db,owner,source['source_block_id'])['rows']
        return {'snapshot_id':configuration['snapshot_id'],'snapshot_name':snapshot['name'],'rows':rows,'roles':snapshot['report']['counts'],
            'binding':source,'bindings':bindings,'frozen_items':{key:canonical_hash(item) for key,item in frozen.items()},
            'definitions':[{**{k:d[k] for k in ['id','owner','revision','alias','matching']},'definition_sha256':canonical_hash(d)} for d in definitions],
            'configuration_hash':canonical_hash(configuration),'code':CODE_BINDING}

    def cached(self,owner,source):
        ready={};missing=[]
        definitions={d['revision']:d['definition_sha256'] for d in source['definitions']}
        for revision,binding in source['bindings'].items():
            item=self.index.cached(owner,binding,definitions[revision])
            if item is None:missing.append(revision)
            else:ready[revision]=item
        return ready,missing

    def preview(self,owner,body):
        config=self.normalize_request({**body,'request_key':'preview'})
        source=self.capture_request(owner,config)
        if source.get('corpus'):
            missing=[r for r,folder in source['rules'].items() if not corpus_custom.cached_rule(Path(folder))]
            ready={r:True for r in source['rules'] if r not in missing}
        else:
            ready,missing=self.cached(owner,source)
        return {'snapshot_id':config['snapshot_id'],'configuration_hash':canonical_hash(config),'source_hash':canonical_hash(source),
            'can_reuse_all':not missing,'reused_targets':len(ready)+len(source['frozen_items']),'missing_targets':missing,
            'target_total':len(source['definitions']),'models_run':0,'runtime_structure_matching':False,
            'can_compose_cached':bool(source.get('corpus') and not missing)}

    def _published(self,job):
        configuration=job['configuration'];source=job['source'];owner=job['owner']
        if source['code']!=CODE_BINDING:raise ValueError('准备代码版本已变化，请重新发起明确的新准备')
        if self.capture_request(owner,configuration)!=source:raise ValueError('参考源在准备前已变化，请重新打开参考后准备')
        marker=self._folder(job)/'result.json';entry=None
        with self.store.connect() as db:
            if marker.exists():
                result=read_json(marker)
                if result.get('request_hash')!=job['request_hash'] or result.get('source_hash')!=canonical_hash(source) or not re.fullmatch('[a-f0-9]{64}',str(result.get('compilation_id'))):raise ValueError('任务准备结果与请求来源不一致')
                table='corpus_compiled_tasks' if source.get('corpus') else 'compiled_tasks'
                row=db.execute(f'SELECT entry_json FROM {table} WHERE owner=? AND compilation_id=?',(owner,result['compilation_id'])).fetchone()
            elif source.get('corpus'):
                corpus_custom.ensure_table(db)
                row=db.execute('''SELECT c.entry_json FROM corpus_compilation_receipts r
                    JOIN corpus_compiled_tasks c ON c.compilation_id=r.compilation_id AND c.owner=r.owner
                    WHERE r.owner=? AND r.request_id=? AND r.source_hash=?''',
                    (owner,job['id'],canonical_hash(source))).fetchone()
            else:
                # Recover a commit completed just before a process interruption.
                request_hash=canonical_hash({'owner':owner,'snapshot_id':configuration['snapshot_id'],'block_id':source['binding']['source_block_id'],
                    'label_field':None,'target_revisions':configuration['target_revisions'],'compiler':COMPILER_IMPLEMENTATION_SHA,
                    'prepared_fragments':configuration.get('prepared_fragments'),'structural_index':INDEX_SHA,'matcher':MATCHER_IMPLEMENTATION_SHA,
                    'annotation_targets':None,'annotation_catalog_hash':None})
                row=db.execute('''SELECT c.entry_json FROM compilation_requests r JOIN compiled_tasks c ON c.compilation_id=r.compilation_id AND c.owner=r.owner
                    WHERE r.owner=? AND r.request_hash=?''',(owner,request_hash)).fetchone()
                if row:
                    entry=json.loads(row[0]);wanted={k:v for k,v in entry.items() if k!='compilation_id'};wanted['title']=configuration['title']
                    key=canonical_hash({'owner':owner,**wanted})
                    row=db.execute('SELECT entry_json FROM compiled_tasks WHERE owner=? AND compilation_id=?',(owner,key)).fetchone()
            if not row:return None
            entry=json.loads(row[0])
        if source.get('corpus'):
            expected=[*configuration['target_revisions'],*source['frozen_items']]
            content={k:v for k,v in entry.items() if k!='compilation_id'}
            if (entry.get('asset_kind')!=corpus_custom.SYSTEM or entry['classes']!=expected or entry['title']!=configuration['title']
                    or entry['compilation_id']!=canonical_hash({'owner':owner,**content})):
                raise ValueError('总库结构任务与已保存定义不一致')
            for items in entry['fragment_variants'].values():
                for item in items.values():
                    self.store.require_ready(owner,item['block_id'])
            return entry
        self.index.validate_entry(owner,entry)
        classes=[*configuration['target_revisions'],*source['frozen_items']]
        if entry['classes']!=classes or entry['title']!=configuration['title'] or entry.get('compiler_sha256')!=COMPILER_IMPLEMENTATION_SHA or entry.get('matcher_sha256')!=MATCHER_IMPLEMENTATION_SHA or entry.get('structural_preparation',{}).get('implementation_sha256')!=INDEX_SHA:raise ValueError('准备任务与所选结构规则不一致')
        ready,missing=self.cached(owner,source)
        if missing:raise ValueError('任务仍缺少已保存的结构索引')
        for target,item in entry['binary_tasks'].items():
            self.store.require_ready(owner,item['block_id'])
            if target in ready:
                if item!=ready[target]:raise ValueError('准备任务与所选结构规则不一致')
            elif canonical_hash(item)!=source['frozen_items'].get(target):raise ValueError('片段位置来源与任务不一致')
        return entry

    def completion(self,entry):
        if entry.get('asset_kind')==corpus_custom.SYSTEM:
            modalities={variant:{'context_ready':all(item['preflight']['context_ready'] for item in items.values()),
                                 'prediction_only':corpus_custom.prediction_only(entry,entry['classes'],variant),
                                 'support':[{'id':key,'positive':item['preflight']['rows']['context']['present'],
                                             'negative':item['preflight']['rows']['context']['absent'],
                                             'unknown':item.get('unknown_rows',{}).get('context',0)}
                                            for key,item in items.items()]}
                        for variant,items in entry['fragment_variants'].items()}
            return {'context_ready':entry['preflight']['context_ready'],'targets':entry['classes'],
                    'prediction_only':modalities['full']['prediction_only'],
                    'support':modalities['full']['support'],'modalities':modalities}
        return {'context_ready':entry['preflight']['context_ready'],'targets':entry['classes'],
            'support':[{'id':target,'positive':entry['preflight']['label_support']['context'][target]['positive'],
                'negative':entry['preflight']['label_support']['context'][target]['negative'],
                'unknown':entry['preflight']['label_support']['context'][target]['unknown']} for target in entry['classes']]}

    def list(self,owner,snapshot_id):
        try:
            catalog=CorpusAccess(self.root).catalog()
            corpus=corpus_custom.snapshot(catalog)
        except (OSError,ValueError):
            corpus=None
        if not corpus or snapshot_id!=corpus['snapshot_id']:
            return super().list(owner,snapshot_id)
        return self._list_jobs(owner,snapshot_id)

    def get(self,owner,job_id):
        value=super().get(owner,job_id)
        with self.lock:
            value['target_summaries']=[{**{k:d[k] for k in ['id','revision','alias','matching','owner']},
                'class_id':d['id'] if d['matching']=='ring_safe_induced_fragment_v1' else d['revision']} for d in self._get(owner,job_id)['source']['definitions']]
        return value


def run_worker(root,job_id):
    import tracemalloc
    from .store import LocalFeatureStore
    from .datasets import DatasetSnapshots
    from .chemistry import TargetLibrary
    from .compiler import TaskCompiler
    from . import structural_index,scaffolds,scaffold_keys
    if not re.fullmatch('[a-f0-9]{32}',job_id):raise ValueError('准备任务标识无效')
    folder=root/'storage/task-preparations'/job_id
    if sys.stdin.buffer.readline()!=b'GO\n':return
    job=read_json(folder/'job.json')
    def on_eof():sys.stdin.buffer.read();os._exit(73)
    threading.Thread(target=on_eof,daemon=True).start()
    try:
        if job['owner']!='local' or job['id']!=job_id or job['source']['code']!=CODE_BINDING:raise ValueError('准备代码版本已变化，请重新发起明确的新准备')
        store=LocalFeatureStore(root/'storage/local');protocol=json.loads((root/'configs/features/historical_2662.json').read_text(encoding='utf-8'))
        snapshots=DatasetSnapshots(store,protocol);compiler=TaskCompiler(store,snapshots,TargetLibrary(store))
        probe=object.__new__(TaskPreparations);probe.root=root;probe.store=store;probe.snapshots=snapshots;probe.compiler=compiler;probe.index=compiler.structural_index
        if probe.capture_request('local',job['configuration'])!=job['source']:raise ValueError('参考源在准备前已变化，请重新打开参考后准备')
        if job['source'].get('corpus'):
            configuration=job['configuration']
            catalog,snapshot,definitions,frozen=probe.corpus_request('local',configuration)
            def corpus_progress(stage,**value):
                write_json(folder/'progress.json',{'stage':stage,**value})
            entry=corpus_custom.compile_rules(store,catalog,snapshot['snapshot_id'],definitions,configuration['title'],corpus_progress,
                                             [d['id'] for d in frozen],publication=(job['id'],canonical_hash(job['source'])))
            write_json(folder/'result.json',{'compilation_id':entry['compilation_id'],'request_hash':job['request_hash'],
                                            'source_hash':canonical_hash(job['source'])})
            return
        cached,missing=probe.cached('local',job['source']);counts={};positions=0;last_write=0;last_phase=None
        def progress(stage,**values):
            nonlocal last_write,last_phase
            now=time.monotonic();phase=(stage,values.get('target_id'))
            if phase!=last_phase or now-last_write>.1 or values.get('completed')==values.get('total'):
                write_json(folder/'progress.json',{'stage':stage,**values});last_write=now;last_phase=phase
        definitions={d['revision']:d for d in job['source']['definitions']}
        complete_definitions=[compiler.library.get('local',d['revision']) for d in job['source']['definitions']]
        contracts={canonical_hash(d['scaffold']):d['revision'] for d in complete_definitions if d['matching']=='exact_scaffold'}
        original_match=structural_index.matches;original_evidence=scaffolds.evidence;original_register=store.register_labels
        prepare_keys=scaffold_keys.prepare
        tracemalloc.start()
        def completed(revision,result):
            nonlocal positions
            counts[revision]=counts.get(revision,0)+1;positions+=len(result['matches'])
            if positions>job['limits']['matched_positions'] or tracemalloc.get_traced_memory()[0]>job['limits']['python_heap_mib']*1048576:raise ValueError('参考准备超过位置或Python内存预算，请缩小参考范围')
            progress('matching',target_id=definitions[revision]['id'],target_revision=revision,completed=counts[revision],total=job['source']['rows'],reused_targets=len(cached)+len(job['source']['frozen_items']),target_total=len(definitions))
            return result
        def match(molecule,definition):return completed(definition['revision'],original_match(molecule,definition))
        def evidence(extracted,contract):return completed(contracts[canonical_hash(contract)],original_evidence(extracted,contract))
        def build_keys(store,owner,source,records,deadline):
            def key_progress(done,total):
                if tracemalloc.get_traced_memory()[0]>job['limits']['python_heap_mib']*1048576:
                    raise ValueError('参考准备超过Python内存预算，请缩小参考范围')
                progress('scaffold_keys',completed=done,total=total)
            return prepare_keys(store,owner,source,records,deadline,progress=key_progress)
        def register(**values):
            result=original_register(**values);progress('indexing',target_id=definitions[values['provenance']['target_revision']]['id'],completed=job['source']['rows'],total=job['source']['rows']);return result
        structural_index.matches=match;scaffolds.evidence=evidence;store.register_labels=register
        scaffold_keys.prepare=build_keys
        progress('checking',completed=0,total=len(definitions),reused_targets=len(cached)+len(job['source']['frozen_items']))
        config=job['configuration'];entry=compiler.compile('local',config['snapshot_id'],target_revisions=config['target_revisions'],prepared_fragments=config.get('prepared_fragments'),title=config['title'])
        write_json(folder/'result.json',{'compilation_id':entry['compilation_id'],'request_hash':job['request_hash'],'source_hash':canonical_hash(job['source'])})
        progress('complete',completed=len(definitions),total=len(definitions),reused=not missing)
    except Exception as error:write_json(folder/'failure.json',{'error':str(error)[:1000]});raise

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--root',type=Path,required=True);parser.add_argument('--run',required=True);args=parser.parse_args();run_worker(args.root.resolve(),args.run)
