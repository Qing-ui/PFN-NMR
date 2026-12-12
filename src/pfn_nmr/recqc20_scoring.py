"""ReCQC 2.0 reference scoring over explicitly assigned spectra."""

from collections import deque
from dataclasses import dataclass
import math

from .recqc20 import greedy_carbon_pairs, greedy_hsqc_pairs, typed_carbon_pairs


@dataclass(frozen=True)
class CarbonAssignment:
    index: int
    shift: float
    hydrogen_shifts: tuple[float | None, ...]
    carbon_neighbors: tuple[int, ...]


@dataclass(frozen=True)
class AssignedSpectrum:
    identity: str
    formula_weight: float
    carbons: tuple[CarbonAssignment, ...]


@dataclass(frozen=True)
class ScoreSettings:
    carbon_count_range: tuple[int, int] = (5, 30)
    formula_weight_range: tuple[float, float] = (100.0, 500.0)
    typed_carbon: bool = True
    merge_carbon: bool = False
    carbon_thresholds: tuple[float, float] = (0.5, 2.0)
    fine_ranges: tuple[tuple[tuple[float, float], float, float], ...] = ()
    environment_level: int = 2
    environment_weights: tuple[float, float] = (0.7, 0.3)
    hsqc_mode: int = 2
    merge_hsqc: bool = False
    hsqc_tolerances: tuple[float, float] = (1.0, 0.2)
    joint_weights: tuple[float, float] = (0.7, 0.3)
    query_by_row: bool = False

    def __post_init__(self):
        for low, high in (self.carbon_count_range, self.formula_weight_range):
            if not (math.isfinite(high) and 0 <= low <= high):
                raise ValueError('Candidate bounds must be finite and ordered')
        thresholds = [self.carbon_thresholds]
        for (low, high), green, yellow in self.fine_ranges:
            if not (math.isfinite(low) and math.isfinite(high) and low < high):
                raise ValueError('Fine scoring ranges must be finite and ordered')
            thresholds.append((green, yellow))
        for green, yellow in thresholds:
            if not (math.isfinite(yellow) and 0 <= green < yellow):
                raise ValueError('Carbon thresholds must satisfy 0 <= green < yellow')
        for weights in (self.environment_weights, self.joint_weights):
            if any(not 0 <= w <= 1 for w in weights) or abs(sum(weights) - 1) > 1e-6:
                raise ValueError('Weights must be in [0, 1] and sum to 1')
        if self.environment_level not in (1, 2, 3) or self.hsqc_mode not in (1, 2, 3):
            raise ValueError('Environment depth and HSQC mode must be 1, 2 or 3')
        if any(not math.isfinite(tol) or tol <= 0 for tol in self.hsqc_tolerances):
            raise ValueError('HSQC tolerances must be finite and positive')


def _eligible(reference, peaks, settings):
    count = len(reference.carbons)
    low_c, high_c = settings.carbon_count_range
    low_fw, high_fw = settings.formula_weight_range
    if not (low_c <= count <= high_c and low_fw <= reference.formula_weight <= high_fw):
        return False
    distinct = len({atom.shift for atom in reference.carbons}) if settings.merge_carbon else count
    return distinct <= peaks


def _carbon_peak_score(observed, assigned, type_matched, settings):
    if not type_matched:
        return 0.0, 'red'
    thresholds = settings.carbon_thresholds
    if settings.fine_ranges:
        thresholds = next(((green, yellow) for (low, high), green, yellow in settings.fine_ranges
                           if low <= assigned <= high), None)
        if thresholds is None:
            return 0.0, 'red'
    green, yellow = thresholds
    delta = abs(assigned - observed)
    if delta < green:
        return 1.0, 'green'
    if delta > yellow:
        return 0.0, 'red'
    return round(1 - (delta - green) / (yellow - green), 2), 'yellow'


def _environment(start, adjacency, depth):
    visited = {start}
    queue = deque([(start, 0)])
    atoms = []
    while queue:
        atom, level = queue.popleft()
        if level == depth:
            continue
        for other in adjacency[atom]:
            if other not in visited:
                visited.add(other)
                atoms.append(other)
                queue.append((other, level + 1))
    return atoms


def _carbon_result(reference, query, pairs, settings):
    rows = {}
    for q, r, type_matched in pairs:
        atom = reference.carbons[r]
        observed = query[q][0]
        score, band = _carbon_peak_score(observed, atom.shift, type_matched, settings)
        rows[atom.index] = {'atom': atom.index, 'query_row': q, 'sample_shift': observed,
                           'reference_shift': atom.shift, 'type_matched': type_matched,
                           'self_score': score, 'band': band}
    adjacency = {atom.index: [idx for idx in atom.carbon_neighbors if idx in rows]
                 for atom in reference.carbons if atom.index in rows}
    own_weight, env_weight = settings.environment_weights
    total = 0.0
    for index, row in rows.items():
        neighbors = _environment(index, adjacency, settings.environment_level)
        average = sum(rows[n]['self_score'] for n in neighbors) / len(neighbors) if neighbors else 1.0
        own = row['self_score']
        composite = own_weight * own + env_weight * average if own else 0.0
        total += composite
        row.update(environment_atoms=neighbors, environment_score=round(average, 4), composite=round(composite, 4))
    return {'score': round(total / len(rows), 4), 'atoms': list(rows.values())}


def assigned_hsqc_points(reference):
    points = []
    for atom in reference.carbons:
        kind = len(atom.hydrogen_shifts)
        observed = [h for h in atom.hydrogen_shifts if h is not None]
        if kind == 3 and observed:
            mean = round(sum(round(h, 2) for h in observed) / len(observed), 2)
            points.append((atom.index, kind, (round(atom.shift, 2), mean)))
        elif kind in (1, 2):
            points.extend((atom.index, kind, (atom.shift, h)) for h in observed)
    return points


def _hsqc_point_score(reference, sample, tolerances):
    if sample is None or sample == (0, 0):
        return 0.0
    c, h = reference
    qc, qh = sample
    tc, th = tolerances
    if c - tc <= qc <= c + tc and h - th <= qh <= h + th:
        return 1.0
    dc, dh = abs(qc - c), abs(qh - h)
    if dc == 0 or dh / dc > th / tc:
        return min(th / dh, 1.0)
    return min(tc / dc, 1.0)


def _hsqc_result(reference, query_groups, settings):
    points = assigned_hsqc_points(reference)
    if not points:
        return None
    total = 0.0
    matches = []
    for types, query_ids, query in query_groups:
        members = [row for row in points if types is None or row[1] in types]
        assignments = greedy_hsqc_pairs(query, [row[2] for row in members], merge=settings.merge_hsqc)
        for q, r, distance in assignments:
            atom, kind, ref_point = members[r]
            sample = query[q] if q is not None else None
            score = _hsqc_point_score(ref_point, sample, settings.hsqc_tolerances)
            total += score
            matches.append({'atom': atom, 'carbon_type': kind, 'reference': ref_point, 'sample': sample,
                            'query_row': query_ids[q] if q is not None else None,
                            'distance': distance if q is not None else None, 'score': score})
    matched = sum(row['sample'] is not None and row['sample'] != (0, 0) for row in matches)
    return {'score': total / len(matches), 'matched_points': matched, 'points': matches}


def _hsqc_groups(query, mode):
    types = {1: (None,), 2: ((1, 3), (2,)), 3: ((1,), (2,), (3,))}[mode]
    if not query or (mode != 1 and any(kind not in (1, 2, 3) for kind, _ in query)):
        raise ValueError('Provide observed HSQC coordinates with types compatible with the selected mode')
    groups = []
    for group in types:
        indices = [i for i, (kind, _) in enumerate(query) if group is None or kind in group]
        groups.append((group, indices, [tuple(query[i][1]) for i in indices]))
    return groups


def rank_assigned(query_carbon, query_hsqc, references, settings, *, mode='joint'):
    """Return molecule scores and their atom/peak evidence in ranking order.

    Query inputs are ordered (shift, type) carbon rows and (type, (δC, δH))
    HSQC rows. Assigned reference atoms are in original structure order.
    """
    if mode not in ('carbon', 'hsqc', 'joint'):
        raise ValueError('Unknown ReCQC 2.0 scoring mode')
    if mode == 'hsqc':
        carbon_pairs = [None] * len(references)
    else:
        if not query_carbon:
            raise ValueError('Provide at least one observed carbon peak')
        references = [ref for ref in references if _eligible(ref, len(query_carbon), settings)]
        typed = [[(atom.shift, len(atom.hydrogen_shifts)) for atom in ref.carbons] for ref in references]
        if settings.typed_carbon:
            if settings.query_by_row:
                carbon_pairs = typed_carbon_pairs(query_carbon, typed, merge=settings.merge_carbon, by_row=True)
            else:
                carbon_pairs = typed_carbon_pairs(query_carbon, typed, merge=settings.merge_carbon)
        else:
            raw = greedy_carbon_pairs([shift for shift, _ in query_carbon],
                                      [[shift for shift, _ in rows] for rows in typed], merge=settings.merge_carbon)
            carbon_pairs = [[(q, r, True) for q, r in pairs] for pairs in raw]

    groups = _hsqc_groups(query_hsqc, settings.hsqc_mode) if mode != 'carbon' else None
    ranked = []
    for reference, pairs in zip(references, carbon_pairs):
        carbon = _carbon_result(reference, query_carbon, pairs, settings) if pairs else None
        hsqc = _hsqc_result(reference, groups, settings) if groups is not None else None
        if (mode != 'hsqc' and carbon is None) or (mode != 'carbon' and hsqc is None):
            continue
        if mode == 'joint':
            c_weight, h_weight = settings.joint_weights
            score = round(carbon['score'] * c_weight + hsqc['score'] * h_weight, 4)
        else:
            score = (carbon if mode == 'carbon' else hsqc)['score']
        ranked.append({'sample_id': reference.identity, 'carbon_count': len(reference.carbons),
                       'score': score, 'carbon': carbon, 'hsqc': hsqc})
    return sorted(ranked, key=lambda row: (row['score'], row['carbon_count']), reverse=True)
