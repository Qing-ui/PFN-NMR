"""Versioned assigned spectra for the ReCQC 2.0 candidate search."""

from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path

from rdkit import Chem, rdBase

from . import recqc20, recqc20_scoring, recqc20_sdf
from .carbon_index import RESULT_LIMIT
from .chemistry import draw
from .features import canonical_hash
from .store import file_hash


METHOD = 'recqc20_assigned_v1'
PARSER = canonical_hash({'source': file_hash(Path(recqc20_sdf.__file__)), 'rdkit': rdBase.rdkitVersion})
SCORER = canonical_hash([file_hash(Path(module.__file__)) for module in (recqc20, recqc20_scoring)])
MAX_REFERENCES = 512
MAX_CARBONS = 512
MAX_POINTS = 1024
MAX_SOURCE_BYTES = 8 * 1024 * 1024
SCORE_CONTROLS = {'green': .5, 'hsqc_c': 1.0, 'hsqc_h': .2, 'carbon_weight': .7,
                  'query_by_row': False}
DEFAULTS = {'mode': 'carbon', 'c_min': 5, 'c_max': 30, 'fw_min': 100, 'fw_max': 500,
            'typed': True, 'merge': False, 'hsqc_mode': 2, 'hsqc_merge': False, **SCORE_CONTROLS}


def validate_score_controls(config):
    for key, low, high in (('green', 0, 10), ('hsqc_c', .01, 10), ('hsqc_h', .01, 10),
                           ('carbon_weight', 0, 1)):
        value = config[key]
        if type(value) not in (int, float) or not low <= value <= high:
            raise ValueError('ReCQC 2.0 评分容差或权重无效。')
    if type(config['query_by_row']) is not bool:
        raise ValueError('ReCQC 2.0 重叠峰设置无效。')


def scoring_controls(config):
    validate_score_controls(config)
    carbon_weight = config['carbon_weight']
    return {'hsqc_tolerances': (config['hsqc_c'], config['hsqc_h']),
            'joint_weights': (carbon_weight, round(1 - carbon_weight, 8)),
            'query_by_row': config['query_by_row']}


def options(raw):
    if raw is None:
        return DEFAULTS.copy()
    if len(raw) > 2048:
        raise ValueError('ReCQC 2.0 参数格式无效。')
    value = json.loads(raw)
    if not isinstance(value, dict) or not set(value) <= set(DEFAULTS):
        raise ValueError('ReCQC 2.0 参数格式无效。')
    result = {**DEFAULTS, **value}
    if (result['mode'] not in ('carbon', 'hsqc', 'joint')
            or any(type(result[k]) is not bool for k in ('typed', 'merge', 'hsqc_merge'))
            or type(result['hsqc_mode']) is not int or not 1 <= result['hsqc_mode'] <= 3
            or any(type(result[k]) is not int or not 0 <= result[k] <= MAX_CARBONS for k in ('c_min', 'c_max'))
            or result['c_min'] > result['c_max']
            or any(type(result[k]) not in (int, float) or not 0 <= result[k] <= 10000
                   for k in ('fw_min', 'fw_max')) or result['fw_min'] > result['fw_max']):
        raise ValueError('ReCQC 2.0 参数格式无效。')
    validate_score_controls(result)
    return result


def query_peaks(record):
    carbons = [(shift, kind) for _, shift, kind in record['carbon_rows']]
    by_id = {identity: (shift, kind) for identity, shift, kind in record['carbon_rows']}
    hsqc = [(by_id[parent][1], (by_id[parent][0], shift)) for shift, parent in record['proton_rows']]
    return carbons, hsqc


def _depiction(molecule, spectrum):
    for atom in molecule.GetAtoms():
        atom.SetIntProp('_pfn_source_index', atom.GetIdx())
    structure = Chem.RemoveHs(molecule)
    carbon_ids = {str(atom.index) for atom in spectrum.carbons}
    mapping = {str(a.GetIntProp('_pfn_source_index')): a.GetIdx() for a in structure.GetAtoms()
               if a.GetAtomicNum() == 6}
    if mapping.keys() != carbon_ids:
        raise ValueError('ReCQC 2.0 碳原子与绘图结构映射不一致。')
    return {'mol_block': Chem.MolToMolBlock(structure), 'source_to_draw_atom': mapping}


class AssignedReferences:
    def __init__(self, store):
        self.store = store
        with store.connect() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS recqc20_assignments (
                owner TEXT NOT NULL, source_sha TEXT NOT NULL, parser TEXT NOT NULL,
                sample_id TEXT NOT NULL, projection_sha TEXT NOT NULL, projection_json TEXT NOT NULL,
                PRIMARY KEY(owner,source_sha,parser,sample_id))''')

    def prepare_mnova(self, app, path):
        """Prepare only explicitly selected 584 Context records in a bounded SDF."""
        with Path(path).open('rb') as stream:
            payload = stream.read(MAX_SOURCE_BYTES + 1)
        if len(payload) > MAX_SOURCE_BYTES:
            raise ValueError('ReCQC 2.0 归属文件超过本机准备预算。')
        sdf_sha = sha256(payload).hexdigest()
        prepared = []
        for row, molecule in recqc20_sdf.mnova_records(payload, maximum=MAX_REFERENCES):
            if molecule.GetProp('DTC_TASK_584_SELECTED') != '1':
                continue
            sample = molecule.GetProp('identifier')
            target = molecule.GetProp('DTC_TASK_584_LABEL')
            scope = app.reference_target('skeleton584', target)
            binding = app.carbon_index_binding(scope, target)
            if not app.reference_members(scope, sample_id=sample):
                continue
            raw, = app.context_references(scope, [sample])
            spectrum = recqc20_sdf.bound_mnova_spectrum(molecule, raw)
            if not 1 <= len(spectrum.carbons) <= MAX_CARBONS:
                raise ValueError('ReCQC 2.0 归属参考碳数超过本机预算。')
            source = {'source_sha256': binding['source_records_sha256'], 'sdf_sha256': sdf_sha,
                      'source_record': row, 'parser': PARSER,
                      'graph_sha256': canonical_hash(raw['canonical_isomeric_smiles'])}
            projection = {'source': source, 'spectrum': asdict(spectrum), 'drawing': _depiction(molecule, spectrum),
                          'observed_shifts': sorted(shift for _, shift, _ in raw['carbon_rows'])}
            prepared.append((source['source_sha256'], sample, canonical_hash(projection), projection))
        if not prepared:
            raise ValueError('文件中没有可核验的 584 Context 归属谱。')
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            for source_sha, sample, digest, projection in prepared:
                key = ('local', source_sha, PARSER, sample)
                old = db.execute('''SELECT projection_sha FROM recqc20_assignments
                    WHERE owner=? AND source_sha=? AND parser=? AND sample_id=?''', key).fetchone()
                if old and old[0] != digest:
                    raise ValueError('同一参考已有不同的冻结归属，请保留原版并检查来源。')
                if not old:
                    db.execute('INSERT INTO recqc20_assignments VALUES (?,?,?,?,?,?)',
                               (*key, digest, json.dumps(projection, ensure_ascii=False, allow_nan=False)))
        return {'source_file': Path(path).name, 'sdf_sha256': sdf_sha, 'verified': len(prepared),
                'sample_ids': [item[1] for item in prepared]}

    @staticmethod
    def _checked(payload, digest, sample_id, source_sha):
        value = json.loads(payload)
        if (canonical_hash(value) != digest or value['source']['source_sha256'] != source_sha
                or value['source']['parser'] != PARSER or value['spectrum']['identity'] != sample_id):
            raise ValueError('ReCQC 2.0 归属记录校验失败。')
        return value

    def _pool(self, app, case, targets):
        if not targets:
            return {}
        names = [item['target'] for item in targets]
        scope = app.reference_target(case, names[0])
        binding = app.carbon_index_binding(scope, names[0])
        source_sha = binding['source_records_sha256']
        placeholders = ','.join('?' for _ in names)
        with self.store.connect() as db:
            meta = db.execute(f'''SELECT v.class_id, v.code, COALESCE(s.row_count,0)
                FROM vocabulary v LEFT JOIN target_support s
                ON s.block_id=v.block_id AND s.label_code=v.code AND s.role='context'
                WHERE v.block_id=? AND v.class_id IN ({placeholders})''', (scope['block'], *names)).fetchall()
            if len(meta) != len(names):
                raise ValueError('ReCQC 2.0 候选库与冻结标签块不一致。')
            by_code = {code: (name, count) for name, code, count in meta}
            # Begin with the assignment index, then use the member key.
            # Unassigned molecules' spectra and structures are never read.
            rows = db.execute(f'''SELECT a.sample_id, a.projection_sha, a.projection_json, m.label_code
                FROM recqc20_assignments a CROSS JOIN members m
                ON m.block_id=? AND m.sample_id=a.sample_id
                WHERE a.owner='local' AND a.source_sha=? AND a.parser=?
                    AND m.label_code IN ({placeholders}) AND m.role='context'
                ORDER BY m.row_number LIMIT ?''', (scope['block'], source_sha, PARSER, *by_code, MAX_REFERENCES + 1)).fetchall()
        if len(rows) > MAX_REFERENCES:
            raise ValueError('ReCQC 2.0 归属谱超过本次预算，请缩小候选范围。')
        if app.carbon_index_binding(app.reference_target(case, names[0]), names[0]) != binding:
            raise ValueError('参考来源在筛选时发生变化。')
        found = {}
        by_target = {name: (code, count) for name, code, count in meta}
        for item in targets:
            target = item['target']
            item.update(binding={**binding, 'target': target}, eligible=by_target[target][1], assigned=0, searchable=0)
        target_items = {item['target']: item for item in targets}
        for identity, digest, payload, code in rows:
            target = by_code[code][0]
            target_items[target]['assigned'] += 1
            found[identity] = {'projection': self._checked(payload, digest, identity, source_sha),
                               'digest': digest, 'targets': [target]}
        return found

    def _rank_corpus(self, app, case, targets, c, h, settings, mode):
        from itertools import islice

        from .corpus_recqc20 import load_rows, receipt
        from .corpus_tasks import reference_count

        catalog = app.corpus.catalog()
        index_revision = receipt(catalog)['revision']
        ranked = []
        total = assigned = context = 0
        for item in targets:
            target = item['target']
            scope = app.reference_target(case,target)
            source = app.carbon_index_binding(scope,target)
            binding = app.corpus_reference_binding(scope)
            eligible = reference_count(binding,scope['label'])
            item.update(binding=source,eligible=eligible,assigned=0,searchable=0)
            context += eligible
            rows = load_rows(catalog,binding,scope['label'])
            while page := list(islice(rows,256)):
                references = [ref for _,ref,_ in page]
                scored = recqc20_scoring.rank_assigned(c,h,references,settings,mode=mode)
                item['assigned'] += len(page)
                item['searchable'] += len(scored)
                assigned += len(page)
                total += len(scored)
                by_id = {ref.identity:(ref,digest) for _,ref,digest in page}
                for result in scored[:RESULT_LIMIT]:
                    reference,digest = by_id[result['sample_id']]
                    result.update(target=target,matched_targets=[target],projection_sha256=digest,
                                  assignment_source={'source_sha256':source['source_records_sha256'],'parser':PARSER,
                                                     'catalog_revision':catalog.revision,'index_revision':index_revision},
                                  shifts_ppm=sorted(atom.shift for atom in reference.carbons),formula_weight=reference.formula_weight)
                ranked.extend(scored[:RESULT_LIMIT])
                ranked.sort(key=lambda r:(r['score'],r['carbon_count']),reverse=True)
                del ranked[RESULT_LIMIT:]
        return ranked,context,assigned,total

    def rank(self, app, case, record, targets, tolerance, raw_options):
        config = options(raw_options)
        mode = config['mode']
        if mode != 'hsqc' and not config['green'] < tolerance <= 10:
            raise ValueError('二级碳谱容差须大于一级容差，且不超过 10 ppm。')
        c, h = query_peaks(record)
        if len(c) > MAX_CARBONS or mode != 'carbon' and len(h) > MAX_POINTS:
            raise ValueError('ReCQC 2.0 样品峰数超过本机预算。')
        if mode != 'hsqc' and config['typed'] and any(kind not in (0, 1, 2, 3) for _, kind in c):
            raise ValueError('样品含未知碳型，请选择无分型碳谱匹配。')
        if mode != 'carbon' and not h:
            raise ValueError('本次样品没有保存的碳氢关联，请选择碳谱评分。')
        if mode != 'carbon' and config['hsqc_mode'] != 1 and any(kind not in (1, 2, 3) for kind, _ in h):
            raise ValueError('碳氢关联含未知碳型，请选择 HSQC 无分型匹配。')
        settings = recqc20_scoring.ScoreSettings(
            carbon_count_range=(config['c_min'], config['c_max']), formula_weight_range=(config['fw_min'], config['fw_max']),
            typed_carbon=config['typed'], merge_carbon=config['merge'],
            carbon_thresholds=(config['green'], tolerance) if mode != 'hsqc' else (.5, 2.0),
            hsqc_mode=config['hsqc_mode'], merge_hsqc=config['hsqc_merge'], **scoring_controls(config))
        corpus = targets and app.reference_target(case,targets[0]['target'])['entry'].get('corpus_task')
        if corpus:
            ranked,total_context,assigned,total = self._rank_corpus(app,case,targets,c,h,settings,mode)
        else:
            found = self._pool(app, case, targets)
            references = []
            for entry in found.values():
                value = entry['projection']['spectrum']
                atoms = tuple(recqc20_scoring.CarbonAssignment(a['index'], a['shift'], tuple(a['hydrogen_shifts']),
                                                               tuple(a['carbon_neighbors'])) for a in value['carbons'])
                references.append(recqc20_scoring.AssignedSpectrum(value['identity'], value['formula_weight'], atoms))
            if mode != 'carbon' and sum(len(h) * len(ref.carbons) ** 2 for ref in references) > 50_000_000:
                raise ValueError('ReCQC 2.0 归属谱超过本次预算，请缩小候选范围。')
            ranked = recqc20_scoring.rank_assigned(c, h, references, settings, mode=mode)
            by_target = {row['target']: row for row in targets}
            for result in ranked:
                item = found[result['sample_id']]
                for target in item['targets']:
                    by_target[target]['searchable'] += 1
            for result in ranked[:RESULT_LIMIT]:
                item = found[result['sample_id']]
                projection = item['projection']
                result.update(target=item['targets'][0], matched_targets=item['targets'], projection_sha256=item['digest'],
                              assignment_source=projection['source'], shifts_ppm=projection['observed_shifts'],
                              formula_weight=projection['spectrum']['formula_weight'])
            total_context = sum(row['eligible'] for row in targets)
            assigned,total=len(found),len(ranked)
        return {'method': METHOD, 'tolerance': tolerance, 'records': ranked[:RESULT_LIMIT], 'total': total,
                'query_peaks': len(c), 'records_with_carbon': total, 'eligible_context_rows': total_context,
                'assignment_counts': {'context': total_context, 'assigned': assigned, 'scored': total},
                'recqc20': {'mode': mode, 'options': config, 'settings': asdict(settings), 'source_commit': recqc20.SOURCE_COMMIT,
                            'implementation_sha256': SCORER, 'query_proton_rows': record['proton_rows']}}

    def corpus_row(self,app,scope,identity,digest):
        from .corpus_recqc20 import load_rows
        from .coconut_store import readonly

        catalog=app.corpus.catalog()
        binding=app.corpus_reference_binding(scope)
        for row_id,_,projection in load_rows(catalog,binding,scope['label'],identities=[identity]):
            if projection==digest:
                return row_id
        legacy=catalog.root/'prepared/recqc20_v1'
        if (legacy/'manifest.json').is_file() and app.reference_members(scope,sample_id=identity):
            old=json.loads((legacy/'manifest.json').read_text('utf-8'))
            record,=app.context_references(scope,[identity])
            row_id=record['row_id']
            if digest==canonical_hash([old['revision'],row_id,identity]):
                with readonly(legacy/'index.sqlite') as db:
                    if db.execute('SELECT 1 FROM projections WHERE row_id=? AND payload IS NOT NULL',(row_id,)).fetchone():
                        return row_id
        raise ValueError('ReCQC 2.0 归属谱来源与目标不一致。')

    def image(self, app, case, target, identity, digest, atom):
        scope = app.reference_target(case, target)
        if scope['entry'].get('corpus_task'):
            from .chemistry import display_graph
            catalog=app.corpus.catalog()
            row_id=self.corpus_row(app,scope,identity,digest)
            molecule=catalog.molecule(row_id)
            if atom is not None and (not 0<=atom<molecule.GetNumAtoms() or molecule.GetAtomWithIdx(atom).GetAtomicNum()!=6):
                raise ValueError('所选原子不在该参考的碳归属中。')
            molecule,highlight=display_graph(molecule,None if atom is None else {'atom_ids':[atom]})
            return draw(molecule,highlight,width=760,height=520)
        if not app.reference_members(scope, sample_id=identity):
            raise PermissionError('该记录不属于当前目标的授权Context参考池')
        binding = app.carbon_index_binding(scope, target)
        source_sha = binding['source_records_sha256']
        with self.store.connect() as db:
            row = db.execute('''SELECT projection_sha, projection_json FROM recqc20_assignments
                WHERE owner='local' AND source_sha=? AND parser=? AND sample_id=?''', (source_sha, PARSER, identity)).fetchone()
        if row is None or row[0] != digest:
            raise ValueError('ReCQC 2.0 归属图来源已变更。')
        projection = self._checked(row[1], digest, identity, source_sha)
        value = projection['drawing']
        molecule = Chem.MolFromMolBlock(value['mol_block'], removeHs=False)
        if molecule is None or canonical_hash(Chem.MolToSmiles(molecule, isomericSmiles=True)) != projection['source']['graph_sha256']:
            raise ValueError('ReCQC 2.0 归属图无法解析。')
        if atom is not None and str(atom) not in value['source_to_draw_atom']:
            raise ValueError('所选原子不在该参考的碳归属中。')
        occurrence = None if atom is None else {'atom_ids': [value['source_to_draw_atom'][str(atom)]]}
        return draw(molecule, occurrence, width=760, height=520)
