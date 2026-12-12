"""Persistent local reference registration, independent of development reports."""
from __future__ import annotations

import json
import re
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from .features import canonical_hash
from .store import file_hash

class WorkspaceLease:
    """An OS lock, not a stale PID file, excludes a second service process."""
    def __init__(self, root):self.path=Path(root).resolve()/'storage/workspace.lock';self.stream=None
    def __enter__(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        stream=self.path.open('a+b')
        if stream.tell()==0:stream.write(b'1');stream.flush()
        stream.seek(0)
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as error:
            stream.close()
            raise RuntimeError('这个项目已有本地服务运行，请使用已打开的工作台。') from error
        self.stream=stream
        return self
    def __exit__(self,*args):
        if self.stream:self.stream.close();self.stream=None


class ReferenceCatalog:
    def __init__(self, store, project_root):
        self.store,self.root=store,Path(project_root).resolve()
        with store.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS reference_catalog (
                owner TEXT NOT NULL, case_id TEXT NOT NULL, revision TEXT NOT NULL,
                entry_json TEXT NOT NULL, PRIMARY KEY(owner,case_id))""")
            db.execute('''CREATE TABLE IF NOT EXISTS reference_source_indexes (
                owner TEXT NOT NULL, case_id TEXT NOT NULL, catalog_revision TEXT NOT NULL,
                source_sha256 TEXT NOT NULL, source_stat_json TEXT NOT NULL,
                PRIMARY KEY(owner,case_id),
                FOREIGN KEY(owner,case_id) REFERENCES reference_catalog(owner,case_id))''')

    def _entry(self, owner, case_id):
        with self.store.connect() as db:
            row=db.execute('SELECT * FROM reference_catalog WHERE owner=? AND case_id=?',(owner,case_id)).fetchone()
        if row is None:raise PermissionError('参考任务不在当前授权范围')
        value=json.loads(row['entry_json'])
        if canonical_hash({'owner':owner,'case_id':case_id,**value})!=row['revision']:
            raise ValueError('参考目录登记校验失败')
        self.store.require_ready(owner,value['block_id'])
        return value,row['revision']

    def prepare_source_index(self, owner, case_id):
        """Preparation only: bind an already indexed frozen SQLite, without copying it."""
        value,revision=self._entry(owner,case_id)
        path=self.resolve_source(value['source_relative_directory'])/'records.sqlite'
        expected=value.get('source_artifacts',{}).get('records.sqlite')
        stamp=self.store._file_stamp(path)
        if not expected or file_hash(path)!=expected:raise ValueError('已登记参考索引SHA不一致')
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as source:
            columns={r[1] for r in source.execute('PRAGMA table_info(records)')}
            if columns!={'sample_id','label','role','record_json'}:raise ValueError('参考记录索引协议不兼容')
            plans=[r[3] for r in source.execute('EXPLAIN QUERY PLAN SELECT record_json FROM records WHERE sample_id=?',('probe',))]
            if not plans or any('SEARCH' not in step for step in plans):raise ValueError('参考记录缺少可直接查询的ID索引')
        if stamp!=self.store._file_stamp(path):raise ValueError('参考索引在准备期间发生变化')
        with self.store.connect() as db:
            db.execute('INSERT OR REPLACE INTO reference_source_indexes VALUES (?,?,?,?,?)',
                (owner,case_id,revision,expected,json.dumps(stamp)))
        return {'case':case_id,'ready':True,'provider':'existing_readonly_sqlite',
            'source_sha256':expected,'copied_records':0,'chemical_relabeling':False}

    def source_readiness(self, owner, case_id):
        value,revision=self._entry(owner,case_id)
        with self.store.connect() as db:
            row=db.execute('SELECT * FROM reference_source_indexes WHERE owner=? AND case_id=?',(owner,case_id)).fetchone()
        path=self.resolve_source(value['source_relative_directory'])/'records.sqlite'
        try:
            ready=bool(row and row['catalog_revision']==revision and
                row['source_sha256']==value['source_artifacts'].get('records.sqlite') and
                json.loads(row['source_stat_json'])==self.store._file_stamp(path) and
                not Path(str(path)+'-wal').exists())
        except OSError:ready=False
        return {'ready':ready,'reason':'' if ready else '参考记录索引需由后台准备或修复，不能临时扫描库',
            'provider':'existing_readonly_sqlite','runtime_full_scan':False}

    def records(self, owner, case_id, sample_ids, *, allow_missing=False):
        value,_=self._entry(owner,case_id)
        readiness=self.source_readiness(owner,case_id)
        if not readiness['ready']:raise ValueError(readiness['reason'])
        path=self.resolve_source(value['source_relative_directory'])/'records.sqlite'
        identities=sorted(set(sample_ids))
        records=[]
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as source:
            for start in range(0,len(identities),500):
                ids=identities[start:start+500]
                placeholders=','.join('?' for _ in ids)
                rows=source.execute(f'''SELECT sample_id,label,role,record_json FROM records
                    WHERE sample_id IN ({placeholders}) ORDER BY sample_id''',ids).fetchall()
                if len(rows)!=len(ids) and not allow_missing:raise ValueError('已标记的参考行在索引中缺失')
                for sample,label,role,payload in rows:
                    record=json.loads(payload)
                    if record.get('sample_id')!=sample or record.get('role')!=role or record.get('label')!=label:
                        raise ValueError('参考行与已冻结索引不一致')
                    records.append(record)
        if not self.source_readiness(owner,case_id)['ready']:raise ValueError('参考索引在读取期间发生变化')
        return records

    def resolve_source(self, relative):
        if not isinstance(relative,str) or not relative or Path(relative).is_absolute():
            raise ValueError("参考源目录必须是项目相对路径")
        path=(self.root/relative).resolve()
        if not path.is_relative_to(self.root) or path==self.root:
            raise ValueError("参考源目录超出项目范围")
        return path

    def register(self, owner, case_id, entry, source_relative_directory):
        if not isinstance(case_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',case_id):
            raise ValueError("参考任务ID无效")
        if entry.get('source_kind','predicted') not in {'experimental','predicted'}:
            raise ValueError('参考谱来源类型无效')
        spec=self.store.task(owner,entry['task_id'])
        if spec['block_id']!=entry['block_id'] or spec['targets']!=entry['classes']:
            raise ValueError("参考登记与数据库中冻结的类别或任务不一致")
        directory=self.resolve_source(source_relative_directory)
        artifacts={name:file_hash(directory/name) for name in ('raw_records.json','records.sqlite','manifest.json') if (directory/name).is_file()}
        if (directory/'raw_records.json').is_file():
            self.store.register_reference_records(owner,spec['block_id'],json.loads((directory/'raw_records.json').read_text(encoding='utf-8')))
        descriptor={'block_id':spec['block_id'],'task_id':entry['task_id'],'classes':spec['targets'],
                    'entity':spec['entity'],'source_relative_directory':directory.relative_to(self.root).as_posix(),
                    'source_artifacts':artifacts,'source_kind':entry.get('source_kind','predicted')}
        if entry.get('title'):descriptor['title']=str(entry['title'])[:100]
        if entry.get('asset_kind'):descriptor['asset_kind']=entry['asset_kind']
        if entry.get('reference_profile'):descriptor['reference_profile']=entry['reference_profile']
        revision=canonical_hash({'owner':owner,'case_id':case_id,**descriptor})
        with self.store.connect() as db:
            previous=db.execute('SELECT revision FROM reference_catalog WHERE owner=? AND case_id=?',(owner,case_id)).fetchone()
            if previous and previous[0]!=revision:
                raise ValueError("同名参考登记内容不同，请使用新的case ID保存版本")
            db.execute('INSERT OR IGNORE INTO reference_catalog VALUES (?,?,?,?)',(owner,case_id,revision,json.dumps(descriptor,ensure_ascii=False)))
        if (directory/'records.sqlite').is_file():self.prepare_source_index(owner,case_id)
        return revision

    def load(self, owner):
        result={}
        with self.store.connect() as db:
            rows=db.execute('SELECT * FROM reference_catalog WHERE owner=? ORDER BY case_id',(owner,)).fetchall()
        for row in rows:
            value=json.loads(row['entry_json'])
            if canonical_hash({'owner':owner,'case_id':row['case_id'],**value})!=row['revision']:
                raise ValueError("参考目录登记校验失败")
            spec=self.store.task(owner,value['task_id'])
            if spec['block_id']!=value['block_id'] or spec['targets']!=value['classes']:
                raise ValueError("参考登记与冻结任务不一致")
            self.resolve_source(value['source_relative_directory'])
            result[row['case_id']]={**value,'registry_revision':row['revision'],
                                   'preflight':self.store.preflight(owner,value['task_id'])}
        return result

    def register_shared_source(self, owner, case_id, entry, source_case_id):
        """Publish a prepared label view over an already audited source, no copy/hash scan."""
        if not isinstance(case_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',case_id):
            raise ValueError('参考任务ID无效')
        source,source_revision=self._entry(owner,source_case_id)
        if not self.source_readiness(owner,source_case_id)['ready']:
            raise ValueError('共享参考源尚未就绪，请先准备原始来源索引')
        spec=self.store.task(owner,entry['task_id'])
        if spec['block_id']!=entry['block_id'] or spec['targets']!=entry['classes']:
            raise ValueError('共享标签任务与已登记规则不一致')
        with self.store.connect() as db:
            original=self.store._block(db,owner,source['block_id']);view=self.store._block(db,owner,spec['block_id'])
            if any(original[k]!=view[k] for k in ['matrix_path','matrix_sha256','rows','columns','schema_hash','entity']):
                raise ValueError('共享标签任务必须使用同一不可变特征矩阵与行布局')
            if json.loads(view['manifest_json'])['provenance'].get('source_block_id')!=source['block_id']:
                raise ValueError('共享标签任务缺少精确来源块绑定')
            receipt=db.execute('SELECT * FROM reference_source_indexes WHERE owner=? AND case_id=?',(owner,source_case_id)).fetchone()
        descriptor={'block_id':spec['block_id'],'task_id':entry['task_id'],'classes':spec['targets'],
                    'entity':spec['entity'],'source_relative_directory':source['source_relative_directory'],
                    'source_artifacts':source['source_artifacts'],'source_kind':source['source_kind'],
                    'shared_source_case':source_case_id,'shared_source_revision':source_revision,
                    'title':entry['title'],'asset_kind':entry['asset_kind'],'reference_profile':entry['reference_profile']}
        revision=canonical_hash({'owner':owner,'case_id':case_id,**descriptor})
        with self.store.connect() as db:
            previous=db.execute('SELECT revision FROM reference_catalog WHERE owner=? AND case_id=?',(owner,case_id)).fetchone()
            if previous and previous[0]!=revision:
                raise ValueError('同名参考登记内容不同，请使用新的case ID保存版本')
            db.execute('INSERT OR IGNORE INTO reference_catalog VALUES (?,?,?,?)',(owner,case_id,revision,json.dumps(descriptor,ensure_ascii=False)))
            db.execute('INSERT OR REPLACE INTO reference_source_indexes VALUES (?,?,?,?,?)',
                (owner,case_id,revision,receipt['source_sha256'],receipt['source_stat_json']))
        if not self.source_readiness(owner,case_id)['ready']:
            raise ValueError('共享参考源在登记期间发生变化，当前任务不可运行')
        return revision

    def migrate_legacy(self, owner):
        # An old import report is a one-time migration source, never an ongoing
        # authority. Entries are validated against the actual owner's tasks.
        path=self.root/'work/store-import.json'
        with self.store.connect() as db:
            exists=db.execute('SELECT 1 FROM reference_catalog WHERE owner=? LIMIT 1',(owner,)).fetchone()
        if exists or not path.is_file():return []
        warnings=[]
        try:
            values=json.loads(path.read_text(encoding='utf-8'))['blocks']
            if not isinstance(values,dict):raise ValueError('blocks不是字典')
            for case_id,entry in values.items():
                try:self.register(owner,case_id,entry,f'data/server_inspection_20261031/{case_id}')
                except (ValueError,PermissionError,KeyError,TypeError) as error:
                    warnings.append({'source':'work/store-import.json','case':str(case_id),'message':str(error)})
        except (ValueError,KeyError,TypeError) as error:
            warnings.append({'source':'work/store-import.json','message':'旧导入报告无法迁移：'+str(error)})
        return warnings
