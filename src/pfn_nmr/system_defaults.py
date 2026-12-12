"""Installed defaults and prepared support only; never prepare on a read."""
from __future__ import annotations

import json
from rdkit import rdBase

from .chemistry import MATCHER_IMPLEMENTATION_SHA
from .features import canonical_hash
from .structural_index import IMPLEMENTATION_SHA


def structural_defaults(workbench, owner='local'):
    path = workbench.root / 'configs/system-task-defaults.json'
    result = {'status': 'unavailable', 'snapshot_id': None, 'targets': [],
              'model_id': 'official_tabpfn3', 'variant': 'full', 'estimators': 1,
              'probability_method': 'raw', 'decision': None,
              'reason': '系统参考尚未安装，请检查项目数据配置。'}
    if not path.is_file():
        return result
    try:
        config = json.loads(path.read_text(encoding='utf-8'))
        if config.get('schema_version') != 1:
            raise ValueError('系统任务默认配置版本无效')
        index = workbench.compiler.structural_index
        snapshot, source = index.source(owner, config['snapshot_id'])
        items = []
        # The system catalogue contains both the original six chemistry
        # examples and the installed scaffold library.  All system supplied
        # definitions must be evaluated against the prepared index; limiting
        # this report to the historical examples made the UI look as if users
        # had to import their own structures before a task could run.
        system_targets = [target for target in workbench.library.list(owner)
                          if target.get('owner') == 'builtin' and target.get('visible', True)]
        for target in system_targets:
            binding = {**source, 'target_revision': target['revision'],
                       'matcher': MATCHER_IMPLEMENTATION_SHA,
                       'implementation': IMPLEMENTATION_SHA, 'rdkit': rdBase.rdkitVersion}
            definition = workbench.library.get(owner, target['revision'])
            item = index.cached(owner, binding, canonical_hash(definition))
            items.append({'revision': target['revision'], 'prepared': bool(item),
                          'context_ready': bool(item and item['preflight']['context_ready']),
                          'context_support': item['preflight']['rows']['context'] if item else None})
        result.update(status='ready' if all(t['prepared'] for t in items) and items else 'preparation_required',
                      snapshot_id=snapshot['snapshot_id'], reference_name=snapshot['name'],
                      reference_rows=snapshot['report']['valid_rows'],
                      source_kind=snapshot['source_kind'], counts=snapshot['report']['counts'],
                      profile_id=config['profile_id'], profile_sha256=canonical_hash(config),
                      targets=items, reason='当前系统参考为本机验证样本，覆盖范围有限。')
    except (KeyError, ValueError, OSError) as error:
        result['reason'] = '系统参考不可用：' + str(error)
    return result
