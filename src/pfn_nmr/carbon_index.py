"""Prepared carbon peak projections and exact bounded reference ranking."""

from hashlib import sha256
import json
import math
import os
from pathlib import Path
import tempfile
import zipfile

import numpy as np

from .features import canonical_hash


MEMBER_LIMIT = 20000
SHIFT_LIMIT = 2000000
PAIR_STEP_LIMIT = 5000000
PAIR_CELL_LIMIT = 1000000
REFINEMENT_CELL_LIMIT = 4000000
RESULT_LIMIT = 12
MAX_BYTES = 24 * 1024 * 1024
ENTRIES = {'manifest.json', 'offsets.bin', 'shifts.bin'}
METHOD = 'carbon_dice_pairing_v1'
VERSION = 1


def index_path(root, binding):
    return Path(root) / 'storage/local/carbon-search' / (canonical_hash(binding) + '.zip')


def publish_index(root, binding, members, read_records):
    """Project only explicitly selected reference members, then publish one file."""
    if not members or len(members) > MEMBER_LIMIT:
        raise ValueError('所选目标的参考数量超出碳谱索引准备范围。')
    identities, values, offsets = [], [], [0]
    for start in range(0, len(members), 256):
        for record in read_records(members[start:start+256]):
            shifts = [row[1] for row in record.get('carbon_rows', [])]
            if any(type(v) not in (float, int) or abs(v) > 3.4e38 or not math.isfinite(v) for v in shifts):
                raise ValueError('参考碳谱含无效位移，请检查参考来源。')
            if len(values) + len(shifts) > SHIFT_LIMIT:
                raise ValueError('所选目标的参考碳峰超出索引准备预算。')
            if shifts:
                values.extend(sorted(shifts))
                offsets.append(len(values))
                identities.append(record['sample_id'])
    shifts = np.asarray(values, dtype='<f8').tobytes()
    index = np.asarray(offsets, dtype='<u4').tobytes()
    manifest = {'version': VERSION, 'binding': binding, 'sample_ids': identities,
                'eligible_context_rows': len(members), 'offsets_sha256': sha256(index).hexdigest(),
                'shifts_sha256': sha256(shifts).hexdigest()}
    manifest['index_sha256'] = canonical_hash(manifest)
    payload = json.dumps(manifest, ensure_ascii=False).encode('utf-8')
    if len(shifts) + len(index) + len(payload) > MAX_BYTES:
        raise ValueError('碳谱索引超出文件预算。')
    path = index_path(root, binding)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix='.tmp', delete=False) as stream:
        temporary = Path(stream.name)
    try:
        with zipfile.ZipFile(temporary, 'w', compression=zipfile.ZIP_STORED) as archive:
            archive.writestr('manifest.json', payload)
            archive.writestr('offsets.bin', index)
            archive.writestr('shifts.bin', shifts)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return {'path': path.relative_to(root).as_posix(), 'index_sha256': manifest['index_sha256'],
            'eligible_context_rows': len(members), 'records_with_carbon': len(identities),
            'carbon_peaks': len(values), 'bytes': path.stat().st_size}


def load_index(root, binding):
    path = index_path(root, binding)
    invalid = '碳谱索引缺失、已变更或校验失败，请离线重新准备。'
    try:
        with path.open('rb') as stream:
            if os.fstat(stream.fileno()).st_size > MAX_BYTES + 1024:
                raise ValueError(invalid)
            with zipfile.ZipFile(stream) as archive:
                entries = archive.infolist()
                if len(entries) != len(ENTRIES) or {e.filename for e in entries} != ENTRIES or sum(e.file_size for e in entries) > MAX_BYTES:
                    raise ValueError(invalid)
                manifest = json.loads(archive.read('manifest.json'))
                offsets = archive.read('offsets.bin')
                shifts = archive.read('shifts.bin')
        digest = manifest.pop('index_sha256')
        ids = manifest['sample_ids']
        eligible = manifest['eligible_context_rows']
        if (digest != canonical_hash(manifest) or manifest['version'] != VERSION or manifest['binding'] != binding
                or not isinstance(ids, list) or any(not isinstance(v, str) or not v for v in ids)
                or len(ids) != len(set(ids)) or type(eligible) is not int or not len(ids) <= eligible <= MEMBER_LIMIT
                or manifest['offsets_sha256'] != sha256(offsets).hexdigest()
                or manifest['shifts_sha256'] != sha256(shifts).hexdigest()
                or len(offsets) != 4*(len(ids)+1) or len(shifts) % 8 or len(shifts) > 8*SHIFT_LIMIT):
            raise ValueError(invalid)
        index = np.frombuffer(offsets, dtype='<u4').tolist()
        values = np.frombuffer(shifts, dtype='<f8')
        if (index[0] != 0 or index[-1] != len(values) or any(a >= b for a, b in zip(index, index[1:]))
                or not np.isfinite(values).all()):
            raise ValueError(invalid)
        return ids, index, values, eligible, digest
    except (OSError, KeyError, TypeError, ValueError, zipfile.BadZipFile) as error:
        raise ValueError(invalid) from error


def within_tolerance(a, b, tolerance):
    # Match the browser's boundary treatment for decimal ppm values.
    return abs(a-b) <= tolerance + 4*math.ulp(1.0)*max(1, abs(a), abs(b))


def pair_count(left, right, tolerance):
    """Earliest compatible pair is safe for maximum cardinality on a line."""
    i = j = count = 0
    while i < len(left) and j < len(right):
        a, b = left[i], right[j]
        if within_tolerance(a, b, tolerance):
            i += 1
            j += 1
            count += 1
        elif a < b:
            i += 1
        else:
            j += 1
    return count


def minimum_deviation(left, right, tolerance):
    """Same lexicographic objective as the single-pair browser chart."""
    previous = [(0, 0.0)] * (len(right)+1)
    for a in left:
        current = [(0, 0.0)]
        for j, b in enumerate(right, 1):
            best = min(previous[j], current[-1])
            if within_tolerance(a, b, tolerance):
                negative_count, cost = previous[j-1]
                best = min(best, (negative_count-1, cost+abs(a-b)))
            current.append(best)
        previous = current
    return -previous[-1][0], previous[-1][1]


def rank_index(index, query, tolerance):
    ids, offsets, values, eligible, digest = index
    if not 0.01 <= tolerance <= 10 or not query:
        raise ValueError('请输入 0.01 到 10 ppm 之间的配对容差。')
    if len(ids)*len(query)+len(values) > PAIR_STEP_LIMIT:
        raise ValueError('当前样品与参考的碳峰数量超过排序预算。')
    left = sorted(query)
    candidates = []
    for i, identity in enumerate(ids):
        peaks = values[offsets[i]:offsets[i+1]].tolist()
        count = pair_count(left, peaks, tolerance)
        if count:
            candidates.append((2*count/(len(left)+len(peaks)), identity, i, count))
    candidates.sort(key=lambda item: -item[0])
    cutoff = candidates[min(RESULT_LIMIT, len(candidates))-1][0] if candidates else 1
    shortlist, budget = [], 0
    for overlap, identity, i, count in candidates:
        if overlap < cutoff:
            break
        peaks = values[offsets[i]:offsets[i+1]].tolist()
        cells = (len(left)+1)*(len(peaks)+1)
        budget += cells
        if cells > PAIR_CELL_LIMIT or budget > REFINEMENT_CELL_LIMIT:
            raise ValueError('候选谱精确排序超出预算，请尝试调整容差。')
        exact_count, cost = minimum_deviation(left, peaks, tolerance)
        if exact_count != count:
            raise ValueError('碳峰配对校验失败。')
        shortlist.append({'sample_id': identity, 'reference_peaks': len(peaks), 'paired_peaks': count,
                          'overlap': overlap, 'mean_abs_delta_ppm': cost/count, 'shifts_ppm': peaks})
    shortlist.sort(key=lambda item: (-item['overlap'], item['mean_abs_delta_ppm'], item['sample_id'].encode('utf-16-be')))
    return {'records': shortlist[:RESULT_LIMIT], 'total': len(candidates), 'tolerance': tolerance,
            'query_peaks': len(query), 'eligible_context_rows': eligible, 'records_with_carbon': len(ids),
            'pool_sha256': digest, 'method': METHOD}
