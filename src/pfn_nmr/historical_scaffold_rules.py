"""Historical aromatic-parent rules for offline drafts on known structures.

Graph operations adapted from verified historical sources. See EXACT_SCAFFOLDS.md
for source hashes, the C20 configuration and the audit against frozen labels.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations

from rdkit import Chem

from .datasets import connectivity


HETERO_ATOMS = {7, 8, 9, 15, 16, 17, 35, 53}
MIN_CARBON = 10


@dataclass(frozen=True)
class ParentRule:
    target_c: int
    min_c: int
    include_ring_bonds: bool = False


PARENT_RULES = {
    family: ParentRule(target, max(4, target - 8))
    for family, target in {
        "coumarins": 9,
        "flavonoids": 15,
        "lignans": 18,
        "monoterpenoids": 10,
        "sesquiterpenoids": 15,
        "triterpenoids": 30,
    }.items()
}
# The original C20 build evaluated ring C–hetero cuts and used an 8-C floor.
PARENT_RULES["diterpenoids"] = ParentRule(20, 8, include_ring_bonds=True)


@dataclass(frozen=True)
class ScaffoldDraft:
    family: str
    input_representation: str
    skeleton_smiles: str | None
    used_multicut: bool | None
    prune_steps: int | None


def draft_scaffold(family: str, smiles: str) -> ScaffoldDraft:
    """Generate an offline draft from an independently annotated reference."""
    if not isinstance(family, str) or (family != "alkaloids" and family not in PARENT_RULES):
        raise ValueError("A supported, independently annotated natural-product family is required")
    if not isinstance(smiles, str) or not smiles.strip():
        raise ValueError("A known reference SMILES is required")
    representation = "isomeric_smiles"
    if family == "diterpenoids":
        # The frozen connectivity representation reproduces the audited C20 labels.
        _, smiles = connectivity(smiles)
        representation = "connectivity_smiles"
    molecule = Chem.MolFromSmiles(smiles)
    if molecule is None or not 1 <= molecule.GetNumAtoms() <= 1000:
        raise ValueError("Invalid reference structure or more than 1000 atoms")
    if family == "alkaloids":
        result = ncore_skeleton_smiles(molecule)
        if result is None:
            return ScaffoldDraft(family, representation, None, None, None)
        skeleton, _, _, multicut, steps = result
    else:
        parent, multicut, steps = prune_parent(molecule, PARENT_RULES[family])
        skeleton = aromatic_preserved_parent_smiles(parent)
    return ScaffoldDraft(family, representation, skeleton, multicut, steps)


def safe_sanitize(mol: Chem.Mol) -> Chem.Mol:
    try:
        Chem.SanitizeMol(mol)
    except Exception:
        mol.UpdatePropertyCache(strict=False)
    return mol


def clean_input(mol: Chem.Mol) -> Chem.Mol:
    return safe_sanitize(Chem.RemoveHs(Chem.Mol(mol), sanitize=False))


def atom_counts(mol: Chem.Mol, atoms: set[int] | None = None) -> tuple[int, int, int]:
    iterator = mol.GetAtoms() if atoms is None else (mol.GetAtomWithIdx(i) for i in atoms)
    carbon = hetero = heavy = 0
    for atom in iterator:
        num = atom.GetAtomicNum()
        if num > 1:
            heavy += 1
        if num == 6:
            carbon += 1
        elif num in HETERO_ATOMS:
            hetero += 1
    return carbon, hetero, heavy


def ring_count_for_atoms(mol: Chem.Mol, atoms: set[int]) -> int:
    return sum(1 for ring in mol.GetRingInfo().AtomRings() if set(ring).issubset(atoms))


def fragment_score(mol: Chem.Mol, atoms: set[int], target_c: int) -> tuple[int, int, int, int, int]:
    carbon, hetero, heavy = atom_counts(mol, atoms)
    rings = ring_count_for_atoms(mol, atoms)
    outside_window = 0 if target_c - 5 <= carbon <= target_c + 5 else 1
    return (abs(carbon - target_c), outside_window, hetero, -rings, -heavy)


def mol_score(mol: Chem.Mol, target_c: int) -> tuple[int, int, int, int, int]:
    return fragment_score(mol, set(range(mol.GetNumAtoms())), target_c)


def c_hetero_bonds(mol: Chem.Mol, include_ring_bonds: bool) -> list[tuple[int, int, int]]:
    out = []
    for bond in mol.GetBonds():
        if not include_ring_bonds and bond.IsInRing():
            continue
        a_idx = bond.GetBeginAtomIdx()
        b_idx = bond.GetEndAtomIdx()
        a_num = bond.GetBeginAtom().GetAtomicNum()
        b_num = bond.GetEndAtom().GetAtomicNum()
        if a_num == 6 and b_num in HETERO_ATOMS:
            out.append((bond.GetIdx(), a_idx, b_idx))
        elif b_num == 6 and a_num in HETERO_ATOMS:
            out.append((bond.GetIdx(), b_idx, a_idx))
    return out


def candidate_cut_groups(mol: Chem.Mol, include_ring_bonds: bool = False) -> list[tuple[int, ...]]:
    groups: set[tuple[int, ...]] = set()
    by_carbon: defaultdict[int, list[int]] = defaultdict(list)
    by_hetero: defaultdict[int, list[int]] = defaultdict(list)
    for bond_idx, carbon_idx, hetero_idx in c_hetero_bonds(mol, include_ring_bonds):
        groups.add((bond_idx,))
        by_carbon[carbon_idx].append(bond_idx)
        by_hetero[hetero_idx].append(bond_idx)
    for bucket in list(by_carbon.values()) + list(by_hetero.values()):
        unique = sorted(set(bucket))
        if len(unique) < 2:
            continue
        if len(unique) <= 5:
            for r in range(2, len(unique) + 1):
                for combo in combinations(unique, r):
                    groups.add(tuple(combo))
        else:
            groups.add(tuple(unique))
            for combo in combinations(unique, 2):
                groups.add(tuple(combo))
    return sorted(groups, key=lambda g: (len(g), g))


def cut_mol(mol: Chem.Mol, group: tuple[int, ...]) -> Chem.Mol | None:
    rw = Chem.RWMol(mol)
    pairs = []
    for bond_idx in group:
        if bond_idx >= mol.GetNumBonds():
            return None
        bond = mol.GetBondWithIdx(bond_idx)
        pairs.append((bond.GetBeginAtomIdx(), bond.GetEndAtomIdx()))
    for a_idx, b_idx in pairs:
        if rw.GetBondBetweenAtoms(a_idx, b_idx) is not None:
            rw.RemoveBond(a_idx, b_idx)
    return safe_sanitize(rw.GetMol())


def keep_atoms(mol: Chem.Mol, atoms: set[int]) -> Chem.Mol:
    rw = Chem.RWMol(mol)
    for idx in sorted(set(range(mol.GetNumAtoms())) - atoms, reverse=True):
        rw.RemoveAtom(idx)
    return safe_sanitize(rw.GetMol())


def select_best_fragment(cut: Chem.Mol, rule: ParentRule) -> set[int] | None:
    frags = [set(f) for f in Chem.GetMolFrags(cut, asMols=False, sanitizeFrags=False)]
    frags = [f for f in frags if atom_counts(cut, f)[0] >= rule.min_c]
    if not frags:
        return None
    return min(frags, key=lambda f: fragment_score(cut, f, rule.target_c))


def best_step(mol: Chem.Mol, rule: ParentRule) -> tuple[Chem.Mol, bool] | None:
    target_c = rule.target_c
    current_score = mol_score(mol, target_c)
    best = None
    for group in candidate_cut_groups(mol, rule.include_ring_bonds):
        cut = cut_mol(mol, group)
        if cut is None:
            continue
        if len(Chem.GetMolFrags(cut, asMols=False, sanitizeFrags=False)) <= 1:
            continue
        keep = select_best_fragment(cut, rule)
        if not keep:
            continue
        discard = set(range(cut.GetNumAtoms())) - keep
        discard_c, discard_h, discard_heavy = atom_counts(cut, discard)
        if discard_heavy == 0:
            continue
        candidate_score = fragment_score(cut, keep, target_c)
        keep_c, _, keep_heavy = atom_counts(cut, keep)
        removes_hetero_substituent = discard_h > 0
        improves_target_parent = candidate_score[:2] < current_score[:2]
        reduces_parent_hetero = candidate_score[2] < current_score[2]
        if not (removes_hetero_substituent or improves_target_parent or reduces_parent_hetero):
            continue
        rank = (
            candidate_score,
            0 if keep_c == target_c else 1,
            len(group),
            -discard_h,
            -discard_c,
            -keep_heavy,
        )
        if best is None or rank < best[0]:
            best = (rank, keep_atoms(cut, keep), len(group) > 1)
    if best is None:
        return None
    return best[1], best[2]


def prune_parent(mol: Chem.Mol, rule: ParentRule, max_rounds: int = 80) -> tuple[Chem.Mol, bool, int]:
    current = clean_input(mol)
    used_multicut = False
    seen = set()
    steps = 0
    for _ in range(max_rounds):
        smi = Chem.MolToSmiles(current, canonical=True, isomericSmiles=False)
        if smi in seen:
            break
        seen.add(smi)
        step = best_step(current, rule)
        if step is None:
            break
        current, was_multi = step
        used_multicut = used_multicut or was_multi
        steps += 1
    return current, used_multicut, steps


def aromatic_preserved_parent_smiles(mol: Chem.Mol) -> str:
    rw = Chem.RWMol(mol)
    aromatic_atoms = set()
    for bond in rw.GetBonds():
        if bond.GetIsAromatic():
            aromatic_atoms.add(bond.GetBeginAtomIdx())
            aromatic_atoms.add(bond.GetEndAtomIdx())
    for atom in rw.GetAtoms():
        atom.SetFormalCharge(0)
        atom.SetIsotope(0)
        atom.SetChiralTag(Chem.ChiralType.CHI_UNSPECIFIED)
        atom.SetNoImplicit(False)
        atom.SetIsAromatic(atom.GetIdx() in aromatic_atoms)
    for bond in rw.GetBonds():
        bond.SetStereo(Chem.BondStereo.STEREONONE)
        if not bond.GetIsAromatic():
            bond.SetBondType(Chem.BondType.SINGLE)
            bond.SetIsAromatic(False)
    out = safe_sanitize(rw.GetMol())
    return Chem.MolToSmiles(out, canonical=True, isomericSmiles=False)


def atom_counts_for(mol: Chem.Mol, atoms: set[int] | None = None) -> dict[str, int]:
    iterator = mol.GetAtoms() if atoms is None else (mol.GetAtomWithIdx(i) for i in atoms)
    out = {"heavy": 0, "carbon": 0, "hetero": 0, "nitrogen": 0}
    for atom in iterator:
        num = atom.GetAtomicNum()
        if num > 1:
            out["heavy"] += 1
        if num == 6:
            out["carbon"] += 1
        if num in HETERO_ATOMS:
            out["hetero"] += 1
        if num == 7:
            out["nitrogen"] += 1
    return out


def best_n_fragment(cut: Chem.Mol) -> set[int] | None:
    frags = [set(f) for f in Chem.GetMolFrags(cut, asMols=False, sanitizeFrags=False)]
    if not frags:
        return None

    def score(frag: set[int]) -> tuple[int, int, int, int, int]:
        counts = atom_counts_for(cut, frag)
        rings = ring_count_for_atoms(cut, frag)
        # For alkaloids, C-O/C-S/etc. cuts should behave like the previous
        # 500-class skeleton workflow: choose the main parent framework instead
        # of forcing the N-containing side chain to remain. N is checked only
        # after pruning; no-N final skeletons are excluded from alkaloid classes.
        return (rings, counts["heavy"], counts["carbon"], counts["nitrogen"], -counts["hetero"])

    return max(frags, key=score)


def ncore_step(mol: Chem.Mol) -> tuple[Chem.Mol, bool] | None:
    current_counts = atom_counts_for(mol)
    if current_counts["nitrogen"] == 0:
        return None
    current_rings = mol.GetRingInfo().NumRings()
    current_heavy = current_counts["heavy"]
    best = None
    for group in candidate_cut_groups(mol):
        # Alkaloid-specific rule: do not cut any bond touching nitrogen.
        # N may be a substituent or part of the core; preserving all C-N bonds
        # avoids collapsing a large carbon framework into a small amine fragment.
        touches_nitrogen = False
        for bond_idx in group:
            bond = mol.GetBondWithIdx(bond_idx)
            if bond.GetBeginAtom().GetAtomicNum() == 7 or bond.GetEndAtom().GetAtomicNum() == 7:
                touches_nitrogen = True
                break
        if touches_nitrogen:
            continue
        cut = cut_mol(mol, group)
        if cut is None:
            continue
        if len(Chem.GetMolFrags(cut, asMols=False, sanitizeFrags=False)) <= 1:
            continue
        keep = best_n_fragment(cut)
        if not keep:
            continue
        keep_counts = atom_counts_for(cut, keep)
        drop = set(range(cut.GetNumAtoms())) - keep
        drop_counts = atom_counts_for(cut, drop)
        if drop_counts["heavy"] == 0:
            continue
        # For alkaloids, keep the N core. Do not discard N atoms; otherwise the
        # same molecule may collapse into a non-alkaloid-like carbon framework.
        if drop_counts["nitrogen"] > 0:
            continue
        keep_rings = ring_count_for_atoms(cut, keep)
        drop_rings = ring_count_for_atoms(cut, drop)
        # Ring loss is allowed when the dropped fragment has no nitrogen and is
        # detached through non-ring C-O/C-S/etc. bonds. This removes benzyl/aryl
        # ether and glycoside-like substituents while preserving all C-N links.
        # Ring C-O bonds inside the core are never candidates because ring bonds
        # are filtered out before this point.
        if current_rings > 0 and keep_rings == 0:
            continue
        if current_rings == 0 and keep_counts["heavy"] < max(4, int(current_heavy * 0.55)):
            continue
        rank = (
            drop_counts["hetero"],
            drop_counts["heavy"],
            drop_rings,
            keep_rings,
            keep_counts["heavy"],
            keep_counts["carbon"],
            keep_counts["nitrogen"],
            -len(group),
        )
        if best is None or rank > best[0]:
            best = (rank, keep_atoms(cut, keep), len(group) > 1)
    if best is None:
        return None
    return best[1], best[2]


def prune_ncore(mol: Chem.Mol, max_rounds: int = 80) -> tuple[Chem.Mol, bool, int]:
    current = clean_input(mol)
    used_multicut = False
    steps = 0
    seen: set[str] = set()
    for _ in range(max_rounds):
        smi = Chem.MolToSmiles(current, canonical=True, isomericSmiles=False)
        if smi in seen:
            break
        seen.add(smi)
        step = ncore_step(current)
        if step is None:
            break
        current, was_multi = step
        used_multicut = used_multicut or was_multi
        steps += 1
    return current, used_multicut, steps


def ncore_skeleton_smiles(mol: Chem.Mol) -> tuple[str, dict[str, int], int, bool, int] | None:
    parent, used_multi, steps = prune_ncore(mol)
    counts = atom_counts_for(parent)
    if counts["nitrogen"] <= 0:
        return None
    skel = aromatic_preserved_parent_smiles(parent)
    skel_mol = Chem.MolFromSmiles(skel)
    skel_counts = atom_counts_for(skel_mol) if skel_mol is not None else {"nitrogen": 0, "carbon": 0}
    if skel_mol is None or skel_counts["nitrogen"] <= 0:
        return None
    if skel_counts["carbon"] < MIN_CARBON:
        return None
    counts = skel_counts
    rings = skel_mol.GetRingInfo().NumRings()
    return skel, counts, rings, used_multi, steps
