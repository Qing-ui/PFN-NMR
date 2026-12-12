"""Small structure-only projection of an immutable reference record index."""


def create_tables(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS reference_structures (
            block_id TEXT NOT NULL REFERENCES blocks(block_id),
            sample_id TEXT NOT NULL,
            role TEXT NOT NULL,
            canonical_smiles TEXT NOT NULL,
            PRIMARY KEY(block_id,sample_id)
        );
        CREATE TABLE IF NOT EXISTS reference_structure_indexes (
            block_id TEXT PRIMARY KEY REFERENCES blocks(block_id),
            record_count INTEGER NOT NULL,
            record_index_hash TEXT NOT NULL
        );
        CREATE TRIGGER IF NOT EXISTS structure_index_insert
            AFTER INSERT ON reference_structures BEGIN
            DELETE FROM reference_structure_indexes WHERE block_id=NEW.block_id;
            END;
        CREATE TRIGGER IF NOT EXISTS structure_index_update
            AFTER UPDATE ON reference_structures BEGIN
            DELETE FROM reference_structure_indexes WHERE block_id IN (OLD.block_id,NEW.block_id);
            END;
        CREATE TRIGGER IF NOT EXISTS structure_index_delete
            AFTER DELETE ON reference_structures BEGIN
            DELETE FROM reference_structure_indexes WHERE block_id=OLD.block_id;
            END;
    """)


def publish(db, block_id, records, record_index_hash):
    """Publish from records already verified against the frozen member index."""
    db.execute("DELETE FROM reference_structure_indexes WHERE block_id=?", (block_id,))
    db.execute("DELETE FROM reference_structures WHERE block_id=?", (block_id,))
    if not all(isinstance(row.get("canonical_smiles"), str) and row["canonical_smiles"] for row in records):
        return
    db.executemany(
        "INSERT INTO reference_structures VALUES (?,?,?,?)",
        ((block_id, row["sample_id"], row["role"], row["canonical_smiles"]) for row in records),
    )
    db.execute("INSERT INTO reference_structure_indexes VALUES (?,?,?)", (block_id, len(records), record_index_hash))


def _source_count(db, block_id, expected_hash):
    source = db.execute(
        "SELECT record_count,content_hash FROM reference_record_indexes WHERE block_id=?", (block_id,)
    ).fetchone()
    if not source or source["content_hash"] != expected_hash:
        raise ValueError("参考结构来源在准备期间发生变化")
    return source["record_count"]


def _projected(db, block_id, count, record_index_hash):
    index = db.execute(
        "SELECT record_count,record_index_hash FROM reference_structure_indexes WHERE block_id=?", (block_id,)
    ).fetchone()
    if not index or tuple(index) != (count, record_index_hash):
        return None
    rows = db.execute("""
        SELECT m.sample_id,m.role,s.canonical_smiles,s.role AS structure_role
        FROM members m LEFT JOIN reference_structures s
            ON s.block_id=m.block_id AND s.sample_id=m.sample_id
        WHERE m.block_id=? ORDER BY m.row_number
    """, (block_id,)).fetchall()
    if len(rows) != count or any(row["structure_role"] != row["role"] or not row["canonical_smiles"] for row in rows):
        raise ValueError("结构投影与冻结成员的身份或角色不一致")
    return [{key: row[key] for key in ("sample_id", "role", "canonical_smiles")} for row in rows]


def for_preparation(store, owner, block_id, record_index_hash):
    """Read just the structures, upgrading older snapshots during explicit preparation."""
    store.require_ready(owner, block_id)
    with store.connect() as db:
        db.execute("BEGIN")
        store._block(db, owner, block_id)
        count = _source_count(db, block_id, record_index_hash)
        projected = _projected(db, block_id, count, record_index_hash)
        if projected is not None:
            return projected
        identities = [row[0] for row in db.execute("SELECT sample_id FROM members WHERE block_id=?", (block_id,))]
    records = store.reference_records(owner, block_id, identities)
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        store._block(db, owner, block_id)
        count = _source_count(db, block_id, record_index_hash)
        projected = _projected(db, block_id, count, record_index_hash)
        if projected is None:
            publish(db, block_id, records, record_index_hash)
            projected = _projected(db, block_id, count, record_index_hash)
        if projected is None:
            raise ValueError("参考中缺少有效结构，无法发布结构投影")
        return projected
