"""Owned, immutable original-file archives, separate from scientific snapshots."""
from __future__ import annotations
from collections import OrderedDict
import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile
import threading
import time
import uuid
from .features import canonical_hash

MAX_FILE = 8 * 1024 * 1024
MAX_PENDING = 32 * 1024 * 1024
QUOTA = 1024 * 1024 * 1024
IMPLEMENTATION_SHA = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def input_identity(value):
    # Browsers serialize JSON 20.0 as 20. Accept exact numerical equivalence,
    # keeping booleans, strings and non-representable large integers distinct.
    def normalize(item):
        if isinstance(item,dict):return {k:normalize(v) for k,v in item.items()}
        if isinstance(item,list):return [normalize(v) for v in item]
        if type(item) is float and item.is_integer():return int(item)
        return item
    return canonical_hash(normalize(value))


def filename(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 200 or any(ord(c)<32 or ord(c)==127 for c in value) or '/' in value or '\\' in value:
        raise ValueError('原文件名称无效')
    return value


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.archive-', delete=False) as stream:
            name = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if name is not None and name.exists():
            name.unlink()


class SourceArchives:
    def __init__(self, store):
        self.store = store
        self.root = (store.root/'source-archives').resolve()
        if (store.root/'source-archives').is_symlink() or not self.root.is_relative_to(store.root.resolve()):
            raise ValueError('原文件归档路径超出工作区')
        self.lock = threading.RLock()
        self.pending = OrderedDict()
        with store.connect() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS source_archive_blobs (
                owner TEXT NOT NULL,sha256 TEXT NOT NULL,size_bytes INTEGER NOT NULL,
                PRIMARY KEY(owner,sha256));
                CREATE TABLE IF NOT EXISTS reference_source_archives (
                owner TEXT NOT NULL,snapshot_id TEXT NOT NULL,revision TEXT NOT NULL,
                manifest_json TEXT NOT NULL,created_at REAL NOT NULL,
                PRIMARY KEY(owner,snapshot_id,revision));
                CREATE INDEX IF NOT EXISTS source_archive_listing
                ON reference_source_archives(owner,snapshot_id,created_at DESC);''')

    def _path(self, owner, kind, key):
        if not re.fullmatch('[a-f0-9]{64}', key):
            raise ValueError('原文件归档标识无效')
        owner_root=self.root/canonical_hash({'owner':owner})
        path = owner_root/kind/(key+'.bin' if kind=='blobs' else key+'.json')
        if owner_root.is_symlink() or path.is_symlink() or not path.resolve().is_relative_to(owner_root):
            raise ValueError('原文件归档路径超出工作区')
        return path

    def _prune(self):
        now = time.monotonic()
        for key, value in list(self.pending.items()):
            if now-value['access'] > 900:
                del self.pending[key]

    def stage(self, owner, files, payload, columns=None):
        """Only temporary bytes until the user confirms a checked import."""
        values = []
        if not files or len(files)>2 or len({v['usage'] for v in files})!=len(files):
            raise ValueError('原文件归档需要一份JSON或一对结构与NMR文件')
        for value in files:
            data = value['data']
            if not isinstance(data, bytes) or not 0<len(data)<=MAX_FILE or value['usage'] not in ('json','structure','nmr'):
                raise ValueError('原文件为空或超过8 MB')
            values.append({'usage':value['usage'],'source_name':filename(value['source_name']),
                           'format':value['format'],'sha256':digest(data),'size_bytes':len(data),'data':data})
        if {v['usage'] for v in values} not in ({'json'},{'structure','nmr'}):
            raise ValueError('原文件归档需要一份JSON或一对结构与NMR文件')
        item = {'owner':owner,'files':values,'access':time.monotonic(),'columns':columns or {},
                'records_identity':input_identity(payload.get('records')),
                'provenance_identity':input_identity(payload.get('input_provenance'))}
        with self.lock:
            self._prune()
            size = sum(v['size_bytes'] for v in values)
            while self.pending and (len(self.pending)>=3 or sum(sum(f['size_bytes'] for f in p['files']) for p in self.pending.values())+size>MAX_PENDING):
                self.pending.popitem(last=False)
            key = uuid.uuid4().hex
            self.pending[key] = item
        return {'source_archive_token':key, 'source_archive':self._summary_files(values,'staged')}

    def stage_json(self, owner, name, data):
        if len(data)>MAX_FILE:
            raise ValueError('原文件为空或超过8 MB')
        try:
            payload = json.loads(data.decode('utf-8-sig'))
        except (UnicodeError, ValueError):
            raise ValueError('原始JSON文件需为UTF-8对象') from None
        if not isinstance(payload, dict) or not isinstance(payload.get('records'), list):
            raise ValueError('原始JSON文件需为UTF-8对象')
        return self.stage(owner, [{'usage':'json','source_name':name,'format':'json','data':data}], payload)

    def release(self, owner, key):
        if not isinstance(key,str) or not re.fullmatch('[a-f0-9]{32}',key):
            raise ValueError('原文件缓冲标识无效')
        with self.lock:
            value = self.pending.get(key)
            if value and value['owner']!=owner:
                raise PermissionError('原文件不在当前授权范围')
            self.pending.pop(key, None)
        return {'released':True}

    def pin(self, owner, key, payload):
        if not isinstance(key,str) or not re.fullmatch('[a-f0-9]{32}',key):
            raise ValueError('原文件缓冲标识无效')
        with self.lock:
            self._prune()
            item = self.pending.get(key)
            if item is None:
                raise ValueError('原文件缓冲已过期，请重新选择文件并检查')
            if item['owner']!=owner:
                raise PermissionError('原文件不在当前授权范围')
            if input_identity(payload.get('records'))!=item['records_identity'] or input_identity(payload.get('input_provenance'))!=item['provenance_identity']:
                raise ValueError('原文件与当前参考内容不一致，请重新选择文件并检查')
            item['access'] = time.monotonic()
            return {**item,'settings':{k:payload.get(k) for k in ('name','source_kind','source','split_policy','seed')},
                    'records_sha256':canonical_hash(payload.get('records')),
                    'provenance':payload.get('input_provenance')}

    @staticmethod
    def _summary_files(files, status):
        return {'status':status,'files':[{k:v[k] for k in ('usage','source_name','format','sha256','size_bytes')} for v in files],
                'total_bytes':sum(v['size_bytes'] for v in files)}

    def _blob(self, owner, value):
        path = self._path(owner,'blobs',value['sha256'])
        if path.exists():
            if path.stat().st_size!=value['size_bytes'] or digest(path.read_bytes())!=value['sha256']:
                raise ValueError('已归档原文件校验失败，请保留文件并检查工作区')
        else:
            with self.store.connect() as db:
                size = db.execute('SELECT COALESCE(SUM(size_bytes),0) FROM source_archive_blobs WHERE owner=?',(owner,)).fetchone()[0]
            if size+value['size_bytes']>QUOTA:
                raise ValueError('原文件归档已达到1 GiB本机容量上限')
            atomic(path,value['data'])
        with self.store.connect() as db:
            db.execute('INSERT OR IGNORE INTO source_archive_blobs VALUES (?,?,?)',(owner,value['sha256'],value['size_bytes']))

    def prepare(self, owner, checked, capture, accept_valid_only):
        """Durable intent precedes snapshot publication; no accepted snapshot yet."""
        if capture['owner']!=owner:
            raise PermissionError('原文件不在当前授权范围')
        report = checked['metadata']['report']
        if report['fatal'] or report['invalid_rows'] and not accept_valid_only:
            raise ValueError('请先通过参考质量检查，再保存原文件')
        quality = json.dumps(report,ensure_ascii=False,indent=2).encode('utf-8')
        rows = ''.join(json.dumps(r,ensure_ascii=False,separators=(',',':'))+'\n' for r in checked['records']).encode('utf-8')
        manifest = {'contract':'reference_source_archive_v1','owner':owner,'snapshot_id':checked['snapshot_id'],
                    **self._summary_files(capture['files'],'archived'),
                    'input_records_sha256':capture['records_sha256'],'settings':capture['settings'],
                    'columns':capture.get('columns',{}),
                    'input_provenance':capture['provenance'],
                    'binding':{'records_sha256':digest(rows),'quality_report_sha256':digest(quality),
                               'schema_hash':checked['metadata']['schema_hash']},
                    'processing':{**{k:checked['metadata'][k] for k in ('importer_sha256','feature_code_sha256','observation_validator_sha256')},
                                  'archive_implementation_sha256':IMPLEMENTATION_SHA},
                    'retained_rows':len(checked['records']),'excluded_rows':report['invalid_rows'],
                    'accepted_valid_only':bool(accept_valid_only)}
        revision = canonical_hash(manifest)
        intent = {'revision':revision,'manifest':manifest,'prepared_at':time.time()}
        content = json.dumps(intent,ensure_ascii=False).encode('utf-8')
        if len(content)>MAX_FILE:
            raise ValueError('原文件导入记录超过8 MB，请拆分导入')
        with self.lock:
            for value in capture['files']:
                self._blob(owner,value)
            path = self._path(owner,'intents',revision)
            if path.exists():
                if path.stat().st_size>MAX_FILE:
                    raise ValueError('原文件归档记录校验失败')
                existing=json.loads(path.read_text(encoding='utf-8'))
                if existing.get('revision')!=revision or existing.get('manifest')!=manifest:
                    raise ValueError('原文件归档记录校验失败')
                intent=existing
            else:
                atomic(path,content)
        return intent

    def publish(self, owner, intent):
        manifest, revision = intent['manifest'], intent['revision']
        if manifest['owner']!=owner or canonical_hash(manifest)!=revision:
            raise ValueError('原文件归档记录校验失败')
        prepared_at=intent.get('prepared_at')
        if type(prepared_at) not in (int,float) or not math.isfinite(prepared_at) or prepared_at<=0:
            raise ValueError('原文件归档记录校验失败')
        with self.store.connect() as db:
            row = db.execute('SELECT manifest_json FROM dataset_snapshots WHERE owner=? AND snapshot_id=?',(owner,manifest['snapshot_id'])).fetchone()
            if row is None:
                return False
            snapshot = json.loads(row[0])
            if any(snapshot.get(k)!=v for k,v in manifest['binding'].items()):
                raise ValueError('原文件导入记录与参考版本不一致')
            db.execute('INSERT OR IGNORE INTO reference_source_archives VALUES (?,?,?,?,?)',
                       (owner,manifest['snapshot_id'],revision,json.dumps(manifest,ensure_ascii=False),prepared_at))
        return True

    def recover(self, owner):
        folder = self.root/canonical_hash({'owner':owner})/'intents'
        warnings = []
        # Only this owner's small intent metadata, never NMR or reference rows.
        for path in sorted(folder.glob('*.json')):
            try:
                if path.is_symlink() or not path.resolve().is_relative_to(self.root) or path.stat().st_size>MAX_FILE:
                    raise ValueError('原文件提交记录路径或大小无效')
                intent = json.loads(path.read_text(encoding='utf-8'))
                if path.stem!=intent['revision']:
                    raise ValueError('原文件提交记录标识不一致')
                self.publish(owner,intent)
            except (ValueError, KeyError, OSError) as error:
                warnings.append({'source':'reference source archive','message':str(error)})
        return warnings

    def get(self, owner, snapshot_id, revision=None):
        with self.store.connect() as db:
            snapshot = db.execute('SELECT manifest_json FROM dataset_snapshots WHERE owner=? AND snapshot_id=?',(owner,snapshot_id)).fetchone()
            if snapshot is None:
                raise PermissionError('参考不在当前授权范围')
            rows = db.execute('SELECT revision,manifest_json,created_at FROM reference_source_archives WHERE owner=? AND snapshot_id=? ORDER BY created_at DESC,revision', (owner,snapshot_id)).fetchall()
        if not rows:
            if revision is not None:
                raise ValueError('原文件归档版本不存在')
            return {'snapshot_id':snapshot_id,'name':json.loads(snapshot[0])['name'],'status':'unavailable','files':[],'versions':[]}
        row = next((v for v in rows if v['revision']==revision),None) if revision else rows[0]
        if row is None:
            raise ValueError('原文件归档版本不存在')
        manifest = json.loads(row[1])
        if canonical_hash(manifest)!=row[0] or manifest['owner']!=owner or manifest['snapshot_id']!=snapshot_id:
            raise ValueError('原文件归档记录校验失败')
        snapshot = json.loads(snapshot[0])
        if any(snapshot.get(k)!=v for k,v in manifest['binding'].items()):
            raise ValueError('原文件导入记录与参考版本不一致')
        return {**manifest,'revision':row[0],'name':snapshot['name'],'created_at':row[2],
                'versions':[{'revision':v[0],'created_at':v[2]} for v in rows]}

    def download(self, owner, snapshot_id, usage, revision):
        manifest = self.get(owner,snapshot_id,revision)
        value = next((v for v in manifest['files'] if v['usage']==usage),None)
        if value is None:
            raise ValueError('这份参考没有该原文件')
        path = self._path(owner,'blobs',value['sha256'])
        try:
            if path.stat().st_size!=value['size_bytes'] or value['size_bytes']>MAX_FILE:
                raise ValueError('已归档原文件校验失败，请保留文件并检查工作区')
            content = path.read_bytes()
        except OSError:
            raise ValueError('已归档原文件缺失，请检查工作区') from None
        if digest(content)!=value['sha256']:
            raise ValueError('已归档原文件校验失败，请保留文件并检查工作区')
        return content, filename(value['source_name'])

    def summary(self, owner, snapshot_id):
        try:
            value=self.get(owner,snapshot_id)
            return self._summary_files(value['files'],value['status'])
        except ValueError as error:
            return {'status':'invalid','files':[],'reason':str(error)}
