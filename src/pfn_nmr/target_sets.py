"""Owner-scoped, immutable selections of chemical rules. No NMR or features."""
from __future__ import annotations

import json
import re
import time
import uuid
from contextlib import contextmanager

from rdkit import Chem, rdBase

from .chemistry import TargetLibrary, query_from_definition, normalize_target, frozen_definition
from .features import canonical_hash

FORMAT = 'PFN-NMR-target-set'
MAX_TARGETS = 5000
DEFINITION_FIELDS = {'format','expression','alias','use_chirality','allow_disconnected',
                     'canonical_smarts','matching','source','rdkit'}


class TargetSetConflict(ValueError):
    pass


class _TransactionStore:
    """Use the existing target writer inside one enclosing import transaction."""
    def __init__(self, connection):
        self.connection = connection

    @contextmanager
    def connect(self):
        # The outer LocalFeatureStore context owns commit/rollback and close.
        yield self.connection


class TargetSets:
    def __init__(self, store, targets):
        self.store, self.targets = store, targets
        with store.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS target_sets (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, latest_revision TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS target_set_revisions (
                    revision TEXT PRIMARY KEY, set_id TEXT NOT NULL REFERENCES target_sets(id),
                    owner TEXT NOT NULL, number INTEGER NOT NULL, document_json TEXT NOT NULL,
                    UNIQUE(set_id,number)
                );
                CREATE TABLE IF NOT EXISTS target_set_requests (
                    owner TEXT NOT NULL, request_key TEXT NOT NULL, payload_sha256 TEXT NOT NULL,
                    revision TEXT NOT NULL REFERENCES target_set_revisions(revision),
                    PRIMARY KEY(owner,request_key)
                );
            ''')

    @staticmethod
    def _refs(values):
        if not isinstance(values,list) or len(values)>MAX_TARGETS or any(not isinstance(v,str) or not re.fullmatch('[0-9a-f]{64}',v) for v in values) or len(set(values))!=len(values):
            raise ValueError('目标集合需为最多5000个互不重复的规则版本。')
        return values

    @staticmethod
    def _name(value):
        if not isinstance(value,str) or not 1<=len(value.strip())<=100:
            raise ValueError('请输入1至100字的目标集合名称。')
        return value.strip()

    @staticmethod
    def _key(value):
        if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}',value):
            raise ValueError('目标集合请求标识无效。')
        return value

    def _document(self, db, owner, revision):
        row=db.execute('SELECT document_json,set_id,number FROM target_set_revisions WHERE revision=? AND owner=?',(revision,owner)).fetchone()
        if row is None:
            raise PermissionError('目标集合不存在或无权访问。')
        document=json.loads(row[0])
        if canonical_hash(document)!=revision or document.get('owner')!=owner or document.get('id')!=row[1] or document.get('number')!=row[2]:
            raise ValueError('目标集合版本校验失败，原记录已保留。')
        self._refs(document['targets'])
        return {**document,'revision':revision}

    @staticmethod
    def _definitions(db,owner,refs):
        result=[]
        for ref in refs:
            row=db.execute("SELECT entry_id,owner,definition_json FROM target_revisions WHERE revision=? AND owner IN (?, 'builtin')",(ref,owner)).fetchone()
            if row is None:
                frozen=frozen_definition(db,ref)
                if frozen:result.append(frozen);continue
                raise PermissionError('目标规则不存在或无权访问，请检查集合中的规则版本。')
            definition=json.loads(row[2])
            if canonical_hash({'entry_id':row[0],'owner':row[1],**definition})!=ref:
                raise ValueError('目标规则版本校验失败，集合未被改写。')
            result.append({'id':row[0],'owner':row[1],'revision':ref,**definition})
        return result

    def get(self, owner, set_id, revision=None):
        with self.store.connect() as db:
            db.execute('BEGIN')
            head=db.execute('SELECT latest_revision FROM target_sets WHERE id=? AND owner=?',(set_id,owner)).fetchone()
            if head is None:
                raise PermissionError('目标集合不存在或无权访问。')
            document=self._document(db,owner,revision or head[0])
            if document['id']!=set_id:
                raise PermissionError('目标集合版本不属于所选集合。')
            versions=[{'revision':r[0],'number':r[1]} for r in db.execute('SELECT revision,number FROM target_set_revisions WHERE set_id=? AND owner=? ORDER BY number DESC',(set_id,owner))]
            # Indexed rule lookups in one connection, including hidden versions.
            definitions=self._definitions(db,owner,document['targets'])
        return {**document,'latest_revision':head[0],'versions':versions,'definitions':definitions}

    def list(self, owner):
        with self.store.connect() as db:
            db.execute('BEGIN')
            heads=db.execute('SELECT id,latest_revision FROM target_sets WHERE owner=? ORDER BY rowid DESC',(owner,)).fetchall()
            result=[]
            for row in heads:
                document=self._document(db,owner,row[1])
                if document['id']!=row[0]:
                    raise ValueError('目标集合版本校验失败，原记录已保留。')
                result.append({**{k:v for k,v in document.items() if k not in {'owner','targets'}},'target_count':len(document['targets'])})
            return result

    def _ack(self, db, owner, key, digest):
        previous=db.execute('SELECT payload_sha256,revision FROM target_set_requests WHERE owner=? AND request_key=?',(owner,key)).fetchone()
        if previous:
            if previous[0]!=digest:
                raise TargetSetConflict('同一目标集合请求标识对应不同内容，请重新保存。')
            document=self._document(db,owner,previous[1])
            return document

    def _publish(self, db, owner, name, refs, key, digest, set_id=None, expected=None, origin=None):
        if set_id:
            head=db.execute('SELECT latest_revision FROM target_sets WHERE id=? AND owner=?',(set_id,owner)).fetchone()
            if head is None:
                raise PermissionError('目标集合不存在或无权访问。')
            if head[0]!=expected:
                raise TargetSetConflict('目标集合已在另一页面更新，请先打开最新版本，或另存为新集合。')
            previous=self._document(db,owner,head[0])
            if previous['name']==name and previous['targets']==refs:
                db.execute('INSERT INTO target_set_requests VALUES (?,?,?,?)',(owner,key,digest,head[0]))
                return previous
            number=previous['number']+1
        else:
            if expected is not None:
                raise ValueError('新目标集合不能指定旧版本。')
            set_id=uuid.uuid4().hex;number=1
        document={'id':set_id,'owner':owner,'number':number,'name':name,'targets':refs,
                  'parent_revision':expected,'created_at':time.time(),'origin':origin}
        revision=canonical_hash(document)
        if number==1:
            db.execute('INSERT INTO target_sets VALUES (?,?,?)',(set_id,owner,revision))
        db.execute('INSERT INTO target_set_revisions VALUES (?,?,?,?,?)',(revision,set_id,owner,number,json.dumps(document,ensure_ascii=False)))
        db.execute('UPDATE target_sets SET latest_revision=? WHERE id=? AND owner=?',(revision,set_id,owner))
        db.execute('INSERT INTO target_set_requests VALUES (?,?,?,?)',(owner,key,digest,revision))
        return {**document,'revision':revision}

    def save(self, owner, payload):
        if not isinstance(payload,dict) or set(payload)-{'name','targets','id','expected_revision','request_key'}:
            raise ValueError('目标集合保存字段无效。')
        name=self._name(payload.get('name'));refs=self._refs(payload.get('targets'));key=self._key(payload.get('request_key'))
        if 'id' in payload and (not isinstance(payload['id'],str) or not re.fullmatch('[0-9a-f]{32}',payload['id'])) or 'expected_revision' in payload and (not isinstance(payload['expected_revision'],str) or not re.fullmatch('[0-9a-f]{64}',payload['expected_revision'])):
            raise ValueError('目标集合或预期版本标识无效。')
        digest=canonical_hash(payload)
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            document=self._ack(db,owner,key,digest)
            if document is None:
                self._definitions(db,owner,refs)
                document=self._publish(db,owner,name,refs,key,digest,payload.get('id'),payload.get('expected_revision'))
        return self.get(owner,document['id'],document['revision'])

    def export(self, owner, set_id, revision=None):
        source=self.get(owner,set_id,revision)
        bundle={'format':FORMAT,'version':3 if any(d['matching']=='ring_safe_induced_fragment_v1' for d in source['definitions']) else 2 if any(d['matching']=='exact_scaffold' for d in source['definitions']) else 1,'name':source['name'],
                'origin':{'set_id':source['id'],'revision':source['revision'],'number':source['number']},
                'targets':source['definitions']}
        return {**bundle,'payload_sha256':canonical_hash(bundle)}

    def import_set(self, owner, payload):
        if not isinstance(payload,dict) or set(payload)!={'bundle','request_key'}:
            raise ValueError('目标集合导入字段无效。')
        key=self._key(payload['request_key']);bundle=payload['bundle'];digest=canonical_hash(payload)
        with self.store.connect() as db:
            acknowledged=self._ack(db,owner,key,digest)
        if acknowledged:
            return self.get(owner,acknowledged['id'],acknowledged['revision'])
        if not isinstance(bundle,dict) or set(bundle)!={'format','version','name','origin','targets','payload_sha256'} or bundle.get('format')!=FORMAT or type(bundle.get('version')) is not int or bundle['version'] not in (1,2,3):
            raise ValueError('目标集合文件格式或版本不支持。')
        if canonical_hash({k:v for k,v in bundle.items() if k!='payload_sha256'})!=bundle['payload_sha256']:
            raise ValueError('目标集合文件摘要不符，请重新导出；尚未导入任何规则。')
        origin=bundle['origin']
        if not isinstance(origin,dict) or set(origin)!={'set_id','revision','number'} or not isinstance(origin['set_id'],str) or not re.fullmatch('[0-9a-f]{32}',origin['set_id']) or not isinstance(origin['revision'],str) or not re.fullmatch('[0-9a-f]{64}',origin['revision']) or type(origin['number']) is not int or origin['number']<1:
            raise ValueError('目标集合来源版本无效。')
        name=self._name(bundle['name']);rows=bundle['targets']
        if not isinstance(rows,list) or len(rows)>MAX_TARGETS:
            raise ValueError('目标集合需为最多5000个互不重复的规则版本。')
        prepared=[]
        # Validate the entire portable definition before any database mutation.
        for index,row in enumerate(rows,1):
            try:
                if isinstance(row,dict) and row.get('matching')=='ring_safe_induced_fragment_v1':
                    with self.store.connect() as db:installed=frozen_definition(db,row.get('revision'))
                    if bundle['version']!=3 or installed!=row:raise ValueError('原412集合必须使用已安装词表的精确规则版本')
                    prepared.append(row);continue
                fields=DEFINITION_FIELDS|({'scaffold'} if isinstance(row,dict) and row.get('matching')=='exact_scaffold' else set())
                if not isinstance(row,dict) or set(row)!=(fields|{'id','revision','owner'}):
                    raise ValueError('目标集合含不完整或额外的规则字段；尚未导入任何规则。')
                definition={k:row[k] for k in fields}
                if definition['rdkit']!=rdBase.rdkitVersion or definition['matching'] not in ('substructure_presence','exact_scaffold') or not all(isinstance(definition[k],bool) for k in ['use_chirality','allow_disconnected']):
                    raise ValueError('目标集合规则的化学引擎或匹配语义不兼容；请先核查规则。')
                if definition['matching']=='exact_scaffold' and bundle['version'] not in (2,3):
                    raise ValueError('含精确骨架的集合需要版本2，不能按旧子结构集合导入。')
                if not all(isinstance(row[k],str) and len(row[k])<=200 for k in ['owner','id','revision']) or canonical_hash({'entry_id':row['id'],'owner':row['owner'],**definition})!=row['revision']:
                    raise ValueError('目标规则版本摘要不符；尚未导入任何规则。')
                query=query_from_definition(definition)
                if Chem.MolToSmarts(query)!=definition['canonical_smarts']:
                    raise ValueError('目标规则规范结构不符；尚未导入任何规则。')
                if normalize_target(definition)!=definition:
                    raise ValueError('目标规则的语义或规范化契约不一致；尚未导入任何规则。')
                if not isinstance(definition['alias'],str) or len(definition['alias'])>100 or not isinstance(definition['source'],str) or len(definition['source'])>200:
                    raise ValueError('目标规则别名或来源字段无效。')
                prepared.append(row)
            except (ValueError,TypeError) as error:
                rule_id=row.get('id','—') if isinstance(row,dict) else '—'
                raise ValueError(f'目标集合第{index}项（{rule_id}）：{error}') from None
        self._refs([row['revision'] for row in prepared])
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            document=self._ack(db,owner,key,digest)
            if document is None:
                # Reuse the exact existing rule writer with a transaction-local
                # store; failures roll back rules, visibility, set and ack together.
                writer=TargetLibrary.__new__(TargetLibrary);writer.store=_TransactionStore(db)
                previous=[tuple(r) for r in db.execute('SELECT owner,revision,visible FROM target_visibility WHERE owner=?',(owner,))]
                refs=[]
                for row in prepared:
                    if row.get('matching')=='ring_safe_induced_fragment_v1':
                        if frozen_definition(db,row['revision'])!=row:raise ValueError('原412集合必须使用已安装词表的精确规则版本')
                        refs.append(row['revision']);continue
                    existing=db.execute("SELECT revision FROM target_revisions WHERE revision=? AND owner IN (?, 'builtin')",(row['revision'],owner)).fetchone()
                    if existing:
                        refs.append(existing[0])
                    else:
                        saved=writer.save(owner,{k:row[k] for k in DEFINITION_FIELDS|{'scaffold'} if k in row})
                        refs.append(saved['revision'])
                self._refs(refs)  # Remapping cannot silently merge two outputs.
                db.executemany('INSERT OR REPLACE INTO target_visibility VALUES (?,?,?)',previous)
                document=self._publish(db,owner,name,refs,key,digest,origin=bundle['origin'])
        return self.get(owner,document['id'],document['revision'])
