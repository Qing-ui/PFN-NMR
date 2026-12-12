"""Project ReCQC-format SDF assignments in source atom and bond order."""

import io
import math
import re

import numpy as np
from rdkit import Chem

from .recqc20_scoring import AssignedSpectrum, CarbonAssignment


_SHIFT_LINE = re.compile(r'\d+[A-Za-z]*\[(\d+)\]\s+([-+]?\d*\.?\d+)')
_MNOVA_INDEXING = '13C bracket index = explicit SDF atom index + 1; HydrogenShifts bracket = explicit H atom index + 1'
_MNOVA_TYPES = {'Q': 0, 'T': 1, 'S': 2, 'P': 3}


def mnova_records(payload, *, maximum):
    blocks = [block for block in re.split(rb'(?m)^\$\$\$\$\r?$', payload) if block.strip()]
    if not 1 <= len(blocks) <= maximum:
        raise ValueError('Mnova SDF record count exceeds the preparation budget')
    for number, block in enumerate(blocks, 1):
        # The archived DTC export may repeat the empty title line.
        body = block.lstrip(b'\r\n')
        if body.startswith(b'     RDKit '):
            body = b'\n' + body
        molecule = next(Chem.ForwardSDMolSupplier(io.BytesIO(body + b'\n$$$$\n'), removeHs=False), None)
        if molecule is None:
            raise ValueError(f'Invalid Mnova SDF record {number}')
        yield number, molecule


def _shifts(molecule, tag):
    values = {}
    if molecule.HasProp(tag):
        for line in molecule.GetProp(tag).splitlines():
            match = _SHIFT_LINE.match(line.strip())
            if match:
                values[int(match[1]) - 1] = float(match[2])
    return values


def assigned_spectrum(molecule, identity):
    """Project a record read with the original RDKit SDF hydrogen handling."""
    if molecule is None:
        raise ValueError('Unreadable assigned SDF record')
    if not any(atom.GetAtomicNum() == 1 for atom in molecule.GetAtoms()):
        molecule = Chem.AddHs(molecule)
    carbon = _shifts(molecule, 'Predicted 13C shifts')
    hydrogen = _shifts(molecule, 'HydrogenShifts')
    return _assigned_atoms(molecule, identity, 'FW', carbon, hydrogen)


def _assigned_atoms(molecule, identity, weight_tag, carbon, hydrogen):
    try:
        weight = float(molecule.GetProp(weight_tag))
    except (KeyError, ValueError) as error:
        raise ValueError(f'Assigned SDF requires a numeric {weight_tag} property') from error
    if not math.isfinite(weight) or weight < 0:
        raise ValueError(f'Assigned SDF has an invalid {weight_tag} property')
    atoms = []
    for atom in molecule.GetAtoms():
        if atom.GetAtomicNum() != 6:
            continue
        index = atom.GetIdx()
        if index not in carbon or not math.isfinite(carbon[index]):
            raise ValueError(f'Missing or invalid assigned shift at SDF carbon {index + 1}')
        attached = tuple(hydrogen.get(n.GetIdx()) for n in atom.GetNeighbors() if n.GetAtomicNum() == 1)
        if any(shift is not None and not math.isfinite(shift) for shift in attached):
            raise ValueError(f'Invalid hydrogen shift at SDF carbon {index + 1}')
        neighbors = tuple(n.GetIdx() for n in atom.GetNeighbors() if n.GetAtomicNum() == 6)
        atoms.append(CarbonAssignment(index, carbon[index], attached, neighbors))
    return AssignedSpectrum(identity, weight, tuple(atoms))


def bound_mnova_spectrum(molecule, record):
    """Verify the explicit Mnova assignments against one frozen Context record.

    The SDF supplier must retain explicit hydrogen atoms. The indexed record
    preserves float32 observations, while scoring uses original SDF decimals.
    """
    if molecule is None:
        raise ValueError('Unreadable Mnova assigned SDF record')
    try:
        identity = molecule.GetProp('identifier')
        if (record['sample_id'] != identity or record['role'] != 'context'
                or molecule.GetProp('DTC_MNOVA_INDEXING').strip() != _MNOVA_INDEXING
                or molecule.GetProp('DTC_MNOVA_DEFAULT_STATUS') != 'ok'):
            raise ValueError('Mnova source identity, role or indexing does not match')
        graph = Chem.MolToSmiles(Chem.RemoveHs(molecule), isomericSmiles=True)
        if graph != record['canonical_isomeric_smiles']:
            raise ValueError('Mnova SDF structure differs from the frozen reference graph')

        rows_c = [(int(index) - 1, float(shift), _MNOVA_TYPES[kind]) for index, shift, kind in
                  (line.split(',') for line in molecule.GetProp('DTC_MNOVA_13C_SHIFTS').splitlines())]
        rows_h = [(int(parent) - 1, int(index) - 1, float(shift)) for parent, _, shift, index in
                  (line.split(',') for line in molecule.GetProp('DTC_MNOVA_1H_ON_C_SHIFTS').splitlines())]
        carbon = {index: shift for index, shift, _ in rows_c}
        hydrogen = {index: shift for _, index, shift in rows_h}
        if (len(carbon) != len(rows_c) or len(hydrogen) != len(rows_h)
                or carbon != _shifts(molecule, 'Predicted 13C shifts mnova default')
                or hydrogen != _shifts(molecule, 'HydrogenShifts mnova default')):
            raise ValueError('Mnova assignment tables disagree with the explicit index tags')
    except (KeyError, TypeError) as error:
        raise ValueError('Mnova assignment metadata is missing or invalid') from error

    carbons = {atom.GetIdx() for atom in molecule.GetAtoms() if atom.GetAtomicNum() == 6}
    if set(carbon) != carbons:
        raise ValueError('Mnova carbon assignments do not cover exactly the structure carbons')
    for parent, index, _ in rows_h:
        if (parent not in carbons or not 0 <= index < molecule.GetNumAtoms()
                or molecule.GetAtomWithIdx(index).GetAtomicNum() != 1
                or molecule.GetBondBetweenAtoms(parent, index) is None):
            raise ValueError('Mnova proton assignment does not match the explicit carbon–hydrogen bond')

    spectrum = _assigned_atoms(molecule, identity, 'molecular_weight', carbon, hydrogen)
    types = {atom.index: len(atom.hydrogen_shifts) for atom in spectrum.carbons}
    if any(types[index] != kind for index, _, kind in rows_c):
        raise ValueError('Mnova carbon type disagrees with the assigned structure')
    observed_c = [(idx, float(np.float32(shift)), kind) for idx, shift, kind in rows_c]
    observed_h = [(float(np.float32(shift)), parent) for parent, _, shift in rows_h]
    if observed_c != list(map(tuple, record['carbon_rows'])) or observed_h != list(map(tuple, record['proton_rows'])):
        raise ValueError('Mnova assignment shifts do not match the frozen reference observations')
    return spectrum
