"""Versioned lookup of exact Murcko keys and source atom and bond positions."""

import json
from pathlib import Path
import time

from rdkit import Chem, rdBase

from . import scaffolds
from .features import canonical_hash
from .store import file_hash


IMPLEMENTATION_SHA = file_hash(Path(__file__))


def create_tables(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS murcko_index_receipts (
            binding TEXT PRIMARY KEY,
            record_count INTEGER NOT NULL,
            graph_count INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS murcko_index_members (
            binding TEXT NOT NULL,
            sample_id TEXT NOT NULL,
            scaffold_key TEXT,
            known INTEGER NOT NULL CHECK(known IN (0,1)),
            reason TEXT NOT NULL,
            occurrence_json TEXT,
            PRIMARY KEY(binding,sample_id)
        );
        CREATE INDEX IF NOT EXISTS murcko_members_key
            ON murcko_index_members(binding,scaffold_key,sample_id);
        CREATE TRIGGER IF NOT EXISTS murcko_index_insert
            AFTER INSERT ON murcko_index_members BEGIN
            DELETE FROM murcko_index_receipts WHERE binding=NEW.binding;
            END;
        CREATE TRIGGER IF NOT EXISTS murcko_index_update
            AFTER UPDATE ON murcko_index_members BEGIN
            DELETE FROM murcko_index_receipts WHERE binding IN (OLD.binding,NEW.binding);
            END;
        CREATE TRIGGER IF NOT EXISTS murcko_index_delete
            AFTER DELETE ON murcko_index_members BEGIN
            DELETE FROM murcko_index_receipts WHERE binding=OLD.binding;
            END;
    """)


def _check_source(db, store, owner, source, count):
    block_id = source["source_block_id"]
    block = store._block(db, owner, block_id)
    record_index = db.execute("""
        SELECT r.record_count,r.content_hash
        FROM reference_record_indexes r JOIN reference_structure_indexes s USING (block_id)
        WHERE r.block_id=? AND s.record_index_hash=r.content_hash AND s.record_count=r.record_count
    """, (block_id,)).fetchone()
    if block["rows"] != count or not record_index or tuple(record_index) != (count,source["source_record_index"]):
        raise ValueError("骨架键索引的参考结构来源已变化")


def _receipt(db, binding, count):
    row = db.execute(
        "SELECT record_count,graph_count FROM murcko_index_receipts WHERE binding=?", (binding,)
    ).fetchone()
    if row is None:
        return None
    if row["record_count"] != count:
        raise ValueError("骨架键索引的参考数量与来源不一致")
    return row["graph_count"]


def _binding(owner, source):
    return canonical_hash({
        "owner": owner, **source, "rdkit": rdBase.rdkitVersion,
        "scaffolds": scaffolds.IMPLEMENTATION_SHA, "index": IMPLEMENTATION_SHA,
    })


def prepare(store, owner, source, records, deadline, progress=None):
    binding = _binding(owner, source)
    count = len(records)
    with store.connect() as db:
        _check_source(db, store, owner, source, count)
        graph_count = _receipt(db, binding, count)
    if graph_count is not None:
        return binding, graph_count

    graphs = {}
    for completed, record in enumerate(records, start=1):
        if time.monotonic() > deadline:
            raise ValueError("结构目标准备超过本机时间预算，请减少目标后重试")
        smiles = record["canonical_smiles"]
        if smiles not in graphs:
            result = scaffolds.extract(Chem.MolFromSmiles(smiles))
            positions = result["occurrence"]
            graphs[smiles] = (
                result["key"], int(result["known"]), result["reason"],
                json.dumps(positions,separators=(",",":")) if positions is not None else None,
            )
        if progress is not None:
            progress(completed, count)

    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        _check_source(db, store, owner, source, count)
        graph_count = _receipt(db, binding, count)
        if graph_count is None:
            db.execute("DELETE FROM murcko_index_members WHERE binding=?", (binding,))
            db.executemany(
                "INSERT INTO murcko_index_members VALUES (?,?,?,?,?,?)",
                ((binding, row["sample_id"], *graphs[row["canonical_smiles"]]) for row in records),
            )
            graph_count = len(graphs)
            db.execute("INSERT INTO murcko_index_receipts VALUES (?,?,?)", (binding,count,graph_count))
    return binding, graph_count


def lookup(store, owner, source, binding, count, contracts):
    if binding != _binding(owner, source):
        raise ValueError("骨架键索引与所选参考版本不一致")
    for contract in contracts:
        scaffolds.validate_contract(contract)
    keys = {contract["canonical_smiles"] for contract in contracts}
    with store.connect() as db:
        db.execute("BEGIN")
        _check_source(db, store, owner, source, count)
        if _receipt(db,binding,count) is None:
            raise ValueError("骨架键索引尚未完成")
        status = db.execute(
            "SELECT sample_id,known,reason FROM murcko_index_members WHERE binding=?", (binding,)
        ).fetchall()
        hits = {}
        for key in keys:
            hits[key] = {
                row["sample_id"]: json.loads(row["occurrence_json"])
                for row in db.execute("""
                SELECT sample_id,occurrence_json FROM murcko_index_members INDEXED BY murcko_members_key
                WHERE binding=? AND scaffold_key=?
                """, (binding,key))
            }
    if len(status) != count:
        raise ValueError("骨架键索引缺少参考成员")
    return {row["sample_id"]: (bool(row["known"]),row["reason"]) for row in status}, hits
