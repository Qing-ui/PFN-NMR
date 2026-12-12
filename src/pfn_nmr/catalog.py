"""Import recovered fixtures and create persisted custom subsets locally."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from .features import canonical_hash
from .store import LocalFeatureStore, ROLES, file_hash
from .workspace import ReferenceCatalog


def import_inspection(source, store, owner="local"):
    protocol = json.loads((source / "feature_protocol_2662.json").read_text(encoding="utf-8"))
    result = {"blocks": {}, "skipped": {}}
    for folder in sorted(p for p in source.iterdir() if p.is_dir() and (p / "samples.npz").exists()):
        name = folder.name
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        data = np.load(folder / "samples.npz", allow_pickle=False)
        ids = data["sample_ids"].tolist()
        roles = [ROLES[int(i)] for i in data["roles"]]
        raw_path = folder / "raw_records.json"
        if raw_path.exists():
            raw = json.loads(raw_path.read_text(encoding="utf-8"))
            if [r["sample_id"] for r in raw] != ids or [r["role"] for r in raw] != roles:
                raise ValueError("Raw records and matrix row order disagree")
            groups = [r["canonical_connectivity_smiles"] for r in raw]
            labels = data["y"].tolist()
            vocabulary = manifest["selected_classes"]
            schema_hash = canonical_hash(protocol)
        elif name == "carbon_CH3":
            members = [m for role in ROLES for m in manifest["members"][role]]
            if [m["sample_id"] for m in members] != ids:
                raise ValueError("Atomic members and matrix row order disagree")
            ids = [str(m["sample_id"]) + ":C" + str(m["target_atom_index"]) for m in members]
            groups = [str(m["group"]) for m in members]
            vocabulary = ["CH3:source_class_" + str(c["class_index"]) for c in manifest["class_definitions"]]
            labels = [vocabulary[int(y)] for y in data["y"]]
            schema_hash = canonical_hash({"base_protocol": protocol, "carbon_protocol_sha256": file_hash(source / "carbon_protocol.json")})
        else:
            result["skipped"][name] = "Fixture lacks row-level molecular group IDs; export assertion alone is insufficient for reusable storage"
            continue
        block = store.register(owner=owner, snapshot="server-inspection-20261031/" + name,
            schema_hash=schema_hash, entity=manifest["entity"], matrix=data["X_raw"],
            sample_ids=ids, groups=groups, roles=roles, labels=labels, vocabulary=vocabulary,
            provenance={"source_manifest_sha256": file_hash(folder / "manifest.json"),
                        "fixture_sha256": file_hash(folder / "samples.npz"),
                        "base_protocol_hash": canonical_hash(protocol),
                        "source_domain": "Mnova predicted NMR", "case": name})
        task = store.create_subset(owner=owner, block_id=block, targets=vocabulary)
        result["blocks"][name] = {"block_id": block, "task_id": task, "classes": vocabulary,
                                   "verification": store.verify(owner, block), "preflight": store.preflight(owner, task)}
        project_root=store.root.parent.parent
        if source.resolve().is_relative_to(project_root):
            registry=ReferenceCatalog(store,project_root)
            registry.register(owner,name,result["blocks"][name],folder.resolve().relative_to(project_root).as_posix())
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--owner", default="local")
    sub = parser.add_subparsers(dest="command", required=True)
    load = sub.add_parser("import-inspection")
    load.add_argument("--source", type=Path, required=True)
    load.add_argument("--output", type=Path, required=True)
    subset = sub.add_parser("subset")
    subset.add_argument("--block-id", required=True)
    subset.add_argument("--classes", nargs="+", required=True)
    args = parser.parse_args()
    store = LocalFeatureStore(args.store)
    if args.command == "import-inspection":
        result = import_inspection(args.source, store, args.owner)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"imported": list(result["blocks"]), "skipped": result["skipped"], "report": str(args.output)}, ensure_ascii=False))
    else:
        task = store.create_subset(owner=args.owner, block_id=args.block_id, targets=args.classes)
        print(json.dumps(store.preflight(args.owner, task), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
