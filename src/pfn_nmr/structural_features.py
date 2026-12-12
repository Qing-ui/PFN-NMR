"""Indexed, observable-only features for independent structural targets."""
from __future__ import annotations
import json
from collections import OrderedDict
from pathlib import Path
import numpy as np
from .features import canonical_hash
from .nmr_input import reference_observations
from .store import file_hash
from .adaptive_reference import member_batch
from . import feature_recipes

IMPLEMENTATION_SHA=file_hash(Path(__file__))
MODE='independent_binary_manual_v1'
QUANTILE_MODE='independent_binary_quantile_v1'


def result_mode(recipe):
    return MODE if recipe['kind']==feature_recipes.manual.KIND else QUANTILE_MODE


class StructuralRecordPool:
    """One bounded per-Job observation cache; never scans source records or X."""
    def __init__(self,store,owner,case,*,compilation_id=None):
        fixed=case=='fragment412'
        if not fixed:
            if not isinstance(case,str) or not case.startswith('custom.'):raise ValueError('结构特征需要已构建的独立结构任务')
            compilation_id=case[7:]
        self.store,self.owner,self.case=store,owner,case;self.cache=OrderedDict()
        with store.connect() as db:
            row=db.execute('SELECT entry_json FROM compiled_tasks WHERE owner=? AND compilation_id=?',(owner,compilation_id)).fetchone()
            if row is None:raise PermissionError('结构特征任务不在当前授权范围')
            entry=json.loads(row[0]);descriptor={k:v for k,v in entry.items() if k!='compilation_id'}
            if (canonical_hash({'owner':owner,**descriptor})!=compilation_id or entry.get('target_kind')!='multilabel' or
                fixed and entry.get('asset_kind')!='frozen_fragment412'):raise ValueError('结构特征任务版本或类型不符')
            row=db.execute('SELECT manifest_json FROM dataset_snapshots WHERE owner=? AND snapshot_id=?',(owner,entry['snapshot_id'])).fetchone()
            if row is None:raise PermissionError('结构特征参考快照不在当前授权范围')
            snapshot=json.loads(row[0]);self.block_id=snapshot['block_id']
            self.block=store._block(db,owner,self.block_id)
            receipt=db.execute('SELECT * FROM reference_record_indexes WHERE block_id=?',(self.block_id,)).fetchone()
        if receipt is None:raise ValueError('结构分箱需要已准备的原始谱记录索引')
        if entry.get('source_block_id')!=self.block_id:raise ValueError('结构特征与原始快照来源不一致')
        store.require_ready(owner,self.block_id);self.entry=entry
        self.binding={'owner':owner,'case':case,'snapshot_id':entry['snapshot_id'],'snapshot_sha256':canonical_hash(snapshot),
            'source_block_id':self.block_id,'record_index':dict(receipt),'projection_sha256':IMPLEMENTATION_SHA}
        if fixed:self.binding['compilation_id']=compilation_id

    def observations(self,batch):
        ids=batch['sample_ids'];role=batch['role']
        if role not in ('context','calibration','evaluation') or not ids or len(set(ids))!=len(ids):raise ValueError('结构特征观测行或角色无效')
        missing=[s for s in ids if (role,s) not in self.cache]
        if missing:
            raw=self.store.reference_records(self.owner,self.block_id,missing);by_id={r['sample_id']:r for r in raw}
            if len(raw)!=len(missing) or set(by_id)!=set(missing) or any(by_id[s].get('role')!=role for s in missing):raise ValueError('结构特征原始谱身份或角色与索引不符')
            # Project in bounded chunks before any encoder sees a record.
            projected=[]
            for start in range(0,len(missing),128):projected.extend(reference_observations([by_id[s] for s in missing[start:start+128]]))
            for value in projected:self.cache[(role,value['sample_id'])]=value
        result=[self.cache[(role,s)] for s in ids]
        for s in ids:self.cache.move_to_end((role,s))
        while len(self.cache)>4096:self.cache.popitem(last=False)
        return result

    def role_batch(self,role):
        if role not in ('context','calibration','evaluation'):raise ValueError('结构特征角色无效')
        with self.store.connect() as db:
            self.store._block(db,self.owner,self.block_id)
            rows=db.execute('SELECT sample_id,group_id FROM members WHERE block_id=? AND role=? ORDER BY row_number LIMIT 4097',(self.block_id,role)).fetchall()
        if not 1<=len(rows)<=4096:raise ValueError('结构特征预测角色需要1至4096份观测谱')
        return {'sample_ids':[r['sample_id'] for r in rows],'groups':[r['group_id'] for r in rows],'role':role}


class StructuralFeatureSource:
    def __init__(self,pool,revision):
        self.pool,self.store,self.owner=pool,pool.store,pool.owner
        if revision not in pool.entry['binary_tasks']:raise ValueError('结构目标不在已构建的任务范围')
        item=pool.entry['binary_tasks'][revision];self.task_id=item['task_id']
        spec=self.store.task(self.owner,self.task_id)
        if spec['block_id']!=item['block_id'] or spec['targets']!=['absent','present'] or spec['entity']!='molecule':raise ValueError('结构特征二分类任务与目标不符')
        self.store.require_ready(self.owner,item['block_id'])
        with self.store.connect() as db:derived=self.store._block(db,self.owner,item['block_id'])
        if any(derived[k]!=pool.block[k] for k in ('matrix_path','matrix_sha256','rows','columns','schema_hash','entity')):raise ValueError('结构标签块未复用原始谱对应的特征行')
        self.binding={**pool.binding,'task_id':self.task_id,'target_revision':revision,'label_block_id':item['block_id']}

    def records(self,batch):return self.pool.observations(batch)

    def transform_batch(self,task_id,role,protocol):
        if task_id!=self.task_id:raise ValueError('结构特征状态与二分类任务不符')
        batch=member_batch(self.store,self.owner,task_id,role)
        ids,matrix=feature_recipes.transform(self.records(batch),protocol)
        if ids!=batch['sample_ids']:raise ValueError('结构特征行顺序不符')
        return {**batch,'X':matrix,'schema_hash':canonical_hash(protocol),'base_protocol_hash':canonical_hash(protocol)}


def validate_result(fitted,job,result,plan):
    """Read historical execution facts without substituting current encoder SHA."""
    recipe=job['feature_recipe'];mode=result_mode(recipe)
    if (not isinstance(fitted,dict) or not isinstance(plan,dict) or not isinstance(fitted.get('per_target'),dict) or fitted.get('mode')!=mode or fitted.get('configuration')!=recipe or
        fitted.get('query_refit') is not False or canonical_hash(plan)!=job['task_id'] or
        plan.get('feature_recipe')!=job['feature_recipe'] or plan.get('reference_case')!=job['case'] or
        list(fitted.get('per_target',{}))!=job['targets']):raise ValueError('独立结构分箱结果与原运行配置不一致')
    states=result.get('binary_feature_states',[])
    if not isinstance(states,list) or len(states)!=len(job['targets']) or not all(isinstance(s,dict) for s in states) or result.get('feature_state')!=states[0]:raise ValueError('独立结构特征状态与目标顺序不符')
    shared=None
    for i,revision in enumerate(job['targets']):
        item=fitted['per_target'][revision]
        if not isinstance(item,dict):raise ValueError('结构目标特征记录无效')
        protocol=feature_recipes.implementation(recipe).validate_state(item.get('protocol'),current=False)
        digest=canonical_hash(protocol);source=item.get('source',{})
        if (protocol['configuration']!=job['feature_recipe'] or item.get('protocol_sha256')!=digest or states[i].get('schema_hash')!=digest or
            source.get('case')!=job['case'] or source.get('task_id')!=plan['binary_tasks'][revision]['task_id'] or source.get('target_revision')!=revision or
            source.get('snapshot_id')!=plan['snapshot_id'] or source.get('source_block_id')!=plan['source_block_id'] or
            source.get('compilation_id')!=plan.get('reference_compilation_id')):raise ValueError('结构目标的分箱边界、Context状态或来源不符')
        expected=sum(plan['binary_tasks'][revision]['preflight']['rows']['context'][label] for label in ('absent','present'))
        if plan.get('context_per_class'):
            expected=sum(min(plan['context_per_class'],plan['binary_tasks'][revision]['preflight']['rows']['context'][label]) for label in ('absent','present'))
        cache=item.get('context_cache',{})
        if (not isinstance(cache,dict) or cache.get('context_rows')!=expected or cache.get('columns')!=protocol['features'] or
            states[i].get('context_ids_hash')!=protocol.get('context_ids_sha256') or states[i].get('raw_columns')!=protocol['features']):raise ValueError('结构目标的Context身份、行数或列数不符')
        if mode==MODE:
            layout=canonical_hash({k:protocol[k] for k in ('grids','feature_names','blocks','policy','summary_block')})
            if shared is not None and layout!=shared:raise ValueError('独立结构目标未共用所选网格与列顺序')
            shared=layout
    if mode==QUANTILE_MODE:
        encoding=fitted.get('prediction_encoding',{})
        digests=[item['protocol_sha256'] for item in fitted['per_target'].values()]
        passes=1+sum(a!=b for a,b in zip(digests,digests[1:]))
        expected={'role':'query' if result.get('mode')=='raw_nmr_query' else 'evaluation',
            'rows':result.get('rows'),'encoded_once':passes==1,'passes':passes}
        if encoding!=expected:raise ValueError('结构目标的预测编码记录与分箱状态不符')
    return fitted
