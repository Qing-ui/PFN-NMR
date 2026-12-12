"""Offline, resumable full-corpus membership of the 583 frozen named cores.

The immutable source catalog and historical training labels are never changed.
Prediction and browsing only read the separately published membership index.
"""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
from pathlib import Path
import sqlite3
import time
import zlib

from rdkit import Chem, rdBase

from . import historical_scaffold_rules as rules
from .coconut_build import BuildLease
from .coconut_store import CoconutCatalog, readonly
from .datasets import connectivity
from .features import canonical_hash

SYSTEM = "skeleton583_generated"
FORMAT = "pfn-coconut-scaffolds-v1"
_DEFINITIONS = None


def frozen_definitions(project):
    project = Path(project)
    manifest = json.loads((project / "data/historical584_20261101/manifest.json").read_text("utf-8"))
    vocabulary = json.loads((project / "configs/libraries/historical_skeleton584.json").read_text("utf-8"))
    if manifest["classes"] != vocabulary["classes"] or len(vocabulary["classes"]) != 584:
        raise ValueError("Frozen scaffold order differs")
    result = []
    for label in vocabulary["classes"]:
        if label == "OTHER":
            continue
        family = "diterpenoids" if label.startswith("apmchparent_") else label.partition("_skel_")[0]
        if family not in {*rules.PARENT_RULES, "alkaloids"}:
            raise ValueError("Unknown frozen scaffold family")
        graph = manifest["skeleton_graphs"][label]
        # Historical normalized graph strings can deliberately be non-kekulizable.
        # They are identity encodings, not newly valence-completed molecules.
        if not graph or Chem.MolFromSmiles(graph, sanitize=False) is None:
            raise ValueError("Invalid frozen named scaffold")
        result.append({"code": len(result), "label_id": label, "family": family, "smiles": graph})
    if len({(d["family"], d["smiles"]) for d in result}) != 583:
        raise ValueError("Ambiguous frozen family/core identity")
    return result


def source_families(pathway, superclass, fineclass):
    """Original source annotations route rules; label IDs are never inputs.

    The original general and alkaloid builds had independent source selection.
    Keep both applicable branches instead of silently resolving their overlap.
    """
    sup, fine = (superclass or "").strip().lower(), (fineclass or "").strip().lower()
    general = None
    if sup in {"flavonoids", "isoflavonoids"}:
        general = "flavonoids"
    elif sup in {"triterpenoids", "sesquiterpenoids", "monoterpenoids", "coumarins"}:
        general = sup
    elif sup == "lignans" or "lignan" in fine:
        general = "lignans"
    families = [general] if general else []
    # The original C20 input also contains e.g. Atisane diterpenoids under
    # Pseudoalkaloids. Keep this explicit source class evidence; superclass
    # alone would lose an entire frozen named core.
    if sup == 'diterpenoids' or 'diterpenoid' in fine:
        families.append('diterpenoids')
    if (pathway or "").strip() == "Alkaloids":
        families.append("alkaloids")
    return families


def _init(definitions):
    global _DEFINITIONS
    _DEFINITIONS = {(d["family"], d["smiles"]): d["code"] for d in definitions}
    rdBase.DisableLog("rdApp.*")


def _generate(family, smiles):
    representation = smiles
    if family == "diterpenoids":
        _, representation = connectivity(smiles)
    molecule = Chem.MolFromSmiles(representation)
    if molecule is None or not 1 <= molecule.GetNumAtoms() <= 1000:
        raise ValueError("invalid_reference_structure")
    for atom in molecule.GetAtoms():
        atom.SetIntProp("pfn_origin", atom.GetIdx())
    if family == "alkaloids":
        parent, multi, steps = rules.prune_ncore(molecule)
        skeleton = rules.aromatic_preserved_parent_smiles(parent)
        core = Chem.MolFromSmiles(skeleton)
        if core is None or not any(a.GetAtomicNum() == 7 for a in core.GetAtoms()) or sum(
                a.GetAtomicNum() == 6 for a in core.GetAtoms()) < rules.MIN_CARBON:
            skeleton = None
    else:
        parent, multi, steps = rules.prune_parent(molecule, rules.PARENT_RULES[family])
        skeleton = rules.aromatic_preserved_parent_smiles(parent)
    return molecule, parent, skeleton, multi, steps


def _source_occurrence(graph, molecule, parent):
    original = Chem.Mol(zlib.decompress(graph))
    Chem.SanitizeMol(original)
    for atom in original.GetAtoms():
        atom.SetIntProp("pfn_source", atom.GetIdx())
    heavy = Chem.RemoveHs(original)
    query = Chem.Mol(molecule)
    # C20 connectivity deliberately removes isotope and stereo annotations.
    for atom in query.GetAtoms():
        atom.SetIsotope(0)
    match = heavy.GetSubstructMatch(query, useChirality=False)
    if len(match) != molecule.GetNumAtoms():
        raise ValueError("canonical_to_source_atom_mapping_failed")
    mapped = {i: heavy.GetAtomWithIdx(j).GetIntProp("pfn_source") for i, j in enumerate(match)}
    atoms = [mapped[a.GetIntProp("pfn_origin")] for a in parent.GetAtoms()]
    bonds = []
    for bond in parent.GetBonds():
        a, b = atoms[bond.GetBeginAtomIdx()], atoms[bond.GetEndAtomIdx()]
        source_bond = original.GetBondBetweenAtoms(a, b)
        if source_bond is None:
            raise ValueError("core_to_source_bond_mapping_failed")
        bonds.append(source_bond.GetIdx())
    return {"atoms": atoms, "bonds": bonds}


def annotate(row):
    row_id, smiles, pathway, superclass, fineclass, graph = row
    families = source_families(pathway, superclass, fineclass)
    generated, members, errors = [], [], []
    for family in families:
        try:
            molecule, parent, key, multi, steps = _generate(family, smiles)
            code = _DEFINITIONS.get((family, key))
            item = {"family": family, "skeleton_smiles": key, "used_multicut": multi,
                    "prune_steps": steps, "code": code}
            if code is not None:
                try:
                    item["occurrence"] = _source_occurrence(graph, molecule, parent)
                except (ValueError, RuntimeError) as error:
                    # Core equality remains valid; position availability is separate.
                    item["position_error"] = str(error)
                members.append((code, row_id, zlib.compress(json.dumps(item, separators=(",", ":")).encode(), 1)))
            generated.append(item)
        except (ValueError, RuntimeError) as error:
            errors.append({"family": family, "error": str(error)})
    status = ("ambiguous" if len(members) > 1 else "matched" if members else
              "error" if errors else "no_named_core" if families else "outside_source_families")
    detail = {"families": families, "generated": generated, "errors": errors}
    return (row_id, status, zlib.compress(json.dumps(detail, separators=(",", ":")).encode(), 1)), members


def _json(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def build(catalog, output, definitions, *, workers=4, chunk_rows=512, max_chunks=None):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    contract = {"format": FORMAT, "corpus_revision": catalog.revision,
                "source_sha256": catalog.manifest["source_sha256"], "source_records": catalog.manifest["records"],
                "definitions": definitions, "rules_sha256": hashlib.sha256(Path(rules.__file__).read_bytes()).hexdigest(),
                "builder_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), "rdkit": rdBase.rdkitVersion,
                "routing": "source_annotations_explicit_diterpenoid_class_v2", "label_system": SYSTEM,
                "sampling_cap": None, "other_policy": "not_inferred", "positions": "source_graph_zero_based"}
    with BuildLease(output):
        manifest_path = output / "manifest.json"
        if manifest_path.exists():
            published = json.loads(manifest_path.read_text("utf-8"))
            if published["contract_hash"] != canonical_hash(contract):
                raise ValueError("Published scaffold index has another contract")
            return published
        db = sqlite3.connect((output / "index.sqlite").resolve().as_uri(), uri=True, timeout=60)
        try:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS records(row_id INTEGER PRIMARY KEY,status TEXT NOT NULL,detail_z BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS members(code INTEGER,row_id INTEGER,detail_z BLOB NOT NULL,PRIMARY KEY(code,row_id)) WITHOUT ROWID;
                CREATE TABLE IF NOT EXISTS vocabulary(code INTEGER PRIMARY KEY,label_id TEXT UNIQUE,family TEXT,smiles TEXT);
                CREATE TABLE IF NOT EXISTS support(code INTEGER,split_version TEXT,role TEXT,rows INTEGER,c_only INTEGER,full INTEGER,PRIMARY KEY(code,split_version,role));
            """)
            prior = db.execute("SELECT value FROM metadata WHERE key='contract'").fetchone()
            if prior and json.loads(prior[0]) != contract:
                raise ValueError("Scaffold resume contract changed")
            with db:
                db.execute("INSERT OR IGNORE INTO metadata VALUES ('contract',?)", (json.dumps(contract),))
                db.executemany("INSERT OR IGNORE INTO vocabulary VALUES (?,?,?,?)", [
                    (d["code"], d["label_id"], d["family"], d["smiles"]) for d in definitions])
            after = db.execute("SELECT COALESCE(MAX(row_id),-1) FROM records").fetchone()[0]
            count = db.execute("SELECT COUNT(*) FROM records").fetchone()[0]
            if count != after + 1:
                raise ValueError("Scaffold checkpoint is not a contiguous source prefix")
            started, chunks = time.monotonic(), 0
            with ProcessPoolExecutor(max_workers=workers, initializer=_init, initargs=(definitions,)) as pool:
                with readonly(catalog.root / "catalog.sqlite") as source:
                    while True:
                        rows = source.execute("""SELECT row_id,smiles,np_pathway,np_superclass,np_class,graph_z
                            FROM compounds WHERE row_id>? ORDER BY row_id LIMIT ?""", (after, chunk_rows)).fetchall()
                        if not rows:
                            break
                        computed = list(pool.map(annotate, map(tuple, rows), chunksize=16))
                        with db:
                            db.executemany("INSERT INTO records VALUES (?,?,?)", [r[0] for r in computed])
                            db.executemany("INSERT INTO members VALUES (?,?,?)", [m for _, members in computed for m in members])
                        after, count, chunks = rows[-1][0], count + len(rows), chunks + 1
                        progress = {"status": "building", "stage": "scaffold_labels", "records": count,
                                    "expected_records": contract["source_records"], "seconds_this_run": time.monotonic()-started}
                        _json(output / "progress.json", progress)
                        if chunks == 1 or chunks % 10 == 0:
                            print(json.dumps(progress), flush=True)
                        if max_chunks and chunks >= max_chunks:
                            return progress
            if count != contract["source_records"]:
                raise ValueError("Scaffold source count differs")
            print('Building scaffold membership and role support indexes', flush=True)
            db.execute("CREATE INDEX IF NOT EXISTS members_row ON members(row_id,code)")
            db.execute("ATTACH DATABASE ? AS corpus", ((catalog.root / "catalog.sqlite").as_uri()+"?mode=ro",))
            with db:
                db.execute("DELETE FROM support")
                db.execute("""INSERT INTO support SELECT m.code,r.split_version,r.role,COUNT(*),
                    SUM(c.default_usable_c_shift_only),SUM(c.default_usable_full)
                    FROM members m JOIN corpus.roles r USING(row_id) JOIN corpus.compounds c USING(row_id)
                    GROUP BY m.code,r.split_version,r.role""")
            statuses = dict(db.execute("SELECT status,COUNT(*) FROM records GROUP BY status"))
            matched = db.execute("SELECT COUNT(*) FROM records WHERE status IN ('matched','ambiguous')").fetchone()[0]
            members = db.execute("SELECT COUNT(*) FROM members").fetchone()[0]
            covered = db.execute("SELECT COUNT(DISTINCT code) FROM members").fetchone()[0]
            comparison = {"historical_named": db.execute("SELECT COUNT(*) FROM corpus.labels WHERE label_system='skeleton584' AND label_id<>'OTHER'").fetchone()[0]}
            comparison["same_generated_label"] = db.execute("""SELECT COUNT(*) FROM corpus.labels l
                JOIN vocabulary v ON v.label_id=l.label_id JOIN members m ON m.row_id=l.row_id AND m.code=v.code
                WHERE l.label_system='skeleton584' AND l.label_id<>'OTHER'""").fetchone()[0]
            comparison["additional_rows_without_historical_named_label"] = db.execute("""SELECT COUNT(*) FROM records p
                WHERE p.status IN ('matched','ambiguous') AND NOT EXISTS (SELECT 1 FROM corpus.labels l
                WHERE l.row_id=p.row_id AND l.label_system='skeleton584' AND l.label_id<>'OTHER')""").fetchone()[0]
            comparison["old_other_now_named"] = db.execute("""SELECT COUNT(DISTINCT m.row_id) FROM members m
                JOIN corpus.labels l ON l.row_id=m.row_id WHERE l.label_system='skeleton584' AND l.label_id='OTHER'""").fetchone()[0]
            integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
            if integrity != "ok":
                raise ValueError("Scaffold SQLite integrity failed")
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            result = {"format": FORMAT, "status": "ready", "label_system": SYSTEM,
                      "revision": canonical_hash(contract), "contract_hash": canonical_hash(contract),
                      "corpus_revision": catalog.revision, "records": count, "matched_records": matched,
                      "memberships": members, "classes": len(definitions), "covered_classes": covered,
                      "statuses": statuses, "comparison": comparison, "contract": contract,
                      "seconds_this_run": time.monotonic()-started, "integrity": integrity}
            migration = db.execute("SELECT value FROM metadata WHERE key='reused_prefix_provenance'").fetchone()
            if migration:
                result['reused_prefix_provenance'] = json.loads(migration[0])
            _json(manifest_path, result)
            _json(output / "progress.json", {k: v for k, v in result.items() if k != "contract"})
            return result
        finally:
            db.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--project", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--chunk-rows", type=int, default=512)
    parser.add_argument("--max-chunks", type=int)
    args = parser.parse_args()
    catalog = CoconutCatalog(args.catalog)
    result = build(catalog, args.output or catalog.root / "prepared" / SYSTEM,
                   frozen_definitions(args.project), workers=args.workers,
                   chunk_rows=args.chunk_rows, max_chunks=args.max_chunks)
    print(json.dumps({k: v for k, v in result.items() if k != "contract"}), flush=True)
    catalog.close()


if __name__ == "__main__":
    main()
