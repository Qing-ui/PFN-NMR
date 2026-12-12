"""Offline resumable full-source import. No task or carbon-count filtering."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
import gzip
import hashlib
import itertools
import json
import os
from pathlib import Path
import re
import sqlite3
import time
import zlib

import numpy as np
from rdkit import Chem, DataStructs, RDLogger, rdBase
from scipy import sparse

from . import features, mnova_sdf
from .coconut_store import FORMAT, VARIANT_BITS, CoconutCatalog

_PROTOCOL = None


def digest_file(path):
    value = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def atomic_json(path, value):
    path = Path(path)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("wb") as stream:
        stream.write(json_bytes(value))
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def file_stamp(path):
    stat = Path(path).stat()
    return {"path": str(Path(path).resolve()), "size": stat.st_size,
            "mtime_ns": stat.st_mtime_ns, "device": stat.st_dev, "inode": stat.st_ino}


def _initialize(protocol):
    global _PROTOCOL
    _PROTOCOL = protocol
    RDLogger.DisableLog("rdApp.*")


def _prop(mol, key):
    return mol.GetProp(key).strip() if mol.HasProp(key) else ""


def _row(item):
    graph = None
    error_blob = None
    properties = {}
    label = None
    smiles = formula = name = pathway = superclass = fineclass = ""
    carbon_count = heavy_count = 0
    status = "ok"
    source_id = None
    patterns = np.zeros(256, dtype=np.uint8)
    pattern_valid = 0
    spectra = []
    vector = np.zeros(_PROTOCOL["features"], dtype=np.float32)
    masks = {"default": 0, "gcnn": 0}
    try:
        mol, metadata = mnova_sdf.parse_record(item.payload, record_number=item.record_number,
                                              byte_offset=item.byte_offset, require_identifier=False)
        source_id = metadata["sample_id"] or None
        properties = {key: mol.GetProp(key) for key in mol.GetPropNames()}
        smiles = _prop(mol, "canonical_smiles")
        formula = _prop(mol, "molecular_formula")
        name = _prop(mol, "name") or _prop(mol, "iupac_name")
        pathway = _prop(mol, "np_classifier_pathway")
        superclass = _prop(mol, "np_classifier_superclass")
        fineclass = _prop(mol, "np_classifier_class")
        carbon_count = sum(a.GetAtomicNum() == 6 for a in mol.GetAtoms())
        heavy_count = sum(a.GetAtomicNum() > 1 for a in mol.GetAtoms())
        graph = zlib.compress(mol.ToBinary(Chem.PropertyPickleOptions.NoProps), 1)
        if source_id is None:
            status = "missing_identifier"
        try:
            parsed_labels = mnova_sdf.selected_source_labels(mol)
            if parsed_labels["skeleton584"]:
                label = (parsed_labels["skeleton584"], parsed_labels["skeleton_category"] or "")
        except ValueError as error:
            properties["pfn_label_import_error"] = str(error)

        try:
            # Pattern fingerprints use a sanitized H-suppressed copy. Stored
            # graph bytes retain the original atom order, H atoms and coordinates.
            match_mol = Chem.RemoveHs(Chem.Mol(mol), sanitize=False)
            Chem.SanitizeMol(match_mol)
            fp = Chem.PatternFingerprint(match_mol, fpSize=2048)
            on_bits = np.asarray(list(fp.GetOnBits()), dtype=np.int64)
            np.bitwise_or.at(patterns, on_bits // 8, (1 << (on_bits % 8)).astype(np.uint8))
            pattern_valid = 1
        except (ValueError, RuntimeError):
            pass

        for variant in ("default", "gcnn"):
            raw_status = _prop(mol, f"DTC_MNOVA_{variant.upper()}_STATUS") or "missing"
            flags = []
            carbons = np.empty((0, 3), dtype="<f8")
            protons = np.empty((0, 2), dtype="<f8")
            try:
                observed = mnova_sdf.parse_mnova_variant(mol, variant, require_ok=False)
                flags.extend(observed.quality_flags)
                carbons = np.asarray(observed.carbon_rows, dtype="<f8").reshape(-1, 3)
                protons = np.asarray(observed.proton_rows, dtype="<f8").reshape(-1, 2)
                c_ok = observed.carbon_complete and not any(
                    flag.startswith(("indexed_carbon_field_disagrees", "invalid_indexed_carbon", "duplicate_indexed_carbon"))
                    for flag in flags)
                h_ok = observed.hsqc_complete and not any(
                    flag.startswith(("indexed_hydrogen_field_disagrees", "invalid_indexed_hydrogen")) for flag in flags)
                if raw_status == "ok":
                    masks[variant] = int(c_ok) | (2 if c_ok and observed.carbon_type_complete else 0)
                    masks[variant] |= 4 if h_ok else 0
                    masks[variant] |= 8 if c_ok and h_ok else 0
                if variant == "default":
                    try:
                        vector = features.encode_observed_record(observed.feature_input(), _PROTOCOL)
                    except ValueError as error:
                        # Preserve unusable raw observations, but keep C-only
                        # access for records missing a proton's C shift.
                        flags.append("feature_pair_error:" + str(error))
                        masks[variant] &= 3
                        vector = features.encode_observed_record({
                            "carbon_rows": observed.feature_input()["carbon_rows"], "proton_rows": []}, _PROTOCOL)
            except (ValueError, RuntimeError) as error:
                flags.append("parse_error:" + str(error))
                masks[variant] = 0
            spectra.append((item.record_number - 1, variant, raw_status, masks[variant],
                            carbons.tobytes(), protons.tobytes(), json.dumps(flags, ensure_ascii=False)))
    except (ValueError, RuntimeError) as error:
        status = "parse_error"
        error_blob = zlib.compress(item.payload, 1)
        properties = {"pfn_parse_error": str(error)}
        found = re.search(rb">\s*<identifier>[^\r\n]*\r?\n([^\r\n]+)", item.payload)
        source_id = found[1].decode("utf-8", errors="replace").strip() if found else None
        for variant in ("default", "gcnn"):
            spectra.append((item.record_number - 1, variant, "unavailable", 0, b"", b"", json.dumps([str(error)])))
    compound = (item.record_number - 1, source_id, item.byte_offset, len(item.payload),
                hashlib.sha256(item.payload).hexdigest(), status, smiles, formula, name,
                carbon_count, heavy_count, pathway, superclass, fineclass, masks["default"], masks["gcnn"],
                graph, zlib.compress(json_bytes(properties), 1), error_blob)
    return compound, spectra, label, vector, patterns, pattern_valid


def _build_chunk(args):
    number, items, output_root = args
    started = time.monotonic()
    directory = Path(output_root) / "features" / f"{number:06d}"
    directory.mkdir(parents=True, exist_ok=True)
    compounds, spectra, labels = [], [], []
    vectors = np.empty((len(items), _PROTOCOL["features"]), dtype=np.float32)
    patterns = np.empty((len(items), 256), dtype=np.uint8)
    valid = np.empty(len(items), dtype=np.uint8)
    for position, item in enumerate(items):
        compound, observed, label, vector, pattern, known = _row(item)
        compounds.append(compound)
        spectra.extend(observed)
        if label:
            labels.append((compound[0], "skeleton584", label[0], label[1], "source_sdf_frozen_584"))
        vectors[position], patterns[position], valid[position] = vector, pattern, known
    matrix = sparse.csr_matrix(vectors)
    arrays = {"data": matrix.data.astype("<f4"), "indices": matrix.indices.astype("<u2"),
              "indptr": matrix.indptr.astype("<u4"), "patterns": patterns, "pattern_valid": valid}
    hashes = {}
    for name, array in arrays.items():
        path = directory / (name + ".npy")
        with path.open("wb") as stream:
            np.save(stream, array, allow_pickle=False)
            stream.flush()
            os.fsync(stream.fileno())
        hashes[name] = digest_file(path)
    receipt = {"number": number, "first_row": compounds[0][0], "rows": len(items),
               "nnz": int(matrix.nnz), "hashes": hashes, "seconds": time.monotonic() - started}
    atomic_json(directory / "receipt.json", receipt)
    return compounds, spectra, labels, receipt


def _schema(connection):
    generated = ",\n".join(f"{source}_usable_{name} INTEGER GENERATED ALWAYS AS (({source}_mask & {bits})={bits}) VIRTUAL"
                            for source in ("default", "gcnn") for name, bits in VARIANT_BITS.items())
    connection.executescript(f"""
        CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY,value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS compounds (
            row_id INTEGER PRIMARY KEY,source_id TEXT,byte_offset INTEGER NOT NULL,byte_length INTEGER NOT NULL,
            record_sha256 TEXT NOT NULL,parse_status TEXT NOT NULL,smiles TEXT,formula TEXT,name TEXT,
            carbon_count INTEGER,heavy_atom_count INTEGER,np_pathway TEXT,np_superclass TEXT,np_class TEXT,
            default_mask INTEGER NOT NULL,gcnn_mask INTEGER NOT NULL,graph_z BLOB,properties_z BLOB NOT NULL,
            parse_error_z BLOB,{generated});
        CREATE TABLE IF NOT EXISTS spectra (
            row_id INTEGER NOT NULL,variant TEXT NOT NULL,status TEXT NOT NULL,usable_mask INTEGER NOT NULL,
            carbon_data BLOB NOT NULL,proton_data BLOB NOT NULL,flags_json TEXT NOT NULL,
            PRIMARY KEY(row_id,variant));
        CREATE TABLE IF NOT EXISTS labels (
            row_id INTEGER NOT NULL,label_system TEXT NOT NULL,label_id TEXT NOT NULL,category TEXT NOT NULL,
            provenance TEXT NOT NULL,PRIMARY KEY(label_system,label_id,row_id));
        CREATE TABLE IF NOT EXISTS roles (
            row_id INTEGER NOT NULL,split_version TEXT NOT NULL,role TEXT NOT NULL,group_id TEXT NOT NULL,
            PRIMARY KEY(split_version,row_id));
        CREATE TABLE IF NOT EXISTS chunks (number INTEGER PRIMARY KEY,receipt_json TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS provenance (kind TEXT PRIMARY KEY,descriptor_json TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS label_support (
            label_system TEXT,label_id TEXT,split_version TEXT,role TEXT,rows INTEGER,c_only INTEGER,full INTEGER,
            PRIMARY KEY(label_system,label_id,split_version,role));
        CREATE TABLE IF NOT EXISTS vocabulary (
            label_system TEXT,code INTEGER,label_id TEXT,parent_id TEXT,PRIMARY KEY(label_system,code),
            UNIQUE(label_system,label_id));
        CREATE TABLE IF NOT EXISTS rule_cache (
            rule_hash TEXT PRIMARY KEY,definition_json TEXT,status TEXT,receipt_json TEXT);
        CREATE TABLE IF NOT EXISTS rule_hits (
            rule_hash TEXT,row_id INTEGER,atoms_json TEXT,bonds_json TEXT,PRIMARY KEY(rule_hash,row_id));
    """)


def _metadata(connection, key, value=None):
    if value is not None:
        connection.execute("INSERT OR REPLACE INTO metadata VALUES (?,?)", (key, json.dumps(value)))
        return value
    row = connection.execute("SELECT value FROM metadata WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else None


class BuildLease:
    def __init__(self, root):
        self.path = Path(root) / "build.lock"
    def __enter__(self):
        self.stream = self.path.open("a+b")
        self.stream.seek(0)
        if os.name == "nt":
            import msvcrt
            if not self.stream.read(1):
                self.stream.write(b"0")
                self.stream.flush()
            self.stream.seek(0)
            msvcrt.locking(self.stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(self.stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return self
    def __exit__(self, *_):
        self.stream.close()


def build(source, root, protocol_path, *, expected_rows, expected_sha256=None,
          chunk_rows=2048, workers=4, max_chunks=None, annotations=None):
    source, root = Path(source).resolve(), Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    with BuildLease(root):
        if (root / "manifest.json").exists():
            existing = CoconutCatalog(root)
            if existing.manifest["source_stamp"] != file_stamp(source):
                raise ValueError("Published corpus source version changed")
            return existing.status()
        protocol = json.loads(Path(protocol_path).read_text(encoding="utf-8"))
        contract = {"format": FORMAT, "source_stamp": file_stamp(source), "expected_rows": expected_rows,
                    "expected_sha256": expected_sha256, "protocol_hash": features.canonical_hash(protocol),
                    "chunk_rows": chunk_rows, "rdkit": rdBase.rdkitVersion,
                    "implementation": {p.name: digest_file(p) for p in (
                        Path(__file__), Path(mnova_sdf.__file__), Path(features.__file__))}}
        connection = sqlite3.connect(root / "catalog.sqlite", timeout=60)
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=FULL")
        connection.execute("PRAGMA cache_size=-65536")
        _schema(connection)
        previous = _metadata(connection, "contract")
        if previous and previous != contract:
            connection.close()
            raise ValueError("Resume contract differs; preserve this corpus and use a new output directory")
        with connection:
            _metadata(connection, "contract", contract)
        atomic_json(root / "feature_protocol.json", protocol)
        next_record = _metadata(connection, "records") or 0
        next_offset = _metadata(connection, "next_offset") or 0
        next_chunk = _metadata(connection, "next_chunk") or 0
        started = time.monotonic()
        source_hash = hashlib.sha256()
        # hashlib state is not portable. Resume verifies the already consumed
        # source prefix in large sequential blocks, without parsing it again.
        with source.open("rb") as stream:
            remaining = next_offset
            while remaining:
                block = stream.read(min(8 * 1024 * 1024, remaining))
                if not block:
                    raise ValueError("Source truncated before resume offset")
                source_hash.update(block)
                remaining -= len(block)
        iterator = mnova_sdf.iter_sdf_records(source, start_offset=next_offset,
                    start_record_number=next_record, include_empty_records=True)
        completed = 0
        exhausted = False
        futures = []
        processed = next_record
        offset = next_offset
        progress = {"status": "building", "stage": "records", "records": processed,
                    "expected_records": expected_rows, "source_bytes": source.stat().st_size,
                    "committed_bytes": next_offset, "output": str(root)}
        atomic_json(root / "progress.json", progress)

        def submit_one(executor):
            nonlocal next_chunk, exhausted
            items = list(itertools.islice(iterator, chunk_rows))
            if not items:
                exhausted = True
                return False
            for item in items:
                source_hash.update(item.payload)
            future = executor.submit(_build_chunk, (next_chunk, items, str(root)))
            futures.append((future, items[-1].byte_offset + len(items[-1].payload)))
            next_chunk += 1
            return True

        try:
            with ProcessPoolExecutor(max_workers=workers, initializer=_initialize, initargs=(protocol,)) as executor:
                for _ in range(min(workers * 2, max_chunks or workers * 2)):
                    if not submit_one(executor):
                        break
                while futures:
                    future, offset = futures.pop(0)
                    compounds, spectra, labels, receipt = future.result()
                    if receipt["first_row"] != processed:
                        raise ValueError("Chunk row order differs from committed corpus")
                    with connection:
                        connection.executemany("""INSERT INTO compounds (
                            row_id,source_id,byte_offset,byte_length,record_sha256,parse_status,smiles,formula,name,
                            carbon_count,heavy_atom_count,np_pathway,np_superclass,np_class,default_mask,gcnn_mask,
                            graph_z,properties_z,parse_error_z) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", compounds)
                        connection.executemany("INSERT INTO spectra VALUES (?,?,?,?,?,?,?)", spectra)
                        connection.executemany("INSERT INTO labels VALUES (?,?,?,?,?)", labels)
                        connection.execute("INSERT INTO chunks VALUES (?,?)", (receipt["number"], json.dumps(receipt)))
                        processed += receipt["rows"]
                        _metadata(connection, "records", processed)
                        _metadata(connection, "next_offset", offset)
                        _metadata(connection, "next_chunk", receipt["number"] + 1)
                    completed += 1
                    progress.update(records=processed, committed_bytes=offset,
                                    seconds=round(time.monotonic() - started, 2), last_chunk=receipt["number"])
                    atomic_json(root / "progress.json", progress)
                    print(json.dumps(progress), flush=True)
                    if not exhausted and (max_chunks is None or completed + len(futures) < max_chunks):
                        submit_one(executor)
            if not exhausted:
                atomic_json(root / "progress.json", {**progress, "status": "staged"})
                return {**progress, "status": "staged"}
            if processed != expected_rows:
                raise ValueError(f"Full source record count differs: {processed} != {expected_rows}")
            if offset != source.stat().st_size or file_stamp(source) != contract["source_stamp"]:
                raise ValueError("Source identity changed or source bytes were not fully consumed")
            source_sha = source_hash.hexdigest()
            if expected_sha256 and source_sha != expected_sha256:
                raise ValueError("Full source SHA256 differs from expected corpus")
            with connection:
                _metadata(connection, "source_sha256", source_sha)
            progress.update(stage="indexes", status="building")
            atomic_json(root / "progress.json", progress)
            _publish(connection, root, contract, source_sha, annotations)
            return CoconutCatalog(root).status()
        except BaseException as error:
            atomic_json(root / "progress.json", {**progress, "status": "interrupted", "error": str(error)})
            raise
        finally:
            connection.close()


def _publish(connection, root, contract, source_sha, annotations):
    connection.execute("CREATE INDEX IF NOT EXISTS compound_source_id ON compounds(source_id,row_id)")
    connection.execute("CREATE INDEX IF NOT EXISTS compound_np_pathway ON compounds(np_pathway,row_id)")
    connection.execute("CREATE INDEX IF NOT EXISTS compound_formula ON compounds(formula,row_id)")
    connection.execute("CREATE INDEX IF NOT EXISTS labels_row ON labels(row_id,label_system,label_id)")
    connection.execute("CREATE INDEX IF NOT EXISTS roles_row ON roles(row_id,split_version,role)")
    connection.execute("CREATE INDEX IF NOT EXISTS roles_selection ON roles(split_version,role,row_id)")
    for source in ("default", "gcnn"):
        for name in VARIANT_BITS:
            connection.execute(f"CREATE INDEX IF NOT EXISTS {source}_modality_{name} ON compounds({source}_usable_{name},row_id)")
    if annotations:
        import_annotations(connection, Path(annotations))
    with connection:
        connection.execute("DELETE FROM label_support")
        connection.execute("""INSERT INTO label_support SELECT l.label_system,l.label_id,
            r.split_version,r.role,COUNT(*),SUM(c.default_usable_c_shift_only),SUM(c.default_usable_full)
            FROM labels l JOIN compounds c ON c.row_id=l.row_id
            JOIN roles r ON r.row_id=l.row_id
            GROUP BY l.label_system,l.label_id,r.split_version,r.role""")
    connection.execute("ANALYZE")
    connection.commit()
    if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise ValueError("Catalog integrity check failed")
    records = connection.execute("SELECT COUNT(*) FROM compounds").fetchone()[0]
    if connection.execute("SELECT COUNT(*) FROM spectra").fetchone()[0] != records * 2:
        raise ValueError("Spectrum row catalog is incomplete")
    missing_ids = connection.execute("SELECT COUNT(*) FROM compounds WHERE source_id IS NULL").fetchone()[0]
    unique_ids = connection.execute("SELECT COUNT(DISTINCT source_id) FROM compounds").fetchone()[0]
    chunks = [json.loads(r[0]) for r in connection.execute("SELECT receipt_json FROM chunks ORDER BY number")]
    if sum(c["rows"] for c in chunks) != records:
        raise ValueError("Feature rows and compound rows disagree")
    for chunk in chunks:
        directory = root / "features" / f"{chunk['number']:06d}"
        for name, expected_hash in chunk["hashes"].items():
            if digest_file(directory / (name + ".npy")) != expected_hash:
                raise ValueError("Feature shard integrity check failed")
    quality = {}
    for variant in ("default", "gcnn"):
        quality[variant] = {name: connection.execute(
            f"SELECT COUNT(*) FROM compounds WHERE {variant}_usable_{name}=1").fetchone()[0] for name in VARIANT_BITS}
    label_counts = [dict(zip(("system", "rows", "classes"), r)) for r in connection.execute(
        "SELECT label_system,COUNT(*),COUNT(DISTINCT label_id) FROM labels GROUP BY label_system")]
    split_counts = [dict(zip(("version", "role", "rows"), r)) for r in connection.execute(
        "SELECT split_version,role,COUNT(*) FROM roles GROUP BY split_version,role")]
    connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    manifest = {"format": FORMAT, "status": "ready", "revision": source_sha[:20] + "-2662-v1",
                "source_sha256": source_sha, "source_stamp": contract["source_stamp"], "records": records,
                "unique_source_ids": unique_ids, "missing_source_ids": missing_ids,
                "duplicate_source_ids": records - missing_ids - unique_ids,
                "chunk_rows": contract["chunk_rows"], "protocol_hash": contract["protocol_hash"],
                "quality": quality, "label_counts": label_counts, "split_counts": split_counts,
                "feature_storage": "CSR float32 values / uint16 columns / uint32 row pointers; NPY mmap",
                "feature_variant": "mnova_default", "chunks": chunks, "implementation": contract["implementation"],
                "rdkit": rdBase.rdkitVersion, "created_at": datetime.now(timezone.utc).isoformat(),
                "artifact_bytes": sum(p.stat().st_size for p in root.rglob("*") if p.is_file()),
                "runtime_requires_source_sdf": False, "carbon_count_filter": None,
                "record_filter": None}
    atomic_json(root / "manifest.json", manifest)
    atomic_json(root / "progress.json", {"status": "ready", "records": records, "revision": manifest["revision"]})


def import_annotations(connection, directory):
    header = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if header.get("format") != "pfn-coconut-annotations-v1":
        raise ValueError("Unknown annotation export format")
    for key, spec in header["files"].items():
        if digest_file(directory / spec["path"]) != spec["sha256"]:
            raise ValueError("Annotation file SHA256 differs")
    connection.execute("CREATE TEMP TABLE annotation_labels (source_id TEXT,system TEXT,label TEXT,category TEXT)")
    connection.execute("CREATE TEMP TABLE annotation_roles (source_id TEXT,version TEXT,role TEXT,group_id TEXT)")
    for kind, table in (("labels", "annotation_labels"), ("roles", "annotation_roles")):
        count = 0
        with gzip.open(directory / header["files"][kind]["path"], "rt", encoding="utf-8") as stream:
            while batch := list(itertools.islice(stream, 10000)):
                rows = [json.loads(line) for line in batch]
                connection.executemany(f"INSERT INTO {table} VALUES (?,?,?,?)", rows)
                count += len(rows)
        if count != header["files"][kind]["rows"]:
            raise ValueError("Annotation export row count differs")
    # Match only unambiguous source IDs, never by SMILES or a class-name prefix.
    connection.execute("CREATE TEMP TABLE unique_compounds AS SELECT source_id,MIN(row_id) row_id FROM compounds WHERE source_id IS NOT NULL GROUP BY source_id HAVING COUNT(*)=1")
    connection.execute("CREATE UNIQUE INDEX temp.unique_source ON unique_compounds(source_id)")
    disagreements = connection.execute("""SELECT COUNT(*) FROM annotation_labels a
        JOIN unique_compounds c ON c.source_id=a.source_id JOIN labels l ON l.row_id=c.row_id
        WHERE a.system='skeleton' AND l.label_system='skeleton584' AND l.label_id<>a.label""").fetchone()[0]
    if disagreements:
        raise ValueError(f"SDF frozen skeleton labels differ from exported labels: {disagreements}")
    with connection:
        for system, classes in header.get("vocabularies", {}).items():
            if len(classes) != len(set(classes)):
                raise ValueError("Frozen vocabulary contains duplicate IDs")
            connection.executemany("INSERT OR REPLACE INTO vocabulary VALUES (?,?,?,?)", [
                (system, code, label, header.get("parent_by_fine_class", {}).get(label) if system == "fine63" else None)
                for code, label in enumerate(classes)])
        connection.execute("""INSERT OR IGNORE INTO labels SELECT c.row_id,
            CASE a.system WHEN 'big' THEN 'broad8' WHEN 'fine' THEN 'fine63' WHEN 'skeleton' THEN 'skeleton584' END,
            a.label,a.category,'old_server_frozen_membership' FROM annotation_labels a
            JOIN unique_compounds c ON c.source_id=a.source_id WHERE a.system IN ('big','fine','skeleton')""")
        connection.execute("""INSERT OR REPLACE INTO roles SELECT c.row_id,a.version,a.role,a.group_id
            FROM annotation_roles a JOIN unique_compounds c ON c.source_id=a.source_id""")
        connection.execute("INSERT OR REPLACE INTO provenance VALUES (?,?)", ("server_annotations", json.dumps(header)))
    for table in ("annotation_labels", "annotation_roles", "unique_compounds"):
        connection.execute(f"DROP TABLE {table}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--protocol", type=Path, required=True)
    parser.add_argument("--expected-rows", type=int, required=True)
    parser.add_argument("--expected-sha256")
    parser.add_argument("--chunk-rows", type=int, default=2048)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--max-chunks", type=int)
    parser.add_argument("--annotations", type=Path)
    args = parser.parse_args()
    if min(args.expected_rows, args.chunk_rows, args.workers) < 1:
        parser.error("counts must be positive")
    result = build(args.source, args.output, args.protocol, expected_rows=args.expected_rows,
                   expected_sha256=args.expected_sha256, chunk_rows=args.chunk_rows,
                   workers=args.workers, max_chunks=args.max_chunks, annotations=args.annotations)
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
