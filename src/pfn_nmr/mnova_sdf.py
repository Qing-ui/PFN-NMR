"""Read the authoritative Mnova-default observations from the source SDF."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from io import BytesIO
from math import isfinite
from pathlib import Path
import re
from typing import Iterator

from rdkit import Chem


MNOVA_INDEXING = (
    "13C bracket index = explicit SDF atom index + 1; "
    "HydrogenShifts bracket = explicit H atom index + 1"
)
_SHIFT = re.compile(r"^\s*(\d+)[A-Za-z]*\[(\d+)\]\s+([-+0-9.eE]+)\s*$")
_CARBON_TYPE = {0: 0, 1: 1, 2: 2, 3: 3}


@dataclass(frozen=True)
class SdfRecordBytes:
    record_number: int
    byte_offset: int
    payload: bytes


@dataclass(frozen=True)
class DefaultObservation:
    sample_id: str
    carbon_rows: tuple[tuple[int, float, int], ...]
    proton_rows: tuple[tuple[float, int], ...]
    carbon_complete: bool
    carbon_type_complete: bool
    hsqc_complete: bool
    quality_flags: tuple[str, ...]
    source_name: str

    def feature_input(self) -> dict:
        return {
            "sample_id": self.sample_id,
            "carbon_rows": [list(row) for row in self.carbon_rows],
            "proton_rows": [list(row) for row in self.proton_rows],
        }


def _property(molecule: Chem.Mol, name: str) -> str:
    return molecule.GetProp(name).strip() if molecule.HasProp(name) else ""


def iter_sdf_records(
    path: str | Path,
    *,
    max_record_bytes: int = 64 * 1024 * 1024,
    chunk_size: int = 8 * 1024 * 1024,
    start_offset: int = 0,
    start_record_number: int = 0,
    include_empty_records: bool = False,
) -> Iterator[SdfRecordBytes]:
    """Read bounded records in large byte blocks and retain exact offsets."""
    if max_record_bytes < 1 or chunk_size < 1:
        raise ValueError("record and chunk sizes must be positive")
    if start_offset < 0 or start_record_number < 0:
        raise ValueError("resume position must be nonnegative")

    record_number = start_record_number
    buffer = bytearray()
    buffer_offset = start_offset
    record_start = 0
    search_from = 0
    eof = False
    with Path(path).open("rb") as source:
        source.seek(start_offset)
        while True:
            chunk = source.read(chunk_size)
            if chunk:
                buffer.extend(chunk)
            else:
                eof = True

            pending_marker = False
            while True:
                marker = buffer.find(b"$$$$", search_from)
                if marker < 0:
                    break
                if marker > record_start and buffer[marker - 1] != 0x0A:
                    search_from = marker + 4
                    continue

                after = marker + 4
                if after == len(buffer) and not eof:
                    search_from = marker
                    pending_marker = True
                    break
                if after < len(buffer) and buffer[after] == 0x0D:
                    if after + 1 == len(buffer) and not eof:
                        search_from = marker
                        pending_marker = True
                        break
                    if after + 1 >= len(buffer) or buffer[after + 1] != 0x0A:
                        search_from = marker + 4
                        continue
                    end = after + 2
                elif after < len(buffer) and buffer[after] == 0x0A:
                    end = after + 1
                elif after == len(buffer) and eof:
                    end = after
                else:
                    search_from = marker + 4
                    continue

                if end - record_start > max_record_bytes:
                    raise ValueError(f"SDF record {record_number + 1} exceeds the bounded record size")
                payload = bytes(buffer[record_start:end])
                is_empty = len(payload.strip()) <= 4
                if include_empty_records or not is_empty:
                    record_number += 1
                    yield SdfRecordBytes(
                        record_number,
                        buffer_offset + record_start,
                        payload,
                    )
                record_start = end
                search_from = record_start

            if eof:
                if record_start != len(buffer):
                    raise ValueError(f"SDF ended before $$$$ after record {record_number + 1}")
                break
            if len(buffer) - record_start > max_record_bytes:
                raise ValueError(f"SDF record {record_number + 1} exceeds the bounded record size")

            if record_start:
                del buffer[:record_start]
                buffer_offset += record_start
                record_start = 0
                search_from = 0
            elif not pending_marker:
                search_from = max(search_from, len(buffer) - 3)


def parse_record(
    payload: bytes,
    *,
    record_number: int,
    byte_offset: int = 0,
    require_identifier: bool = True,
) -> tuple[Chem.Mol, dict]:
    if not payload or not payload.rstrip().endswith(b"$$$$"):
        raise ValueError(f"SDF record {record_number} is not delimiter terminated")
    if sum(line.strip() == b"$$$$" for line in payload.splitlines()) != 1:
        raise ValueError(f"SDF payload {record_number} contains more than one record")
    supplier = Chem.ForwardSDMolSupplier(BytesIO(payload), removeHs=False, sanitize=False, strictParsing=False)
    molecule = next(supplier, None)
    if molecule is None:
        raise ValueError(f"SDF record {record_number} cannot be parsed")
    molecule.UpdatePropertyCache(strict=False)
    sample_id = _property(molecule, "identifier")
    if require_identifier and not sample_id:
        raise ValueError(f"SDF record {record_number} has no stable identifier")
    return molecule, {
        "record_number": record_number,
        "byte_offset": byte_offset,
        "byte_length": len(payload),
        "sample_id": sample_id,
    }


def selected_source_labels(molecule: Chem.Mol) -> dict:
    """Return explicit frozen labels only; taxonomy flags are not label IDs."""
    def selected(name: str) -> bool | None:
        value = _property(molecule, name)
        if not value:
            return None
        if value not in {"0", "1"}:
            raise ValueError(f"Invalid selection flag {name}={value!r}")
        return value == "1"

    skeleton_selected = selected("DTC_TASK_584_SELECTED")
    skeleton_label = _property(molecule, "DTC_TASK_584_LABEL") if skeleton_selected is True else None
    if skeleton_selected is True and not skeleton_label:
        raise ValueError("584-selected SDF molecule has no frozen DTC_TASK_584_LABEL")
    return {
        "skeleton584": skeleton_label,
        "skeleton584_selected": skeleton_selected,
        "skeleton_category": _property(molecule, "DTC_TASK_584_CATEGORY") or None,
        "skeleton_smiles": _property(molecule, "DTC_TASK_584_SKELETON_SMILES") or None,
        "broad_selected": selected("DTC_TASK_BIG_SELECTED"),
        "fine_selected": selected("DTC_TASK_FINE_SELECTED"),
        "np_classifier_pathway": _property(molecule, "np_classifier_pathway") or None,
        "np_classifier_superclass": _property(molecule, "np_classifier_superclass") or None,
        "np_classifier_class": _property(molecule, "np_classifier_class") or None,
    }


def parse_mnova_variant(
    molecule: Chem.Mol,
    variant: str,
    *,
    require_ok: bool = True,
) -> DefaultObservation:
    """Read one named Mnova source without mixing or repairing variants."""
    if variant not in {"default", "gcnn"}:
        raise ValueError(f"Unknown Mnova source variant: {variant}")
    sample_id = _property(molecule, "identifier")
    if not sample_id:
        raise ValueError("SDF has no identifier")
    status = _property(molecule, f"DTC_MNOVA_{variant.upper()}_STATUS")
    if require_ok and status != "ok":
        raise ValueError(f"{sample_id}: {variant} NMR status is {status or 'missing'}")
    if _property(molecule, "DTC_MNOVA_INDEXING") != MNOVA_INDEXING:
        raise ValueError(f"{sample_id}: unrecognized SDF atom-index convention")

    carbon_atoms = {
        atom.GetIdx(): atom
        for atom in molecule.GetAtoms()
        if atom.GetAtomicNum() == 6
    }
    flags: list[str] = []
    carbon_mapping_errors = 0
    carbon_rows: dict[int, tuple[int, float, int]] = {}
    carbon_text = _property(molecule, f"Predicted 13C shifts mnova {variant}")
    if not carbon_text:
        flags.append(f"{variant}_carbon_field_missing")
    for line_number, line in enumerate(carbon_text.splitlines(), 1):
        match = _SHIFT.fullmatch(line)
        if not match:
            carbon_mapping_errors += 1
            flags.append(f"invalid_{variant}_carbon_row:{line_number}")
            continue
        atom_index = int(match.group(2)) - 1
        shift = float(match.group(3))
        atom = carbon_atoms.get(atom_index)
        if atom is None or not isfinite(shift):
            carbon_mapping_errors += 1
            flags.append(f"invalid_{variant}_carbon_atom_or_shift:{line_number}")
            continue
        if atom_index in carbon_rows:
            carbon_mapping_errors += 1
            flags.append(f"duplicate_{variant}_carbon_atom:{atom_index + 1}")
            continue
        hydrogens = sum(neighbor.GetAtomicNum() == 1 for neighbor in atom.GetNeighbors())
        carbon_type = _CARBON_TYPE.get(hydrogens, -1)
        if carbon_type < 0:
            flags.append(f"unsupported_explicit_carbon_h_count:{atom_index + 1}")
        carbon_rows[atom_index] = (atom_index, shift, carbon_type)
    carbon_complete = bool(carbon_atoms) and set(carbon_rows) == set(carbon_atoms) and carbon_mapping_errors == 0
    if not carbon_complete:
        flags.append(f"carbon_coverage:{len(carbon_rows)}/{len(carbon_atoms)}")
    carbon_type_complete = carbon_complete and all(row[2] >= 0 for row in carbon_rows.values())

    if variant == "default" and molecule.HasProp("DTC_MNOVA_13C_SHIFTS"):
        normalized = {}
        for line_number, line in enumerate(_property(molecule, "DTC_MNOVA_13C_SHIFTS").splitlines(), 1):
            parts = [part.strip() for part in line.split(",")]
            try:
                atom_index, shift = int(parts[0]) - 1, float(parts[1])
                carbon_type = {"Q": 0, "T": 1, "S": 2, "P": 3}[parts[2]]
            except (IndexError, KeyError, ValueError):
                flags.append(f"invalid_indexed_carbon_row:{line_number}")
                continue
            if atom_index in normalized:
                flags.append(f"duplicate_indexed_carbon_atom:{atom_index + 1}")
            normalized[atom_index] = (atom_index, shift, carbon_type)
        if normalized != carbon_rows:
            flags.append("indexed_carbon_field_disagrees_with_default")

    proton_rows: list[tuple[float, int]] = []
    proton_assignments: list[tuple[int, int, float]] = []
    observed_hydrogens: set[int] = set()
    duplicate_hydrogen_ids = 0
    invalid_hydrogens = 0
    proton_text = _property(molecule, f"HydrogenShifts mnova {variant}")
    if not proton_text:
        flags.append(f"{variant}_hydrogen_field_missing")
    for line_number, line in enumerate(proton_text.splitlines(), 1):
        match = _SHIFT.fullmatch(line)
        if not match:
            invalid_hydrogens += 1
            flags.append(f"invalid_{variant}_hydrogen_row:{line_number}")
            continue
        carbon_index, hydrogen_index = int(match.group(1)) - 1, int(match.group(2)) - 1
        shift = float(match.group(3))
        carbon = carbon_atoms.get(carbon_index)
        if carbon is None or not 0 <= hydrogen_index < molecule.GetNumAtoms() or not isfinite(shift):
            invalid_hydrogens += 1
            flags.append(f"invalid_{variant}_hydrogen_atom_or_shift:{line_number}")
            continue
        hydrogen = molecule.GetAtomWithIdx(hydrogen_index)
        if hydrogen.GetAtomicNum() != 1 or molecule.GetBondBetweenAtoms(carbon_index, hydrogen_index) is None:
            invalid_hydrogens += 1
            flags.append(f"{variant}_hydrogen_not_bonded_to_carbon:{line_number}")
            continue
        if hydrogen_index in observed_hydrogens:
            duplicate_hydrogen_ids += 1
            flags.append(f"duplicate_{variant}_hydrogen_atom:{hydrogen_index + 1}")
        observed_hydrogens.add(hydrogen_index)
        proton_rows.append((shift, carbon_index))
        proton_assignments.append((carbon_index, hydrogen_index, shift))

    if variant == "default" and molecule.HasProp("DTC_MNOVA_1H_ON_C_SHIFTS"):
        normalized_hydrogens = []
        for line_number, line in enumerate(_property(molecule, "DTC_MNOVA_1H_ON_C_SHIFTS").splitlines(), 1):
            parts = [part.strip() for part in line.split(",")]
            try:
                normalized_hydrogens.append((int(parts[0]) - 1, int(parts[3]) - 1, float(parts[2])))
            except (IndexError, ValueError):
                flags.append(f"invalid_indexed_hydrogen_row:{line_number}")
        if Counter(normalized_hydrogens) != Counter(proton_assignments):
            flags.append("indexed_hydrogen_field_disagrees_with_default")
    expected_hydrogens = {
        neighbor.GetIdx()
        for carbon in carbon_atoms.values()
        for neighbor in carbon.GetNeighbors()
        if neighbor.GetAtomicNum() == 1
    }
    hsqc_complete = (
        bool(expected_hydrogens)
        and observed_hydrogens == expected_hydrogens
        and invalid_hydrogens == 0
        and duplicate_hydrogen_ids == 0
    )
    if observed_hydrogens != expected_hydrogens:
        flags.append(f"hydrogen_coverage:{len(observed_hydrogens)}/{len(expected_hydrogens)}")
    return DefaultObservation(
        sample_id=sample_id,
        carbon_rows=tuple(carbon_rows[index] for index in sorted(carbon_rows)),
        proton_rows=tuple(proton_rows),
        carbon_complete=carbon_complete,
        carbon_type_complete=carbon_type_complete,
        hsqc_complete=hsqc_complete,
        quality_flags=tuple(flags),
        source_name=_property(molecule, f"DTC_MNOVA_{variant.upper()}_SOURCE_NAME") or "",
    )


def parse_mnova_default(molecule: Chem.Mol) -> DefaultObservation:
    """Strict historical default-source adapter used by existing workflows."""
    return parse_mnova_variant(molecule, "default", require_ok=True)
