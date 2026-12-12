"""Immutable browsing hierarchies over prepared class IDs, without relabeling.

Only annotation catalogs and layout metadata are read. No source records,
members, feature matrices or chemical graphs are scanned by these operations.
"""
from __future__ import annotations

import json
import re
import time

from .features import canonical_hash


class LayoutConflict(ValueError):
    pass


def path_value(value):
    if not isinstance(value,list) or len(value)>8 or any(not isinstance(p,str) or not p.strip() or len(p)>100 for p in value):
        raise ValueError('目录路径最多8级，每级需为1至100字的名称')
    return list(value)


def folder_values(paths,folders):
    if not isinstance(folders,list) or len(folders)>20000:raise ValueError('分类目录最多20000个分支')
    found=set()
    for value in [*paths.values(),*folders]:
        value=path_value(value)
        for end in range(1,len(value)+1):found.add(tuple(value[:end]))
    if len(found)>20000:raise ValueError('分类目录最多20000个分支')
    return [list(p) for p in sorted(found)]


class CategoryLayouts:
    def __init__(self,store,datasets):
        self.store,self.datasets=store,datasets
        with store.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS category_layout_heads (
                    owner TEXT NOT NULL, snapshot_id TEXT NOT NULL, field TEXT NOT NULL,
                    revision TEXT NOT NULL, PRIMARY KEY(owner,snapshot_id,field)
                );
                CREATE TABLE IF NOT EXISTS category_layout_revisions (
                    revision TEXT PRIMARY KEY, owner TEXT NOT NULL,
                    snapshot_id TEXT NOT NULL, field TEXT NOT NULL, number INTEGER NOT NULL,
                    document_json TEXT NOT NULL, UNIQUE(owner,snapshot_id,field,number)
                );
                CREATE TABLE IF NOT EXISTS category_layout_requests (
                    owner TEXT NOT NULL, request_key TEXT NOT NULL, payload_sha256 TEXT NOT NULL,
                    revision TEXT NOT NULL REFERENCES category_layout_revisions(revision),
                    PRIMARY KEY(owner,request_key)
                );
            ''')

    @staticmethod
    def _revision(value):
        if not isinstance(value,str) or not re.fullmatch('[a-f0-9]{64}',value):raise ValueError('分类目录版本标识无效')
        return value

    def _document(self,db,owner,revision,base):
        self._revision(revision)
        row=db.execute('SELECT * FROM category_layout_revisions WHERE revision=? AND owner=?',(revision,owner)).fetchone()
        if row is None:raise PermissionError('分类目录不存在或不属于当前工作区')
        doc=json.loads(row['document_json'])
        if canonical_hash(doc)!=revision or any(doc[k]!=row[k] for k in ('owner','snapshot_id','field','number')):
            raise ValueError('分类目录版本内容校验失败，原记录已保留')
        if doc.get('schema_version')!=1 or doc['snapshot_id']!=base['snapshot_id'] or doc['field']!=base['field'] or doc['base_catalog_hash']!=base['catalog_hash']:
            raise ValueError('分类目录与当前标签字段或冻结类别目录不一致')
        self._paths(doc['paths'],base)
        if folder_values(doc['paths'],doc['folders'])!=doc['folders']:raise ValueError('分类目录的分支定义不完整或不规范')
        return {**doc,'revision':revision}

    @staticmethod
    def _paths(paths,base):
        if not isinstance(paths,dict) or set(paths)!={c['id'] for c in base['classes']}:
            raise ValueError('目录必须覆盖当前字段的全部已有类别，不能修改类别ID或增删监督标签')
        return {key:path_value(value) for key,value in paths.items()}

    @staticmethod
    def apply(base,document):
        if document['revision'] is None:return base
        ref={k:document[k] for k in ('revision','snapshot_id','field','number','base_catalog_hash')}
        return {**base,'classes':[{**c,'path':document['paths'][c['id']]} for c in base['classes']],
            'base_catalog_hash':base['catalog_hash'],'catalog_hash':canonical_hash({'base_catalog_hash':base['catalog_hash'],'layout_revision':document['revision']}),
            'layout_ref':ref}

    def get(self,owner,snapshot_id,field,revision=None):
        base=self.datasets.annotation_catalog(owner,snapshot_id,field)
        with self.store.connect() as db:
            head=db.execute('SELECT revision FROM category_layout_heads WHERE owner=? AND snapshot_id=? AND field=?',(owner,snapshot_id,field)).fetchone()
            selected=head['revision'] if revision is None and head else revision
            rows=db.execute('SELECT revision,number FROM category_layout_revisions WHERE owner=? AND snapshot_id=? AND field=? ORDER BY number DESC LIMIT 200',(owner,snapshot_id,field)).fetchall()
            if selected and selected!='original':document=self._document(db,owner,selected,base)
            else:
                paths={c['id']:c['path'] for c in base['classes']}
                document={'revision':None,'schema_version':1,'owner':owner,'snapshot_id':snapshot_id,'field':field,'number':0,
                    'base_catalog_hash':base['catalog_hash'],'paths':paths,'folders':folder_values(paths,[])}
        return {'document':document,'head_revision':head['revision'] if head else None,
            'versions':[dict(row) for row in rows],'catalog':self.apply(base,document),'runtime_full_scan':False}

    def resolve(self,owner,snapshot_id,field,ref):
        if not isinstance(ref,dict) or set(ref)!={'revision'}:raise ValueError('分类目录引用只接受明确的revision')
        self._revision(ref['revision'])
        base=self.datasets.annotation_catalog(owner,snapshot_id,field)
        with self.store.connect() as db:document=self._document(db,owner,ref['revision'],base)
        return self.apply(base,document)

    def catalog(self,owner,snapshot_id,field,revision=None):
        """Read a chooser catalog without building an editor or listing history."""
        base=self.datasets.annotation_catalog(owner,snapshot_id,field)
        if revision=='original':return base
        with self.store.connect() as db:
            if revision is None:
                row=db.execute('SELECT revision FROM category_layout_heads WHERE owner=? AND snapshot_id=? AND field=?',(owner,snapshot_id,field)).fetchone()
                if row is None:return base
                revision=row['revision']
            document=self._document(db,owner,revision,base)
        return self.apply(base,document)

    def save(self,owner,body):
        if not isinstance(body,dict) or set(body)!={'snapshot_id','field','base_catalog_hash','expected_revision','request_key','paths','folders'}:
            raise ValueError('保存分类目录的字段无效')
        key=body['request_key']
        if not isinstance(key,str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}',key):raise ValueError('分类目录请求标识无效')
        base=self.datasets.annotation_catalog(owner,body['snapshot_id'],body['field'])
        if body['base_catalog_hash']!=base['catalog_hash']:raise ValueError('类别目录来源已变化，请重新载入后编辑')
        if body['expected_revision'] is not None:self._revision(body['expected_revision'])
        paths=self._paths(body['paths'],base);folders=folder_values(paths,body['folders'])
        digest=canonical_hash(body)
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            previous=db.execute('SELECT payload_sha256,revision FROM category_layout_requests WHERE owner=? AND request_key=?',(owner,key)).fetchone()
            if previous:
                if previous['payload_sha256']!=digest:raise LayoutConflict('同一目录保存请求对应了不同内容；原版本已保留')
                document=self._document(db,owner,previous['revision'],base)
            else:
                row=db.execute('SELECT revision FROM category_layout_heads WHERE owner=? AND snapshot_id=? AND field=?',(owner,body['snapshot_id'],body['field'])).fetchone()
                current=row['revision'] if row else None
                if current!=body['expected_revision']:raise LayoutConflict('另一页面已保存新的目录版本；当前编辑保留，请重新载入或先导出')
                old=self._document(db,owner,current,base) if current else None
                if old and old['paths']==paths and old['folders']==folders:document=old
                else:
                    document={'schema_version':1,'owner':owner,'snapshot_id':body['snapshot_id'],'field':body['field'],
                        'number':old['number']+1 if old else 1,'previous_revision':current,'base_catalog_hash':base['catalog_hash'],
                        'paths':paths,'folders':folders,'created_at':time.time()}
                    revision=canonical_hash(document)
                    db.execute('INSERT INTO category_layout_revisions VALUES (?,?,?,?,?,?)',(revision,owner,body['snapshot_id'],body['field'],document['number'],json.dumps(document,ensure_ascii=False)))
                    db.execute('INSERT OR REPLACE INTO category_layout_heads VALUES (?,?,?,?)',(owner,body['snapshot_id'],body['field'],revision))
                    document={**document,'revision':revision}
                db.execute('INSERT INTO category_layout_requests VALUES (?,?,?,?)',(owner,key,digest,document['revision']))
        result=self.get(owner,body['snapshot_id'],body['field'],document['revision'])
        return {**result,'saved':True}
