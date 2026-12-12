"""Offline parent-spectrum and first-shell position projection for atomic search."""

import json
import sqlite3
from contextlib import contextmanager, closing
from hashlib import sha256
from pathlib import Path

from rdkit import Chem, rdBase

from .atomic_contract import parse_environment
from .features import canonical_hash
from .store import file_hash


PARENT = 'skeleton584'
IMPLEMENTATION_SHA = file_hash(Path(__file__))
LEGACY_IMPLEMENTATION_SHA = 'f8fbc5cad090c5c267f83fbfa3ca2b80c70bdbed44535a37ebb58879ff6bb52e'
HYBRID = {Chem.HybridizationType.SP: 'sp', Chem.HybridizationType.SP2: 'sp2', Chem.HybridizationType.SP3: 'sp3'}
BONDS = {Chem.BondType.SINGLE: 'single', Chem.BondType.DOUBLE: 'unsaturated',
         Chem.BondType.AROMATIC: 'unsaturated', Chem.BondType.TRIPLE: 'triple'}


@contextmanager
def expanded_index(app, case):
    """Read the case-bound position and spectrum tables if installed."""
    entry = app.catalog[case]
    if (entry.get('reference_profile') or {}).get('profile_kind') != 'carbon_frozen_context50_v1':
        yield None
        return
    folder = app.store.root / 'carbon-search'
    path = folder / 'frozen-context50-parents.sqlite'
    receipt_path = folder / 'frozen-context50-parents.json'
    if not receipt_path.is_file():
        yield None
        return
    receipt = json.loads(receipt_path.read_text('utf-8'))
    stamp = app.store._file_stamp(path)
    if receipt['stamp'] != stamp:
        raise ValueError('逐原子母分子谱索引已变更。')
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True)) as db:
        binding = db.execute('SELECT block_id,manifest FROM binding WHERE case_id=?',(case,)).fetchone()
        if binding != (entry['block_id'],entry['source_artifacts']['manifest.json']):
            raise ValueError('逐原子母分子谱与当前参考版本不一致。')
        yield db, receipt
    if stamp != app.store._file_stamp(path):
        raise ValueError('读取期间逐原子母分子谱索引已变更。')


def expanded_source(app, case):
    return app.catalog[case]['block_id'], 'COCONUT / Mnova · 逐碳冻结母分子谱'


def expanded_positions(app, case, targets):
    with expanded_index(app, case) as index:
        if index is None:
            return None
        db, receipt = index
        records, positions, coverage = {}, {}, {}
        snapshot, source = expanded_source(app,case)
        selected = {row['target'] for row in targets}
        for item in targets:
            target = item['target']
            rows = db.execute('''SELECT p.sample_id,p.payload,h.hits FROM positions i
                JOIN parent p USING(sample_id) JOIN parent_hits h USING(case_id,sample_id)
                WHERE i.case_id=? AND i.target=? ORDER BY p.sample_id''',(case,target)).fetchall()
            item.update(eligible=len(rows), searchable=0, binding={'target':target, 'label_block_id':snapshot,
                        'snapshot_id':snapshot, 'source':source, 'source_records_sha256':receipt['database_sha256']})
            for identity,payload,hits in rows:
                if identity not in records:
                    records[identity] = json.loads(payload)
                    coverage[identity] = {k:v for k,v in json.loads(hits).items() if k in selected}
                positions.setdefault(identity,{})[target] = coverage[identity][target]
        return records,positions,coverage


def expanded_hits(app, case, identity):
    with expanded_index(app,case) as index:
        if index is None:
            return None
        db, _ = index
        row = db.execute('SELECT hits FROM parent_hits WHERE case_id=? AND sample_id=?',(case,identity)).fetchone()
        if row is None:
            raise PermissionError('该记录不属于当前环境的已验证参考池。')
        return json.loads(row[0])


def _binding(app, case):
    entry = app.catalog[case]
    parent = app.catalog.get(PARENT)
    if not parent or not app.reference_catalog.source_readiness('local', PARENT)['ready']:
        raise ValueError('逐原子检索的母分子谱索引尚未就绪。')
    return {'block': entry['block_id'], 'manifest': entry['source_artifacts']['manifest.json'],
            'parent_sha256': parent['source_artifacts']['records.sqlite'],
            'parent_block': parent['block_id'], 'rdkit': rdBase.rdkitVersion}


def _path(app, case):
    return app.root / 'storage/local/carbon-search' / f'atomic-{case}.json'


def _positions(molecule, signatures):
    hits = {}
    for atom in molecule.GetAtoms():
        if atom.GetAtomicNum() != 6 or atom.GetHybridization() not in HYBRID:
            continue
        index = atom.GetIdx()
        neighbors = [('single', 'H', 'h')] * atom.GetTotalNumHs()
        atom_ids, bond_ids = [index], []
        for bond in atom.GetBonds():
            other = bond.GetOtherAtom(atom)
            if other.GetAtomicNum() == 1:
                neighbors.append(('single', 'H', 'h'))
                continue
            neighbors.append((BONDS.get(bond.GetBondType(), ''), other.GetSymbol(), HYBRID.get(other.GetHybridization(), '')))
            atom_ids.append(other.GetIdx())
            bond_ids.append(bond.GetIdx())
        target = signatures.get((HYBRID[atom.GetHybridization()], tuple(sorted(neighbors))))
        if target:
            hits.setdefault(target, []).append({'atom_ids': atom_ids, 'bond_ids': bond_ids})
    return hits


def prepare(app, case):
    from .service import atomic_json

    binding = _binding(app, case)
    entry = app.catalog[case]
    contract = app.atomic_contract(case)
    signatures = {}
    for target, definition in zip(contract['classes'], contract['definitions']):
        center, neighbors = parse_environment(definition['local_environment'])
        signatures[(center, tuple(sorted(neighbors)))] = target
    # Use only the frozen Context keys of each environment. The parent
    # snapshot is queried by those exact keys, retaining its Context role.
    rows_by_target = {target: app.reference_members(app.reference_target(case, target), limit=513)
                      for target in entry['classes']}
    if any(len(rows) > 512 for rows in rows_by_target.values()):
        raise ValueError('逐原子母分子索引超出当前准备预算。')
    manifest_path = app.reference_catalog.resolve_source(entry['source_relative_directory']) / 'manifest.json'
    payload = manifest_path.read_bytes()
    if sha256(payload).hexdigest() != binding['manifest']:
        raise ValueError('逐原子源成员清单校验失败。')
    source = json.loads(payload)['members']['context']
    parents = {f"{item['sample_id']}:C{item['target_atom_index']}": item['sample_id'] for item in source}
    if len(parents) != len(source) or any(row not in parents for rows in rows_by_target.values() for row in rows):
        raise ValueError('逐原子已登记的峰行与源母分子清单不一致。')
    members = {target: list(dict.fromkeys(parents[row] for row in rows)) for target, rows in rows_by_target.items()}
    ids = sorted({identity for rows in members.values() for identity in rows})
    expanded = (entry.get('reference_profile') or {}).get('profile_kind') == 'carbon_frozen_context50_v1'
    if len(ids) > (4000 if expanded else 1000):
        raise ValueError('逐原子母分子索引超出当前准备预算。')
    records = {}
    for record in app.reference_catalog.records('local', PARENT, ids, allow_missing=True):
        if record['role'] != 'context' or not record.get('carbon_rows'):
            continue
        structure = Chem.MolFromSmiles(record['canonical_smiles'])
        if structure is None:
            continue
        records[record['sample_id']] = {'graph': canonical_hash(record['canonical_smiles']),
            'heavy': structure.GetNumHeavyAtoms(), 'hits': _positions(structure, signatures)}
    value = {'binding': {**binding, 'implementation': IMPLEMENTATION_SHA}, 'members': members, 'records': records}
    path = _path(app, case)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_json(path, {**value, 'sha256': canonical_hash(value)})
    verified = {identity for target, rows in members.items() for identity in rows
                if target in records.get(identity, {}).get('hits', {})}
    return {'case': case, 'context_ids': len(ids), 'linked_parents': len(records), 'verified_parents': len(verified)}


def load(app, case):
    try:
        path = _path(app, case)
        if path.stat().st_size > 4 * 1024 * 1024:
            raise ValueError('Index budget exceeded')
        value = json.loads(path.read_text(encoding='utf-8'))
        digest = value.pop('sha256')
        binding = dict(value['binding'])
        implementation = binding.pop('implementation', None)
        if (digest != canonical_hash(value) or binding != _binding(app, case)
                or implementation not in {IMPLEMENTATION_SHA, LEGACY_IMPLEMENTATION_SHA}):
            raise ValueError('Index binding mismatch')
        return value
    except (OSError, KeyError, ValueError) as error:
        raise ValueError('逐原子母分子与环境位置索引尚未准备或已变更。') from error


def detail(app, scope, sample_id, target, match_index):
    case = scope['case']
    with expanded_index(app,case) as index:
        if index is not None:
            db, _ = index
            row = db.execute('''SELECT p.payload,h.hits FROM positions i JOIN parent p USING(sample_id)
                JOIN parent_hits h USING(case_id,sample_id) WHERE i.case_id=? AND i.target=? AND i.sample_id=?''',
                (case,target,sample_id)).fetchone()
            if row is None:
                raise PermissionError('该记录不属于当前环境的已验证参考池。')
            hits = json.loads(row[1])[target]
            if not 0 <= match_index < len(hits):
                raise ValueError('匹配序号超出范围')
            return json.loads(row[0]),hits
    index = load(app, scope['case'])
    location = index['records'].get(sample_id, {})
    hits = location.get('hits', {}).get(target, [])
    if not hits or sample_id not in index['members'][target]:
        raise PermissionError('该记录不属于当前环境的已验证参考池。')
    record, = app.reference_catalog.records('local', PARENT, [sample_id])
    if record['role'] != 'context' or canonical_hash(record['canonical_smiles']) != location['graph']:
        raise ValueError('母分子参考结构与环境位置索引不一致。')
    if not 0 <= match_index < len(hits):
        raise ValueError('匹配序号超出范围')
    return record, hits
