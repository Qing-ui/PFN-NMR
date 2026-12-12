"""Owned precomputed feature references; labels remain in existing task indexes."""
from __future__ import annotations
from collections import OrderedDict
import hashlib
import json
from pathlib import Path
import threading
import time
import uuid
import numpy as np
from . import matrix_exchange as exchange
from .features import canonical_hash
from .source_archives import atomic,filename

IMPLEMENTATION_SHA=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def stamp(path):
    v=path.stat()
    return [v.st_dev,v.st_ino,v.st_size,v.st_mtime_ns,v.st_ctime_ns]


def source_binding(store,owner,entry):
    block_id=entry.get('source_block_id') if entry.get('target_kind')=='multilabel' else entry.get('block_id')
    if not block_id and entry.get('target_kind')=='multilabel' and entry.get('snapshot_id'):
        with store.connect() as db:
            row=db.execute('SELECT manifest_json FROM dataset_snapshots WHERE owner=? AND snapshot_id=?',(owner,entry['snapshot_id'])).fetchone()
        if row:block_id=json.loads(row[0])['block_id']
    if not block_id:raise ValueError('该任务尚未提供可绑定的参考成员索引')
    store.require_ready(owner,block_id)
    with store.connect() as db:block=store._block(db,owner,block_id)
    return {k:block[k] for k in ('block_id','snapshot','entity','matrix_sha256')}|{'membership_sha256':json.loads(block['manifest_json'])['index_hash']}


class MatrixFeatures:
    def __init__(self,store):
        self.store=store;self.lock=threading.RLock();self.pending=OrderedDict()
        with store.connect() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS matrix_feature_sets (
                feature_id TEXT PRIMARY KEY,owner TEXT NOT NULL,source_block_id TEXT NOT NULL,
                descriptor_json TEXT NOT NULL,file_stat_json TEXT NOT NULL,created_at REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS matrix_features_listing ON matrix_feature_sets(owner,source_block_id,created_at DESC);
                CREATE TABLE IF NOT EXISTS matrix_feature_preparations (
                owner TEXT NOT NULL,binding_hash TEXT NOT NULL,state_json TEXT NOT NULL,state_hash TEXT NOT NULL,
                PRIMARY KEY(owner,binding_hash));
                CREATE TABLE IF NOT EXISTS matrix_feature_blobs (
                owner TEXT NOT NULL,kind TEXT NOT NULL,sha256 TEXT NOT NULL,size_bytes INTEGER NOT NULL,
                PRIMARY KEY(owner,kind,sha256));''')

    def _path(self,owner,digest,suffix):
        folder=self.store.root/'matrix-features'/canonical_hash(owner)
        path=folder/(digest+suffix)
        if folder.is_symlink() or path.is_symlink() or not path.resolve().is_relative_to(self.store.root.resolve()) or not path.resolve().is_relative_to(folder):
            raise ValueError('特征工件路径超出授权目录')
        return path

    def stage(self,owner,data,name):
        filename(name);parsed=exchange.unpack(data)
        size=len(data)+parsed['matrix'].nbytes
        with self.lock:
            now=time.monotonic()
            for key,value in list(self.pending.items()):
                if now-value['access']>900:del self.pending[key]
            while self.pending and (len(self.pending)>=3 or sum(v['size'] for v in self.pending.values())+size>192*1024*1024):
                self.pending.popitem(last=False)
            if size>192*1024*1024:raise ValueError('特征预览超过本机内存预算')
            key=uuid.uuid4().hex
            self.pending[key]={'owner':owner,'access':now,'size':size,'name':name,**parsed}
        return {'upload_id':key,**self.upload_summary(parsed,name)}

    @staticmethod
    def upload_summary(value,name):
        m=value['manifest'];p=exchange.protocol(m['schema'],m['transform'])
        return {'source_name':name,'kind':m['kind'],'entity':m['schema']['entity'],'rows':len(m['row_ids']),
                'columns':len(m['schema']['columns']),'schema_sha256':canonical_hash(m['schema']),
                'state_sha256':canonical_hash(m['transform']),'protocol_sha256':canonical_hash(p),
                'fit_policy':m['transform']['fit_policy'],'row_preview':m['row_ids'][:8],
                'column_preview':m['schema']['columns'][:8],
                'values_preview':value['matrix'][:8,:8].tolist(),'bundle_sha256':value['bundle_sha256']}

    def staged(self,owner,key):
        if not isinstance(key,str):raise ValueError('特征上传标识无效')
        with self.lock:
            value=self.pending.get(key)
            if value is None or time.monotonic()-value['access']>900:raise ValueError('特征上传已过期，请重新选择文件')
            if value['owner']!=owner:raise PermissionError('特征不在当前授权范围')
            value['access']=time.monotonic()
            return value

    def release(self,owner,key):
        if not isinstance(key,str):raise ValueError('特征上传标识无效')
        with self.lock:
            value=self.pending.get(key)
            if value and value['owner']!=owner:raise PermissionError('特征不在当前授权范围')
            self.pending.pop(key,None)
        return {'released':True}

    def import_reference(self,owner,entry,key,name):
        exchange.text(name,100);value=self.staged(owner,key);m=value['manifest']
        if m['kind']!='reference':raise ValueError('请选择参考特征包，未知输入不能登记为参考')
        source=source_binding(self.store,owner,entry)
        if source['entity']!=m['schema']['entity']:raise ValueError('特征实体与参考任务不一致')
        members={}
        with self.store.connect() as db:
            for start in range(0,len(m['row_ids']),200):
                selected=m['row_ids'][start:start+200];marks=','.join('?' for _ in selected)
                for row in db.execute('SELECT sample_id,role,group_id,row_number FROM members WHERE block_id=? AND sample_id IN ('+marks+')',(source['block_id'],*selected)):
                    members[row['sample_id']]=dict(row)
        missing=[key for key in m['row_ids'] if key not in members]
        if missing:raise ValueError('参考特征含当前参考之外的实体ID：'+', '.join(missing[:3]))
        row_hashes=[exchange.sha(np.ascontiguousarray(row).tobytes()) for row in value['matrix']]
        descriptor={'contract':'owned_matrix_features_v1','owner':owner,'name':name,'source':source,
                    'exchange':m,'source_name':value['name'],'bundle_sha256':value['bundle_sha256'],
                    'protocol_sha256':value['protocol_sha256'],'row_sha256':row_hashes,
                    'role_counts':{role:sum(members[key]['role']==role for key in m['row_ids']) for role in ('context','calibration','evaluation')},
                    'import_implementation_sha256':IMPLEMENTATION_SHA}
        feature_id=canonical_hash(descriptor)
        matrix_path=self._path(owner,m['matrix_sha256'],'.npy');bundle_path=self._path(owner,value['bundle_sha256'],'.pfnmatrix')
        with self.lock:
            for path,data in [(matrix_path,value['npy']),(bundle_path,value['bundle'])]:
                kind=path.suffix;digest=exchange.sha(data)
                if path.exists():
                    if exchange.sha(path.read_bytes())!=digest:raise ValueError('既有特征工件内容校验失败')
                else:
                    with self.store.connect() as db:used=db.execute('SELECT COALESCE(SUM(size_bytes),0) FROM matrix_feature_blobs WHERE owner=?',(owner,)).fetchone()[0]
                    if used+len(data)>1024*1024*1024:raise ValueError('预计算特征已达到1 GiB本机容量上限')
                    atomic(path,data)
                with self.store.connect() as db:db.execute('INSERT OR IGNORE INTO matrix_feature_blobs VALUES (?,?,?,?)',(owner,kind,digest,len(data)))
            with self.store.connect() as db:
                db.execute('INSERT OR IGNORE INTO matrix_feature_sets VALUES (?,?,?,?,?,?)',
                    (feature_id,owner,source['block_id'],json.dumps(descriptor,ensure_ascii=False),json.dumps(stamp(matrix_path)),time.time()))
                db.execute('UPDATE matrix_feature_sets SET file_stat_json=? WHERE feature_id=? AND owner=?',
                           (json.dumps(stamp(matrix_path)),feature_id,owner))
        return self.get(owner,feature_id)

    def get(self,owner,feature_id):
        with self.store.connect() as db:
            row=db.execute('SELECT * FROM matrix_feature_sets WHERE feature_id=? AND owner=?',(feature_id,owner)).fetchone()
        if row is None:raise PermissionError('特征不在当前授权范围')
        value=json.loads(row['descriptor_json'])
        if canonical_hash(value)!=feature_id or value.get('owner')!=owner:raise ValueError('参考特征版本内容校验失败')
        exchange.validate_manifest(value['exchange'])
        path=self._path(owner,value['exchange']['matrix_sha256'],'.npy')
        try:ready=stamp(path)==json.loads(row['file_stat_json'])
        except OSError:ready=False
        return {**value,'id':feature_id,'ready':ready,'created_at':row['created_at'],'_file_stamp':json.loads(row['file_stat_json'])}

    def list(self,owner,entry):
        source=source_binding(self.store,owner,entry)
        with self.store.connect() as db:rows=db.execute('SELECT feature_id FROM matrix_feature_sets WHERE owner=? AND source_block_id=? ORDER BY created_at DESC,feature_id LIMIT 50',(owner,source['block_id'])).fetchall()
        return [self.summary(self.get(owner,row[0])) for row in rows]

    @staticmethod
    def summary(value):
        m=value['exchange']
        return {k:value[k] for k in ('id','name','ready','created_at','role_counts','source_name','protocol_sha256')}|{
            'rows':len(m['row_ids']),'columns':len(m['schema']['columns']),'entity':m['schema']['entity'],
            'fit_policy':m['transform']['fit_policy'],'schema_sha256':canonical_hash(m['schema']),'state_sha256':canonical_hash(m['transform'])}

    def check_source(self,owner,entry,value):
        if not value['ready']:raise ValueError('参考特征文件缺失或变化，请显式重新导入，不能在线扫描修补')
        if source_binding(self.store,owner,entry)!=value['source']:raise ValueError('参考特征与当前参考版本不一致')

    @staticmethod
    def model_protocol(value):
        m=value['exchange']
        return {'contract':'matrix_model_input_v1','feature_set_id':value['id'],
                'protocol_sha256':value['protocol_sha256'],'features':len(m['schema']['columns']),
                'entity':m['schema']['entity']}

    def matrix(self,owner,value,ids):
        self.require_file(owner,value)
        m=value['exchange'];lookup={key:i for i,key in enumerate(m['row_ids'])}
        positions=[lookup[key] for key in ids]
        array=np.load(self._path(owner,m['matrix_sha256'],'.npy'),mmap_mode='r',allow_pickle=False,max_header_size=65536)
        if array.shape!=(len(m['row_ids']),len(m['schema']['columns'])) or array.dtype!=np.float32:raise ValueError('参考特征矩阵形状或dtype变化')
        result=np.ascontiguousarray(array[positions],dtype=np.float32)
        for key,row,pos in zip(ids,result,positions):
            if exchange.sha(row.tobytes())!=value['row_sha256'][pos]:raise ValueError('所选参考特征行内容校验失败')
        return result

    def role_members(self,owner,task_id,role,value,context_per_class=0):
        if role=='context':
            selection=self.store.context_selection(owner,task_id,context_per_class)
            spec,block,records,info=self.store._selected_records(owner,task_id,role,context_per_class)
            missing={r['sample_id'] for r in records}-set(value['exchange']['row_ids'])
            if missing:raise ValueError('参考特征缺少本次Context实体，请补齐特征后再运行')
        else:
            spec=self.store.task(owner,task_id);self.store.require_ready(owner,spec['block_id'])
            projection=spec.get('projection');groups=projection['groups'] if projection else {c:[c] for c in spec['targets']}
            output={c:t for t,keys in groups.items() for c in keys};records=[]
            with self.store.connect() as db:
                for start in range(0,len(value['exchange']['row_ids']),200):
                    ids=value['exchange']['row_ids'][start:start+200];marks=','.join('?' for _ in ids)
                    for row in db.execute('SELECT m.*,v.class_id FROM members m JOIN vocabulary v ON v.block_id=m.block_id AND v.code=m.label_code WHERE m.block_id=? AND m.role=? AND m.sample_id IN ('+marks+')',(spec['block_id'],role,*ids)):
                        row=dict(row)
                        if row['class_id'] in output:row['class_id']=output[row['class_id']];records.append(row)
            records.sort(key=lambda r:r['row_number']);info=None
        with self.store.connect() as db:
            base={}
            for start in range(0,len(records),200):
                selected=[r['sample_id'] for r in records[start:start+200]];marks=','.join('?' for _ in selected)
                for row in db.execute('SELECT sample_id,group_id,role FROM members WHERE block_id=? AND sample_id IN ('+marks+')',(value['source']['block_id'],*selected)):
                    base[row['sample_id']]=dict(row)
        if any(r['sample_id'] not in base or any(r[k]!=base[r['sample_id']][k] for k in ('group_id','role')) for r in records):
            raise ValueError('标签任务的实体、分子组或角色与参考特征来源不一致')
        return spec,records,info

    def batch(self,owner,task_id,role,value,context_per_class=0):
        spec,records,selection=self.role_members(owner,task_id,role,value,context_per_class)
        ids=[r['sample_id'] for r in records]
        p=self.model_protocol(value);schema_hash=canonical_hash(p)
        return {'X':self.matrix(owner,value,ids),'y':np.array([spec['targets'].index(r['class_id']) for r in records],dtype=np.int64),
                'sample_ids':ids,'groups':[r['group_id'] for r in records],'classes':spec['targets'],
                'schema_hash':schema_hash,'base_protocol_hash':schema_hash,'context_selection':selection}

    def prepare(self,owner,task_id,value,context_per_class=0):
        self.require_file(owner,value)
        spec,records,selection=self.role_members(owner,task_id,'context',value,context_per_class)
        ids=[r['sample_id'] for r in records]
        transform=value['exchange']['transform']
        if transform['fit_policy']=='context' and transform['fit_context_ids']!=ids:
            raise ValueError('外部特征声明的拟合Context与本次实际Context不一致')
        binding={'feature_set_id':value['id'],'task_id':task_id,'context_ids':ids,'implementation_sha256':IMPLEMENTATION_SHA}
        key=canonical_hash(binding)
        with self.store.connect() as db:row=db.execute('SELECT state_json,state_hash FROM matrix_feature_preparations WHERE owner=? AND binding_hash=?',(owner,key)).fetchone()
        if row:
            state=json.loads(row[0])
            if canonical_hash(state)!=row[1]:raise ValueError('特征准备状态校验失败')
            return {**state,'reused':True}
        matrix=self.matrix(owner,value,ids);mask=np.any(matrix!=matrix[0],axis=0)
        count=int(mask.sum())
        if not count:raise ValueError('本次Context没有可用的非恒定特征列')
        if count>2000:raise ValueError('本次Context有效列超过已锁定V3的2000列上限，请修改外部特征')
        state={'binding':binding,'raw_columns':matrix.shape[1],'retained_columns':count,
               'mask_sha256':exchange.sha(mask.tobytes()),'context_ids_hash':canonical_hash(ids),
               'context_rows':len(ids),'classes':spec['targets']}
        with self.store.connect() as db:db.execute('INSERT OR IGNORE INTO matrix_feature_preparations VALUES (?,?,?,?)',(owner,key,json.dumps(state,ensure_ascii=False),canonical_hash(state)))
        return {**state,'reused':False}

    def require_file(self,owner,value):
        try:valid=value['ready'] and stamp(self._path(owner,value['exchange']['matrix_sha256'],'.npy'))==value['_file_stamp']
        except OSError:valid=False
        if not valid:raise ValueError('参考特征文件缺失或变化，请显式重新导入，不能在线扫描修补')
