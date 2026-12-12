"""Published, self-contained COCONUT catalog and shared sparse feature rows.

The source SDF is provenance only. Runtime operations read SQLite, RDKit graph
blobs and immutable memory-mapped NPY shards; they never open the source SDF.
"""
from __future__ import annotations

from collections import OrderedDict
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
import threading
import zlib

import numpy as np
from rdkit import Chem, DataStructs

from .features import active_columns, canonical_hash


FORMAT = "pfn-coconut-catalog-v1"
VARIANT_BITS = {"c_shift_only": 1, "no_hsqc": 7, "no_c_type_full": 13,
                "full": 15, "hsqc_only": 8}


@contextmanager
def readonly(path: Path):
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only=ON")
    try:
        yield connection
    finally:
        connection.close()


class CoconutCatalog:
    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        self.manifest = json.loads((self.root / "manifest.json").read_text(encoding="utf-8"))
        if self.manifest.get("format") != FORMAT or self.manifest.get("status") != "ready":
            raise ValueError("COCONUT catalog is not published")
        self.revision = self.manifest["revision"]
        self.protocol = json.loads((self.root / "feature_protocol.json").read_text(encoding="utf-8"))
        if canonical_hash(self.protocol) != self.manifest["protocol_hash"]:
            raise ValueError("Published feature protocol changed")
        self._chunks = OrderedDict()
        self._feature_lock = threading.RLock()

    def status(self) -> dict:
        result = {key: self.manifest[key] for key in (
            "format", "status", "revision", "records", "unique_source_ids", "source_sha256",
            "quality", "label_counts", "split_counts", "feature_storage", "artifact_bytes")}
        from .coconut_prepared import installed_status
        result['prepared_annotations'] = installed_status(self)
        return result

    def browse(self, *, after: int = -1, limit: int = 48, label_system: str | None = None,
               label_id: str | None = None, variant: str | None = None,
               source_variant: str = "default", source_id: str | None = None,
               np_pathway: str | None = None, taxonomy_node: str | None = None) -> dict:
        from .coconut_prepared import PreparedAnnotations, SYSTEMS
        if taxonomy_node is not None and (label_system is not None or label_id is not None):
            raise ValueError('一次只能使用一个分类或结构标签筛选')
        if label_system in SYSTEMS:
            return PreparedAnnotations(self, label_system).browse(label_id, after=after, limit=limit,
                variant=variant, source_variant=source_variant, source_id=source_id, np_pathway=np_pathway)
        if type(after) is not int or after < -1 or type(limit) is not int or not 1 <= limit <= 200:
            raise ValueError("Invalid catalog page")
        if source_variant not in {"default", "gcnn"}:
            raise ValueError("Unknown spectrum source")
        predicates, values, joins = ["c.row_id > ?"], [after], []
        source_table, order_column = "compounds c", "c.row_id"
        if taxonomy_node is not None:
            from .corpus_taxonomy import browse_path
            terms, params = browse_path(self, taxonomy_node)
            predicates.extend(terms)
            values.extend(params)
            source_table += ' INDEXED BY ' + ('compound_source_id' if source_id is not None else 'compound_np_pathway')
        if label_system is not None or label_id is not None:
            if not label_system or not label_id:
                raise ValueError("Both label system and ID are required")
            if source_id is None:
                # Keep the small ordered membership range as the outer loop.
                # A free JOIN can make SQLite walk the compound directory to
                # satisfy ORDER BY, especially for labels late in SDF order.
                source_table, order_column = "labels l", "l.row_id"
                joins.append("CROSS JOIN compounds c ON c.row_id=l.row_id")
                predicates[0] = "l.row_id > ?"
                predicates.extend(["l.label_system=?", "l.label_id=?"])
            else:
                predicates.append("EXISTS (SELECT 1 FROM labels l WHERE l.row_id=c.row_id AND l.label_system=? AND l.label_id=?)")
            values.extend([label_system, label_id])
        if variant is not None:
            if variant not in VARIANT_BITS:
                raise ValueError("Unknown input modality")
            predicates.append("c." + source_variant + "_usable_" + variant + "=1")
        if source_id is not None:
            predicates.append("c.source_id=?")
            values.append(source_id)
        if np_pathway is not None:
            predicates.append("c.np_pathway=?")
            values.append(np_pathway)
        sql = """SELECT c.row_id,c.source_id,c.name,c.smiles,c.formula,c.carbon_count,
            c.heavy_atom_count,c.parse_status,c.default_mask,c.gcnn_mask,c.np_pathway,
            c.np_superclass,c.np_class FROM """ + source_table + " " + " ".join(joins)
        sql += " WHERE " + " AND ".join(predicates) + " ORDER BY " + order_column + " LIMIT ?"
        with readonly(self.root / "catalog.sqlite") as connection:
            rows = [dict(row) for row in connection.execute(sql, (*values, limit + 1))]
        more = len(rows) > limit
        rows = rows[:limit]
        return {"revision": self.revision, "records": rows,
                "next_after": rows[-1]["row_id"] if more else None}

    def compound(self, row_id: int) -> dict:
        with readonly(self.root / "catalog.sqlite") as connection:
            row = connection.execute("SELECT * FROM compounds WHERE row_id=?", (int(row_id),)).fetchone()
            if row is None:
                raise KeyError(row_id)
            result = dict(row)
            result["properties"] = json.loads(zlib.decompress(result.pop("properties_z")))
            result.pop("graph_z")
            result.pop("parse_error_z")
            result["labels"] = [dict(r) for r in connection.execute(
                "SELECT label_system,label_id,category,provenance FROM labels WHERE row_id=?", (row_id,))]
            result["roles"] = [dict(r) for r in connection.execute(
                "SELECT split_version,role,group_id FROM roles WHERE row_id=?", (row_id,))]
            return result

    def molecule(self, row_id: int) -> Chem.Mol:
        with readonly(self.root / "catalog.sqlite") as connection:
            row = connection.execute("SELECT graph_z FROM compounds WHERE row_id=?", (int(row_id),)).fetchone()
        if row is None or row[0] is None:
            raise ValueError("Reference structure is unavailable")
        return Chem.Mol(zlib.decompress(row[0]))

    def observations(self, row_id: int, source_variant: str = "default") -> dict:
        with readonly(self.root / "catalog.sqlite") as connection:
            row = connection.execute("SELECT * FROM spectra WHERE row_id=? AND variant=?",
                                     (int(row_id), source_variant)).fetchone()
        if row is None:
            raise KeyError((row_id, source_variant))
        return {"row_id": row_id, "source_variant": source_variant, "status": row["status"],
                "usable_mask": row["usable_mask"], "quality_flags": json.loads(row["flags_json"]),
                "carbon_rows": np.frombuffer(row["carbon_data"], dtype="<f8").reshape(-1, 3).tolist(),
                "proton_rows": np.frombuffer(row["proton_data"], dtype="<f8").reshape(-1, 2).tolist()}

    def _chunk(self, number: int):
        if number in self._chunks:
            self._chunks.move_to_end(number)
            return self._chunks[number]
        path = self.root / "features" / f"{number:06d}"
        arrays = tuple(np.load(path / (name + ".npy"), mmap_mode="r", allow_pickle=False)
                       for name in ("data", "indices", "indptr"))
        expected_rows = self.manifest["chunks"][number]["rows"]
        if (arrays[0].dtype != np.dtype("<f4") or arrays[1].dtype != np.dtype("<u2")
                or arrays[2].dtype != np.dtype("<u4") or arrays[0].shape != arrays[1].shape
                or arrays[2].shape != (expected_rows + 1,) or int(arrays[2][-1]) != len(arrays[0])):
            for array in arrays:
                array._mmap.close()
            raise ValueError("Published feature shard contract changed")
        self._chunks[number] = arrays
        if len(self._chunks) > 8:
            _, previous = self._chunks.popitem(last=False)
            for array in previous:
                array._mmap.close()
        return arrays

    def features(self, row_ids, *, variant: str = "full", require_eligible: bool = True) -> np.ndarray:
        with self._feature_lock:
            return self._features(row_ids, variant=variant, require_eligible=require_eligible)

    def _features(self, row_ids, *, variant: str, require_eligible: bool) -> np.ndarray:
        ids = np.asarray(row_ids, dtype=np.int64)
        if ids.ndim != 1 or (len(ids) and (ids.min() < 0 or ids.max() >= self.manifest["records"])):
            raise ValueError("Invalid feature rows")
        if variant not in VARIANT_BITS:
            raise ValueError("Unknown input modality")
        if require_eligible and len(ids):
            with readonly(self.root / "catalog.sqlite") as connection:
                for start in range(0, len(ids), 400):
                    part = list(map(int, ids[start:start + 400]))
                    placeholders = ",".join("?" for _ in part)
                    found = {r[0]: r[1] for r in connection.execute(
                        f"SELECT row_id,default_mask FROM compounds WHERE row_id IN ({placeholders})", part)}
                    bits = VARIANT_BITS[variant]
                    if any((found.get(i, 0) & bits) != bits for i in part):
                        raise ValueError("Selected references lack this input modality")
        output = np.zeros((len(ids), self.protocol["features"]), dtype=np.float32)
        size = self.manifest["chunk_rows"]
        for chunk in np.unique(ids // size):
            data, columns, pointers = self._chunk(int(chunk))
            for position in np.flatnonzero(ids // size == chunk):
                local = int(ids[position] % size)
                left, right = int(pointers[local]), int(pointers[local + 1])
                output[position, columns[left:right]] = data[left:right]
        return np.ascontiguousarray(output[:, active_columns(self.protocol, variant)])

    def context_rows(self, label_system: str, label_id: str, *, split_version: str,
                     role: str = "train", per_class: int = 2, variant: str = "full",
                     annotation_revision: str | None = None) -> list[int]:
        from .coconut_prepared import PreparedAnnotations, SYSTEMS
        if label_system in SYSTEMS:
            return PreparedAnnotations(self, label_system, revision=annotation_revision).context_rows(label_id, split_version=split_version,
                role=role, per_class=per_class, variant=variant)
        if type(per_class) is not int or not 0 <= per_class <= 1000000 or variant not in VARIANT_BITS:
            raise ValueError("Invalid Context request")
        with readonly(self.root / "catalog.sqlite") as connection:
            return [r[0] for r in connection.execute(f"""SELECT l.row_id FROM labels l
                JOIN roles r ON r.row_id=l.row_id AND r.split_version=? AND r.role=?
                JOIN compounds c ON c.row_id=l.row_id
                WHERE l.label_system=? AND l.label_id=? AND c.default_usable_{variant}=1
                ORDER BY l.row_id LIMIT ?""", (split_version, role, label_system, label_id, per_class or -1))]

    def task_batch(self, label_system: str, classes, *, split_version: str = "structure_v1",
                   role: str = "train", per_class: int = 2, variant: str = "full",
                   annotation_revision: str | None = None) -> dict:
        """Indexed reference adapter with the existing TabPFN session DTO.

        It returns raw 2662 columns; the model session fits its own Context-only
        modality/constant-column mask. It does not load or invoke a model.
        """
        classes = list(classes)
        if not classes or len(set(classes)) != len(classes):
            raise ValueError("Select unique output classes")
        from .coconut_prepared import PreparedAnnotations, SYSTEMS
        prepared = None
        if label_system in SYSTEMS:
            if label_system != 'skeleton583_generated':
                raise ValueError('该预标注体系不是分子互斥分类任务，请使用片段正负例或逐碳中心行适配器')
            prepared = PreparedAnnotations(self, label_system, revision=annotation_revision)
            vocabulary = set(prepared.classes())
            annotation_revision = prepared.manifest['revision']
        else:
            with readonly(self.root / "catalog.sqlite") as connection:
                vocabulary = {row[0] for row in connection.execute(
                    "SELECT label_id FROM vocabulary WHERE label_system=?", (label_system,))}
        if not set(classes) <= vocabulary:
            raise ValueError("Output class is absent from the frozen vocabulary")
        rows, codes, allocations = [], [], {}
        for code, label in enumerate(classes):
            selected = (prepared.context_rows(label, split_version=split_version,role=role,per_class=per_class,variant=variant)
                        if prepared else self.context_rows(label_system, label, split_version=split_version,
                                         role=role, per_class=per_class, variant=variant))
            allocations[label] = len(selected)
            rows.extend(selected)
            codes.extend([code] * len(selected))
        if len(rows) != len(set(rows)):
            raise ValueError("Selected single-label classes have overlapping members")
        identities = {}
        with readonly(self.root / "catalog.sqlite") as connection:
            for start in range(0, len(rows), 400):
                part = rows[start:start + 400]
                for row in connection.execute("SELECT row_id,source_id FROM compounds WHERE row_id IN (" +
                                              ",".join("?" for _ in part) + ")", part):
                    identities[row[0]] = row[1]
        return {"X": self.features(rows, variant="full", require_eligible=False),
                "y": np.asarray(codes, dtype=np.int64), "sample_ids": [identities[row] for row in rows],
                "row_ids": rows, "classes": classes, "base_protocol_hash": self.manifest["protocol_hash"],
                "schema_hash": self.manifest["protocol_hash"], "corpus_revision": self.revision,
                "annotation_revision": annotation_revision,
                "split_version": split_version, "role": role, "variant": variant,
                "allocations": allocations, "missing_classes": [label for label, count in allocations.items() if not count],
                "performance_warning": len(rows) > 10000}

    def label_support(self, label_system: str | None = None) -> list[dict]:
        from .coconut_prepared import PreparedAnnotations, SYSTEMS
        if label_system in SYSTEMS:
            return PreparedAnnotations(self, label_system).support()
        with readonly(self.root / "catalog.sqlite") as connection:
            sql = "SELECT * FROM label_support"
            params = ()
            if label_system:
                sql += " WHERE label_system=?"
                params = (label_system,)
            return [dict(row) for row in connection.execute(sql + " ORDER BY label_system,label_id,split_version,role", params)]

    def fragment_batch(self, target: str, *, split_version: str, role="train", per_class=50, variant="full") -> dict:
        """Read a prepared fragment's two supervised classes and shared raw X."""
        from .coconut_prepared import PreparedAnnotations
        index = PreparedAnnotations(self, 'fragment412_generated')
        negative = index.member_rows(target, split_version=split_version, role=role,
                                    per_class=per_class, variant=variant, present=False)
        positive = index.member_rows(target, split_version=split_version, role=role,
                                    per_class=per_class, variant=variant, present=True)
        rows = negative + positive
        identities = {}
        with readonly(self.root / 'catalog.sqlite') as connection:
            for start in range(0,len(rows),400):
                part=rows[start:start+400]
                for row_id,source_id in connection.execute('SELECT row_id,source_id FROM compounds WHERE row_id IN ('+
                    ','.join('?' for _ in part)+')',part): identities[row_id]=source_id
        return {'X':self.features(rows,variant='full',require_eligible=False),
                'y':np.asarray([0]*len(negative)+[1]*len(positive),dtype=np.int64),
                'sample_ids':[identities[row] for row in rows],'row_ids':rows,
                'classes':['absent','present'],'target':target,'label_system':'fragment412_generated',
                'annotation_revision':index.manifest['revision'],'corpus_revision':self.revision,
                'base_protocol_hash':self.manifest['protocol_hash'],'schema_hash':self.manifest['protocol_hash'],
                'split_version':split_version,'role':role,'variant':variant,
                'allocations':{'absent':len(negative),'present':len(positive)},
                'missing_classes':[name for name,group in (('absent',negative),('present',positive)) if not group],
                'performance_warning':len(rows)>10000}

    def fingerprint_candidates(self, smarts: str) -> np.ndarray:
        query = Chem.MolFromSmarts(smarts)
        if query is None or query.GetNumAtoms() == 0:
            raise ValueError("Invalid substructure query")
        # Explicit H queries require the original explicit-H graph; use all graph
        # rows instead of applying a hydrogen-suppressed fingerprint to that query.
        with readonly(self.root / "catalog.sqlite") as connection:
            if any(a.GetAtomicNum() == 1 for a in query.GetAtoms()):
                return np.arange(self.manifest["records"], dtype=np.int64)
        fingerprint = Chem.PatternFingerprint(query, fpSize=2048)
        bits = np.asarray(list(fingerprint.GetOnBits()), dtype=np.int64)
        hits = []
        for chunk in self.manifest["chunks"]:
            directory = self.root / "features" / f"{chunk['number']:06d}"
            packed = np.load(directory / "patterns.npy", mmap_mode="r", allow_pickle=False)
            valid = np.load(directory / "pattern_valid.npy", mmap_mode="r", allow_pickle=False)
            passed = np.ones(len(packed), dtype=bool)
            for bit in bits:
                passed &= (packed[:, bit // 8] & (1 << (bit % 8))) != 0
            # Fingerprint failures remain candidates for exact graph verification.
            passed |= valid == 0
            hits.extend((np.flatnonzero(passed) + chunk["first_row"]).tolist())
            packed._mmap.close()
            valid._mmap.close()
        return np.asarray(hits, dtype=np.int64)

    def close(self):
        with self._feature_lock:
            for arrays in self._chunks.values():
                for array in arrays:
                    array._mmap.close()
            self._chunks.clear()
