"""Read-only, indexed access to offline full-corpus annotations.

Importing or calling this module never generates labels or repairs an index.
"""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import zlib

from .coconut_store import VARIANT_BITS

SYSTEMS = {'skeleton583_generated','carbon148_generated','fragment412_generated'}


def location(catalog,system,revision=None):
    prepared=catalog.root/'prepared'
    descriptor=prepared/'installed.json'
    installed=json.loads(descriptor.read_text('utf-8')) if descriptor.is_file() else {}
    if revision:
        directory=installed.get('versions',{}).get(revision,system)
    else:
        directory=installed.get('systems',{}).get(system,{}).get('directory',system)
    root=(prepared/directory).resolve()
    if not root.is_relative_to(prepared.resolve()):
        raise ValueError('Prepared annotation installation path is invalid')
    return root


def installed_status(catalog):
    result = {}
    for system in sorted(SYSTEMS):
        root = location(catalog,system)
        path = root / 'manifest.json'
        if path.is_file():
            value = json.loads(path.read_text('utf-8'))
            if value.get('corpus_revision') != catalog.revision:
                result[system] = {'status':'version_mismatch'}
                continue
            result[system] = {k:value[k] for k in ('status','revision','records','matched_records','memberships','classes','covered_classes')}
        elif (root / 'progress.json').is_file():
            result[system] = json.loads((root / 'progress.json').read_text('utf-8'))
        else:
            result[system] = {'status':'not_prepared'}
    return result


class PreparedAnnotations:
    def __init__(self, catalog, system, *, revision=None):
        if system not in SYSTEMS:
            raise ValueError('Unknown prepared annotation system')
        self.catalog, self.system = catalog, system
        self.root = location(catalog,system,revision)
        path = self.root / 'manifest.json'
        if not path.is_file():
            raise ValueError('全库任务索引尚未准备完成；运行接口不会即时生成标签')
        self.manifest = json.loads(path.read_text('utf-8'))
        if self.manifest.get('status') != 'ready' or self.manifest.get('corpus_revision') != catalog.revision:
            raise ValueError('Prepared annotation source version differs')
        if revision and self.manifest['revision']!=revision:
            raise ValueError('Requested annotation revision is unavailable')

    def connect(self):
        connection = sqlite3.connect((self.root / 'index.sqlite').as_uri()+'?mode=ro', uri=True)
        connection.row_factory = sqlite3.Row
        connection.execute('ATTACH DATABASE ? AS corpus', ((self.catalog.root/'catalog.sqlite').as_uri()+'?mode=ro',))
        projection=self.catalog.root/'prepared/reference_rows'
        if (projection/'manifest.json').is_file():
            metadata=json.loads((projection/'manifest.json').read_text('utf-8'))
            if metadata.get('corpus_revision')!=self.catalog.revision:
                connection.close()
                raise ValueError('Prepared reference role projection version differs')
            connection.execute('ATTACH DATABASE ? AS lookup',((projection/'index.sqlite').as_uri()+'?mode=ro',))
        connection.execute('PRAGMA query_only=ON')
        return connection

    def classes(self):
        connection = self.connect()
        try:
            return [r[0] for r in connection.execute('SELECT label_id FROM vocabulary ORDER BY code')]
        finally:
            connection.close()

    def browse(self, label_id, *, after=-1, limit=48, variant=None, source_variant='default', source_id=None, np_pathway=None):
        if type(after) is not int or after < -1 or type(limit) is not int or not 1 <= limit <= 200:
            raise ValueError('Invalid prepared annotation page')
        if source_variant not in ('default','gcnn') or (variant is not None and variant not in VARIANT_BITS):
            raise ValueError('Unknown spectrum source or modality')
        connection = self.connect()
        try:
            found = connection.execute('SELECT code FROM vocabulary WHERE label_id=?',(label_id,)).fetchone()
            if found is None:
                raise ValueError('Unknown prepared target')
            where, values = ['m.code=?','m.row_id>?'], [found[0],after]
            if variant:
                where.append('c.'+source_variant+'_usable_'+variant+'=1')
            if source_id is not None:
                where.append('c.source_id=?');values.append(source_id)
            if np_pathway is not None:
                where.append('c.np_pathway=?');values.append(np_pathway)
            sql = '''SELECT c.row_id,c.source_id,c.name,c.smiles,c.formula,c.carbon_count,c.heavy_atom_count,
                c.parse_status,c.default_mask,c.gcnn_mask,c.np_pathway,c.np_superclass,c.np_class
                FROM members m CROSS JOIN corpus.compounds c ON c.row_id=m.row_id
                WHERE '''+' AND '.join(where)+' ORDER BY m.row_id LIMIT ?'
            rows = [dict(r) for r in connection.execute(sql,(*values,limit+1))]
            more, rows = len(rows)>limit, rows[:limit]
            return {'revision':self.catalog.revision,'annotation_revision':self.manifest['revision'],
                    'label_system':self.system,'records':rows,'next_after':rows[-1]['row_id'] if more else None}
        finally:
            connection.close()

    def context_rows(self, label_id, *, split_version, role='train', per_class=2, variant='full'):
        if self.system != 'skeleton583_generated':
            raise ValueError('片段须取独立正负参考，逐碳须按中心原子取行；不能作为分子互斥分类取数')
        if type(per_class) is not int or not 0 <= per_class <= 1000000 or variant not in VARIANT_BITS:
            raise ValueError('Invalid Context request')
        connection = self.connect()
        try:
            found = connection.execute('SELECT code FROM vocabulary WHERE label_id=?',(label_id,)).fetchone()
            if found is None:
                raise ValueError('Unknown prepared target')
            if variant in ('full','c_shift_only') and any(r[1]=='lookup' for r in connection.execute('PRAGMA database_list')):
                column='full' if variant=='full' else 'c_only'
                return [r[0] for r in connection.execute('''SELECT m.row_id FROM members m
                    CROSS JOIN lookup.role_rows r ON r.row_id=m.row_id AND r.split_version=? AND r.role=?
                    CROSS JOIN records p ON p.row_id=m.row_id
                    WHERE m.code=? AND r.'''+column+'''=1 AND p.status='matched'
                    ORDER BY m.row_id LIMIT ?''',(split_version,role,found[0],per_class or -1))]
            # An overlapping family assignment can be browsed, but is not silently
            # coerced into one mutually exclusive training class.
            return [r[0] for r in connection.execute('''SELECT m.row_id FROM members m
                CROSS JOIN corpus.roles r ON r.row_id=m.row_id AND r.split_version=? AND r.role=?
                CROSS JOIN corpus.compounds c ON c.row_id=m.row_id
                CROSS JOIN records p ON p.row_id=m.row_id
                WHERE m.code=? AND c.default_usable_'''+variant+'''=1 AND p.status='matched'
                ORDER BY m.row_id LIMIT ?''',(split_version,role,found[0],per_class or -1))]
        finally:
            connection.close()

    def member_rows(self, label_id, *, split_version, role='train', per_class=2, variant='full', present=True):
        """Known positive/negative molecule IDs; no structural evaluation."""
        if self.system == 'carbon148_generated' and not present:
            raise ValueError('逐碳任务按已标记中心原子取行，不以整分子未命中作为逐碳负例')
        if type(per_class) is not int or not 0 <= per_class <= 1000000 or variant not in VARIANT_BITS or type(present) is not bool:
            raise ValueError('Invalid prepared member selection')
        connection = self.connect()
        try:
            found = connection.execute('SELECT code FROM vocabulary WHERE label_id=?',(label_id,)).fetchone()
            if found is None:
                raise ValueError('Unknown prepared target')
            code = found[0]
            if variant in ('full','c_shift_only') and any(r[1]=='lookup' for r in connection.execute('PRAGMA database_list')):
                column='full' if variant=='full' else 'c_only'
                if present:
                    return [r[0] for r in connection.execute('''SELECT m.row_id FROM members m
                        CROSS JOIN lookup.role_rows r ON r.row_id=m.row_id AND r.split_version=? AND r.role=?
                        WHERE m.code=? AND r.'''+column+'''=1 ORDER BY m.row_id LIMIT ?''',
                        (split_version,role,code,per_class or -1))]
                return [r[0] for r in connection.execute('''SELECT r.row_id FROM lookup.role_rows r
                    CROSS JOIN records p ON p.row_id=r.row_id WHERE r.split_version=? AND r.role=?
                    AND r.'''+column+'''=1 AND p.status IN ('matched','no_named_target') AND NOT EXISTS (
                    SELECT 1 FROM members m WHERE m.code=? AND m.row_id=r.row_id)
                    ORDER BY r.row_id LIMIT ?''',(split_version,role,code,per_class or -1))]
            if present:
                return [r[0] for r in connection.execute('''SELECT m.row_id FROM members m
                    CROSS JOIN corpus.roles r ON r.row_id=m.row_id AND r.split_version=? AND r.role=?
                    CROSS JOIN corpus.compounds c ON c.row_id=m.row_id
                    WHERE m.code=? AND c.default_usable_'''+variant+'''=1 ORDER BY m.row_id LIMIT ?''',
                    (split_version,role,code,per_class or -1))]
            # The role index supplies ordered rows; membership anti-lookups only
            # test stored keys, never source graphs or the original SDF.
            return [r[0] for r in connection.execute('''SELECT r.row_id FROM corpus.roles r
                CROSS JOIN records p ON p.row_id=r.row_id
                CROSS JOIN corpus.compounds c ON c.row_id=r.row_id
                WHERE r.split_version=? AND r.role=? AND p.status IN ('matched','no_named_target')
                AND c.default_usable_'''+variant+'''=1 AND NOT EXISTS (
                SELECT 1 FROM members m WHERE m.code=? AND m.row_id=r.row_id)
                ORDER BY r.row_id LIMIT ?''',(split_version,role,code,per_class or -1))]
        finally:
            connection.close()

    def atomic_members(self, label_id, *, split_version, role='train', limit=50):
        """One row per prelabelled source carbon, with original atom identity."""
        if self.system!='carbon148_generated' or type(limit) is not int or not 0<=limit<=1000000:
            raise ValueError('Atomic member selection requires a carbon target and row limit')
        connection=self.connect()
        try:
            found=connection.execute('SELECT code FROM vocabulary WHERE label_id=?',(label_id,)).fetchone()
            if found is None:raise ValueError('Unknown first-shell environment')
            if any(r[1]=='lookup' for r in connection.execute('PRAGMA database_list')):
                cursor=connection.execute('''SELECT m.row_id,m.detail_z FROM members m
                    CROSS JOIN lookup.role_rows r ON r.row_id=m.row_id AND r.split_version=? AND r.role=?
                    WHERE m.code=? AND r.full=1 ORDER BY m.row_id''',(split_version,role,found[0]))
            else:
                cursor=connection.execute('''SELECT m.row_id,m.detail_z FROM members m
                    CROSS JOIN corpus.roles r ON r.row_id=m.row_id AND r.split_version=? AND r.role=?
                    CROSS JOIN corpus.compounds c ON c.row_id=m.row_id
                    WHERE m.code=? AND c.default_usable_full=1 ORDER BY m.row_id''',(split_version,role,found[0]))
            result=[]
            for row_id,detail in cursor:
                for hit in json.loads(zlib.decompress(detail))['occurrences']:
                    result.append({'row_id':row_id,'center_atom':hit['center'],'atoms':hit['atoms'],'bonds':hit['bonds']})
                    if limit and len(result)>=limit:return result
            return result
        finally:
            connection.close()

    def support(self):
        connection = self.connect()
        try:
            return [{'label_system':self.system,'annotation_revision':self.manifest['revision'],**dict(r)}
                    for r in connection.execute('''SELECT v.label_id,s.split_version,s.role,s.rows,s.c_only,s.full
                    FROM support s JOIN vocabulary v USING(code) ORDER BY v.code,s.split_version,s.role''')]
        finally:
            connection.close()

    def occurrence(self, row_id, label_id):
        """Read just one prepared hit, retaining original atom/bond positions."""
        connection = self.connect()
        try:
            row = connection.execute('''SELECT m.detail_z FROM vocabulary v
                JOIN members m ON m.code=v.code WHERE v.label_id=? AND m.row_id=?''',
                (label_id, row_id)).fetchone()
            if row is None:
                raise ValueError('所选记录没有该预标记目标')
            detail = json.loads(zlib.decompress(row[0]))
            hits = detail.get('occurrences', [detail['occurrence']] if 'occurrence' in detail else [])
            return {'atom_ids': sorted({a for hit in hits for a in hit['atoms']}),
                    'bond_ids': sorted({b for hit in hits for b in hit['bonds']})}
        finally:
            connection.close()

    def detail(self, row_id):
        connection = self.connect()
        try:
            row = connection.execute('SELECT status,detail_z FROM records WHERE row_id=?',(row_id,)).fetchone()
            if row is None:
                raise KeyError(row_id)
            hits = [{'label_id':r[0],**json.loads(zlib.decompress(r[1]))} for r in connection.execute('''
                SELECT v.label_id,m.detail_z FROM members m JOIN vocabulary v USING(code) WHERE m.row_id=? ORDER BY m.code''',(row_id,))]
            return {'label_system':self.system,'annotation_revision':self.manifest['revision'],'row_id':row_id,
                    'status':row[0],'labels':hits,'generation':json.loads(zlib.decompress(row[1]))}
        finally:
            connection.close()
