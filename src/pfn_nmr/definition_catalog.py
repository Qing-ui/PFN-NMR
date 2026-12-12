"""Rule metadata and visibility schema upgrade; no reference science preparation."""
from __future__ import annotations
import json
from .fragment_index import validate_definition


def upgrade_visibility(store):
    """Visibility revisions may belong to ordinary OR frozen rules, atomically.

    The old single-table FK prevented hiding frozen rules. Preserve preferences
    and enforce membership in either immutable registry with insertion triggers.
    """
    with store.connect() as db:
        keys = db.execute('PRAGMA foreign_key_list(target_visibility)').fetchall()
        if not keys:
            return False
        if len(keys) != 1 or keys[0]['table'] != 'target_revisions':
            raise ValueError('目标可见性表的约束版本不支持升级')
        db.execute('BEGIN IMMEDIATE')
        db.execute('''CREATE TABLE target_visibility_v2 (
            owner TEXT NOT NULL,revision TEXT NOT NULL,visible INTEGER NOT NULL,
            PRIMARY KEY(owner,revision))''')
        db.execute('INSERT INTO target_visibility_v2 SELECT owner,revision,visible FROM target_visibility')
        db.execute('DROP TABLE target_visibility')
        db.execute('ALTER TABLE target_visibility_v2 RENAME TO target_visibility')
        for name, action in [('insert', 'INSERT'), ('update', 'UPDATE OF revision')]:
            db.execute('''CREATE TRIGGER target_visibility_''' + name + ''' BEFORE ''' + action + ''' ON target_visibility
                WHEN NOT EXISTS(SELECT 1 FROM target_revisions WHERE revision=NEW.revision)
                 AND NOT EXISTS(SELECT 1 FROM frozen_fragment_rules WHERE revision=NEW.revision)
                BEGIN SELECT RAISE(ABORT,'Unknown target revision'); END''')
        return True


def _rows(store, owner, limit=None):
    with store.connect() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='frozen_fragment_rules'").fetchone():
            return 0, []
        count = db.execute('SELECT COUNT(*) FROM frozen_fragment_rules').fetchone()[0]
        if count not in (0, 412):
            raise ValueError('原412词表定义不完整，请核对已安装的词表资产')
        sql = '''SELECT f.definition_json,COALESCE(v.visible,1) FROM frozen_fragment_rules f
                 LEFT JOIN target_visibility v ON v.revision=f.revision AND v.owner=?
                 ORDER BY f.revision'''
        # Summary previews are bounded and respect this owner's hidden rules.
        if limit is not None:
            sql = sql.replace('ORDER BY', 'WHERE COALESCE(v.visible,1)=1 ORDER BY') + ' LIMIT ?'
        rows = db.execute(sql, (owner,) if limit is None else (owner, limit)).fetchall()
    items = []
    for row in rows:
        value = json.loads(row[0])
        validate_definition(value)
        items.append({**value, 'visible': bool(row[1]), 'frozen': True,
                      'prepared': False, 'context_ready': False, 'context_support': None})
    return count, sorted(items, key=lambda value: value['id'])


def frozen_definitions(store, owner):
    count, items = _rows(store, owner)
    return {'snapshot_id': None, 'ready': False, 'compilation_id': None,
            'status': 'definitions_only' if count else 'missing_dictionary',
            'definition_count': count, 'items': items}


def definition_summary(store, owner):
    try:
        count, items = _rows(store, owner, limit=3)
        return {'status': 'installed' if count else 'missing_dictionary', 'count': count,
                'examples': [{k: value[k] for k in ('id', 'revision', 'alias', 'matching')} for value in items]}
    except (ValueError, KeyError, TypeError) as error:
        return {'status': 'invalid', 'count': 0, 'examples': [], 'reason': str(error)}
