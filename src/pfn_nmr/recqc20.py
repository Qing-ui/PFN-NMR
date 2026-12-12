"""Peak matching with the published ReCQC 2.0 ordering and precision."""

import numpy as np


SOURCE_COMMIT = '31083d018a7068793f09c23ccbce5b004a41147d'
MAX_BATCH_CELLS = 250000


def greedy_carbon_pairs(query, references, *, merge=False, allowed=None):
    """Return ordered (query row, reference row) pairs for each spectrum.

    Each lane runs the original reference-row-first algorithm. Vectorizing
    across lanes keeps the first minimum in the original query column order.
    """
    if not query:
        return [[] for _ in references]
    query32 = np.asarray(query, dtype=np.float32)
    if not np.isfinite(query32).all():
        raise ValueError('ReCQC 2.0 requires finite carbon shifts in float32 range')
    batch_size = max(1, min(512, MAX_BATCH_CELLS // len(query32)))
    result = []
    for start in range(0, len(references), batch_size):
        batch = references[start:start + batch_size]
        representatives = batch
        merged_rows = {}
        if merge:
            representatives = []
            for lane, shifts in enumerate(batch):
                distinct = list(dict.fromkeys(shifts))
                representatives.append(distinct)
                if len(distinct) < len(shifts):
                    groups = {shift: [] for shift in distinct}
                    for row, shift in enumerate(shifts):
                        groups[shift].append(row)
                    merged_rows[lane] = list(groups.values())
        lengths = np.array([len(rows) for rows in representatives])
        width = int(lengths.max())
        ref32 = np.zeros((len(batch), width), dtype=np.float32)
        for i, shifts in enumerate(representatives):
            ref32[i, :lengths[i]] = shifts
        if not np.isfinite(ref32).all():
            raise ValueError('ReCQC 2.0 requires finite carbon shifts in float32 range')
        if allowed is None:
            used = np.zeros((len(batch), len(query32)), dtype=bool)
        else:
            used = ~allowed[start:start + len(batch)]
        assignments = np.full((len(batch), width), -1, dtype=np.int32)
        lane = np.arange(len(batch))
        for reference_row in range(width):
            with np.errstate(over='ignore'):
                delta = np.abs(ref32[:, reference_row, None]-query32)
            delta[used] = np.inf
            columns = delta.argmin(axis=1)
            valid = (reference_row < lengths) & (delta[lane, columns] != np.inf)
            rows = lane[valid]
            used[rows, columns[valid]] = True
            assignments[rows, reference_row] = columns[valid]
        for lane, columns in enumerate(assignments.tolist()):
            if lane in merged_rows:
                result.append([(column, atom) for column, group in zip(columns, merged_rows[lane])
                               if column >= 0 for atom in group])
            else:
                result.append([(column, atom) for atom, column in enumerate(columns) if column >= 0])
    return result


def typed_carbon_pairs(query_rows, reference_rows, *, merge=False, by_row=False):
    """Apply typed passes and the original untyped fallback to known types.

    Inputs are (shift, hydrogen count) pairs in their respective source
    orders. Outputs are (query row, reference row, type matched).
    """
    carbon_types = (0, 1, 2, 3)
    if any(kind not in carbon_types for _, kind in query_rows):
        raise ValueError('ReCQC 2.0 typed matching requires known query carbon types')
    query_keys = list(range(len(query_rows))) if by_row else [shift for shift, _ in query_rows]
    used_query = [set() for _ in reference_rows]
    used_refs = [set() for _ in reference_rows]
    result = [[] for _ in reference_rows]
    query_groups = {kind: [] for kind in carbon_types}
    for i, (_, kind) in enumerate(query_rows):
        query_groups[kind].append(i)
    reference_groups = []
    for rows in reference_rows:
        groups = {kind: [] for kind in carbon_types}
        for i, (_, kind) in enumerate(rows):
            if kind in groups:
                groups[kind].append(i)
        reference_groups.append(groups)
    for kind in (3, 2, 1, 0, None):
        if kind is None:
            query_ids = [i for group in carbon_types for i in query_groups[group]]
        else:
            query_ids = query_groups[kind]
        query = [query_rows[i][0] for i in query_ids]
        if not query:
            continue
        if kind is None:
            ref_ids = [[i for i in range(len(rows)) if i not in used]
                       for rows, used in zip(reference_rows, used_refs)]
        else:
            ref_ids = [groups[kind] for groups in reference_groups]
        references = [[rows[i][0] for i in indices] for rows, indices in zip(reference_rows, ref_ids)]
        allowed = None
        if kind != 3 and reference_rows:
            allowed = np.array([[query_keys[i] not in used for i in query_ids] for used in used_query], dtype=bool)
        batch = greedy_carbon_pairs(query, references, merge=merge, allowed=allowed)
        for j, pairs in enumerate(batch):
            for q, r in pairs:
                reference = ref_ids[j][r]
                result[j].append((query_ids[q], reference, kind is not None))
                used_query[j].add(query_keys[query_ids[q]])
                used_refs[j].add(reference)
    return result


def greedy_hsqc_pairs(query, reference, *, merge=False):
    """Match one HSQC point group in stable, rounded-distance order.

    Inputs are ordered (carbon ppm, proton ppm) coordinates within the same
    source matching group. Return (query row or None, reference row, distance).
    """
    groups = {}
    if merge:
        for row, point in enumerate(reference):
            groups.setdefault(tuple(point), []).append(row)
        coordinates = list(groups)
        reference_rows = list(groups.values())
    else:
        coordinates = reference
        reference_rows = [(row,) for row in range(len(reference))]

    used_reference = set()
    pairs = []
    if coordinates and query:
        if merge:
            # The merged source path uses Python round, which can disagree
            # with NumPy's rounding at a half-cent boundary.
            distances = np.array([[round(((c - qc) ** 2 + ((h - qh) * 10) ** 2) ** 0.5, 2)
                                   for qc, qh in query] for c, h in coordinates])
        else:
            ref = np.asarray(coordinates, dtype=float)
            sample = np.asarray(query, dtype=float)
            dc = ref[:, 0, None] - sample[:, 0]
            dh = (ref[:, 1, None] - sample[:, 1]) * 10.0
            distances = np.round(np.sqrt(dc * dc + dh * dh), 2)
        if not np.isfinite(distances).all():
            raise ValueError('ReCQC 2.0 requires finite HSQC distances')

        # The earliest available minimum is the next edge of the source's
        # stable row-major sort after excluding both used endpoints.
        for _ in range(min(distances.shape)):
            r, q = divmod(int(distances.argmin()), len(query))
            distance = float(distances[r, q])
            pairs.extend((q, row, distance) for row in reference_rows[r])
            used_reference.add(r)
            distances[r, :] = np.inf
            distances[:, q] = np.inf

    pairs.extend((None, row, float('inf')) for r, rows in enumerate(reference_rows)
                 if r not in used_reference for row in rows)
    return pairs
