"""Explicit, grouped holdout calibration using the pinned upstream native logits API.

No sklearn/calibration wrapper, internal random split, Query labels or feature refit.
The small immutable state is reusable only with the exact Context/session/source.
"""
from __future__ import annotations

import importlib.metadata
import json
import warnings
from pathlib import Path

import numpy as np

from .features import canonical_hash
from .store import file_hash

METHOD = 'official_temperature'
MIN_GROUPS = 2
MAX_ROWS = 512
IMPLEMENTATION_SHA = file_hash(Path(__file__))
UPSTREAM_FILES = {
    'tabpfn/inference_tuning.py': '70dad0d5da45c3eba3410f344eb0ff75ea48741a9fcbc6e271e0ebfdf2c0f445',
    'tabpfn/classifier.py': 'ca95684166c6b5d8110e228fd8c7a64860fafa10e27aa897521e76e58e7d3a60',
}


def method_name(value='raw'):
    if value not in ('raw', METHOD):
        raise ValueError('概率处理方式无效；可选原始概率或已验证的官方温度校准')
    return value


def upstream_manifest():
    """Metadata/source check without importing torch into the web service."""
    dist = importlib.metadata.distribution('tabpfn')
    if dist.version != '8.0.8':
        raise ValueError('官方温度校准要求锁定的 tabpfn 8.0.8')
    actual = {name: file_hash(Path(dist.locate_file(name))) for name in UPSTREAM_FILES}
    if actual != UPSTREAM_FILES:
        raise ValueError('官方温度校准源码与已核验版本不符，需重新验证')
    return {'package': 'tabpfn', 'version': dist.version, 'source_sha256': actual,
            'dependencies': {name: importlib.metadata.version(name) for name in
                ('tabpfn', 'torch', 'numpy', 'scikit-learn', 'scipy')},
            'search': 'find_optimal_temperature', 'conversion': 'TabPFNClassifier.logits_to_probabilities',
            'source_url': 'https://github.com/PriorLabs/TabPFN/blob/v8.0.8/src/tabpfn/inference_tuning.py'}


def eligibility(report, targets, *, multilabel=False):
    """Only materialized counts: no feature or membership reads in HTTP preview."""
    reasons = []
    if multilabel:
        reasons.append('独立多标签温度与阈值适配尚未验证，当前使用原始概率')
    elif len(targets) > 160:
        reasons.append('ManyClass的编码聚合尚未接入原生logits温度校准，当前使用原始概率')
    rows = report.get('rows', {}).get('calibration', {}) if not multilabel else {}
    groups = report.get('groups', {}).get('calibration', {}) if not multilabel else {}
    missing = [t for t in targets if groups.get(t, 0) < MIN_GROUPS] if not multilabel else []
    if missing:
        reasons.append(f'{len(missing)}个类别的独立Calibration结构组少于{MIN_GROUPS}个')
    count = sum(rows.get(t, 0) for t in targets)
    if count > MAX_ROWS:
        reasons.append(f'本机校准预算为{MAX_ROWS}行；当前{count}行，需另建明确的校准划分')
    return {'method': METHOD, 'available': not reasons, 'reasons': reasons,
            'rows': count, 'groups': {t: groups.get(t, 0) for t in targets},
            'minimum_groups_per_class': MIN_GROUPS, 'max_rows': MAX_ROWS,
            'fit_role': 'calibration', 'selection_metric': 'log_loss',
            'evaluation_used_for_selection': False, 'threshold_policy': 'none'}


def metrics(y, probabilities, classes):
    from sklearn.metrics import accuracy_score, balanced_accuracy_score, f1_score, log_loss
    p = np.asarray(probabilities, dtype=np.float64)
    y = np.asarray(y)
    validate_probabilities(p, len(y), len(classes))
    p = p / p.sum(axis=1, keepdims=True)
    if not len(y) or y.ndim != 1 or not np.issubdtype(y.dtype, np.integer) or not np.isin(y, np.arange(len(classes))).all():
        raise ValueError('评分标签与固定类别空间不一致')
    predicted = p.argmax(axis=1)
    one_hot = np.eye(len(classes))[y]
    return {'rows': len(y), 'accuracy': float(accuracy_score(y, predicted)),
            'balanced_accuracy': float(balanced_accuracy_score(y, predicted)),
            'macro_f1': float(f1_score(y, predicted, average='macro', labels=range(len(classes)), zero_division=0)),
            'log_loss': float(log_loss(y, p, labels=range(len(classes)))),
            'brier': float(np.mean(np.sum((p - one_hot) ** 2, axis=1))),
            'support': {c: int((y == i).sum()) for i, c in enumerate(classes)}}


def validate_probabilities(probabilities, rows, columns):
    p = np.asarray(probabilities)
    if p.shape != (rows, columns) or not np.isfinite(p).all() or (p < 0).any() or (p > 1).any() or not np.allclose(p.sum(axis=1), 1, atol=1e-5):
        raise ValueError('官方概率转换输出无效')
    return p


def predict_logits(session, matrix):
    if not session.prepared or session.manyclass:
        raise ValueError('当前校准仅支持已固定Context的原生TabPFN分类器')
    logits = np.asarray(session.clf.predict_raw_logits(session.state.transform(matrix)))
    if logits.shape != (session.estimators, len(matrix), len(session.classes)) or not np.isfinite(logits).all():
        raise ValueError('官方原始logits形状或数值不符')
    return logits


def convert_logits(session, logits, temperature):
    # This is the exact upstream conversion used by its own calibration search.
    result = session.clf.logits_to_probabilities(raw_logits=logits,
        softmax_temperature=temperature, average_before_softmax=session.clf.average_before_softmax,
        balance_probabilities=session.clf.balance_probabilities).float().detach().cpu().numpy()
    return validate_probabilities(result, logits.shape[1], len(session.classes))


class CalibrationStates:
    def __init__(self, store):
        self.store = store
        with store.connect() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS calibration_states (
                binding_hash TEXT NOT NULL, owner TEXT NOT NULL,
                artifact_id TEXT NOT NULL, artifact_json TEXT NOT NULL,
                PRIMARY KEY(owner,binding_hash))''')

    def binding(self, owner, task_id, session):
        spec = self.store.task(owner, task_id)
        self.store.require_ready(owner, spec['block_id'])
        with self.store.connect() as db:
            block = self.store._block(db, owner, spec['block_id'])
        return {'owner': owner, 'task_id': task_id, 'context_session': session.fingerprint,
                'classes': session.classes, 'source': {k: block[k] for k in
                    ('block_id', 'snapshot', 'schema_hash', 'matrix_sha256')},
                'membership_sha256': json.loads(block['manifest_json'])['index_hash'],
                'method': METHOD, 'implementation_sha256': IMPLEMENTATION_SHA,
                'upstream': upstream_manifest(), 'minimum_groups_per_class': MIN_GROUPS,
                'max_rows': MAX_ROWS}

    def load(self, owner, binding):
        if binding.get('owner') != owner:
            raise PermissionError('校准状态不在当前授权范围')
        with self.store.connect() as db:
            row = db.execute('SELECT artifact_id,artifact_json FROM calibration_states WHERE owner=? AND binding_hash=?',
                             (owner, canonical_hash(binding))).fetchone()
        if row is None:
            return None
        state = json.loads(row['artifact_json'])
        if canonical_hash(state) != row['artifact_id'] or state.get('binding') != binding:
            raise ValueError('校准状态校验失败，不能静默重拟合或复用')
        temperature = state.get('temperature')
        if type(temperature) not in (float, int) or not np.isfinite(temperature) or temperature <= 0:
            raise ValueError('已保存温度参数无效')
        return {**state, 'artifact_id': row['artifact_id'], 'reuse': 'reused'}

    def fit_or_load(self, owner, task_id, session, context, *, batch_loader=None):
        report = eligibility(self.store.preflight(owner, task_id), session.classes)
        if not report['available']:
            raise ValueError('；'.join(report['reasons']))
        binding = self.binding(owner, task_id, session)
        saved = self.load(owner, binding)
        if saved is not None:
            return saved
        calibration = batch_loader() if batch_loader is not None else self.store.batch(owner, task_id, 'calibration')
        if set(calibration['groups']) & set(context['groups']):
            raise ValueError('Calibration与Context结构组重叠，禁止拟合')
        if calibration['classes'] != session.classes or set(calibration['y']) != set(range(len(session.classes))):
            raise ValueError('Calibration必须覆盖固定输出词表')
        for i in range(len(session.classes)):
            if len({g for g, y in zip(calibration['groups'], calibration['y']) if y == i}) < MIN_GROUPS:
                raise ValueError('Calibration独立结构组支持不足')
        logits = predict_logits(session, calibration['X'])
        default = float(session.clf.softmax_temperature_)
        raw = convert_logits(session, logits, default)
        from tabpfn.inference_tuning import find_optimal_temperature
        with warnings.catch_warnings():
            # Pinned upstream uses sklearn's deprecated argument name. Suppress
            # this exact deprecation only, not numerical or data-quality warnings.
            warnings.filterwarnings('ignore', message='`y_pred` was renamed to `y_proba`.*',
                category=FutureWarning, module=r'sklearn\.metrics\._classification')
            temperature = float(find_optimal_temperature(raw_logits=logits, y_true=calibration['y'],
                logits_to_probabilities_fn=lambda values, t: convert_logits(session, values, t),
                current_default_temperature=default))
        calibrated = convert_logits(session, logits, temperature)
        # The upstream grid does not include every model's default temperature.
        # Include the unchanged baseline as an explicit candidate; never force harm
        # even on the calibration selection data. No Evaluation data enters this.
        raw_metrics = metrics(calibration['y'], raw, session.classes)
        fitted_metrics = metrics(calibration['y'], calibrated, session.classes)
        fallback = fitted_metrics['log_loss'] >= raw_metrics['log_loss']
        selected = default if fallback else temperature
        state = {'binding': binding, 'temperature': selected, 'searched_temperature': temperature,
                 'default_temperature': default, 'selection': 'raw_baseline_retained' if fallback else 'grid_selected',
                 'calibration_members_sha256': canonical_hash({'ids': calibration['sample_ids'],
                     'groups': calibration['groups'], 'y': calibration['y'].tolist()}),
                 'calibration_rows': len(calibration['y']), 'calibration_groups': len(set(calibration['groups'])),
                 'calibration_metrics': {'raw': raw_metrics, 'selected': raw_metrics if fallback else fitted_metrics},
                 'threshold_policy': 'none', 'schema_version': 1}
        artifact_id = canonical_hash(state)
        with self.store.connect() as db:
            db.execute('INSERT OR IGNORE INTO calibration_states VALUES (?,?,?,?)',
                (canonical_hash(binding), owner, artifact_id, json.dumps(state, ensure_ascii=False, allow_nan=False)))
        # Verify the committed content (including a concurrently published state).
        saved = self.load(owner, binding)
        if saved['artifact_id'] != artifact_id:
            raise ValueError('同一绑定产生了不同校准状态，需检查确定性')
        return {**saved, 'reuse': 'fitted'}
