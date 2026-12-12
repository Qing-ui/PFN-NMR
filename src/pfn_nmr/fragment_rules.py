"""Recovered original ring-safe graph rules for known reference preparation.

The reviewed pure graph functions below retain the historical engine bodies.
No source CLI, file/database IO, environment mutation, process control or server
execution is included. This module never consumes unknown NMR Query records.
"""
from __future__ import annotations
import collections
import hashlib
import json
from pathlib import Path
import time
from rdkit import Chem, rdBase

ORIGINAL_ENGINE_SHA256='9ea72542334559131a172de0b71fab42ccb4e42e7faa4052fbb5ed964d7cc4d8'
ORIGINAL_RUNNER_SHA256='e0328fe13e6adb729636fe6b569a6410780298ffa0f2d6e4f71091b7fc3eb304'
ORIGINAL_BUILDER_SHA256='508393395664a4b5d88db44f22c6ac6b3703cc00a8be5e9c9022f289d22bf843'
VOCABULARY_SHA256='1f6dcce9bbf53bd2fb6745f93e91cde413183cc3095e4e90bfa06418d022db90'
ORIGINAL_RDKIT_VERSION='2025.09.3'
CAP=10
MAX_OCCURRENCES=250000
MAX_MOLECULE_SECONDS=180
BOND_SYMBOLS={Chem.BondType.SINGLE:'-',Chem.BondType.DOUBLE:'=',Chem.BondType.TRIPLE:'#',Chem.BondType.AROMATIC:':'}
IMPLEMENTATION_SHA256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()

def ring_systems(mol):
    """Connected components of cyclic bonds: fused, bridged, spiro stay whole.

    Bonds linking two otherwise separate rings are bridges and do not merge them.
    This protects ALL cycles, independent of a chosen SSSR representation.
    """
    adj = collections.defaultdict(set)
    for b in mol.GetBonds():
        if b.IsInRing():
            a, c = b.GetBeginAtomIdx(), b.GetEndAtomIdx()
            adj[a].add(c)
            adj[c].add(a)
    pending = set(adj)
    systems = []
    while pending:
        todo = [min(pending)]
        comp = set()
        while todo:
            a = todo.pop()
            if a in comp:
                continue
            comp.add(a)
            todo.extend(adj[a] - comp)
        pending -= comp
        systems.append(frozenset(comp))
    return sorted(systems, key=lambda x: min(x))

def ring_safe(atoms, systems):
    atoms = set(atoms)
    return all(not (atoms & s) or s <= atoms for s in systems)

def blocks(mol):
    systems = ring_systems(mol)
    covered = set().union(*systems) if systems else set()
    bs = systems + [frozenset([a.GetIdx()]) for a in mol.GetAtoms() if a.GetIdx() not in covered]
    bs.sort(key=lambda x: min(x))
    owner = {a: i for i, block in enumerate(bs) for a in block}
    adj = [set() for _ in bs]
    for b in mol.GetBonds():
        i, j = owner[b.GetBeginAtomIdx()], owner[b.GetEndAtomIdx()]
        if i != j:
            adj[i].add(j)
            adj[j].add(i)
    return systems, bs, adj

def induced_graph(mol, indices):
    """Identity graph; no H capping, external degree constraints or stereochemistry.

    Bracket graph SMILES is an unsanitized graph encoding, not a molecule with
    invented radical/H chemistry. SMARTS below is the matching definition.
    """
    r = Chem.RWMol()
    mapping = {}
    for i in sorted(indices):
        a = mol.GetAtomWithIdx(i)
        x = Chem.Atom(a.GetAtomicNum())
        x.SetFormalCharge(a.GetFormalCharge())
        x.SetIsAromatic(a.GetIsAromatic())
        x.SetNoImplicit(True)
        mapping[i] = r.AddAtom(x)
    for b in mol.GetBonds():
        i, j = b.GetBeginAtomIdx(), b.GetEndAtomIdx()
        if i in mapping and j in mapping:
            if b.GetBondType() not in BOND_SYMBOLS:
                raise ValueError('Unsupported bond type: ' + str(b.GetBondType()))
            r.AddBond(mapping[i], mapping[j], b.GetBondType())
    g = r.GetMol()
    g.UpdatePropertyCache(strict=False)
    return g

def graph_key(mol, indices):
    return Chem.MolToSmiles(induced_graph(mol, indices), canonical=True,
                            isomericSmiles=False, allHsExplicit=True)

def query_from_key(key):
    p = Chem.MolFromSmiles(key, sanitize=False)
    if p is None:
        raise ValueError('Bad graph key: ' + key)
    q = Chem.RWMol()
    for a in p.GetAtoms():
        charge = a.GetFormalCharge()
        charge = ('+' + str(charge)) if charge >= 0 else str(charge)
        arom = 'a' if a.GetIsAromatic() else 'A'
        q.AddAtom(Chem.AtomFromSmarts('[#%d;%s;%s]' % (a.GetAtomicNum(), charge, arom)))
    for b in p.GetBonds():
        q.AddBond(b.GetBeginAtomIdx(), b.GetEndAtomIdx(), b.GetBondType())
        q.ReplaceBond(q.GetNumBonds()-1, Chem.BondFromSmarts(BOND_SYMBOLS[b.GetBondType()]))
    return q.GetMol()

def boundary(mol, atoms):
    atoms = set(atoms)
    out = []
    for b in mol.GetBonds():
        a, c = b.GetBeginAtomIdx(), b.GetEndAtomIdx()
        if (a in atoms) != (c in atoms):
            if c in atoms:
                a, c = c, a
            x = mol.GetAtomWithIdx(c)
            out.append([a, c, BOND_SYMBOLS[b.GetBondType()], x.GetAtomicNum(),
                        x.GetFormalCharge(), str(x.GetHybridization()), x.GetIsAromatic()])
    return sorted(out)

def heavy_atom_graph_from_smiles(smiles, sample_id):
    """Build the identity graph after explicitly removing every H isotope.

    RDKit deliberately retains bonded deuterium during RemoveHs().  Fragment
    identity excludes hydrogen and isotopes, so remove atomic-number-one atoms
    directly and retain a graph-index-to-source-index mapping for audit.
    """
    source = Chem.MolFromSmiles(smiles)
    if source is None:
        raise ValueError('Invalid source SMILES for ' + str(sample_id))
    retained_source_indices = [a.GetIdx() for a in source.GetAtoms()
                               if a.GetAtomicNum() != 1]
    removed_hydrogen_atoms = 0
    removed_isotopic_hydrogen_atoms = 0
    rw = Chem.RWMol(source)
    for idx in range(source.GetNumAtoms() - 1, -1, -1):
        atom = source.GetAtomWithIdx(idx)
        if atom.GetAtomicNum() != 1:
            continue
        if atom.GetDegree() > 1:
            raise ValueError('Hydrogen with degree > 1 for ' + str(sample_id))
        removed_hydrogen_atoms += 1
        removed_isotopic_hydrogen_atoms += int(atom.GetIsotope() != 0)
        rw.RemoveAtom(idx)
    mol = rw.GetMol()
    mol.UpdatePropertyCache(strict=False)
    if any(a.GetAtomicNum() == 1 for a in mol.GetAtoms()):
        raise ValueError('Explicit hydrogen cleanup failed for ' + str(sample_id))
    if mol.GetNumAtoms() != len(retained_source_indices):
        raise AssertionError('Heavy-atom source mapping mismatch for ' + str(sample_id))
    return mol, retained_source_indices, {
        'removed_hydrogen_atoms': removed_hydrogen_atoms,
        'removed_isotopic_hydrogen_atoms': removed_isotopic_hydrogen_atoms,
    }

def enumerate_molecule(record):
    start = time.monotonic()
    m, source_atom_indices, cleanup = heavy_atom_graph_from_smiles(
        record['smiles'], record['sample_id'])
    systems, bs, adj = blocks(m)
    fragments = {}
    occurrences = 0
    sizes = collections.Counter()
    for root, block in enumerate(bs):
        if len(block) > CAP:
            continue
        initial = (root,)
        stack, seen = [initial], {initial}
        while stack:
            chosen = stack.pop()
            atoms = sorted(set().union(*(bs[i] for i in chosen)))
            assert 1 <= len(atoms) <= CAP and ring_safe(atoms, systems)
            key = graph_key(m, atoms)
            if key not in fragments:
                fragments[key] = {'nheavy': len(atoms), 'occurrences': [],
                                  'source_atom_occurrences': []}
            fragments[key]['occurrences'].append(atoms)
            fragments[key]['source_atom_occurrences'].append(
                [source_atom_indices[i] for i in atoms])
            occurrences += 1
            sizes[len(atoms)] += 1
            if occurrences > MAX_OCCURRENCES:
                raise RuntimeError('Enumeration occurrence guard exceeded; no truncated support allowed')
            if occurrences % 256 == 0 and time.monotonic()-start > MAX_MOLECULE_SECONDS:
                raise RuntimeError('Enumeration time guard exceeded; no truncated support allowed')
            if len(atoms) == CAP:
                continue
            frontier = set().union(*(adj[i] for i in chosen)) - set(chosen)
            for j in sorted(frontier, reverse=True):
                if j <= root or len(atoms)+len(bs[j]) > CAP:
                    continue
                nxt = tuple(sorted((*chosen, j)))
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
    return {'sample_index': record['sample_index'], 'nheavy': m.GetNumAtoms(),
            'ring_system_sizes': [len(s) for s in systems],
            'oversize_ring_atoms': sum(len(s) for s in systems if len(s) > CAP),
            'fragments': fragments, 'occurrences': occurrences,
            'occurrence_sizes': dict(sizes), 'seconds': time.monotonic()-start,
            'ring_integrity_checked_occurrences': occurrences,
            'source_atom_mapping': source_atom_indices, **cleanup}


class FrozenFragment412Rules:
    """Offline preparation only; absent labels require completed enumeration."""
    def __init__(self,vocabulary_path):
        with Path(vocabulary_path).open('rb') as stream:raw=stream.read(100001)
        if len(raw)>100000 or hashlib.sha256(raw).hexdigest()!=VOCABULARY_SHA256:
            raise ValueError('冻结412词表身份不一致，不能重排或自动替换')
        entries=json.loads(raw)
        if (len(entries)!=412 or [e['id'] for e in entries]!=[f'F{i+1:03d}' for i in range(412)] or
            len({e['graph_key'] for e in entries})!=412 or
            entries!=sorted(entries,key=lambda e:(-e['train_support'],e['graph_key']))):
            raise ValueError('冻结412词表顺序或图身份不一致')
        for entry in entries:
            graph=Chem.MolFromSmiles(entry['graph_key'],sanitize=False)
            if (graph is None or graph.GetNumAtoms()!=entry['nheavy'] or not 2<=entry['nheavy']<=CAP or
                entry['train_support']<5000 or entry['full_support']<entry['train_support']):
                raise ValueError('冻结412词表的来源支持或重原子范围无效')
        self._entries=entries
        self.implementation_sha256=IMPLEMENTATION_SHA256

    @property
    def classes(self):return [entry['id'] for entry in self._entries]

    def label_reference(self,record):
        if not isinstance(record,dict) or not isinstance(record.get('sample_id'),str) or not record['sample_id']:
            raise ValueError('片段标签准备需要明确的已知参考样品ID')
        smiles=record.get('canonical_smiles') or record.get('smiles')
        if not isinstance(smiles,str) or not smiles or len(smiles)>16384:
            raise ValueError('片段标签只能从已知参考结构生成，未知NMR不能调用')
        source=Chem.MolFromSmiles(smiles)
        if source is None or source.GetNumAtoms()>512:
            raise ValueError('片段参考结构无效或超过512原子准备预算')
        complete=enumerate_molecule(dict(sample_id=record['sample_id'],smiles=smiles,sample_index=0))
        labels=[];hits={}
        for entry in self._entries:
            match=complete['fragments'].get(entry['graph_key']);labels.append(int(match is not None))
            if match:
                hits[entry['id']]=[]
                for atom_ids in match['source_atom_occurrences']:
                    atoms=set(atom_ids)
                    bond_ids=[b.GetIdx() for b in source.GetBonds() if b.GetBeginAtomIdx() in atoms and b.GetEndAtomIdx() in atoms]
                    hits[entry['id']].append({'atoms':atom_ids,'bonds':bond_ids})
        return {'sample_id':record['sample_id'],'classes':self.classes,'labels':labels,'known':[True]*412,
            'occurrences':hits,'complete':True,'enumerated_occurrences':complete['occurrences'],
            'source_atom_mapping':complete['source_atom_mapping'],
            'binding':{'implementation_sha256':self.implementation_sha256,'vocabulary_sha256':VOCABULARY_SHA256,
                'original_engine_sha256':ORIGINAL_ENGINE_SHA256,'original_runner_sha256':ORIGINAL_RUNNER_SHA256,
                'original_builder_sha256':ORIGINAL_BUILDER_SHA256,'rdkit_version':rdBase.rdkitVersion,
                'original_rdkit_version':ORIGINAL_RDKIT_VERSION,'source_smiles_sha256':hashlib.sha256(smiles.encode()).hexdigest()}}
