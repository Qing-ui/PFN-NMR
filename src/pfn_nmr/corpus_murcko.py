"""Offline exact Murcko keys and source positions for the shared catalog."""
from __future__ import annotations

import argparse
from collections import deque
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import time
import zlib

from rdkit import Chem, rdBase

from . import scaffolds
from .coconut_build import BuildLease, atomic_json, file_stamp
from .coconut_store import CoconutCatalog, readonly
from .features import canonical_hash
from .store import file_hash


FORMAT = 'pfn-corpus-murcko-v1'


def directory(catalog):
    return catalog.root/'prepared/murcko_exact_v1'


def contract(catalog):
    return {'format': FORMAT, 'corpus_revision': catalog.revision,
            'source': file_stamp(catalog.root/'catalog.sqlite'),
            'records': catalog.manifest['records'], 'rdkit': rdBase.rdkitVersion,
            'scaffolds': scaffolds.IMPLEMENTATION_SHA,
            'projection': file_hash(Path(__file__))}


def receipt(catalog):
    root = directory(catalog)
    path = root/'manifest.json'
    if not path.is_file():
        return None
    data = json.loads(path.read_text('utf-8'))
    if (data['binding'] != contract(catalog)
            or data['revision'] != canonical_hash(data['binding'])
            or data['artifact'] != file_stamp(root/'index.sqlite')):
        raise ValueError('精确骨架索引与当前总库版本不一致')
    return data


def shape_with_source_ids(molecule):
    for atom in molecule.GetAtoms():
        atom.SetIntProp('_pfn_source', atom.GetIdx())
    for bond in molecule.GetBonds():
        bond.SetIntProp('_pfn_source', bond.GetIdx())
    return Chem.RemoveHs(molecule)


def project(row):
    row_id, graph = row
    try:
        if graph is None:
            return row_id, None, 'invalid_reference', None
        molecule = Chem.Mol(zlib.decompress(graph))
        Chem.SanitizeMol(molecule)
        mol = shape_with_source_ids(molecule)
        result = scaffolds.extract(mol)
        hit = result['occurrence']
        if hit is not None:
            hit = {'atom_ids': [mol.GetAtomWithIdx(i).GetIntProp('_pfn_source') for i in hit['atom_ids']],
                   'bond_ids': [mol.GetBondWithIdx(i).GetIntProp('_pfn_source') for i in hit['bond_ids']]}
            hit = zlib.compress(json.dumps(hit, separators=(',', ':')).encode(), 1)
        return row_id, result['key'], result['reason'], hit
    except (ValueError, RuntimeError, zlib.error):
        return row_id, None, 'invalid_reference', None


def project_chunk(rows):
    return [project(row) for row in rows]


def prepare(catalog, *, workers=6, chunk_rows=512):
    if workers < 1 or chunk_rows < 1:
        raise ValueError('workers and chunk_rows must be positive')
    root = directory(catalog)
    root.mkdir(parents=True, exist_ok=True)
    source = catalog.root/'catalog.sqlite'
    database = root/'index.sqlite'
    binding = contract(catalog)
    with BuildLease(root):
        if published := receipt(catalog):
            return published
        with closing(sqlite3.connect(database)) as db, readonly(source) as corpus:
            db.executescript("""CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY,value TEXT);
                CREATE TABLE IF NOT EXISTS members(row_id INTEGER PRIMARY KEY,scaffold_key TEXT,reason TEXT NOT NULL,hit BLOB);""")
            prior = db.execute("SELECT value FROM metadata WHERE key='binding'").fetchone()
            if prior and json.loads(prior[0]) != binding:
                raise ValueError('Exact Murcko projection checkpoint source changed')
            with db:
                db.execute("INSERT OR IGNORE INTO metadata VALUES ('binding',?)", (json.dumps(binding),))
            count, last = db.execute('SELECT COUNT(*),COALESCE(MAX(row_id),-1) FROM members').fetchone()
            if count != last + 1:
                raise ValueError('Exact Murcko checkpoint is not contiguous')
            scan = last
            pending = deque()
            started = time.monotonic()
            with ProcessPoolExecutor(max_workers=workers) as pool:
                while True:
                    rows = [tuple(row) for row in corpus.execute(
                        'SELECT row_id,graph_z FROM compounds WHERE row_id>? ORDER BY row_id LIMIT ?', (scan, chunk_rows))]
                    if rows:
                        scan = rows[-1][0]
                        pending.append(pool.submit(project_chunk, rows))
                        if len(pending) < workers * 2:
                            continue
                    if not pending:
                        break
                    results = pending.popleft().result()
                    if results[0][0] != count or results[-1][0] != count + len(results) - 1:
                        raise ValueError('Exact Murcko projection order differs from source')
                    with db:
                        db.executemany('INSERT INTO members VALUES (?,?,?,?)', results)
                    count += len(results)
                    if (count // chunk_rows) % 32 == 0 or count == binding['records']:
                        print(json.dumps({'records': count, 'expected': binding['records'],
                                          'seconds': round(time.monotonic() - started, 1)}), flush=True)
            if count != binding['records'] or contract(catalog) != binding:
                raise ValueError('Exact Murcko source changed or is incomplete')
            db.execute('CREATE INDEX IF NOT EXISTS exact_key ON members(scaffold_key,row_id) WHERE scaffold_key IS NOT NULL')
            db.execute("CREATE INDEX IF NOT EXISTS unknown_rows ON members(row_id) WHERE reason NOT IN ('scaffold','acyclic')")
            status = dict(db.execute('SELECT reason,COUNT(*) FROM members GROUP BY reason'))
            if db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise ValueError('Exact Murcko projection integrity check failed')
        value = {'binding': binding, 'revision': canonical_hash(binding), 'records': count, 'status': status,
                 'artifact': file_stamp(database), 'seconds': round(time.monotonic() - started, 1)}
        atomic_json(root/'manifest.json', value)
        return value


def labels(catalog, key):
    """Read exact key hits plus explicitly unknown rows. No graph evaluation."""
    with readonly(directory(catalog)/'index.sqlite') as db:
        for row, hit in db.execute('SELECT row_id,hit FROM members WHERE scaffold_key=? ORDER BY row_id', (key,)):
            payload = {'known': True, 'matches': [json.loads(zlib.decompress(hit))], 'truncated': False,
                       'reason': 'scaffold', 'matching': scaffolds.MATCHING}
            yield row, 1, zlib.compress(json.dumps(payload, separators=(',', ':')).encode(), 1)
        for (row,) in db.execute("SELECT row_id FROM members WHERE reason NOT IN ('scaffold','acyclic')"):
            yield row, -1, None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--catalog', type=Path, required=True)
    parser.add_argument('--workers', type=int, default=6)
    args = parser.parse_args()
    with_catalog = CoconutCatalog(args.catalog)
    try:
        print(json.dumps(prepare(with_catalog, workers=args.workers), indent=2))
    finally:
        with_catalog.close()


if __name__ == '__main__':
    main()
