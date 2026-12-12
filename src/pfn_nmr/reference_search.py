"""Result-scoped reference search over prepared Context membership and locations."""

from collections import defaultdict
from decimal import Decimal
from hashlib import sha256
import json
import math
import re

import numpy as np
from rdkit import Chem

from . import atomic_reference, carbon_index, recqc_carbon
from .comparison_index import REMAINDER
from .features import canonical_hash
from .nmr_input import validate_nmr_records


MAX_TOP = 20
MAX_LOCATION_MEMBERS = 512
SMALL_SCOPE_LIMIT = 3
DEFAULT_COVERAGE = 50.0
STRUCTURAL_KINDS = ('fragment', 'structure')


def policy(app, case):
    entry = app.catalog[case]
    for _ in range(8):
        if not entry.get('comparison'):
            break
        case = entry['comparison']['source']['case']
        entry = app.catalog[case]
    else:
        raise ValueError('参考比较来源层级无效')
    if entry.get('entity') == 'carbon_resonance':
        return 'atomic', 3
    if entry.get('asset_kind') == 'frozen_fragment412':
        return 'fragment', None
    if entry.get('target_kind') == 'multilabel' and (entry.get('structural_preparation') or entry.get('fragment_variants')):
        return 'structure', None
    if case.startswith('skeleton'):
        return 'category', 10
    if case.startswith('fine'):
        return 'category', 3
    if case in ('broad8', 'big_subset') or entry.get('reference_profile', {}).get('space') == 'broad':
        return 'category', 1
    raise ValueError('该任务尚未登记候选参考库检索规则。')


def select_targets(result, row, kind, count):
    classes = result['classes']
    if kind in STRUCTURAL_KINDS:
        selected, excluded = [], []
        states = result.get('decisions', {}).get('per_target', {})
        decisions = row.get('decisions')
        fingerprints = result.get('binary_session_fingerprints', [])
        for i, target in enumerate(classes):
            state = states.get(target, {})
            artifact = state.get('artifact_id')
            binding = state.get('binding') or {}
            metrics = (state.get('calibration_metrics') or {}).get('fixed_0_5') or {}
            f1 = metrics.get('f1')
            if (state.get('fit_role') != 'calibration' or state.get('evaluation_used_for_selection') is not False
                    or not artifact or artifact != canonical_hash({k: v for k, v in state.items() if k not in ('artifact_id', 'reuse')})
                    or len(fingerprints) != len(classes) or binding.get('session_fingerprint') != fingerprints[i]
                    or binding.get('task_id') != result.get('specification', {}).get('binary_tasks', {}).get(target, {}).get('task_id')):
                excluded.append({'target': target, 'reason': 'validation_missing'})
            elif state.get('status') == 'fallback_insufficient_support':
                excluded.append({'target': target, 'reason': 'validation_insufficient', 'support': state.get('support')})
            elif type(f1) not in (int, float) or not 0 <= f1 <= 1:
                excluded.append({'target': target, 'reason': 'validation_missing'})
            elif f1 < 0.5:
                excluded.append({'target': target, 'reason': 'f1_below', 'f1': f1})
            elif decisions is None:
                excluded.append({'target': target, 'reason': 'decision_missing', 'f1': f1})
            elif decisions[i] != 1:
                excluded.append({'target': target, 'reason': 'not_positive', 'f1': f1})
            else:
                selected.append({'target': target, 'f1': f1, 'threshold': state['threshold'],
                                 'probability': row['probabilities'][i], 'validation_id': state.get('artifact_id')})
        return selected, excluded, False

    order = sorted(range(len(classes)), key=lambda i: (-row['probabilities'][i], i))
    other = classes[order[0]] == 'OTHER'
    selected, excluded = [], []
    for rank, i in enumerate(order, 1):
        target = classes[i]
        if target == REMAINDER or target == 'OTHER' and not other:
            excluded.append({'target': target, 'reason': 'aggregate' if target == REMAINDER else 'other_excluded'})
            continue
        selected.append({'target': target, 'prediction_rank': rank, 'probability': row['probabilities'][i]})
        if other or len(selected) == count:
            break
    return selected, excluded, other


def atomic_targets(result, sample_id, count):
    mappings = [item for item in result['query_row_mapping'] if item['sample_id'] == sample_id]
    predictions = {row['sample_id']: row for row in result['predictions']}
    targets = {}
    for mapping in mappings:
        row_id = mapping['row_id']
        selected, _, _ = select_targets(result, predictions[row_id], 'atomic', count)
        for entry in selected:
            target = entry['target']
            if target not in targets:
                targets[target] = {'target': target, 'peak_support': []}
            targets[target]['peak_support'].append({'row_id': row_id, 'rank': entry['prediction_rank'],
                                                    'probability': entry['probability']})
    return list(targets.values()), mappings


def coverage_default(kind, label_count, peak_count):
    if kind == 'category':
        return None
    reason = 'few_labels' if label_count <= SMALL_SCOPE_LIMIT else None
    if kind == 'atomic' and peak_count <= SMALL_SCOPE_LIMIT and reason is None:
        reason = 'few_peaks'
    return {'minimum': None if reason else DEFAULT_COVERAGE, 'reason': reason,
            'basis': 'carbon_centers' if kind == 'atomic' else 'heavy_atoms'}


def _small_index(pool):
    ids, offsets, shifts = [], [0], []
    for record in pool['records']:
        ids.append(record['sample_id'])
        shifts.extend(sorted(record['shifts_ppm']))
        offsets.append(len(shifts))
    return ids, offsets, np.asarray(shifts, dtype=np.float64), pool['eligible_context_rows'], pool['pool_sha256']


def rank_corpus_categories(app,case,targets,query,tolerance,method):
    """Rank every member in bounded batches, merging exact top results."""
    from itertools import islice

    from .corpus_tasks import reference_count, reference_spectra

    scorer = recqc_carbon if method == 'recqc' else carbon_index
    score_field = 'score' if method == 'recqc' else 'overlap'
    shortlist = []
    matches = scored = eligible = 0
    sources = []
    for item in targets:
        target = item['target']
        scope = app.reference_target(case,target)
        carbon_binding = app.carbon_index_binding(scope,target)
        binding = app.corpus_reference_binding(scope)
        expected = reference_count(binding,scope['label'])
        source_digest = canonical_hash(carbon_binding)
        count = 0
        with_rows = reference_spectra(binding,scope['label'])
        while batch := list(islice(with_rows,512)):
            ids, vectors = map(list,zip(*batch))
            sizes = [len(v) for v in vectors]
            offsets = np.cumsum([0,*sizes]).tolist()
            index = (ids,offsets,np.concatenate(vectors),len(ids),source_digest)
            ranked = scorer.rank_index(index,query,tolerance)
            for row in ranked['records']:
                row.update(target=target,matched_targets=[target])
            shortlist.extend(ranked['records'])
            shortlist.sort(key=lambda row:(-row[score_field],row['mean_abs_delta_ppm'],row['sample_id'].encode('utf-16-be')))
            del shortlist[carbon_index.RESULT_LIMIT:]
            matches += ranked['total']
            count += len(ids)
        if app.carbon_index_binding(app.reference_target(case,target),target) != carbon_binding:
            raise ValueError('参考来源在筛选时发生变化。')
        item.update(eligible=expected,searchable=count,binding=carbon_binding,pool_sha256=source_digest)
        sources.append(source_digest)
        scored += count
        eligible += expected
    return {'records':shortlist,'total':matches,'tolerance':tolerance,'query_peaks':len(query),
            'eligible_context_rows':eligible,'records_with_carbon':scored,'pool_sha256':canonical_hash(sources),
            'method':scorer.METHOD,**({'green_ppm':recqc_carbon.GREEN_PPM} if method=='recqc' else {})}


def _category_spectra(app, case, targets):
    spectra = {}
    for item in targets:
        target = item['target']
        try:
            scope = app.reference_target(case, target)
            binding = app.carbon_index_binding(scope, target)
            if carbon_index.index_path(app.root, binding).is_file():
                index = carbon_index.load_index(app.root, binding)
            else:
                index = _small_index(app.reference_carbon(case, target))
            ids, offsets, values, eligible, digest = index
            if app.carbon_index_binding(app.reference_target(case, target), target) != binding:
                raise ValueError('参考来源在筛选时发生变化。')
            item.update(eligible=eligible, searchable=len(ids), binding=binding, pool_sha256=digest)
        except (KeyError, ValueError) as error:
            item.update(searchable=0, unavailable=str(error))
            continue
        for i, identity in enumerate(ids):
            shifts = values[offsets[i]:offsets[i + 1]].tolist()
            _add_spectrum(spectra, identity, shifts, target)
    return spectra


def _add_spectrum(spectra, identity, shifts, target):
    if identity in spectra:
        if shifts != spectra[identity]['shifts']:
            raise ValueError('同一参考记录在多个库中的碳谱不一致。')
        spectra[identity]['targets'].append(target)
    else:
        if len(spectra) >= carbon_index.MEMBER_LIMIT:
            raise ValueError('所选参考库合计超出筛选预算，请减少候选库数量。')
        spectra[identity] = {'shifts': shifts, 'targets': [target]}


def _position_sources(app, entry, targets):
    """Resolve the immutable receipts once for all the selected rules."""
    index = app.compiler.structural_index
    source, frozen = None, None
    original = entry.get('asset_kind') == 'frozen_fragment412'
    if original:
        frozen = app.fragment_index.validate_entry('local', entry)
    else:
        index.validate_entry('local', entry)
        _, source = index.source('local', entry['snapshot_id'])
        if any(entry['binary_tasks'][target].get('prepared_fragment') for target in targets):
            ref = entry['prepared_fragments']
            frozen = index.fragment_source('local', entry['snapshot_id'], ref['compilation_id'])
            if not frozen:
                raise ValueError('片段位置来源与任务不一致')
    receipts = {}
    with app.store.connect() as db:
        for target in targets:
            item = entry['binary_tasks'][target]
            ref = item.get('prepared_fragment')
            if original or ref:
                if ref and (ref['compilation_id'] != frozen['compilation_id'] or ref['target'] != target
                            or {k: v for k, v in item.items() if k != 'prepared_fragment'} != frozen['binary_tasks'].get(target)):
                    raise ValueError('片段位置来源与任务不一致')
                receipts[target] = ('fragment', frozen['fragment_preparation']['binding_hash'])
                continue
            reference = item.get('prepared_index') or {}
            digest, binding = reference.get('binding_hash'), reference.get('binding') or {}
            if (not digest or canonical_hash(binding) != digest or binding.get('target_revision') != target
                    or any(binding.get(k) != v for k, v in source.items())):
                raise ValueError('结构位置索引与参考来源不一致')
            saved = db.execute('SELECT item_hash FROM structural_preparations WHERE owner=? AND binding_hash=?',
                               ('local', digest)).fetchone()
            if not saved or saved[0] != canonical_hash(item):
                raise ValueError('结构位置索引不存在或任务内容不一致')
            receipts[target] = ('structure', digest)
    return receipts


def _indexed_matches(db, receipt, target, ids, records):
    kind, digest = receipt
    if kind == 'fragment':
        table, scope, args = 'fragment_occurrences', ' AND target=?', ('local', digest, target)
    else:
        table, scope, args = 'structural_occurrences', '', ('local', digest)
    for start in range(0, len(ids), 256):
        keys = ids[start:start + 256]
        placeholders = ','.join('?' for _ in keys)
        rows = db.execute(f'''SELECT sample_id,graph_hash,payload_json,payload_hash FROM {table}
            WHERE owner=? AND binding_hash=?{scope} AND sample_id IN ({placeholders})''', (*args, *keys)).fetchall()
        if len(rows) != len(keys):
            raise ValueError('阳性参考缺少已准备的结构位置。')
        for identity, graph, raw, payload_hash in rows:
            payload = json.loads(raw)
            hits = payload if kind == 'fragment' else payload['matches']
            smiles = records[identity]['canonical_smiles']
            if not hits or sha256(smiles.encode()).hexdigest() != graph or canonical_hash(payload) != payload_hash:
                raise ValueError('结构位置与参考结构身份不一致')
            yield identity, hits, kind == 'structure' and payload['truncated']


def _corpus_fragment_positions(app, case, entry, targets, plan):
    from .corpus_fragments import known_occurrences
    records, positions, active = {}, defaultdict(dict), []
    from .corpus_tasks import external, records as read_records
    for item in targets:
        target = item['target']
        scope = app.reference_target(case,target)
        task = plan['binary_tasks'][target]
        quota = plan.get('context_per_class',0)
        available = task['preflight']['rows']['context']['present']
        selected = min(quota,available) if quota else available
        item.update(eligible=selected,searchable=0,binding=app.carbon_index_binding(scope,target),
                    position_binding=entry['corpus_task'].get('annotation_revision',entry['corpus_task']['revision']))
        if selected > MAX_LOCATION_MEMBERS:
            item['unavailable']='本次入模阳性参考超过在线覆盖预算。'
            continue
        with app.store.connect() as db:
            binding=external(app.store._block(db,'local',task['block_id']))
        active.append(target)
        for record in read_records(app,binding,target='present',limit=selected):
            records[record['sample_id']]=record
    if records:
        from .corpus_custom import occurrences
        identities = {record['row_id']:identity for identity,record in records.items()}
        frozen=[]
        for target in active:
            with app.store.connect() as db:
                binding=external(app.store._block(db,'local',plan['binary_tasks'][target]['block_id']))
            if binding.get('rule_root'):
                for row,identity in identities.items():
                    hit=occurrences(binding,row)
                    if hit['matches']:
                        positions[identity][target]=hit['matches']
            else:
                frozen.append(target)
                frozen_binding=binding
        if frozen:
            for row,target,hits in known_occurrences(frozen_binding,list(identities),frozen):
                positions[identities[row]][target]=hits
    return records, positions, {}



def _structural_positions(app, case, entry, targets):
    receipts = _position_sources(app, entry, [item['target'] for item in targets])
    positions = defaultdict(dict)
    incomplete = defaultdict(list)
    records = {}
    for item in targets:
        target = item['target']
        scope = app.reference_target(case, target)
        if scope['entry'] is not entry:
            raise ValueError('参考来源在筛选时发生变化。')
        ids = app.reference_members(scope, limit=MAX_LOCATION_MEMBERS + 1)
        if len(ids) > MAX_LOCATION_MEMBERS:
            item.update(searchable=0, unavailable='该目标参考超过在线覆盖预算。')
            continue
        item.update(eligible=len(ids), searchable=0, binding=app.carbon_index_binding(scope, target),
                    position_binding=receipts[target][1])
        for record in app.context_references(scope, [identity for identity in ids if identity not in records]):
            records[record['sample_id']] = record
        with app.store.connect() as db:
            for identity, hits, truncated in _indexed_matches(db, receipts[target], target, ids, records):
                positions[identity][target] = hits
                if truncated:
                    incomplete[identity].append(target)
    return records, positions, incomplete


def _atomic_positions(app, case, targets):
    expanded = atomic_reference.expanded_positions(app,case,targets)
    if expanded is not None:
        return expanded
    index = atomic_reference.load(app, case)
    positions = defaultdict(dict)
    snapshot, source = app.reference_source(app.reference_target(atomic_reference.PARENT, 'OTHER'))
    for item in targets:
        target = item['target']
        members = index['members'][target]
        scope = app.reference_target(case, target)
        item.update(eligible=len(members), searchable=0, binding={'target': target, 'label_block_id': scope['block'],
                    'snapshot_id': snapshot, 'source': source, 'source_records_sha256': index['binding']['parent_sha256']})
        for identity in members:
            if target in index['records'].get(identity, {}).get('hits', {}):
                positions[identity][target] = index['records'][identity]['hits'][target]
    records = {record['sample_id']: record for record in
               app.reference_catalog.records('local', atomic_reference.PARENT, list(positions))}
    for identity, record in records.items():
        if record['role'] != 'context' or canonical_hash(record['canonical_smiles']) != index['records'][identity]['graph']:
            raise ValueError('母分子参考结构与环境位置索引不一致。')
    targets_set = {item['target'] for item in targets}
    coverage = {identity: {target: hits for target, hits in index['records'][identity]['hits'].items()
                           if target in targets_set} for identity in positions}
    return records, positions, coverage


def _covered_spectra(app, case, targets, kind, minimum, structural_entry=None, plan=None, job=None):
    incomplete = {}
    if kind == 'atomic':
        if app is not None and app.catalog[case].get('corpus_task'):
            from .corpus_atomic import candidate_positions
            records,positions,all_hits=candidate_positions(app,case,targets,job)
        elif app is not None and app.catalog[case].get('private_carbon'):
            from .private_atomic import candidate_positions
            records,positions,all_hits=candidate_positions(app,case,targets,job)
        else:
            records, positions, all_hits = _atomic_positions(app, case, targets)
    else:
        if (structural_entry or {}).get('fragment_variants'):
            records, positions, incomplete = _corpus_fragment_positions(app,case,structural_entry,targets,plan)
        else:
            records, positions, incomplete = _structural_positions(app, case, structural_entry, targets)
        all_hits = positions
    spectra = {}
    ratios = []
    numerator, denominator = Decimal(str(minimum if minimum is not None else 0)).as_integer_ratio()
    by_target = {row['target']: row for row in targets}
    atomic = kind == 'atomic'
    for identity, groups in positions.items():
        record = records[identity]
        if atomic and 'carbon_count' in record:
            count = record['carbon_count']
            by_position = {target:{hit['atom_ids'][0] for hit in hits} for target,hits in all_hits[identity].items()}
        elif kind in STRUCTURAL_KINDS and (structural_entry or {}).get('fragment_variants'):
            count = record['heavy_atom_count']
            by_position = {target:{i for hit in hits for i in hit['atom_ids']} for target,hits in all_hits[identity].items()}
        else:
            mol = Chem.MolFromSmiles(record['canonical_smiles'])
            if mol is None:
                raise ValueError('参考结构无法解析')
            atoms = {atom.GetIdx() for atom in mol.GetAtoms()
                     if (atom.GetAtomicNum() == 6 if atomic else atom.GetAtomicNum() > 1)}
            count = len(atoms)
            by_position = {
                target: {i for hit in hits for i in (hit['atom_ids'][:1] if atomic else hit['atom_ids'])} & atoms
                for target, hits in all_hits[identity].items()
            }
        covered = set().union(*by_position.values())
        if not count or not record['carbon_rows']:
            continue
        ratios.append((len(covered), count))
        if 100 * len(covered) * denominator < numerator * count:
            continue
        shifts = sorted(peak[1] for peak in record['carbon_rows'])
        for target in groups:
            _add_spectrum(spectra, identity, shifts, target)
            by_target[target]['searchable'] += 1
        basis = 'carbon_centers' if kind == 'atomic' else 'heavy_atoms'
        spectra[identity]['coverage'] = {'covered': len(covered), 'total_atoms': count, 'basis': basis,
                                         'targets': list(by_position), 'atom_ids': sorted(covered),
                                         'covered_by_target': {target: len(indices) for target, indices in by_position.items()}}
        if kind in STRUCTURAL_KINDS:
            spectra[identity]['coverage']['heavy_atoms'] = count
        if identity in incomplete:
            spectra[identity]['coverage']['incomplete_targets'] = incomplete[identity]
    diagnostics = {'evaluable': len(ratios), 'highest': None, 'alternative': None}
    if incomplete:
        diagnostics['incomplete_references'] = len(incomplete)
    if ratios:
        best_covered, best_total = max(ratios, key=lambda pair: pair[0] / pair[1])
        diagnostics['highest'] = {'covered': best_covered, 'total_atoms': best_total}
        if not spectra:
            # Round down so applying the displayed decimal cannot exclude
            # the reference from which the alternative was calculated.
            tenths = 1000 * best_covered // best_total
            diagnostics['alternative'] = {'minimum': tenths / 10,
                'passing': sum(1000 * covered >= tenths * total for covered, total in ratios)}
    return spectra, len(positions), diagnostics


def coverage_occurrence(app, case, detail, targets):
    """Resolve coverage drawings from the same verified position sources as ranking."""
    kind, _ = policy(app, case)
    limit = len(app.catalog[case]['classes']) if kind == 'atomic' else MAX_TOP
    if kind not in ('atomic', *STRUCTURAL_KINDS) or not 1 <= len(targets) <= limit or len(set(targets)) != len(targets):
        raise ValueError('参考覆盖图的目标范围无效。')
    identity = detail['sample_id']
    if kind == 'atomic':
        if app.catalog[case].get('corpus_task') or app.catalog[case].get('private_carbon'):
            from . import corpus_atomic, private_atomic
            references=(private_atomic if app.catalog[case].get('private_carbon') else corpus_atomic).references
            available = {}
            for target in targets:
                scope=app.reference_target(case,target)
                rows=references(app,scope,identity=identity,limit=1)
                if rows:
                    available[target]=rows[0]['hits']
        else:
            available = atomic_reference.expanded_hits(app,case,identity)
        if available is None:
            available = atomic_reference.load(app, case)['records'][identity]['hits']
        if not set(targets) <= set(available):
            raise ValueError('参考覆盖图含未验证的原子环境。')
        return {'atom_ids': sorted({hit['atom_ids'][0] for target in targets for hit in available[target]}), 'bond_ids': []}
    else:
        entry = app.catalog[case]
        if detail['snapshot_id'] != entry['snapshot_id'] or not set(targets) <= set(entry['classes']):
            raise ValueError('参考覆盖图的目标范围无效。')
        for target in targets:
            scope = app.reference_target(case, target)
            if scope['entry'] is not entry:
                raise ValueError('参考来源在筛选时发生变化。')
            if not app.reference_members(scope, sample_id=identity):
                raise PermissionError('参考覆盖图只显示已索引的结构阳性位置。')
        if entry.get('fragment_variants'):
            groups = [app.target_evidence(entry,target,detail)['matches'] for target in targets]
        else:
            receipts = _position_sources(app, entry, targets)
            with app.store.connect() as db:
                groups = [hits for target in targets for _, hits, _ in
                          _indexed_matches(db, receipts[target], target, [identity], {identity: detail})]
    return {key: sorted({i for hits in groups for hit in hits for i in hit[key]})
            for key in ('atom_ids', 'bond_ids')}


def rank(app, job_id, row_id, tolerance, method, top=None, minimum=None, coverage_filter=None, recqc20_options=None):
    if not re.fullmatch('[a-f0-9]{32}', job_id) or not 1 <= len(row_id) <= 256:
        raise ValueError('碳谱筛选的运行或样品标识无效。')
    if not 0.01 <= tolerance <= 10 or method not in ('coverage', 'recqc', 'recqc20'):
        raise ValueError('碳谱排序方法或配对容差无效。')
    if method == 'recqc' and tolerance <= recqc_carbon.GREEN_PPM:
        raise ValueError('ReCQC 碳谱截止容差须大于 0.5 ppm，且不超过 10 ppm。')
    with app.lock:
        job = dict(app.jobs[job_id])
    if job.get('owner', 'local') != 'local' or job.get('id') != job_id:
        raise PermissionError('无权读取该运行')
    if job.get('status') != 'succeeded' or job.get('mode') != 'query' or job.get('input_kind') == 'precomputed':
        raise ValueError('碳谱筛选需要已完成的原谱运行。')
    case = job['case']
    kind, default_top = policy(app, case)
    if (method == 'recqc20' and kind != 'category') or (method != 'recqc20' and recqc20_options is not None):
        raise ValueError('ReCQC 2.0 归属谱目前从类别候选库检索。')
    if top is not None and (kind in STRUCTURAL_KINDS or not 1 <= top <= MAX_TOP):
        raise ValueError('候选库数量须为 1 到 20 的整数。')
    if minimum is not None and (kind == 'category' or not math.isfinite(minimum) or not 0 <= minimum <= 100):
        raise ValueError('最低覆盖须为 0% 到 100%。')
    if coverage_filter is not None and (coverage_filter != 'off' or minimum is not None or kind == 'category'):
        raise ValueError('覆盖筛选设置无效。')
    if not app.reference_rank_slots.acquire(blocking=False):
        raise ValueError('正在筛选其他参考，请稍后重试。')
    try:
        result = app.result(job_id)
        structural_entry = None
        if kind in STRUCTURAL_KINDS:
            structural_entry = app.catalog[case]
            spec = result['specification']
            if (structural_entry or {}).get('fragment_variants'):
                from .corpus_fragments import items
                current = items(structural_entry,spec['variant'])
                source_block = current[result['classes'][0]]['block_id']
            else:
                current = structural_entry['binary_tasks']
                source_block = structural_entry['source_block_id']
            if (spec['snapshot_id'] != structural_entry['snapshot_id'] or spec['source_block_id'] != source_block
                    or any(spec['binary_tasks'].get(target) != current.get(target) for target in result['classes'])):
                raise ValueError('当前结构参考库与本次运行绑定的来源不一致。')
        row = next((item for item in result['predictions'] if item['sample_id'] == row_id), None)
        if row is None:
            raise ValueError('所选样品不在本次运行中。')
        mapping = next((item for item in (result.get('query_row_mapping') or []) if item['row_id'] == row_id), None)
        sample_id = mapping['sample_id'] if mapping else row_id
        path = (app.jobs_root / job_id / 'query.json').resolve()
        if not path.is_relative_to(app.jobs_root.resolve()):
            raise ValueError('原运行的碳谱文件超出读取范围。')
        try:
            with path.open('rb') as stream:
                data = stream.read(8 * 1024 * 1024 + 1)
            if len(data) > 8 * 1024 * 1024:
                raise ValueError('原运行的碳谱文件超出读取范围。')
            raw = next(item for item in json.loads(data) if item['sample_id'] == sample_id)
        except (OSError, StopIteration, UnicodeError, json.JSONDecodeError) as error:
            raise ValueError('原运行的碳谱文件缺失或损坏。') from error
        record, = validate_nmr_records([{key: raw[key] for key in ('sample_id', 'carbon_rows', 'proton_rows')}])
        query = [peak[1] for peak in record['carbon_rows']]
        count = top if top is not None else default_top
        atomic_input = None
        if kind == 'atomic':
            targets, mappings = atomic_targets(result, sample_id, count)
            excluded, other = [], False
            atomic_input = {'predicted_peaks': len(mappings), 'observed_peaks': len(query),
                            'carbon_type': mapping['carbon_type']}
        else:
            targets, excluded, other = select_targets(result, row, kind, count)
        default = coverage_default(kind, len(result['classes']), atomic_input['predicted_peaks'] if atomic_input else 0)
        if minimum is None and default and coverage_filter is None:
            minimum = default['minimum']
        before_coverage = None
        diagnostics = None
        common = {'case': case, 'job_id': job_id, 'sample_id': sample_id, 'row_id': row_id, 'query_shifts_ppm': query}
        if method == 'recqc20':
            ranked = app.assigned_references.rank(app, case, record, targets, tolerance, recqc20_options)
            selection = {'kind': kind, 'top': count, 'other_limited': other, 'targets': targets,
                         'excluded': excluded, 'min_coverage': None, 'before_coverage': None}
            return {**ranked, **common, 'selection': selection}
        if kind == 'category' and targets and app.reference_target(case,targets[0]['target'])['entry'].get('corpus_task'):
            ranked = rank_corpus_categories(app,case,targets,query,tolerance,method)
            return {**ranked,**common,'selection':{'kind':kind,'top':count,'other_limited':other,
                    'targets':targets,'excluded':excluded,'min_coverage':None,'before_coverage':None}}
        if not targets:
            spectra = {}
        elif default is None:
            spectra = _category_spectra(app, case, targets)
        else:
            spectra, before_coverage, diagnostics = _covered_spectra(app, case, targets, kind, minimum, structural_entry,result.get('specification'),job)
        selection = {'kind': kind, 'top': count, 'other_limited': other, 'targets': targets, 'excluded': excluded,
                     'min_coverage': minimum, 'min_heavy_atom_coverage': minimum if kind in STRUCTURAL_KINDS else None,
                     'before_coverage': before_coverage, 'coverage_default': default,
                     'coverage_diagnostics': diagnostics, 'atomic_input': atomic_input,
                     **({'reference_scope':'selected_context'} if structural_entry and structural_entry.get('fragment_variants') else {})}
        ids, offsets, shifts = list(spectra), [0], []
        for entry in spectra.values():
            shifts.extend(entry['shifts'])
            offsets.append(len(shifts))
        digest = canonical_hash({'selection': selection, 'ids': ids})
        index = (ids, offsets, np.asarray(shifts, dtype=np.float64), len(ids), digest)
        ranked = (recqc_carbon if method == 'recqc' else carbon_index).rank_index(index, query, tolerance)
        for item in ranked['records']:
            evidence = spectra[item['sample_id']]
            item.update(target=evidence['targets'][0], matched_targets=evidence['targets'])
            if 'coverage' in evidence:
                item['structure_coverage'] = evidence['coverage']
        return {**ranked, **common, 'selection': selection}
    finally:
        app.reference_rank_slots.release()
