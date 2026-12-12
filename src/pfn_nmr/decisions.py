"""Independent structural-event decisions, with explicit holdout-only thresholds."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .features import canonical_hash
from .store import file_hash
from .calibration import upstream_manifest, IMPLEMENTATION_SHA as UPSTREAM_ADAPTER_SHA

IMPLEMENTATION_SHA = file_hash(Path(__file__))
MIN_GROUPS = 2
MAX_ROWS = 512
METRICS = ('f1', 'accuracy', 'balanced_accuracy')


def configuration(value=None):
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError('结构判定设置需为对象')
    method = value.get('method')
    if method == 'none' and set(value) == {'method'}:
        return None
    if method == 'fixed' and set(value) == {'method', 'threshold'}:
        threshold = value['threshold']
        if type(threshold) not in (int, float) or not np.isfinite(threshold) or not 0 <= threshold <= 1:
            raise ValueError('固定阈值必须是0至1之间的有限数值')
        return {'method': 'fixed', 'threshold': float(threshold)}
    if method == 'official' and set(value) == {'method', 'metric'} and value['metric'] in METRICS:
        return {'method': 'official', 'metric': value['metric']}
    raise ValueError('结构判定只支持固定阈值或官方F1／accuracy／balanced_accuracy优化')


def support(report):
    rows = report['rows']['calibration']
    groups = report['groups']['calibration']
    count = sum(rows.values())
    eligible = all(groups.get(c, 0) >= MIN_GROUPS for c in ('absent', 'present'))
    return {'eligible': eligible, 'positive_rows': rows.get('present', 0),
            'negative_rows': rows.get('absent', 0), 'positive_groups': groups.get('present', 0),
            'negative_groups': groups.get('absent', 0), 'rows': count,
            'budget_ready': count <= MAX_ROWS,
            'reason': '' if eligible else f'独立Calibration阳性和阴性各需至少{MIN_GROUPS}个结构组；保留0.5',
            'minimum_groups_per_sign': MIN_GROUPS, 'max_rows': MAX_ROWS}


def binary_metrics(y, probability, threshold):
    validate_threshold(threshold)
    y, p = np.asarray(y), np.asarray(probability)
    if y.ndim != 1 or p.shape != y.shape or not np.isin(y, [0, 1]).all() or not np.isfinite(p).all() or (p < 0).any() or (p > 1).any():
        raise ValueError('二分类评分只接受已知0／1标签与对应概率')
    if not len(y):
        return {'rows': 0, 'positive_rows': 0, 'negative_rows': 0, 'accuracy': None,
                'precision': None, 'recall': None, 'f1': None, 'balanced_accuracy': None,
                'tp': 0, 'fp': 0, 'tn': 0, 'fn': 0}
    predicted = p >= threshold
    actual = y == 1
    tp, fp = int((predicted & actual).sum()), int((predicted & ~actual).sum())
    tn, fn = int((~predicted & ~actual).sum()), int((~predicted & actual).sum())
    precision = tp / (tp + fp) if tp + fp else 0.
    recall = tp / (tp + fn) if tp + fn else 0.
    rates = ([recall] if tp + fn else []) + ([tn / (tn + fp)] if tn + fp else [])
    return {'rows': len(y), 'positive_rows': tp + fn, 'negative_rows': tn + fp,
            'accuracy': (tp + tn) / len(y), 'precision': precision, 'recall': recall,
            'f1': 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0.,
            'balanced_accuracy': float(np.mean(rates)), 'tp': tp, 'fp': fp, 'tn': tn, 'fn': fn}


def aggregate(reports):
    counts = {key: sum(r[key] for r in reports) for key in ('tp', 'fp', 'tn', 'fn')}
    tp, fp, tn, fn = [counts[key] for key in ('tp', 'fp', 'tn', 'fn')]
    valid = [r for r in reports if r['rows']]
    return {**counts, 'known_label_pairs': tp + fp + tn + fn, 'scored_targets': len(valid),
            'macro_f1': float(np.mean([r['f1'] for r in valid])) if valid else None,
            'micro_f1': (2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0.) if valid else None}


def validate_threshold(value):
    if type(value) not in (int, float) or not np.isfinite(value) or not 0 <= value <= 1:
        raise ValueError('已保存结构阈值无效')


class ThresholdStates:
    def __init__(self, store):
        self.store = store
        with store.connect() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS threshold_states (
                owner TEXT NOT NULL, binding_hash TEXT NOT NULL, artifact_id TEXT NOT NULL,
                artifact_json TEXT NOT NULL, PRIMARY KEY(owner,binding_hash))''')

    def binding(self, owner, task_id, session, policy, pipeline_sha):
        spec = self.store.task(owner, task_id)
        self.store.require_ready(owner, spec['block_id'])
        if spec['targets'] != ['absent', 'present'] or session.classes != spec['targets']:
            raise ValueError('结构阈值只适用于固定absent／present顺序的独立事件')
        with self.store.connect() as db:
            block = self.store._block(db, owner, spec['block_id'])
        return {'owner': owner, 'task_id': task_id, 'classes': session.classes,
                'session_fingerprint': session.fingerprint, 'policy': policy, 'probability_policy': 'raw',
                'source': {k: block[k] for k in ('block_id', 'snapshot', 'schema_hash', 'matrix_sha256')},
                'membership_sha256': json.loads(block['manifest_json'])['index_hash'],
                'implementation_sha256': IMPLEMENTATION_SHA, 'pipeline_sha256': pipeline_sha,
                'upstream_adapter_sha256': UPSTREAM_ADAPTER_SHA, 'upstream': upstream_manifest(),
                'minimum_groups_per_sign': MIN_GROUPS, 'max_rows': MAX_ROWS}

    def load(self, owner, binding):
        if binding.get('owner') != owner:
            raise PermissionError('阈值状态不在当前授权范围')
        with self.store.connect() as db:
            row = db.execute('SELECT artifact_id,artifact_json FROM threshold_states WHERE owner=? AND binding_hash=?',
                             (owner, canonical_hash(binding))).fetchone()
        if row is None:
            return None
        state = json.loads(row['artifact_json'])
        if state.get('binding') != binding or canonical_hash(state) != row['artifact_id']:
            raise ValueError('阈值状态校验失败，禁止静默重拟合')
        validate_threshold(state.get('threshold'))
        return {**state, 'artifact_id': row['artifact_id'], 'reuse': 'reused'}

    def fit_or_load(self, owner, task_id, session, context, policy, pipeline_sha, *, batch_loader=None):
        policy = configuration(policy)
        if policy is None or policy['method'] != 'official':
            raise ValueError('只有显式官方阈值策略可以拟合')
        info = support(self.store.preflight(owner, task_id))
        if info['eligible'] and not info['budget_ready']:
            raise ValueError(f'独立Calibration超过本机{MAX_ROWS}行预算，需明确调整划分')
        binding = self.binding(owner, task_id, session, policy, pipeline_sha)
        saved = self.load(owner, binding)
        if saved:
            return saved
        state = {'binding': binding, 'threshold': .5, 'support': info,
                 'status': 'fallback_insufficient_support', 'calibration_metrics': None,
                 'fit_role': 'calibration', 'evaluation_used_for_selection': False, 'schema_version': 1}
        if info['eligible']:
            calibration = batch_loader() if batch_loader else self.store.batch(owner, task_id, 'calibration')
            if set(context['groups']) & set(calibration['groups']):
                raise ValueError('Calibration与Context结构组重叠，禁止阈值拟合')
            if calibration['classes'] != ['absent', 'present']:
                raise ValueError('阈值校准词表顺序不一致')
            for label in (0, 1):
                groups = {g for g, y in zip(calibration['groups'], calibration['y']) if y == label}
                if len(groups) < MIN_GROUPS:
                    raise ValueError('阈值校准结构组支持与预建统计不一致')
            probability = session.predict(calibration['X'], schema_hash=calibration['schema_hash'])[:, 1]
            from tabpfn.inference_tuning import find_optimal_classification_threshold_single_class
            searched = float(find_optimal_classification_threshold_single_class(
                metric_name=policy['metric'], y_true=calibration['y'], y_pred_probas=probability))
            validate_threshold(searched)
            baseline = binary_metrics(calibration['y'], probability, .5)
            tuned = binary_metrics(calibration['y'], probability, searched)
            improves = tuned[policy['metric']] > baseline[policy['metric']]
            state.update(threshold=searched if improves else .5, searched_threshold=searched,
                status='optimized' if improves else 'fixed_baseline_retained',
                calibration_metrics={'fixed_0_5': baseline, 'selected': tuned if improves else baseline},
                calibration_members_sha256=canonical_hash({'sample_ids': calibration['sample_ids'],
                    'groups': calibration['groups'], 'y': calibration['y'].tolist()}))
        artifact_id = canonical_hash(state)
        with self.store.connect() as db:
            db.execute('INSERT OR IGNORE INTO threshold_states VALUES (?,?,?,?)',
                (owner, canonical_hash(binding), artifact_id, json.dumps(state, ensure_ascii=False, allow_nan=False)))
        saved = self.load(owner, binding)
        if saved['artifact_id'] != artifact_id:
            raise ValueError('相同绑定产生不同阈值状态，需检查确定性')
        return {**saved, 'reuse': 'fitted'}
