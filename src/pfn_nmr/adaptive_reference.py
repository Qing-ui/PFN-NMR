"""Indexed raw-reference projection and owner-scoped adaptive Context cache."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

import numpy as np

from . import feature_recipes as encoder
from .features import canonical_hash
from .nmr_input import reference_observations
from .store import file_hash
from .workspace import ReferenceCatalog

IMPLEMENTATION_SHA=file_hash(Path(__file__))


def member_batch(store,owner,task_id,role,limit=0):
    """The existing prepared membership index, without opening its fixed X NPY."""
    spec,block,rows,selection=store._selected_records(owner,task_id,role,limit)
    return {'y':np.asarray([spec['targets'].index(r['class_id']) for r in rows],dtype=np.int32),
            'sample_ids':[r['sample_id'] for r in rows],'groups':[r['group_id'] for r in rows],
            'classes':spec['targets'],'row_numbers':np.asarray([r['row_number'] for r in rows],dtype=np.int64),
            'context_selection':selection if role=='context' else None,'source_schema_hash':block['schema_hash'],
            'role':role}


class ReferenceFeatureSource:
    def __init__(self,store,root,owner,case,task_id):
        self.store,self.root,self.owner,self.case=store,Path(root).resolve(),owner,case
        spec=store.task(owner,task_id)
        if spec['entity']!='molecule':raise ValueError('动态分箱当前需要分子级观测谱')
        from .corpus_tasks import external
        with store.connect() as db:self.corpus_binding=external(store._block(db,owner,spec['block_id']))
        if self.corpus_binding:
            store.require_ready(owner,spec['block_id'])
            self.binding={'owner':owner,'case':case,'task_id':task_id,'label_block_id':spec['block_id'],
                          'source_revision':self.corpus_binding['index_revision'],
                          'corpus':self.corpus_binding,'source_projection_sha256':IMPLEMENTATION_SHA}
            self.entry={'block_id':spec['block_id']}
            return
        self.registry=ReferenceCatalog(store,self.root);self.record_block=None
        scope = None
        if case.startswith('comparison.'):
            from .comparison_tasks import resolve
            scope = resolve(store, owner, case)
            if scope['task_id'] != task_id:raise ValueError('比较任务与动态特征状态不一致')
            case = scope['comparison']['source']['case']
        self.record_case = case
        if case.startswith('custom.'):
            with store.connect() as db:
                row=db.execute('SELECT entry_json FROM compiled_tasks WHERE owner=? AND compilation_id=?',(owner,case[7:])).fetchone()
                if row is None:raise PermissionError('动态特征参考任务不在当前授权范围')
                entry=json.loads(row[0]);descriptor={k:v for k,v in entry.items() if k!='compilation_id'}
                if canonical_hash({'owner':owner,**descriptor})!=case[7:]:raise ValueError('动态特征任务版本不符')
                snapshot=db.execute('SELECT manifest_json FROM dataset_snapshots WHERE owner=? AND snapshot_id=?',(owner,entry['snapshot_id'])).fetchone()
                if snapshot is None:raise PermissionError('动态特征参考快照不在当前授权范围')
                snapshot=json.loads(snapshot[0]);self.record_block=snapshot['block_id']
            source_revision=canonical_hash(snapshot)
        else:
            entry,source_revision=self.registry._entry(owner,case)
            if 'records.sqlite' not in entry['source_artifacts']:self.record_block=entry['block_id']
        source_targets = spec['projection']['domain'] if scope else spec['targets']
        if entry.get('target_kind','single_label')!='single_label' or entry['block_id']!=spec['block_id'] or not set(source_targets)<=set(entry['classes']):
            raise ValueError('动态分箱与所选任务或参考来源不匹配')
        if scope:
            from .comparison_tasks import binding
            if scope['comparison']['source'] != binding(case, entry):raise ValueError('比较任务源版本不匹配')
            source_revision = canonical_hash([source_revision, scope['comparison']])
        self.entry=entry
        self.binding={'owner':owner,'case':self.case,'task_id':task_id,'source_revision':source_revision,
                      'label_block_id':spec['block_id'],'source_projection_sha256':IMPLEMENTATION_SHA}
        if self.record_block:
            store.require_ready(owner,self.record_block)
            with store.connect() as db:
                store._block(db,owner,self.record_block)
                receipt=db.execute('SELECT * FROM reference_record_indexes WHERE block_id=?',(self.record_block,)).fetchone()
            if receipt is None:raise ValueError('动态分箱需要已准备的原始谱记录索引')
            self.binding['record_index']=dict(receipt)
        else:
            ready=self.registry.source_readiness(owner,case)
            if not ready['ready']:raise ValueError(ready['reason'])
            self.binding['source_artifacts']=entry['source_artifacts']

    def records(self,batch):
        if not batch['sample_ids']:return []
        if self.corpus_binding:
            from .coconut_store import CoconutCatalog
            catalog=CoconutCatalog(self.corpus_binding['catalog_root'])
            try:
                values=[]
                for identity,row in zip(batch['sample_ids'],batch['row_numbers'],strict=True):
                    observed=catalog.observations(int(row),'default')
                    values.extend(reference_observations([{'sample_id':identity,
                        **{k:observed[k] for k in ('carbon_rows','proton_rows')}}]))
                return values
            finally:catalog.close()
        ids=batch['sample_ids']
        records=self.store.reference_records(self.owner,self.record_block,ids) if self.record_block else self.registry.records(self.owner,self.record_case,ids)
        by_id={r['sample_id']:r for r in records}
        if len(records)!=len(ids) or set(by_id)!=set(ids) or any(by_id[s].get('role')!=batch['role'] for s in ids):
            raise ValueError('动态特征的原始谱身份或角色与成员索引不一致')
        projected=[]
        for start in range(0,len(ids),128):projected.extend(reference_observations([by_id[s] for s in ids[start:start+128]]))
        return projected

    def transform_batch(self,task_id,role,protocol):
        batch=member_batch(self.store,self.owner,task_id,role)
        if not batch['sample_ids']:raise ValueError('动态特征没有该角色的观测谱')
        identities,matrix=encoder.transform(self.records(batch),protocol)
        if identities!=batch['sample_ids']:raise ValueError('动态特征的行顺序不一致')
        return {**batch,'X':matrix,'schema_hash':canonical_hash(protocol),'base_protocol_hash':canonical_hash(protocol)}


class AdaptiveFeatureStates:
    def __init__(self,store):
        self.store=store
        with store.connect() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS adaptive_feature_states (
                owner TEXT NOT NULL, binding_hash TEXT NOT NULL, binding_json TEXT NOT NULL,
                protocol_json TEXT NOT NULL, matrix_path TEXT NOT NULL, matrix_sha256 TEXT NOT NULL,
                PRIMARY KEY(owner,binding_hash))''')

    def prepare(self,source,task_id,config,limit=0):
        config=encoder.configuration(config)
        batch=member_batch(self.store,source.owner,task_id,'context',limit)
        if len(batch['sample_ids'])<2:raise ValueError('动态特征至少需要2条已选Context')
        binding={'owner':source.owner,'source':source.binding,'configuration':config,
                 'context_ids':batch['sample_ids'],'context_groups':batch['groups'],'classes':batch['classes'],
                 'context_y':batch['y'].tolist(),'row_numbers':batch['row_numbers'].tolist(),
                 'dependencies':{'numpy':np.__version__},
                 'encoder_sha256':encoder.IMPLEMENTATION_SHA,'cache_sha256':IMPLEMENTATION_SHA}
        key=canonical_hash(binding)
        with self.store.connect() as db:cached=db.execute('SELECT * FROM adaptive_feature_states WHERE owner=? AND binding_hash=?',(source.owner,key)).fetchone()
        if cached:
            if json.loads(cached['binding_json'])!=binding:raise ValueError('动态特征缓存来源不符')
            protocol=encoder.validate_state(json.loads(cached['protocol_json']))
            if protocol['configuration']!=config or protocol['context_ids_sha256']!=canonical_hash(batch['sample_ids']):
                raise ValueError('动态特征状态与选定Context或配置不一致')
            path=self.store.resolve_artifact(cached['matrix_path'])
            if file_hash(path)!=cached['matrix_sha256']:raise ValueError('动态Context特征缓存摘要不符')
            matrix=np.load(path,allow_pickle=False)
            reused=True
        else:
            # Only this observed Context projection enters fit. Neither labels,
            # structures nor heldout/Query records are passed to the encoder.
            records=source.records(batch);protocol=encoder.fit(records,config)
            identities,matrix=encoder.transform(records,protocol)
            if identities!=batch['sample_ids']:raise ValueError('动态Context特征行未对齐')
            directory=self.store.root/'adaptive_features'/canonical_hash(source.owner);directory.mkdir(parents=True,exist_ok=True)
            path=directory/(key+'.npy');fd,temporary=tempfile.mkstemp(dir=directory,suffix='.partial')
            try:
                with os.fdopen(fd,'wb') as stream:np.save(stream,matrix,allow_pickle=False);stream.flush();os.fsync(stream.fileno())
                matrix_sha=file_hash(Path(temporary));os.replace(temporary,path)
                with self.store.connect() as db:
                    db.execute('INSERT OR IGNORE INTO adaptive_feature_states VALUES (?,?,?,?,?,?)',
                        (source.owner,key,json.dumps(binding,ensure_ascii=False),json.dumps(protocol,ensure_ascii=False),path.relative_to(self.store.root).as_posix(),matrix_sha))
            finally:Path(temporary).unlink(missing_ok=True)
            reused=False
        if matrix.dtype!=np.float32 or matrix.shape!=(len(batch['sample_ids']),protocol['features']) or not np.isfinite(matrix).all():
            raise ValueError('动态Context特征缓存形状或数值不符')
        protocol_hash=canonical_hash(protocol)
        return {**batch,'X':matrix,'schema_hash':protocol_hash,'base_protocol_hash':protocol_hash},protocol,{'artifact_id':key,'reused':reused,'context_rows':len(matrix),'columns':matrix.shape[1]}
