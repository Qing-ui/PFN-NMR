"""Prepared annotation vocabularies; choosing classes never relabels a snapshot."""
from __future__ import annotations

import json
from pathlib import Path

from .features import canonical_hash
from .store import ROLES, file_hash

ANNOTATION_IMPLEMENTATION_SHA = file_hash(Path(__file__))
ANNOTATION_INDEX_VERSION = 'explicit-annotation-catalog-v1'
UNKNOWN = '__unknown_annotation__'


def validate_paths(value, fields):
    """Paths group explicit class IDs for browsing; they do not generate labels."""
    if not isinstance(value, dict) or not set(value) <= set(fields):
        raise ValueError('category_paths需按已有标签字段登记分类路径')
    result = {}
    for field, paths in value.items():
        if not isinstance(paths, dict) or not set(paths) <= set(fields[field]):
            raise ValueError('分类路径中的类别ID必须出现在对应标签字段中')
        result[field] = {}
        for class_id, path in paths.items():
            if (not isinstance(path, list) or len(path) > 8 or
                any(not isinstance(p, str) or not p.strip() or len(p) > 100 for p in path)):
                raise ValueError('分类路径应为最多8级、每级1至100字的名称数组')
            result[field][class_id] = list(path)
    return result


class AnnotationCatalogs:
    def __init__(self, store):
        self.store = store
        with store.connect() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS annotation_catalogs (
                snapshot_id TEXT NOT NULL REFERENCES dataset_snapshots(snapshot_id),
                field TEXT NOT NULL, owner TEXT NOT NULL, catalog_json TEXT NOT NULL,
                catalog_hash TEXT NOT NULL, PRIMARY KEY(snapshot_id,field))''')

    def prepare(self, owner, snapshot, records, category_paths=None):
        """Import/admin preparation only, using already validated frozen records."""
        if snapshot['owner'] != owner:
            raise PermissionError('参考快照不属于当前工作区')
        self.store.require_ready(owner, snapshot['block_id'])
        paths = category_paths or {}
        prepared = []
        for field in snapshot['report']['label_fields']:
            known = sorted({r['labels'][field] for r in records if field in r['labels']})
            if UNKNOWN in known:
                raise ValueError('标签ID使用了保留值')
            labels = [r['labels'].get(field, UNKNOWN) for r in records]
            block = self.store.register_labels(owner=owner, source_block_id=snapshot['block_id'],
                labels=labels, vocabulary=[*known, UNKNOWN], provenance={
                    'label_rule':'explicit_annotation', 'label_field':field,
                    'snapshot_id':snapshot['snapshot_id'], 'annotation_code_sha256':ANNOTATION_IMPLEMENTATION_SHA})
            if not self.store.readiness(owner, block)['ready']:
                self.store.verify(owner, block)
            support = self.store.target_report(owner, block, known)
            examples = {}
            for record, label in zip(records, labels):
                if record['role'] == 'context' and label != UNKNOWN:
                    examples.setdefault(label, record['sample_id'])
            catalog = {'index_version':ANNOTATION_INDEX_VERSION, 'owner':owner,
                'snapshot_id':snapshot['snapshot_id'], 'field':field, 'block_id':block,
                'source_block_id':snapshot['block_id'], 'records_sha256':snapshot['records_sha256'],
                'annotation_code_sha256':ANNOTATION_IMPLEMENTATION_SHA,
                'unknown_rows':labels.count(UNKNOWN), 'classes':[
                    {'id':c, 'path':paths.get(field, {}).get(c, []),
                     'rows':{r:support['rows'][r][c] for r in ROLES},
                     'groups':{r:support['groups'][r][c] for r in ROLES},
                     'representative_id':examples.get(c)} for c in known]}
            with self.store.connect() as db:
                db.execute('INSERT OR REPLACE INTO annotation_catalogs VALUES (?,?,?,?,?)',
                    (snapshot['snapshot_id'], field, owner, json.dumps(catalog, ensure_ascii=False), canonical_hash(catalog)))
            prepared.append(field)
        return prepared

    def get(self, owner, snapshot, field):
        if snapshot['owner'] != owner:
            raise PermissionError('参考快照不属于当前工作区')
        if not isinstance(field, str) or field not in snapshot['report']['label_fields']:
            raise ValueError('请选择该快照已有的标签字段')
        with self.store.connect() as db:
            row = db.execute('SELECT catalog_json,catalog_hash FROM annotation_catalogs WHERE snapshot_id=? AND field=? AND owner=?',
                (snapshot['snapshot_id'], field, owner)).fetchone()
        if row is None:
            raise ValueError('该标签字段尚未准备索引，请在数据库准备阶段升级；选择类别不会临时扫描参考库')
        value = json.loads(row['catalog_json'])
        if (canonical_hash(value) != row['catalog_hash'] or value['index_version'] != ANNOTATION_INDEX_VERSION or
            value['owner'] != owner or value['snapshot_id'] != snapshot['snapshot_id'] or value['field'] != field or
            value['source_block_id'] != snapshot['block_id'] or value['records_sha256'] != snapshot['records_sha256']):
            raise ValueError('类别目录与冻结快照不一致，请显式重新准备索引')
        self.store.require_ready(owner, value['source_block_id'])
        self.store.require_ready(owner, value['block_id'])
        return {**value, 'catalog_hash':row['catalog_hash'], 'ready':True, 'runtime_full_scan':False}
