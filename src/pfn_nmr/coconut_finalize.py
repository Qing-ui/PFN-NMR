"""Publish completed offline labels using one compact shared role projection.

This only builds lookup/support metadata. It never generates chemistry labels.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sqlite3
import time

from .coconut_build import BuildLease
from .coconut_scaffolds import _json
from .coconut_store import CoconutCatalog
from .features import canonical_hash


def reference_projection(catalog):
    root = catalog.root/'prepared/reference_rows'
    root.mkdir(parents=True,exist_ok=True)
    with BuildLease(root):
        published = root/'manifest.json'
        if published.is_file():
            value=json.loads(published.read_text('utf-8'))
            if value['corpus_revision']!=catalog.revision:
                raise ValueError('Reference role projection version differs')
            return root
        db=sqlite3.connect((root/'index.sqlite').resolve().as_uri(),uri=True)
        try:
            db.execute('ATTACH DATABASE ? AS corpus',((catalog.root/'catalog.sqlite').as_uri()+'?mode=ro',))
            db.executescript('''CREATE TABLE IF NOT EXISTS role_rows(
                row_id INTEGER,split_version TEXT,role TEXT,c_only INTEGER,full INTEGER,
                PRIMARY KEY(row_id,split_version)) WITHOUT ROWID;
                CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY,value TEXT);''')
            expected_roles=sum(r['rows'] for r in catalog.manifest.get('split_counts',[]))
            previous=db.execute("SELECT value FROM metadata WHERE key='corpus_revision'").fetchone()
            already=db.execute('SELECT COUNT(*) FROM role_rows').fetchone()[0]
            if not (previous==(catalog.revision,) and expected_roles and already==expected_roles):
                print('Preparing compact role projection from stored eligibility indexes',flush=True)
                available={r[0] for r in db.execute("SELECT name FROM corpus.sqlite_master WHERE type='index'")}
                with db:
                    db.execute('DELETE FROM role_rows')
                    if {'compound_source_id','default_modality_c_shift_only','default_modality_full','roles_selection'} <= available:
                        db.execute('CREATE TEMP TABLE eligibility(row_id INTEGER PRIMARY KEY,c_only INTEGER,full INTEGER)')
                        db.execute('INSERT INTO eligibility SELECT row_id,0,0 FROM corpus.compounds INDEXED BY compound_source_id')
                        db.execute('''UPDATE eligibility SET c_only=1 WHERE row_id IN (SELECT row_id FROM corpus.compounds
                            INDEXED BY default_modality_c_shift_only WHERE default_usable_c_shift_only=1)''')
                        db.execute('''UPDATE eligibility SET full=1 WHERE row_id IN (SELECT row_id FROM corpus.compounds
                            INDEXED BY default_modality_full WHERE default_usable_full=1)''')
                        db.execute('''INSERT INTO role_rows SELECT r.row_id,r.split_version,r.role,e.c_only,e.full
                            FROM corpus.roles r INDEXED BY roles_selection CROSS JOIN eligibility e ON e.row_id=r.row_id''')
                    else:
                        db.execute('''INSERT INTO role_rows SELECT c.row_id,r.split_version,r.role,
                            c.default_usable_c_shift_only,c.default_usable_full
                            FROM corpus.compounds c CROSS JOIN corpus.roles r ON r.row_id=c.row_id''')
                    db.execute("INSERT OR REPLACE INTO metadata VALUES ('corpus_revision',?)",(catalog.revision,))
            db.execute('CREATE INDEX IF NOT EXISTS role_selection ON role_rows(split_version,role,row_id)')
            value={'format':'pfn-coconut-reference-roles-v1','status':'ready','corpus_revision':catalog.revision,
                   'rows':db.execute('SELECT COUNT(*) FROM role_rows').fetchone()[0]}
            if db.execute('PRAGMA main.integrity_check').fetchone()[0]!='ok':raise ValueError('Reference projection integrity failed')
            db.close();db=None
            value['sha256']=hashlib.sha256((root/'index.sqlite').read_bytes()).hexdigest()
            _json(published,value)
            return root
        finally:
            if db:db.close()


def finalize(catalog, system, *, label_system=None):
    root=catalog.root/'prepared'/system
    with BuildLease(root):
        if (root/'manifest.json').is_file():
            return json.loads((root/'manifest.json').read_text('utf-8'))
        started=time.monotonic()
        db=sqlite3.connect((root/'index.sqlite').resolve().as_uri(),uri=True,timeout=60)
        try:
            contract=json.loads(db.execute("SELECT value FROM metadata WHERE key='contract'").fetchone()[0])
            expected=contract['source_records']
            extent=db.execute('SELECT COUNT(*),MIN(row_id),MAX(row_id) FROM records').fetchone()
            if expected!=catalog.manifest['records'] or contract['corpus_revision']!=catalog.revision or extent!=(expected,0,expected-1):
                raise ValueError('All source records must be annotated before publication')
            db.execute('CREATE INDEX IF NOT EXISTS members_row ON members(row_id,code)')
            projection=reference_projection(catalog)
            db.execute('ATTACH DATABASE ? AS lookup',((projection/'index.sqlite').as_uri()+'?mode=ro',))
            db.execute('ATTACH DATABASE ? AS corpus',((catalog.root/'catalog.sqlite').as_uri()+'?mode=ro',))
            codes=db.execute('SELECT code FROM vocabulary ORDER BY code').fetchall()
            with db:
                db.execute('DELETE FROM support')
                for index,(code,) in enumerate(codes):
                    # Group one label at a time: bounded sort working set and no
                    # repeated reads of large graph/property pages from corpus.
                    db.execute('''INSERT INTO support SELECT m.code,r.split_version,r.role,COUNT(*),SUM(r.c_only),SUM(r.full)
                        FROM members m CROSS JOIN lookup.role_rows r ON r.row_id=m.row_id
                        WHERE m.code=? GROUP BY r.split_version,r.role''',(code,))
                    if index%25==0:
                        progress={'status':'building','stage':'support_indexes','records':expected,
                                  'expected_records':expected,'labels_prepared':index+1,'labels_total':len(codes),
                                  'seconds_this_run':time.monotonic()-started}
                        _json(root/'progress.json',progress)
                        print(json.dumps(progress),flush=True)
            statuses=dict(db.execute('SELECT status,COUNT(*) FROM records GROUP BY status'))
            result={'format':contract['format'],'status':'ready','label_system':label_system or system,
                    'revision':canonical_hash(contract),'contract_hash':canonical_hash(contract),
                    'corpus_revision':catalog.revision,'records':expected,
                    'matched_records':statuses.get('matched',0)+statuses.get('ambiguous',0),
                    'memberships':db.execute('SELECT COUNT(*) FROM members').fetchone()[0],
                    'classes':len(codes),'covered_classes':db.execute('SELECT COUNT(DISTINCT code) FROM members').fetchone()[0],
                    'statuses':statuses,'contract':contract,'finalization_seconds':time.monotonic()-started,
                    'support_builder_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
            if result['label_system']=='skeleton583_generated':
                result['comparison']={
                    'historical_named':db.execute("SELECT COUNT(*) FROM corpus.labels WHERE label_system='skeleton584' AND label_id<>'OTHER'").fetchone()[0],
                    'same_generated_label':db.execute('''SELECT COUNT(*) FROM corpus.labels l JOIN vocabulary v ON v.label_id=l.label_id
                        JOIN members m ON m.row_id=l.row_id AND m.code=v.code WHERE l.label_system='skeleton584' AND l.label_id<>'OTHER' ''').fetchone()[0],
                    'additional_rows_without_historical_named_label':db.execute('''SELECT COUNT(*) FROM records p
                        WHERE p.status IN ('matched','ambiguous') AND NOT EXISTS(SELECT 1 FROM corpus.labels l
                        WHERE l.row_id=p.row_id AND l.label_system='skeleton584' AND l.label_id<>'OTHER')''').fetchone()[0],
                    'old_other_now_named':db.execute("SELECT COUNT(DISTINCT m.row_id) FROM members m JOIN corpus.labels l ON l.row_id=m.row_id WHERE l.label_system='skeleton584' AND l.label_id='OTHER'").fetchone()[0]}
            migration=db.execute("SELECT value FROM metadata WHERE key='reused_prefix_provenance'").fetchone()
            if migration:result['reused_prefix_provenance']=json.loads(migration[0])
            optimization=db.execute("SELECT value FROM metadata WHERE key='c20_topology_optimization'").fetchone()
            if optimization:result['c20_topology_optimization']=json.loads(optimization[0])
            integrity=db.execute('PRAGMA main.integrity_check').fetchone()[0]
            if integrity!='ok':raise ValueError('Prepared index integrity failed')
            db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
            db.close();db=None
            result['integrity']=integrity
            result['index_bytes']=(root/'index.sqlite').stat().st_size
            with (root/'index.sqlite').open('rb') as stream:
                digest=hashlib.file_digest(stream,'sha256').hexdigest()
            result['index_sha256']=digest
            _json(root/'manifest.json',result)
            _json(root/'progress.json',{k:v for k,v in result.items() if k!='contract'})
            return result
        finally:
            if db:db.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--catalog',type=Path,required=True)
    parser.add_argument('--system',required=True,choices=('skeleton583_generated','carbon148_generated','fragment412_generated'))
    args=parser.parse_args()
    catalog=CoconutCatalog(args.catalog)
    result=finalize(catalog,args.system)
    print(json.dumps({k:v for k,v in result.items() if k!='contract'}),flush=True)
    catalog.close()


if __name__=='__main__':main()
