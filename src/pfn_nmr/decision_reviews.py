"""Immutable manual decisions over one completed probability artifact; no fitting."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import math
import time
import uuid
import zipfile
from pathlib import Path

import numpy as np

from .features import canonical_hash

CODE_SHA256 = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
MAX_ARTIFACT_BYTES = 32 * 1024 * 1024


class ReviewConflict(ValueError):
    pass


def _text(value, label):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 100 or any(ord(c) < 32 for c in value):
        raise ValueError(label + '应为1至100字的单行文字')
    return value.strip()


def _threshold(value):
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError('每个目标的判定线必须为0至1的有限数值')
    return float(value)


def _complete_frozen_fragments(classes, definitions):
    if classes != [f'F{i:03d}' for i in range(1, 413)] or not isinstance(definitions,dict):
        return False
    from .fragment_rules import VOCABULARY_SHA256

    return set(definitions)==set(classes) and all(
        definitions[target].get('matching')=='ring_safe_induced_fragment_v1'
        and definitions[target].get('fragment',{}).get('class_id')==target
        and definitions[target]['fragment'].get('vocabulary_sha256')==VOCABULARY_SHA256
        for target in classes
    )


class DecisionReviews:
    def __init__(self, store, source_loader):
        self.store, self.source_loader = store, source_loader
        with store.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS decision_reviews (
                    review_id TEXT PRIMARY KEY, owner TEXT NOT NULL, job_id TEXT NOT NULL,
                    number INTEGER NOT NULL, request_key TEXT NOT NULL, request_digest TEXT NOT NULL,
                    artifact_hash TEXT NOT NULL, artifact_json TEXT NOT NULL,
                    UNIQUE(owner, request_key), UNIQUE(owner, job_id, number)
                );
                CREATE INDEX IF NOT EXISTS decision_reviews_listing ON decision_reviews(owner,job_id,number);
            ''')

    def _source(self, owner, job_id):
        try:
            return self._load_source(owner, job_id)
        except (zipfile.BadZipFile, TypeError, AttributeError, UnicodeDecodeError) as error:
            raise ValueError('原预测工件格式损坏，不能建立判读版本') from error

    def _load_source(self, owner, job_id):
        # The service supplies trusted job metadata and exact bytes, never caller paths.
        job, result_bytes, npz_bytes = self.source_loader(owner, job_id)
        if job.get('id') != job_id:
            raise ValueError('原运行标识不一致')
        if len(result_bytes) > MAX_ARTIFACT_BYTES or len(npz_bytes) > MAX_ARTIFACT_BYTES:
            raise ValueError('原预测工件超出判读预算')
        result = json.loads(result_bytes)
        if job.get('status') != 'succeeded' or result.get('status') != 'passed':
            raise ValueError('只能判读成功完成的运行')
        if result.get('target_kind') != 'multilabel' or result.get('implementation') != 'independent_binary_tasks' or result.get('calibration_fitted'):
            raise ValueError('当前只支持独立结构目标的原概率判读')
        if job.get('mode') not in ('query', 'evaluation'):
            raise ValueError('原运行用途无效')
        classes = result.get('classes')
        if (not isinstance(classes,list) or not classes or classes!=job.get('targets')
            or any(not isinstance(c,str) or not c.strip() for c in classes) or len(set(classes))!=len(classes)
            or len(classes)>16 and not _complete_frozen_fragments(classes,result.get('definitions'))):
            raise ValueError('原运行目标顺序不一致')
        with zipfile.ZipFile(io.BytesIO(npz_bytes)) as archive:
            entries=archive.infolist()
            if len(entries) > 16 or len({i.filename for i in entries}) != len(entries) or sum(i.file_size for i in entries) > MAX_ARTIFACT_BYTES:
                raise ValueError('原概率矩阵超出判读预算')
        with np.load(io.BytesIO(npz_bytes), allow_pickle=False) as archive:
            ids, stored_classes, p = archive['sample_ids'], archive['classes'], archive['probabilities']
            if ids.ndim != 1 or ids.dtype.kind != 'U' or stored_classes.ndim != 1 or stored_classes.dtype.kind != 'U' or stored_classes.tolist() != classes:
                raise ValueError('原概率的行列标识无效')
            sample_ids = ids.tolist()
            if not 1 <= len(ids) <= 5000 or len(set(sample_ids)) != len(ids) or any(not i.strip() for i in sample_ids):
                raise ValueError('原样品标识重复、为空或超过5000条')
            if type(result.get('rows')) is not int or result['rows'] != len(ids) or job.get('input_count') != len(ids):
                raise ValueError('原运行样品数与概率矩阵不一致')
            if p.shape != (len(ids), len(classes)) or p.dtype.kind not in 'fiu' or not np.isfinite(p).all() or (p < 0).any() or (p > 1).any():
                raise ValueError('原概率矩阵形状或数值无效')
            original, baseline = None, None
            if result.get('decisions'):
                per_target = result['decisions']['per_target']
                if set(per_target) != set(classes):
                    raise ValueError('原判定线与目标不一致')
                baseline = [_threshold(per_target[c]['threshold']) for c in classes]
                original = archive['decisions']
                if original.shape != p.shape or original.dtype.kind not in 'iu' or not np.isin(original, [0, 1]).all():
                    raise ValueError('原判定矩阵无效')
                # Match the worker's stored hard decisions without rewriting them.
                original = original.astype(np.uint8)
                if not np.array_equal(original, p.astype(np.float64) >= np.asarray(baseline, dtype=np.float64)):
                    raise ValueError('原判定与已保存概率及判定线不一致')
        binding = dict(job_id=job_id, case=job.get('case'), mode=job['mode'], classes=classes,
            rows=len(sample_ids), execution_fingerprint=result.get('execution_fingerprint'),
            result_sha256=hashlib.sha256(result_bytes).hexdigest(),
            predictions_sha256=hashlib.sha256(npz_bytes).hexdigest(),
            job_binding_sha256=canonical_hash({k: job.get(k) for k in ('id', 'case', 'mode', 'targets', 'input_count', 'request_digest', 'model_binding', 'plan_ref')}))
        return dict(source=binding, source_id=canonical_hash(binding), classes=classes, sample_ids=sample_ids,
            probabilities=p, original=original, original_thresholds=baseline, definitions=result.get('definitions',{}))

    @staticmethod
    def _artifact(row):
        artifact = json.loads(row['artifact_json'])
        if canonical_hash(artifact) != row['artifact_hash'] or any(artifact.get(k) != row[k] for k in ('review_id', 'owner', 'job_id', 'number')):
            raise ValueError('判读工件校验失败，原记录不会被重写')
        return artifact

    @staticmethod
    def _check_source(artifact, source):
        if artifact['source'] != source['source']:
            raise ValueError('原预测工件已变化，不能继续使用这条运行的判读版本')

    @staticmethod
    def _summary(artifact, checksum):
        return {k: artifact[k] for k in ('review_id', 'job_id', 'number', 'name', 'created_at', 'source', 'thresholds', 'counts', 'purpose')} | {'artifact_hash': checksum}

    def list(self, owner, job_id):
        source = self._source(owner, job_id)
        with self.store.connect() as db:
            rows = db.execute('SELECT * FROM decision_reviews WHERE owner=? AND job_id=? ORDER BY number DESC LIMIT 100', (owner, job_id)).fetchall()
            total = db.execute('SELECT COUNT(*) FROM decision_reviews WHERE owner=? AND job_id=?', (owner, job_id)).fetchone()[0]
        items = []
        for row in rows:
            artifact = self._artifact(row)
            self._check_source(artifact, source)
            items.append(self._summary(artifact, row['artifact_hash']))
        return {k: source[k] for k in ('source', 'source_id', 'classes', 'sample_ids', 'original_thresholds')} | {
            'probabilities': source['probabilities'].tolist(), 'items': items, 'total': total}

    def save(self, owner, job_id, body):
        if not isinstance(body, dict) or set(body) != {'name', 'thresholds', 'request_key', 'source_id'}:
            raise ValueError('保存判读需要名称、完整判定线、源版本和请求标识')
        name, key = _text(body['name'], '判读名称'), _text(body['request_key'], '请求标识')
        source = self._source(owner, job_id)
        if body['source_id'] != source['source_id']:
            raise ReviewConflict('原预测源版本不符，请重新打开判读设置')
        thresholds = body['thresholds']
        if not isinstance(thresholds, dict) or set(thresholds) != set(source['classes']):
            raise ValueError('必须为本次全部目标提供判定线，不能省略或加入其他目标')
        ordered = [dict(target_id=c, threshold=_threshold(thresholds[c])) for c in source['classes']]
        digest = canonical_hash(dict(job_id=job_id, name=name, thresholds=ordered, source_id=source['source_id']))
        # float64 matches JSON/JavaScript Number comparison, including float32 boundaries.
        decided = (source['probabilities'].astype(np.float64) >= np.asarray([r['threshold'] for r in ordered], dtype=np.float64)).astype(np.uint8)
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            previous = db.execute('SELECT * FROM decision_reviews WHERE owner=? AND request_key=?', (owner, key)).fetchone()
            if previous:
                if previous['request_digest'] != digest:
                    raise ReviewConflict('同一保存请求内容不同，请使用新的保存请求')
                self._check_source(self._artifact(previous), source)
                return self._full(previous, source)
            latest = db.execute('SELECT * FROM decision_reviews WHERE owner=? AND job_id=? ORDER BY number DESC LIMIT 1', (owner, job_id)).fetchone()
            if latest:
                self._check_source(self._artifact(latest), source)
            artifact = dict(schema_version=1, review_id=uuid.uuid4().hex, owner=owner, job_id=job_id,
                number=latest['number'] + 1 if latest else 1, name=name, created_at=time.time(), source=source['source'],
                thresholds=ordered, shape=list(decided.shape), decisions_bits=base64.b64encode(np.packbits(decided, bitorder='little').tobytes()).decode('ascii'),
                counts=dict(positive_pairs=int(decided.sum()), changed_pairs=int(np.count_nonzero(decided != source['original'])) if source['original'] is not None else None),
                purpose='manual_exploration' if source['source']['mode'] == 'evaluation' else 'manual_query_decisions',
                method='fixed_per_target', implementation_sha256=CODE_SHA256)
            checksum = canonical_hash(artifact)
            db.execute('INSERT INTO decision_reviews VALUES (?,?,?,?,?,?,?,?)', (artifact['review_id'], owner, job_id,
                artifact['number'], key, digest, checksum, json.dumps(artifact, ensure_ascii=False)))
            row = db.execute('SELECT * FROM decision_reviews WHERE review_id=?', (artifact['review_id'],)).fetchone()
            return self._full(row, source)

    def _full(self, row, source):
        artifact = self._artifact(row)
        self._check_source(artifact, source)
        shape = source['probabilities'].shape
        if artifact['shape'] != list(shape):
            raise ValueError('判读行列数量不符')
        bits = base64.b64decode(artifact['decisions_bits'], validate=True)
        size = shape[0] * shape[1]
        if len(bits) != (size + 7) // 8:
            raise ValueError('判读矩阵长度无效')
        unpacked = np.unpackbits(np.frombuffer(bits, dtype=np.uint8), bitorder='little')
        if unpacked[size:].any():
            raise ValueError('判读矩阵填充位无效')
        decisions = unpacked[:size].reshape(shape)
        return self._summary(artifact, row['artifact_hash']) | dict(schema_version=1,
            classes=source['classes'], definitions=source['definitions'], predictions=[dict(sample_id=i, probabilities=p.tolist(), decisions=d.tolist())
                for i, p, d in zip(source['sample_ids'], source['probabilities'], decisions)],
            implementation_sha256=artifact['implementation_sha256'],
            note='手动判读复用原概率；未拟合模型、校准或重新计算独立测试成绩。')

    def get(self, owner, review_id):
        with self.store.connect() as db:
            row = db.execute('SELECT * FROM decision_reviews WHERE review_id=?', (review_id,)).fetchone()
        if row is None:
            raise KeyError('判读版本不存在')
        if row['owner'] != owner:
            raise PermissionError('无权访问该判读版本')
        source = self._source(owner, row['job_id'])
        return self._full(row, source)
