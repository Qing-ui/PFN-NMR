"""Local single-workspace feature store. Task subsets never copy source matrices.

SQLite indexes small metadata and row membership; immutable NPY blocks support
memory-mapped reads. This is an application boundary, not an OS security sandbox.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
from datetime import datetime, timezone
from contextlib import contextmanager
from pathlib import Path

import numpy as np

from .features import canonical_hash

ROLES = ("context", "calibration", "evaluation")
INDEX_VERSION = "target-membership-feature-rows-v1"


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class LocalFeatureStore:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.database = self.root / "catalog.sqlite"
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS blocks (
                    block_id TEXT PRIMARY KEY, owner TEXT NOT NULL,
                    snapshot TEXT NOT NULL, schema_hash TEXT NOT NULL,
                    entity TEXT NOT NULL, matrix_path TEXT NOT NULL,
                    matrix_sha256 TEXT NOT NULL, rows INTEGER NOT NULL,
                    columns INTEGER NOT NULL, manifest_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS vocabulary (
                    block_id TEXT NOT NULL REFERENCES blocks(block_id),
                    code INTEGER NOT NULL, class_id TEXT NOT NULL,
                    PRIMARY KEY(block_id, code), UNIQUE(block_id, class_id)
                );
                CREATE TABLE IF NOT EXISTS members (
                    block_id TEXT NOT NULL REFERENCES blocks(block_id),
                    row_number INTEGER NOT NULL, sample_id TEXT NOT NULL,
                    group_id TEXT NOT NULL, role TEXT NOT NULL,
                    label_code INTEGER NOT NULL,
                    PRIMARY KEY(block_id, row_number), UNIQUE(block_id, sample_id),
                    FOREIGN KEY(block_id, label_code) REFERENCES vocabulary(block_id, code),
                    CHECK(role IN ('context','calibration','evaluation'))
                );
                CREATE INDEX IF NOT EXISTS members_selection
                    ON members(block_id, label_code, role, row_number);
                CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY, owner TEXT NOT NULL,
                    block_id TEXT NOT NULL REFERENCES blocks(block_id),
                    specification_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS target_support (
                    block_id TEXT NOT NULL REFERENCES blocks(block_id),
                    label_code INTEGER NOT NULL, role TEXT NOT NULL,
                    row_count INTEGER NOT NULL, group_count INTEGER NOT NULL,
                    PRIMARY KEY(block_id,label_code,role)
                );
                CREATE TABLE IF NOT EXISTS context_candidates (
                    block_id TEXT NOT NULL REFERENCES blocks(block_id),
                    label_code INTEGER NOT NULL, rank INTEGER NOT NULL,
                    row_number INTEGER NOT NULL,
                    PRIMARY KEY(block_id,label_code,rank)
                );
                CREATE TABLE IF NOT EXISTS ready_indexes (
                    block_id TEXT PRIMARY KEY REFERENCES blocks(block_id),
                    index_version TEXT NOT NULL, matrix_stat_json TEXT NOT NULL,
                    index_hash TEXT NOT NULL, verified_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS reference_records (
                    block_id TEXT NOT NULL REFERENCES blocks(block_id),
                    sample_id TEXT NOT NULL, record_json TEXT NOT NULL, record_hash TEXT NOT NULL,
                    PRIMARY KEY(block_id,sample_id)
                );
                CREATE TABLE IF NOT EXISTS reference_record_indexes (
                    block_id TEXT PRIMARY KEY REFERENCES blocks(block_id),
                    record_count INTEGER NOT NULL, content_hash TEXT NOT NULL
                );
            """)
            # A changed source or materialized index requires an explicit rebuild.
            # Never repair it by scanning the source during a user request.
            for table in ('blocks','members','vocabulary','target_support','context_candidates'):
                for operation in ('INSERT','UPDATE','DELETE'):
                    row='NEW' if operation=='INSERT' else 'OLD'
                    db.execute(f'''CREATE TRIGGER IF NOT EXISTS invalidate_{table}_{operation}
                        AFTER {operation} ON {table} BEGIN
                        DELETE FROM ready_indexes WHERE block_id={row}.block_id;
                        END''')
                    if operation=='UPDATE':
                        db.execute(f'''CREATE TRIGGER IF NOT EXISTS invalidate_{table}_moved
                            AFTER UPDATE ON {table} BEGIN
                            DELETE FROM ready_indexes WHERE block_id=NEW.block_id;
                            END''')
            for operation in ('INSERT','UPDATE','DELETE'):
                row='NEW' if operation=='INSERT' else 'OLD'
                db.execute(f'''CREATE TRIGGER IF NOT EXISTS invalidate_reference_records_{operation}
                    AFTER {operation} ON reference_records BEGIN
                    DELETE FROM reference_record_indexes WHERE block_id={row}.block_id;
                    END''')
            from .comparison_index import schema
            schema(db)
            from .reference_structures import create_tables
            create_tables(db)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.database, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def resolve_artifact(self, relative: str) -> Path:
        path = (self.root / relative).resolve()
        if path == self.root or not path.is_relative_to(self.root):
            raise ValueError("Artifact path escapes store root")
        return path

    @staticmethod
    def _file_stamp(path):
        stat = path.stat()
        return [stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns]

    def _publish_index(self, db, block, members, vocabulary):
        """Offline import/audit only: materialize support and ranked row locators."""
        support, candidates = {}, {}
        for row in members:
            key=(row['label_code'],row['role'])
            count,groups=support.setdefault(key,[0,set()])
            support[key][0]=count+1
            groups.add(row['group_id'])
            if row['role']=='context':
                rank=canonical_hash([20261101,vocabulary[row['label_code']],row['group_id'],row['sample_id']])
                candidates.setdefault(row['label_code'],[]).append((rank,row['group_id'],row['row_number']))
        block_id=block['block_id']
        db.execute('DELETE FROM target_support WHERE block_id=?',(block_id,))
        db.execute('DELETE FROM context_candidates WHERE block_id=?',(block_id,))
        db.executemany('INSERT INTO target_support VALUES (?,?,?,?,?)',[
            (block_id,code,role,count,len(groups)) for (code,role),(count,groups) in support.items()])
        locators=[]
        for code,rows in candidates.items():
            seen=set()
            for _,group,row_number in sorted(rows):
                if group not in seen:
                    seen.add(group)
                    locators.append((block_id,code,len(seen)-1,row_number))
        db.executemany('INSERT INTO context_candidates VALUES (?,?,?,?)',locators)
        from .comparison_index import publish
        publish(db, block, members)
        descriptor=json.loads(block['manifest_json'])
        db.execute('INSERT OR REPLACE INTO ready_indexes VALUES (?,?,?,?,?)',(
            block_id,INDEX_VERSION,json.dumps(self._file_stamp(self.resolve_artifact(block['matrix_path']))),
            descriptor['index_hash'],datetime.now(timezone.utc).isoformat()))

    def _readiness(self, db, block):
        from .corpus_tasks import external, readiness
        binding=external(block)
        if binding:return readiness(self,block,binding)
        receipt=db.execute('SELECT * FROM ready_indexes WHERE block_id=?',(block['block_id'],)).fetchone()
        ready=False
        reason='命中索引尚未构建或已失效，请先显式构建索引；运行时不会扫描参考库'
        if receipt and receipt['index_version']==INDEX_VERSION and receipt['index_hash']==json.loads(block['manifest_json'])['index_hash']:
            try:
                ready=json.loads(receipt['matrix_stat_json'])==self._file_stamp(self.resolve_artifact(block['matrix_path']))
            except OSError:
                pass
            reason='' if ready else '特征文件缺失或已改变，请先离线校验并重建索引；运行时不会重建特征'
        return {'ready':ready,'status':'ready' if ready else 'build_required',
            'reason':reason,'index_version':INDEX_VERSION,'block_id':block['block_id'],
            'schema_hash':block['schema_hash'],'columns':block['columns'],
            'matrix_sha256':block['matrix_sha256'],
            'verified_at':receipt['verified_at'] if receipt else None,
            'validation':'persisted_audit_and_file_stat','runtime_full_scan':False}

    def readiness(self, owner, block_id):
        """Constant-size metadata/file-stat check; no feature hashing or matching."""
        with self.connect() as db:
            return self._readiness(db,self._block(db,owner,block_id))

    def require_ready(self, owner, block_id):
        report=self.readiness(owner,block_id)
        if not report['ready']:
            raise ValueError(report['reason'])
        return report

    def register_reference_records(self, owner, block_id, records):
        """Offline import only: index known structure/NMR records by source row ID."""
        self.require_ready(owner,block_id)
        with self.connect() as db:
            block=self._block(db,owner,block_id)
            expected={r[0]:r[1] for r in db.execute('SELECT sample_id,role FROM members WHERE block_id=?',(block_id,))}
            if len(records)!=len(expected) or {r['sample_id'] for r in records}!=set(expected):
                raise ValueError('参考记录与冻结成员身份不一致')
            if any(r.get('role')!=expected[r['sample_id']] for r in records):
                raise ValueError('参考记录与冻结成员的数据角色不一致')
            values=[(block_id,r['sample_id'],json.dumps(r,ensure_ascii=False,separators=(',',':')),canonical_hash(r)) for r in records]
            db.execute('DELETE FROM reference_records WHERE block_id=?',(block_id,))
            db.executemany('INSERT INTO reference_records VALUES (?,?,?,?)',values)
            content_hash=canonical_hash(sorted((v[1],v[3]) for v in values))
            db.execute('INSERT OR REPLACE INTO reference_record_indexes VALUES (?,?,?)',
                (block_id,len(values),content_hash))
            if block['entity']=='molecule':
                from .reference_structures import publish
                publish(db,block_id,records,content_hash)

    def reference_records(self, owner, block_id, sample_ids):
        """Fetch only selected known references; never fall back to a JSON scan."""
        self.require_ready(owner,block_id)
        sample_ids=sorted(set(sample_ids))
        if not sample_ids:return []
        with self.connect() as db:
            self._block(db,owner,block_id)
            if not db.execute('SELECT 1 FROM reference_record_indexes WHERE block_id=?',(block_id,)).fetchone():
                raise ValueError('参考结构／谱记录索引尚未构建；不会临时扫描原始记录')
            records=[]
            for start in range(0,len(sample_ids),500):
                ids=sample_ids[start:start+500]
                placeholders=','.join('?' for _ in ids)
                rows=db.execute(f'''SELECT record_json,record_hash FROM reference_records
                    WHERE block_id=? AND sample_id IN ({placeholders}) ORDER BY sample_id''',(block_id,*ids)).fetchall()
                if len(rows)!=len(ids):raise ValueError('所选参考记录在索引中缺失，请离线检查')
                for row in rows:
                    record=json.loads(row['record_json'])
                    if canonical_hash(record)!=row['record_hash']:raise ValueError('参考记录校验失败')
                    records.append(record)
        return records

    def reference_example_ids(self, owner, block_id, role='evaluation', targets=None, limit=3):
        """A few indexed known spectra for an input example, without reading X."""
        if role not in ROLES or type(limit) is not int or not 1<=limit<=3:raise ValueError('Invalid example selection')
        self.require_ready(owner,block_id)
        with self.connect() as db:
            self._block(db,owner,block_id)
            if targets is None:
                codes=[r[0] for r in db.execute('SELECT code FROM vocabulary WHERE block_id=? ORDER BY code',(block_id,))]
            else:
                codes=[]
                for target in targets[:limit]:
                    row=db.execute('SELECT code FROM vocabulary WHERE block_id=? AND class_id=?',(block_id,target)).fetchone()
                    if row is None:raise ValueError('Unknown example target')
                    codes.append(row[0])
            ids=[]
            for code in codes:
                if len(ids)>=limit:break
                ids.extend(r[0] for r in db.execute('''SELECT sample_id FROM members INDEXED BY members_selection
                    WHERE block_id=? AND label_code=? AND role=? ORDER BY row_number LIMIT ?''',
                    (block_id,code,role,1 if targets is not None else limit-len(ids))))
        return ids

    def reference_examples(self, owner, block_id, role='evaluation', targets=None, limit=3, records_block_id=None):
        ids=self.reference_example_ids(owner,block_id,role,targets,limit)
        return self.reference_records(owner,records_block_id or block_id,ids)

    def _block(self, db, owner, block_id):
        row = db.execute("SELECT * FROM blocks WHERE block_id=? AND owner=?", (block_id, owner)).fetchone()
        if row is None:
            raise PermissionError("Block unavailable in this owner scope")
        return row

    def register(self, *, owner, snapshot, schema_hash, entity, matrix, sample_ids,
                 groups, roles, labels, vocabulary, provenance):
        """Register one immutable block; all IDs include snapshot and entity semantics.

        Caller supplies authenticated owner scope; HTTP authentication is outside
        this module. No role is inferred from labels or automatically reassigned.
        """
        matrix = np.asarray(matrix)
        sample_ids, groups, roles, labels = [list(map(str, values)) for values in (sample_ids, groups, roles, labels)]
        vocabulary = list(map(str, vocabulary))
        if not owner or not snapshot or not schema_hash or entity not in {"molecule", "carbon_resonance"}:
            raise ValueError("Missing scope, snapshot, schema or supported entity")
        if matrix.ndim != 2 or matrix.dtype != np.float32 or not np.isfinite(matrix).all() or not len(matrix):
            raise ValueError("Expected a finite nonempty float32 matrix")
        if any(len(values) != len(matrix) for values in (sample_ids, groups, roles, labels)):
            raise ValueError("Row metadata is not aligned with the matrix")
        if len(set(sample_ids)) != len(sample_ids) or any(not x for x in sample_ids + groups):
            raise ValueError("Missing or duplicate sample identity")
        if len(set(vocabulary)) != len(vocabulary) or len(vocabulary) < 2 or any(not x for x in vocabulary):
            raise ValueError("Expected a unique ordered vocabulary with at least two classes")
        code = {label: i for i, label in enumerate(vocabulary)}
        if not set(labels) <= code.keys() or not set(roles) <= set(ROLES):
            raise ValueError("Unknown label or data role")
        group_roles = {}
        for group, role in zip(groups, roles):
            previous = group_roles.setdefault(group, role)
            if previous != role:
                raise ValueError("A molecular group crosses data roles")
        index_hash = canonical_hash([sample_ids, groups, roles, labels, vocabulary])
        descriptor = {"owner": owner, "snapshot": snapshot, "schema_hash": schema_hash,
                      "entity": entity, "shape": list(matrix.shape), "index_hash": index_hash,
                      "provenance": provenance}
        artifact_dir = self.root / "blocks" / canonical_hash(owner)
        artifact_dir.mkdir(parents=True, exist_ok=True)
        # Publish the file before committing its reference; an interrupted import
        # can leave an unreferenced file, never a committed partial NPY file.
        fd, temporary = tempfile.mkstemp(dir=artifact_dir, suffix=".partial")
        try:
            with os.fdopen(fd, "wb") as stream:
                np.save(stream, matrix, allow_pickle=False)
                stream.flush()
                os.fsync(stream.fileno())
            matrix_hash = file_hash(Path(temporary))
            block_id = canonical_hash({**descriptor, "matrix_sha256": matrix_hash})
            destination = artifact_dir / (matrix_hash + ".npy")
            if destination.exists():
                if file_hash(destination) != matrix_hash:
                    raise ValueError("Existing artifact checksum mismatch")
            else:
                os.replace(temporary, destination)
            with self.connect() as db:
                if not db.execute("SELECT 1 FROM blocks WHERE block_id=?", (block_id,)).fetchone():
                    db.execute("INSERT INTO blocks VALUES (?,?,?,?,?,?,?,?,?,?)", (
                        block_id, owner, snapshot, schema_hash, entity,
                        destination.relative_to(self.root).as_posix(), matrix_hash,
                        matrix.shape[0], matrix.shape[1], json.dumps(descriptor, ensure_ascii=False)))
                    db.executemany("INSERT INTO vocabulary VALUES (?,?,?)", [(block_id, i, label) for i, label in enumerate(vocabulary)])
                    db.executemany("INSERT INTO members VALUES (?,?,?,?,?,?)", [
                        (block_id, i, sample, group, role, code[label])
                        for i, (sample, group, role, label) in enumerate(zip(sample_ids, groups, roles, labels))])
                    block=self._block(db,owner,block_id)
                    members=db.execute('SELECT * FROM members WHERE block_id=? ORDER BY row_number',(block_id,)).fetchall()
                    self._publish_index(db,block,members,vocabulary)
            return block_id
        finally:
            Path(temporary).unlink(missing_ok=True)

    def verify(self, owner, block_id):
        """Explicit offline audit/rebuild. Never call from prediction or browsing."""
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            block = self._block(db, owner, block_id)
            stamp=self._file_stamp(self.resolve_artifact(block['matrix_path']))
            members = db.execute("SELECT * FROM members WHERE block_id=? ORDER BY row_number", (block_id,)).fetchall()
            vocab = [r[0] for r in db.execute("SELECT class_id FROM vocabulary WHERE block_id=? ORDER BY code", (block_id,))]
            if file_hash(self.resolve_artifact(block["matrix_path"])) != block["matrix_sha256"]:
                raise ValueError("Matrix checksum mismatch")
            observed = [[r[key] for r in members] for key in ("sample_id", "group_id", "role")]
            descriptor = json.loads(block["manifest_json"])
            observed.extend([[vocab[r["label_code"]] for r in members], vocab])
            if descriptor.get("indexed_row_view"):
                observed.append([r["row_number"] for r in members])
            if canonical_hash(observed) != descriptor["index_hash"]:
                raise ValueError("Membership checksum mismatch")
            matrix = np.load(self.resolve_artifact(block["matrix_path"]), mmap_mode="r", allow_pickle=False)
            if list(matrix.shape) != [block["rows"], block["columns"]] or matrix.dtype != np.float32:
                raise ValueError("Matrix shape or dtype mismatch")
            del matrix
            if stamp!=self._file_stamp(self.resolve_artifact(block['matrix_path'])):
                raise ValueError('Feature artifact changed during audit')
            self._publish_index(db,block,members,vocab)
        return {"block_id": block_id, "status": "verified", "rows": block["rows"], "columns": block["columns"]}

    def register_labels(self, *, owner, source_block_id, labels, vocabulary, provenance):
        """Attach a new label space to existing immutable features, without rewriting X."""
        labels, vocabulary = list(map(str, labels)), list(map(str, vocabulary))
        if len(vocabulary) < 2 or len(set(vocabulary)) != len(vocabulary) or not set(labels) <= set(vocabulary):
            raise ValueError("Invalid label vocabulary")
        self.require_ready(owner, source_block_id)
        with self.connect() as db:
            source = self._block(db, owner, source_block_id)
            members = db.execute("SELECT * FROM members WHERE block_id=? ORDER BY row_number", (source_block_id,)).fetchall()
            if len(labels) != len(members):
                raise ValueError("New labels are not aligned with the source feature rows")
            identities = [[r[key] for r in members] for key in ("sample_id", "group_id", "role")]
            previous = json.loads(source["manifest_json"])
            descriptor = {"owner": owner, "snapshot": source["snapshot"], "schema_hash": source["schema_hash"],
                "entity": source["entity"], "shape": [source["rows"], source["columns"]],
                "index_hash": canonical_hash([*identities, labels, vocabulary]),
                "provenance": {**previous["provenance"], **provenance, "source_block_id": source_block_id}}
            block_id = canonical_hash({**descriptor, "matrix_sha256": source["matrix_sha256"]})
            if not db.execute("SELECT 1 FROM blocks WHERE block_id=?", (block_id,)).fetchone():
                db.execute("INSERT INTO blocks VALUES (?,?,?,?,?,?,?,?,?,?)", (block_id, owner, source["snapshot"], source["schema_hash"],
                    source["entity"], source["matrix_path"], source["matrix_sha256"], source["rows"], source["columns"], json.dumps(descriptor,ensure_ascii=False)))
                db.executemany("INSERT INTO vocabulary VALUES (?,?,?)", [(block_id,i,label) for i,label in enumerate(vocabulary)])
                codes = {label:i for i,label in enumerate(vocabulary)}
                db.executemany("INSERT INTO members VALUES (?,?,?,?,?,?)", [(block_id,r["row_number"],r["sample_id"],r["group_id"],r["role"],codes[label]) for r,label in zip(members,labels)])
                block=self._block(db,owner,block_id)
                self._publish_index(db,block,db.execute('SELECT * FROM members WHERE block_id=? ORDER BY row_number',(block_id,)).fetchall(),vocabulary)
        return block_id

    def register_row_view(self, *, owner, source_block_id, labels_by_row, vocabulary, provenance):
        """Materialize selected membership while retaining physical source row numbers."""
        vocabulary = list(vocabulary)
        if (len(vocabulary) < 2 or len(set(vocabulary)) != len(vocabulary) or not labels_by_row
            or not set(labels_by_row.values()) <= set(vocabulary)
            or any(type(row) is not int or row < 0 for row in labels_by_row)):
            raise ValueError("Invalid indexed row view")
        self.require_ready(owner, source_block_id)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            source = self._block(db, owner, source_block_id)
            if not self._readiness(db, source)["ready"]:
                raise ValueError("Source index changed before row view preparation")
            members = []
            physical_rows = sorted(labels_by_row)
            for start in range(0, len(physical_rows), 500):
                chunk = physical_rows[start:start+500]
                marks = ",".join("?" for _ in chunk)
                members.extend(db.execute(
                    f"SELECT * FROM members WHERE block_id=? AND row_number IN ({marks}) ORDER BY row_number",
                    (source_block_id,*chunk),
                ).fetchall())
            if [row["row_number"] for row in members] != physical_rows:
                raise ValueError("Indexed row view refers to an unavailable source row")
            labels = [labels_by_row[row] for row in physical_rows]
            identities = [[row[key] for row in members] for key in ("sample_id", "group_id", "role")]
            previous = json.loads(source["manifest_json"])
            descriptor = {
                "owner": owner, "snapshot": source["snapshot"], "schema_hash": source["schema_hash"],
                "entity": source["entity"], "shape": [source["rows"],source["columns"]], "indexed_row_view": True,
                "index_hash": canonical_hash([*identities,labels,vocabulary,physical_rows]),
                "provenance": {**previous["provenance"],**provenance,"source_block_id":source_block_id},
            }
            block_id = canonical_hash({**descriptor,"matrix_sha256":source["matrix_sha256"]})
            if db.execute("SELECT 1 FROM blocks WHERE block_id=?", (block_id,)).fetchone():
                if not self._readiness(db,self._block(db,owner,block_id))["ready"]:
                    raise ValueError("Existing row view requires offline verification")
                return block_id
            db.execute("INSERT INTO blocks VALUES (?,?,?,?,?,?,?,?,?,?)",
                (block_id,owner,source["snapshot"],source["schema_hash"],source["entity"],source["matrix_path"],
                 source["matrix_sha256"],source["rows"],source["columns"],json.dumps(descriptor,ensure_ascii=False)))
            codes = {label: i for i,label in enumerate(vocabulary)}
            db.executemany("INSERT INTO vocabulary VALUES (?,?,?)", ((block_id,i,label) for label,i in codes.items()))
            db.executemany("INSERT INTO members VALUES (?,?,?,?,?,?)", (
                (block_id,row["row_number"],row["sample_id"],row["group_id"],row["role"],codes[label])
                for row,label in zip(members,labels,strict=True)))
            indexed = db.execute("SELECT * FROM members WHERE block_id=? ORDER BY row_number",(block_id,)).fetchall()
            self._publish_index(db,self._block(db,owner,block_id),indexed,vocabulary)
        return block_id

    def create_subset(self, *, owner, block_id, targets):
        """Compile a closed-world single-label subset; outside classes excluded."""
        targets = list(map(str, targets))
        if len(targets) < 2 or len(set(targets)) != len(targets):
            raise ValueError("Select at least two distinct class IDs; binary presence requires explicit negatives")
        with self.connect() as db:
            block = self._block(db, owner, block_id)
            placeholders=','.join('?' for _ in targets)
            available = {r[0] for r in db.execute(f"SELECT class_id FROM vocabulary WHERE block_id=? AND class_id IN ({placeholders})", (block_id,*targets))}
            if not set(targets) <= available:
                raise ValueError("Selected class is absent from this snapshot")
            specification = {"block_id": block_id, "schema_hash": block["schema_hash"],
                             "entity": block["entity"], "targets": targets,
                             "outside_policy": "exclude", "target_kind": "single_label"}
            task_id = canonical_hash({"owner": owner, **specification})
            db.execute("INSERT OR IGNORE INTO tasks VALUES (?,?,?,?)", (
                task_id, owner, block_id, json.dumps(specification, ensure_ascii=False)))
        return task_id

    def prepare_comparison_index(self, owner, block_id):
        """Explicit admin preparation of group metadata; no X/NMR/chemistry scan."""
        from .comparison_index import publish
        self.require_ready(owner, block_id)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            block = self._block(db, owner, block_id)
            if not self._readiness(db, block)['ready']:
                raise ValueError('Source index changed before comparison preparation')
            members = db.execute('SELECT label_code,group_id,role FROM members WHERE block_id=?', (block_id,)).fetchall()
            publish(db, block, members)
        return {'block_id': block_id, 'ready': True, 'runtime_full_scan': False}

    def task(self, owner, task_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM tasks WHERE task_id=? AND owner=?", (task_id, owner)).fetchone()
            if row is None:
                raise PermissionError("Task unavailable in this owner scope")
            self._block(db, owner, row["block_id"])
        spec = json.loads(row["specification_json"])
        if spec.get('projection') and canonical_hash({'owner': owner, **spec}) != task_id:
            raise ValueError('Comparison task specification checksum mismatch')
        return spec

    def _selected_records(self, owner, task_id, role, context_per_class=0):
        if role not in ROLES:
            raise ValueError("Unknown role")
        from .context_policy import validate_limit
        validate_limit(context_per_class)
        if context_per_class and role != "context":
            raise ValueError("Context selection cannot sample calibration or evaluation")
        specification = self.task(owner, task_id)
        with self.connect() as db:
            candidate=self._block(db,owner,specification['block_id'])
            from .corpus_tasks import external, selected_records
            if external(candidate):
                return selected_records(self,specification,candidate,role,context_per_class)
        targets = specification["targets"]
        projection = specification.get('projection')
        source_targets = projection['domain'] if projection else targets
        output_for = {c: t for t, classes in projection['groups'].items() for c in classes} if projection else {t:t for t in targets}
        if projection:
            from .comparison_index import report
            checked = report(self, owner, specification)
            if not checked['context_ready']:
                raise ValueError(checked['comparison_reason'] or checked['index']['reason'] or '比较目标缺少Context')
        with self.connect() as db:
            block = self._block(db, owner, specification["block_id"])
            readiness=self._readiness(db,block)
            if not readiness['ready']:raise ValueError(readiness['reason'])
            placeholders = ",".join("?" for _ in source_targets)
            vocabulary={r['code']:r['class_id'] for r in db.execute(
                f'SELECT code,class_id FROM vocabulary WHERE block_id=? AND class_id IN ({placeholders})',
                (block['block_id'],*source_targets))}
            available=dict.fromkeys(targets,0)
            for code,label in vocabulary.items():
                row=db.execute('SELECT row_count FROM target_support WHERE block_id=? AND label_code=? AND role=?',
                    (block['block_id'],code,role)).fetchone()
                available[output_for[label]]+=row[0] if row else 0
            from .context_policy import allocate_rows
            allocation=allocate_rows(available,context_per_class) if role=='context' else None
            quotas=allocation['counts'] if allocation else available
            records=[]
            eligible=sum(available.values())
            for code,label in vocabulary.items():
                selected=db.execute('''SELECT * FROM members INDEXED BY members_selection
                    WHERE block_id=? AND label_code=? AND role=? ORDER BY row_number LIMIT ?''',
                    (block['block_id'],code,role,quotas[output_for[label]])).fetchall()
                records.extend({**dict(r),'class_id':output_for[label]} for r in selected)
            records.sort(key=lambda r:r['row_number'])
            if projection:
                counts=dict.fromkeys(targets,0)
                selected=[]
                for row in records:
                    target=row['class_id']
                    if counts[target]<quotas[target]:
                        selected.append(row)
                        counts[target]+=1
                records=selected
        selection={"policy":"rows_per_output_class_v1" if context_per_class else "all_then_project_v1" if projection else "all",
            "per_class_limit":context_per_class or None,"seed":None,
            "eligible_rows":eligible,"selected_rows":len(records),
            "members_sha256":canonical_hash([r['sample_id'] for r in records])}
        if context_per_class:selection['limit_unit']='output_class'
        if allocation:
            selection.update(execution_budget=allocation)
        return specification,block,records,selection

    def context_selection(self, owner, task_id, context_per_class=0):
        specification,_,records,selection=self._selected_records(owner,task_id,"context",context_per_class)
        counts=dict.fromkeys(specification['targets'],0)
        for row in records:counts[row['class_id']]+=1
        return {**selection,"counts":counts}

    def batch(self, owner, task_id, role, context_per_class=0):
        specification,block,records,selection=self._selected_records(owner,task_id,role,context_per_class)
        from .corpus_tasks import external, batch
        if external(block):return batch(self,specification,block,records,selection,role)
        targets=specification['targets']
        matrix = np.load(self.resolve_artifact(block["matrix_path"]), mmap_mode="r", allow_pickle=False)
        if matrix.shape != (block["rows"], block["columns"]) or matrix.dtype != np.float32:
            raise ValueError("Matrix shape or dtype mismatch")
        indices = np.array([r["row_number"] for r in records], dtype=np.int64)
        # Gather only selected rows into the model's contiguous input, no full-copy load.
        return {"X": np.ascontiguousarray(matrix[indices]),
                "y": np.array([targets.index(r["class_id"]) for r in records], dtype=np.int32),
                "sample_ids": [r["sample_id"] for r in records], "groups": [r["group_id"] for r in records],
                "classes": targets, "row_numbers": indices, "schema_hash": block["schema_hash"],
                "context_selection":selection if role=="context" else None,
                "base_protocol_hash": json.loads(block["manifest_json"])["provenance"].get("base_protocol_hash")}

    def preflight(self, owner, task_id):
        specification = self.task(owner, task_id)
        if specification.get('projection'):
            from .comparison_index import report
            return {'task_id': task_id, **report(self, owner, specification)}
        return {'task_id':task_id,**self.target_report(owner,specification['block_id'],specification['targets'])}

    def target_report(self, owner, block_id, targets):
        """Indexed support/readiness for a visual selection, including one target."""
        if not isinstance(targets,list) or not targets or len(set(targets))!=len(targets):
            raise ValueError('Select distinct target IDs')
        support = {role: {target: 0 for target in targets} for role in ROLES}
        groups = {role: {target: 0 for target in targets} for role in ROLES}
        with self.connect() as db:
            block=self._block(db,owner,block_id)
            readiness=self._readiness(db,block)
            placeholders=','.join('?' for _ in targets)
            available={r[0] for r in db.execute(f'SELECT class_id FROM vocabulary WHERE block_id=? AND class_id IN ({placeholders})',
                (block_id,*targets))}
            if available!=set(targets):raise ValueError('Selected class is absent from this snapshot')
            # Counts/group support were built once with the versioned label index.
            # Online preflight never visits members, raw NMR, or chemical graphs.
            rows=db.execute(f'''SELECT s.role,s.row_count,s.group_count,v.class_id
                FROM vocabulary v JOIN target_support s ON s.block_id=v.block_id AND s.label_code=v.code
                WHERE v.block_id=? AND v.class_id IN ({placeholders})''',
                (block_id,*targets)).fetchall() if readiness['ready'] else []
        for row in rows:
            support[row['role']][row['class_id']]=row['row_count']
            groups[row['role']][row['class_id']]=row['group_count']
        missing = [target for target in targets if support["context"][target] == 0] if readiness['ready'] else []
        return {"context_ready": readiness['ready'] and not missing, "missing_context_classes": missing,
                "rows": support, "groups": groups,'index':readiness,
                "calibration_fitted": False, "evaluation_performed": False}

    def role_rows(self, owner, block_id, role):
        """Read all observable rows for a role, without exposing supervision."""
        if role not in ROLES:
            raise ValueError("Unknown data role")
        with self.connect() as db:
            block=self._block(db,owner,block_id)
            readiness=self._readiness(db,block)
            if not readiness['ready']:raise ValueError(readiness['reason'])
            rows=db.execute("SELECT row_number,sample_id,group_id FROM members WHERE block_id=? AND role=? ORDER BY row_number",(block_id,role)).fetchall()
        matrix=np.load(self.resolve_artifact(block["matrix_path"]),mmap_mode="r",allow_pickle=False)
        if matrix.shape!=(block["rows"],block["columns"]):
            raise ValueError("Feature shape mismatch")
        indices=np.array([r["row_number"] for r in rows],dtype=np.int64)
        return {"X":np.ascontiguousarray(matrix[indices]),"sample_ids":[r["sample_id"] for r in rows],"groups":[r["group_id"] for r in rows]}
