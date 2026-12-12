"""Offline full-corpus first-shell and frozen ring-safe fragment annotation.

This builds lookup artifacts explicitly. No inference endpoint calls this file.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
from pathlib import Path
import sqlite3
import time
import zlib

from rdkit import Chem, DataStructs, rdBase

from .atomic_contract import parse_environment
from .atomic_reference import HYBRID, BONDS
from .coconut_build import BuildLease
from .coconut_scaffolds import _json
from .coconut_store import CoconutCatalog, readonly
from .features import canonical_hash
from .fragment_rules import FrozenFragment412Rules, ring_systems, ring_safe, query_from_key

FORMAT = 'pfn-coconut-fixed-annotations-v1'
_KIND = None
_TARGETS = None


def definitions(project, kind):
    root = Path(project) / 'configs/libraries'
    result = []
    if kind == 'carbon':
        for count in range(4):
            payload = json.loads((root/f'historical_CH{count}.json').read_text('utf-8'))
            rows = payload if count == 3 else payload['definitions']
            for definition in rows:
                result.append({'code':len(result), 'label_id':f'CH{count}:source_class_{definition["class_index"]}',
                               'family':f'carbon_CH{count}', 'hydrogen_count':count, 'definition':definition})
        if [sum(d['hydrogen_count']==i for d in result) for i in range(4)] != [80,44,17,7]:
            raise ValueError('Frozen first-shell class counts differ')
    elif kind == 'fragment':
        source = FrozenFragment412Rules(root/'historical_fragment412.json')
        for entry in source._entries:
            result.append({'code':len(result),'label_id':entry['id'],'family':'fragment412','definition':entry})
    else:
        raise ValueError('Unknown fixed annotation kind')
    return result


def _init(kind, targets):
    global _KIND, _TARGETS
    _KIND = kind
    rdBase.DisableLog('rdApp.*')
    if kind == 'carbon':
        _TARGETS = {}
        for item in targets:
            center, neighbors = parse_environment(item['definition']['local_environment'])
            _TARGETS[(center,tuple(sorted(neighbors)))] = item['code']
    else:
        _TARGETS = []
        for item in targets:
            query = query_from_key(item['definition']['graph_key'])
            Chem.GetSymmSSSR(query)
            # A ring-safe induced occurrence preserves every source cycle.
            # Therefore acyclic query atoms cannot match ring atoms, and cyclic
            # query atoms must match ring atoms. This prunes partial-ring matches
            # before enumeration without changing the accepted atom sets.
            for atom in query.GetAtoms():
                atom.ExpandQuery(Chem.AtomFromSmarts('[R]' if atom.IsInRing() else '[!R]'))
            _TARGETS.append((item['code'], query, Chem.PatternFingerprint(query), query.GetNumBonds()))


def carbon_positions(molecule, signatures):
    matches, unrecognized = {}, 0
    for atom in molecule.GetAtoms():
        if atom.GetAtomicNum() != 6:
            continue
        neighbors = [('single','H','h')] * atom.GetTotalNumHs()
        center = atom.GetIdx()
        atoms, bonds = [center], []
        for bond in atom.GetBonds():
            other = bond.GetOtherAtom(atom)
            if other.GetAtomicNum() == 1:
                neighbors.append(('single','H','h'))
            else:
                neighbors.append((BONDS.get(bond.GetBondType(),''),other.GetSymbol(),HYBRID.get(other.GetHybridization(),'')))
                atoms.append(other.GetIdx());bonds.append(bond.GetIdx())
        code = signatures.get((HYBRID.get(atom.GetHybridization(),''),tuple(sorted(neighbors))))
        if code is None:
            unrecognized += 1
        else:
            matches.setdefault(code,[]).append({'atoms':atoms,'bonds':bonds,'center':center})
    return matches, {'unrecognized_carbon_centers':unrecognized}


def fragment_positions(molecule, targets):
    # The original engine excludes all hydrogen isotopes from graph identity.
    heavy = Chem.RWMol(molecule)
    retained = [a.GetIdx() for a in molecule.GetAtoms() if a.GetAtomicNum()!=1]
    for atom in reversed(list(heavy.GetAtoms())):
        if atom.GetAtomicNum()==1:
            if atom.GetDegree()>1:
                raise ValueError('hydrogen_degree_exceeds_one')
            heavy.RemoveAtom(atom.GetIdx())
    heavy = heavy.GetMol()
    heavy.UpdatePropertyCache(strict=False)
    Chem.GetSymmSSSR(heavy)
    systems = ring_systems(heavy)
    fingerprint = Chem.PatternFingerprint(heavy)
    result = {}
    for code, query, query_fingerprint, edges in targets:
        if not DataStructs.AllProbeBitsMatch(query_fingerprint, fingerprint):
            continue
        occurrences = []
        for match in heavy.GetSubstructMatches(query, uniquify=True, useChirality=False, maxMatches=0):
            atoms = set(match)
            if not ring_safe(atoms, systems):
                continue
            # Original labels are induced graphs: reject extra internal edges.
            bonds = [b for i in atoms for b in heavy.GetAtomWithIdx(i).GetBonds()
                     if b.GetBeginAtomIdx()==i and b.GetEndAtomIdx() in atoms]
            if len(bonds) != edges:
                continue
            original_atoms = sorted(retained[i] for i in atoms)
            original_bonds = sorted(molecule.GetBondBetweenAtoms(retained[b.GetBeginAtomIdx()],retained[b.GetEndAtomIdx()]).GetIdx()
                                    for b in bonds)
            occurrences.append({'atoms':original_atoms,'bonds':original_bonds})
        if occurrences:
            result[code] = sorted(occurrences, key=lambda o:o['atoms'])
    return result, {'ring_systems':len(systems),'matching':'exact_frozen_induced_graph_and_whole_ring_systems'}


def annotate(row):
    row_id, graph = row
    try:
        if graph is None:
            raise ValueError('unavailable_source_graph')
        molecule = Chem.Mol(zlib.decompress(graph))
        Chem.SanitizeMol(molecule)
        matches, detail = (carbon_positions(molecule,_TARGETS) if _KIND=='carbon' else fragment_positions(molecule,_TARGETS))
        status = 'matched' if matches else 'no_named_target'
        detail['occurrences'] = sum(len(v) for v in matches.values())
        members = [(code,row_id,zlib.compress(json.dumps({'occurrences':hits},separators=(',',':')).encode(),1))
                   for code,hits in matches.items()]
    except (ValueError,RuntimeError) as error:
        status,detail,members = 'error', {'reason':str(error)}, []
    return (row_id,status,zlib.compress(json.dumps(detail,separators=(',',':')).encode(),1)),members


def build(catalog, output, kind, targets, *, workers=4, chunk_rows=512, max_chunks=None):
    root = Path(output)
    root.mkdir(parents=True,exist_ok=True)
    source = Path(__file__).resolve().parent
    code_files = ['coconut_fixed.py','atomic_contract.py','atomic_reference.py','fragment_rules.py']
    contract = {'format':FORMAT,'corpus_revision':catalog.revision,'kind':kind,'definitions':targets,
                'source_records':catalog.manifest['records'],'source_sha256':catalog.manifest['source_sha256'],
                'code_sha256':{name:hashlib.sha256((source/name).read_bytes()).hexdigest() for name in code_files},
                'rdkit':rdBase.rdkitVersion,'source_atom_indices':'original_binary_graph_zero_based',
                'sampling_cap':None,'unknown_policy':'not_negative','ring_safe':kind=='fragment'}
    contract_hash = canonical_hash(contract)
    with BuildLease(root):
        if (root/'manifest.json').is_file():
            published = json.loads((root/'manifest.json').read_text('utf-8'))
            if published['contract_hash']!=contract_hash:
                raise ValueError('Published fixed annotation contract changed')
            return published
        db = sqlite3.connect((root/'index.sqlite').resolve().as_uri(),uri=True,timeout=60)
        try:
            db.executescript('''PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY,value TEXT);
                CREATE TABLE IF NOT EXISTS records(row_id INTEGER PRIMARY KEY,status TEXT,detail_z BLOB);
                CREATE TABLE IF NOT EXISTS vocabulary(code INTEGER PRIMARY KEY,label_id TEXT UNIQUE,family TEXT,definition_json TEXT);
                CREATE TABLE IF NOT EXISTS members(code INTEGER,row_id INTEGER,detail_z BLOB,PRIMARY KEY(code,row_id)) WITHOUT ROWID;
                CREATE TABLE IF NOT EXISTS support(code INTEGER,split_version TEXT,role TEXT,rows INTEGER,c_only INTEGER,full INTEGER,PRIMARY KEY(code,split_version,role));''')
            prior = db.execute("SELECT value FROM metadata WHERE key='contract'").fetchone()
            if prior and json.loads(prior[0])!=contract:
                raise ValueError('Fixed annotation resume contract changed')
            with db:
                db.execute("INSERT OR IGNORE INTO metadata VALUES ('contract',?)",(json.dumps(contract),))
                db.executemany('INSERT OR IGNORE INTO vocabulary VALUES (?,?,?,?)',[(d['code'],d['label_id'],d['family'],json.dumps(d['definition'])) for d in targets])
            after = db.execute('SELECT COALESCE(MAX(row_id),-1) FROM records').fetchone()[0]
            count = db.execute('SELECT COUNT(*) FROM records').fetchone()[0]
            if count!=after+1:
                raise ValueError('Fixed annotation checkpoint is not a contiguous prefix')
            started,chunks = time.monotonic(),0
            with ProcessPoolExecutor(max_workers=workers,initializer=_init,initargs=(kind,targets)) as pool:
                with readonly(catalog.root/'catalog.sqlite') as corpus:
                    while True:
                        rows=corpus.execute('SELECT row_id,graph_z FROM compounds WHERE row_id>? ORDER BY row_id LIMIT ?',(after,chunk_rows)).fetchall()
                        if not rows:break
                        computed=list(pool.map(annotate,map(tuple,rows),chunksize=16))
                        with db:
                            db.executemany('INSERT INTO records VALUES (?,?,?)',[r for r,_ in computed])
                            db.executemany('INSERT INTO members VALUES (?,?,?)',[m for _,members in computed for m in members])
                        after,count,chunks=rows[-1][0],count+len(rows),chunks+1
                        progress={'status':'building','stage':kind+'_labels','records':count,'expected_records':contract['source_records'],
                                  'seconds_this_run':time.monotonic()-started}
                        _json(root/'progress.json',progress)
                        if chunks==1 or chunks%10==0:print(json.dumps(progress),flush=True)
                        if max_chunks and chunks>=max_chunks:return progress
            if count!=contract['source_records']:raise ValueError('Fixed annotation count differs')
            print('Building '+kind+' indexes and role support',flush=True)
            db.execute('CREATE INDEX IF NOT EXISTS members_row ON members(row_id,code)')
            db.execute('ATTACH DATABASE ? AS corpus',((catalog.root/'catalog.sqlite').as_uri()+'?mode=ro',))
            with db:
                db.execute('DELETE FROM support')
                db.execute('''INSERT INTO support SELECT m.code,r.split_version,r.role,COUNT(*),
                    SUM(c.default_usable_c_shift_only),SUM(c.default_usable_full)
                    FROM members m JOIN corpus.roles r USING(row_id) JOIN corpus.compounds c USING(row_id)
                    GROUP BY m.code,r.split_version,r.role''')
            integrity=db.execute('PRAGMA integrity_check').fetchone()[0]
            if integrity!='ok':raise ValueError('Fixed annotation integrity failed')
            statuses=dict(db.execute('SELECT status,COUNT(*) FROM records GROUP BY status'))
            result={'format':FORMAT,'status':'ready','kind':kind,'revision':contract_hash,'contract_hash':contract_hash,
                    'corpus_revision':catalog.revision,'records':count,'matched_records':statuses.get('matched',0),
                    'memberships':db.execute('SELECT COUNT(*) FROM members').fetchone()[0],
                    'classes':len(targets),'covered_classes':db.execute('SELECT COUNT(DISTINCT code) FROM members').fetchone()[0],
                    'statuses':statuses,'contract':contract,'seconds_this_run':time.monotonic()-started,'integrity':integrity}
            db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
            _json(root/'manifest.json',result)
            _json(root/'progress.json',{k:v for k,v in result.items() if k!='contract'})
            return result
        finally:
            db.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--catalog',type=Path,required=True)
    parser.add_argument('--kind',choices=('carbon','fragment'),required=True)
    parser.add_argument('--output',type=Path)
    parser.add_argument('--project',type=Path,default=Path(__file__).resolve().parents[2])
    parser.add_argument('--workers',type=int,default=4)
    parser.add_argument('--chunk-rows',type=int,default=512)
    parser.add_argument('--max-chunks',type=int)
    args=parser.parse_args()
    catalog=CoconutCatalog(args.catalog)
    system='carbon148_generated' if args.kind=='carbon' else 'fragment412_generated'
    result=build(catalog,args.output or catalog.root/'prepared'/system,args.kind,definitions(args.project,args.kind),
                 workers=args.workers,chunk_rows=args.chunk_rows,max_chunks=args.max_chunks)
    print(json.dumps({k:v for k,v in result.items() if k!='contract'}),flush=True)
    catalog.close()


if __name__=='__main__':main()
