"""Local adaptation of ReCQC 2.6 global, untyped carbon threshold scoring."""

import numpy as np

from .carbon_index import RESULT_LIMIT


METHOD = 'recqc26_global_carbon_v1'
GREEN_PPM = 0.5
MAX_CELLS = 40000000
MAX_PAIR_CELLS = 250000


def threshold_assignment(query, reference, yellow):
    from scipy.optimize import linear_sum_assignment

    delta = np.abs(reference[:, None] - query)
    weight = np.where(delta <= GREEN_PPM, 1.0, np.clip(1.0-(delta-GREEN_PPM)/(yellow-GREEN_PPM), 0.0, 1.0))
    # The unmatched option costs the same as a zero-score pair. Keep the
    # source's secondary absolute-error term for positively scored pairs.
    cost = np.full((len(reference), len(query)+len(reference)), np.inf)
    cost[:, :len(query)] = np.where(weight > 0.0, (1.0-weight)*10000 + delta*0.001, np.inf)
    ref_indices = np.arange(len(reference))
    cost[ref_indices, len(query)+ref_indices] = 10000
    rows, columns = linear_sum_assignment(cost)
    real = columns < len(query)
    rows, columns = rows[real], columns[real]
    distances = delta[rows, columns]
    scores = [round(float(value), 2) for value in weight[rows, columns]]
    return rows, columns, distances, scores


def rank_index(index, query, tolerance):
    if not GREEN_PPM < tolerance <= 10 or not query:
        raise ValueError('ReCQC 碳谱截止容差须大于 0.5 ppm，且不超过 10 ppm。')
    ids, offsets, values, eligible, digest = index
    lengths = [end-start for start,end in zip(offsets,offsets[1:])]
    cells = [n*(len(query)+n) for n in lengths]
    if any(n>MAX_PAIR_CELLS for n in cells) or sum(cells)>MAX_CELLS:
        raise ValueError('当前样品与参考的碳峰数量超过排序预算。')
    left = np.sort(np.asarray(query, dtype=np.float64))
    candidates = []
    for i, identity in enumerate(ids):
        reference = values[offsets[i]:offsets[i+1]]
        _, _, distances, scores = threshold_assignment(left, reference, tolerance)
        if not any(scores):
            continue
        n = len(scores)
        candidates.append({'sample_id':identity,'reference_peaks':len(reference),'paired_peaks':n,
                           'score':sum(scores)/len(reference),'mean_abs_delta_ppm':float(distances.mean()),
                           'index':i})
    candidates.sort(key=lambda row:(-row['score'],row['mean_abs_delta_ppm'],row['sample_id'].encode('utf-16-be')))
    shortlist = candidates[:RESULT_LIMIT]
    for row in shortlist:
        i = row.pop('index')
        reference = values[offsets[i]:offsets[i+1]]
        ref_rows, query_rows, _, scores = threshold_assignment(left, reference, tolerance)
        row['shifts_ppm'] = reference.tolist()
        row['pair_assignments'] = [[int(q),int(r),score] for r,q,score in zip(ref_rows,query_rows,scores)]
    return {'records':shortlist,'total':len(candidates),'tolerance':tolerance,'green_ppm':GREEN_PPM,
            'query_peaks':len(left),'eligible_context_rows':eligible,'records_with_carbon':len(ids),
            'pool_sha256':digest,'method':METHOD}
