"""Explicit offline substructure preparation, followed by indexed rule reads."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sqlite3
import time
import zlib

from rdkit import Chem, rdBase

from .coconut_store import CoconutCatalog, readonly
from .features import canonical_hash


def rule_definition(catalog, smarts, use_chirality=False):
    query = Chem.MolFromSmarts(smarts)
    if query is None or not query.GetNumAtoms():
        raise ValueError("Invalid SMARTS rule")
    definition = {"kind": "rdkit_substructure_v1", "smarts": Chem.MolToSmarts(query),
                  "use_chirality": bool(use_chirality), "corpus_revision": catalog.revision,
                  "rdkit": rdBase.rdkitVersion}
    return query, definition, canonical_hash(definition)


def prepare(catalog, smarts, *, use_chirality=False):
    """May scan fingerprint blocks once. This is never an inference read path."""
    query, definition, rule_hash = rule_definition(catalog, smarts, use_chirality)
    database = catalog.root / "rules.sqlite"
    connection = sqlite3.connect(database, timeout=60)
    connection.executescript("""
        CREATE TABLE IF NOT EXISTS rules (rule_hash TEXT PRIMARY KEY,definition_json TEXT NOT NULL,status TEXT NOT NULL,receipt_json TEXT);
        CREATE TABLE IF NOT EXISTS hits (rule_hash TEXT,row_id INTEGER,occurrences_json TEXT NOT NULL,PRIMARY KEY(rule_hash,row_id));
        CREATE TABLE IF NOT EXISTS unknown (rule_hash TEXT,row_id INTEGER,reason TEXT NOT NULL,PRIMARY KEY(rule_hash,row_id));
    """)
    old = connection.execute("SELECT status,receipt_json FROM rules WHERE rule_hash=?", (rule_hash,)).fetchone()
    if old and old[0] == "ready":
        connection.close()
        return {**json.loads(old[1]), "cache_hit": True}
    started = time.perf_counter()
    try:
        # BEGIN IMMEDIATE serializes preparation in the separate rule index;
        # catalog, source observations and shared X are never modified.
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("INSERT OR REPLACE INTO rules VALUES (?,?,?,NULL)",
                           (rule_hash, json.dumps(definition), "building"))
        connection.execute("DELETE FROM hits WHERE rule_hash=?", (rule_hash,))
        connection.execute("DELETE FROM unknown WHERE rule_hash=?", (rule_hash,))
        candidates = catalog.fingerprint_candidates(smarts)
        found = unknown = 0
        with readonly(catalog.root / "catalog.sqlite") as source:
            for start in range(0, len(candidates), 400):
                ids = list(map(int, candidates[start:start + 400]))
                placeholders = ",".join("?" for _ in ids)
                rows = source.execute(f"SELECT row_id,graph_z FROM compounds WHERE row_id IN ({placeholders}) ORDER BY row_id", ids)
                hit_rows, unknown_rows = [], []
                for row_id, graph in rows:
                    try:
                        if graph is None:
                            raise ValueError("unreadable_reference_structure")
                        molecule = Chem.Mol(zlib.decompress(graph))
                        Chem.SanitizeMol(molecule)
                        occurrences = []
                        for atoms in molecule.GetSubstructMatches(query, uniquify=True,
                                                useChirality=use_chirality, maxMatches=0):
                            bonds = [molecule.GetBondBetweenAtoms(atoms[b.GetBeginAtomIdx()], atoms[b.GetEndAtomIdx()]).GetIdx()
                                     for b in query.GetBonds()]
                            occurrences.append({"atoms": list(atoms), "bonds": bonds})
                        if occurrences:
                            hit_rows.append((rule_hash, row_id, json.dumps(occurrences, separators=(",", ":"))))
                    except (ValueError, RuntimeError) as error:
                        unknown_rows.append((rule_hash, row_id, str(error)))
                connection.executemany("INSERT INTO hits VALUES (?,?,?)", hit_rows)
                connection.executemany("INSERT INTO unknown VALUES (?,?,?)", unknown_rows)
                found += len(hit_rows)
                unknown += len(unknown_rows)
        receipt = {"rule_hash": rule_hash, "definition": definition,
                   "corpus_records": catalog.manifest["records"], "fingerprint_candidates": len(candidates),
                   "positive_rows": found, "unknown_rows": unknown,
                   "negative_rows": catalog.manifest["records"] - found - unknown,
                   "seconds": time.perf_counter() - started, "cache_hit": False,
                   "positions": "source_SDF_atom_and_bond_order_zero_based"}
        connection.execute("UPDATE rules SET status='ready',receipt_json=? WHERE rule_hash=?", (json.dumps(receipt), rule_hash))
        connection.commit()
        return receipt
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()


def hits(catalog, rule_hash, *, after=-1, limit=48):
    if type(limit) is not int or not 1 <= limit <= 200 or type(after) is not int or after < -1:
        raise ValueError("Invalid rule page")
    with readonly(catalog.root / "rules.sqlite") as connection:
        row = connection.execute("SELECT definition_json,status FROM rules WHERE rule_hash=?", (rule_hash,)).fetchone()
        if row is None or row[1] != "ready":
            raise ValueError("Rule index has not been prepared")
        if json.loads(row[0])["corpus_revision"] != catalog.revision:
            raise ValueError("Rule index belongs to another corpus")
        rows = connection.execute("SELECT row_id,occurrences_json FROM hits WHERE rule_hash=? AND row_id>? ORDER BY row_id LIMIT ?",
                                  (rule_hash, after, limit + 1)).fetchall()
    more = len(rows) > limit
    rows = rows[:limit]
    return {"rule_hash": rule_hash, "revision": catalog.revision,
            "records": [{"row_id": row[0], "occurrences": json.loads(row[1])} for row in rows],
            "next_after": rows[-1][0] if more else None}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--smarts", required=True)
    parser.add_argument("--use-chirality", action="store_true")
    args = parser.parse_args()
    catalog = CoconutCatalog(args.catalog)
    print(json.dumps(prepare(catalog, args.smarts, use_chirality=args.use_chirality), ensure_ascii=False))
    catalog.close()


if __name__ == "__main__":
    main()
