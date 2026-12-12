"""The recovered 2662-column protocol, fitted only on the selected Context."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

FEATURE_IMPLEMENTATION_SHA = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


VARIANTS = {
    "full": {"C", "C_TYPE", "H", "HSQC"},
    "no_c_type_full": {"C", "H", "HSQC"},
    "no_hsqc": {"C", "C_TYPE", "H"},
    "c_shift_only": {"C"},
    "hsqc_only": {"HSQC"},
}


def canonical_hash(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def active_columns(protocol: dict, variant: str, dimensions: int = 2662) -> np.ndarray:
    if variant not in VARIANTS:
        raise ValueError(f"Unknown feature variant: {variant}")
    mask = np.zeros(protocol["features"], dtype=bool)
    allowed = VARIANTS[variant]
    for modality, _, _, start, stop in protocol["blocks"]:
        if modality in allowed:
            mask[start:stop] = True
    start = protocol["summary_block"][3]
    for i, modality in enumerate(["C", "H", "HSQC", "HSQC"]):
        if modality in allowed:
            mask[start + i * 5:start + (i + 1) * 5] = True
    if dimensions == protocol["features"]:
        return mask
    if dimensions == protocol["features"] * 2:
        return np.concatenate([mask, mask])
    raise ValueError(f"Protocol does not support {dimensions} columns")


def encode_observed_record(record: dict, protocol: dict) -> np.ndarray:
    """IDs only join observable carbon/proton records; structure and y are ignored."""
    raw_carbons = np.asarray(record["carbon_rows"], dtype=np.float64).reshape(-1, 3)
    raw_protons = np.asarray(record["proton_rows"], dtype=np.float64).reshape(-1, 2)
    if not np.isfinite(raw_carbons).all() or not np.isfinite(raw_protons).all():
        raise ValueError("Non-finite NMR observation")
    if not np.equal(raw_carbons[:, 0], np.floor(raw_carbons[:, 0])).all() or not np.equal(raw_protons[:, 1], np.floor(raw_protons[:, 1])).all():
        raise ValueError("Carbon/resonance IDs must be integers")
    carbons = np.asarray(record["carbon_rows"], dtype=np.float32).reshape(-1, 3)
    protons = np.asarray(record["proton_rows"], dtype=np.float32).reshape(-1, 2)
    if not np.isfinite(carbons).all() or not np.isfinite(protons).all():
        raise ValueError("Non-finite NMR observation")
    if not np.isin(raw_carbons[:, 2], [-1, 0, 1, 2, 3]).all():
        raise ValueError("Invalid carbon-type code")
    carbon_map = {int(raw[0]): (float(row[1]), int(row[2])) for raw, row in zip(record["carbon_rows"], carbons)}
    if len(carbon_map) != len(carbons):
        raise ValueError("Duplicate carbon/resonance IDs")
    if any(int(row[1]) not in carbon_map for row in record["proton_rows"]):
        raise ValueError("Proton row references a missing carbon")
    hsqc = np.asarray(sorted({(carbon_map[int(raw[1])][0], float(row[0])) for raw, row in zip(record["proton_rows"], protons)}), dtype=float).reshape(-1, 2)
    peaks = {"C": carbons[:, 1], "H": protons[:, 0], "HSQC": hsqc}
    output = np.zeros(protocol["features"], dtype=np.float32)
    for modality, c_width, h_width, start, stop in protocol["blocks"]:
        if modality == "C_TYPE":
            shifts, types = carbons[:, 1], carbons[:, 2]
            valid = (shifts >= 0) & (shifts < 230) & (types >= 0)
            bins = types[valid].astype(int) * int(np.ceil(230 / c_width)) + np.floor(shifts[valid] / c_width).astype(int)
        elif modality in {"C", "H"}:
            shifts = peaks[modality]
            valid = (shifts >= 0) & (shifts < (230 if modality == "C" else 14))
            bins = np.floor(shifts[valid] / c_width).astype(int)
        elif modality == "HSQC":
            valid = (hsqc[:, 0] >= 0) & (hsqc[:, 0] < 230) & (hsqc[:, 1] >= 0) & (hsqc[:, 1] < 14)
            bins = np.floor(hsqc[valid, 0] / c_width).astype(int) * int(np.ceil(14 / h_width)) + np.floor(hsqc[valid, 1] / h_width).astype(int)
        else:
            raise ValueError(f"Unsupported block: {modality}")
        output[start:stop] = np.bincount(bins, minlength=stop - start)
    start = protocol["summary_block"][3]
    for values in [carbons[:, 1], protons[:, 0], hsqc[:, 0], hsqc[:, 1]]:
        output[start:start + 5] = [len(values), values.mean(), values.std(), values.min(), values.max()] if len(values) else 0
        start += 5
    return output


def encode_query_records(records, protocol):
    """Strict public projection for the currently supported narrow Query format."""
    fields = {"sample_id", "carbon_rows", "proton_rows"}
    if not isinstance(records, list) or not records:
        raise ValueError("Query must be a nonempty list")
    if any(not isinstance(r, dict) or set(r) != fields for r in records):
        raise ValueError("Query requires only IDs and observed carbon/proton rows")
    ids = [r["sample_id"] for r in records]
    if any(not isinstance(i, str) or not i.strip() for i in ids) or len(set(ids)) != len(ids):
        raise ValueError("Query IDs must be nonempty and unique")
    if any(not r["carbon_rows"] for r in records):
        raise ValueError("This Query recipe requires observed carbon rows")
    return ids, np.stack([encode_observed_record(r, protocol) for r in records])


@dataclass(frozen=True)
class FeatureState:
    mask: np.ndarray
    schema_hash: str
    context_ids_hash: str
    variant: str

    @classmethod
    def fit(cls, context: np.ndarray, context_ids, protocol: dict, variant="full"):
        if context.ndim != 2 or len(context) < 2 or not np.isfinite(context).all():
            raise ValueError("Invalid Context feature matrix")
        context_ids = list(map(str, context_ids))
        if len(context_ids) != len(context) or len(set(context_ids)) != len(context_ids):
            raise ValueError("Context IDs must be unique and row-aligned")
        active = active_columns(protocol, variant, context.shape[1])
        mask = active & (np.ptp(context, axis=0) != 0)
        if not mask.any():
            raise ValueError("No nonconstant feature in Context")
        mask.setflags(write=False)
        return cls(mask, canonical_hash(protocol), canonical_hash(context_ids), variant)

    def transform(self, matrix: np.ndarray) -> np.ndarray:
        if matrix.ndim != 2 or matrix.shape[1] != len(self.mask):
            raise ValueError("Feature schema mismatch")
        if not np.isfinite(matrix).all():
            raise ValueError("Non-finite feature values")
        return np.ascontiguousarray(matrix[:, self.mask], dtype=np.float32)

    def manifest(self):
        return {"schema_hash": self.schema_hash, "context_ids_hash": self.context_ids_hash, "variant": self.variant,
                "implementation_sha256": FEATURE_IMPLEMENTATION_SHA,
                "raw_columns": len(self.mask), "retained_columns": int(self.mask.sum()),
                "mask_sha256": hashlib.sha256(self.mask.tobytes()).hexdigest()}
