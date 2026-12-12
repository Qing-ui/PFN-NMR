"""Saved, continuously scheduled classification stages and full-spectrum ReCQC."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
from dataclasses import asdict
from threading import Event
from time import monotonic
import json
import re
from uuid import uuid4
import zlib

from . import corpus_recqc20, corpus_tasks, corpus_taxonomy as tax
from .coconut_prepared import PreparedAnnotations
from .coconut_store import VARIANT_BITS, readonly
from .context_policy import validate_limit
from .features import canonical_hash
from .nmr_input import validate_nmr_records
from .recqc20_index import SCORE_CONTROLS, query_peaks, scoring_controls
from .recqc20_scoring import AssignedSpectrum, CarbonAssignment, ScoreSettings, rank_assigned

DEPTHS = {'broad': 1, 'fine': 2, 'family': 3, 'scaffold': 4}
EXPORT_LIMIT = 20
MATCH_FIELDS = {'enabled', 'keep_unlabelled', 'green', 'yellow', 'c_min', 'c_max', 'fw_min', 'fw_max'}
MATCH_DEFAULTS = {k: v for k, v in SCORE_CONTROLS.items() if k != 'green'} | {
    'merge_carbon': False, 'mode': 'auto', 'typed': None, 'hsqc_mode': 0, 'merge_hsqc': False}


def validate_stages(stages):
    if not isinstance(stages, list) or not 1 <= len(stages) <= len(DEPTHS):
        raise ValueError('请选择至少一级判别')
    clean = []
    for stage in stages:
        if not isinstance(stage, dict) or set(stage) != {'kind', 'scope', 'targets', 'top', 'variant', 'model_id', 'context_per_class'}:
            raise ValueError('逐级任务设置无效')
        kind = stage['kind']
        if kind not in DEPTHS or stage['variant'] not in VARIANT_BITS:
            raise ValueError('逐级任务类型或模态无效')
        if any(not isinstance(stage[key], str) or len(stage[key]) > 120 for key in ('scope', 'model_id')):
            raise ValueError('逐级任务范围或模型无效')
        targets = stage['targets']
        if (not isinstance(targets, list) or len(targets) > 584
                or any(not isinstance(target, str) or len(target) > 120 for target in targets)
                or len(set(targets)) != len(targets)):
            raise ValueError('请选择有效的目标标签')
        if type(stage['top']) is not int or not 1 <= stage['top'] <= 10:
            raise ValueError('每级保留数须为 1 至 10')
        validate_limit(stage['context_per_class'])
        clean.append(deepcopy(stage))
    order = [DEPTHS[stage['kind']] for stage in clean]
    if order != sorted(set(order)):
        raise ValueError('每级最多使用一次，按从大类到骨架排列')
    return clean


def scopes_for(stage, previous):
    if stage['scope']=='*':
        return ['']
    if stage['scope']:
        return [stage['scope']]
    return list(dict.fromkeys(scope['node'] for scope in previous)) or ['']


def retained_scopes(kind, branches):
    scopes = []
    for branch in branches:
        if branch['status']=='fallback':
            scopes.append({'node':branch['parent']})
        elif kind=='scaffold' and branch['retained']:
            scopes.append({'node':branch['parent'],'scaffolds':branch['retained']})
        else:
            scopes.extend({'node':node} for node in branch['retained'])
    return scopes


def choices(catalog, stage, parents):
    """List eligible labels using published support and taxonomy signatures."""
    kind, variant = stage['kind'], stage['variant']
    meta = tax.manifest(tax.directory(catalog), catalog.revision)
    nodes = meta['nodes']
    if not isinstance(parents, list) or not parents or any(parent and parent not in nodes for parent in parents):
        raise ValueError('请选择数据库分类范围')
    if kind == 'scaffold':
        return {parent: _scaffold_choices(catalog, parent, variant) for parent in parents}
    depth = DEPTHS[kind]
    bit = VARIANT_BITS[variant]
    with readonly(tax.directory(catalog)/'index.sqlite') as db:
        support = dict(db.execute("SELECT signature,SUM(rows) FROM buckets WHERE role='train' AND (mask & ?)=? "
                                  "GROUP BY signature", (bit, bit)))
    by_parent = {}
    for parent in parents:
        allowed = set(nodes[parent]['signatures']) if parent else None
        result = []
        for node in nodes.values():
            if node['depth'] != depth:
                continue
            members = node['signatures']
            if allowed is not None and not set(members).issubset(allowed):
                continue
            count = sum(support.get(signature, 0) for signature in members)
            if count:
                result.append({**{key: node[key] for key in ('id', 'zh', 'en', 'curated')}, 'count': count})
        by_parent[parent] = sorted(result, key=lambda item: (-item['count'], item['id']))
    return by_parent


def _scaffold_choices(catalog, parent, variant):
    if parent:
        counts = {row['class_id']: row['rows'] for row in corpus_tasks.scaffold_scope_support(catalog,parent,variant)
                  if row['role']=='train'}
    else:
        with readonly(corpus_tasks.directory(catalog)/'index.sqlite') as db:
            counts = dict(db.execute("SELECT class_id,rows FROM support WHERE space='skeleton584' "
                                     "AND scope='' AND role='train' AND variant=? AND class_id<>'OTHER'", (variant,)))
    return [{'id': label, 'zh': label, 'en': label, 'count': count}
            for label, count in sorted(counts.items(), key=lambda item: (-item[1], item[0])) if count]


def candidate_ids(catalog, scopes, keep_unlabelled):
    """Take unions of paths and intersections with exact precomputed scaffold keys."""
    if any(not scope['node'] and not scope.get('scaffolds') for scope in scopes) or not scopes:
        return None
    annotation = PreparedAnnotations(catalog, 'skeleton583_generated')
    visible = set()
    with readonly(catalog.root/'catalog.sqlite') as db, closing(annotation.connect()) as cores:
        named = None
        for scope in scopes:
            node, labels = scope['node'], scope.get('scaffolds', [])
            if node:
                predicates, parameters = tax.browse_path(catalog,node)
                members = {row[0] for row in db.execute(
                    'SELECT c.row_id FROM compounds c WHERE '+' AND '.join(predicates),parameters)}
            else:
                members = None
            if labels:
                slots = ','.join('?' for _ in labels)
                chosen = {row[0] for row in cores.execute(
                    f'SELECT m.row_id FROM members m JOIN vocabulary v USING(code) WHERE v.label_id IN ({slots})', labels)}
                if keep_unlabelled and members is not None:
                    if named is None:
                        named = {row[0] for row in cores.execute('SELECT DISTINCT row_id FROM members')}
                    chosen.update(members - named)
                members = chosen if members is None else members & chosen
            visible.update(members or ())
    return visible


def match(catalog, record, scopes, settings, keep_unlabelled, stop, progress, *, mode='auto'):
    """Pass the same complete query to every batch of the existing ReCQC 2.0 scorer."""
    started = monotonic()
    carbon, hsqc = query_peaks(record)
    if mode == 'auto':
        mode = 'joint' if hsqc else 'carbon'
    root = corpus_recqc20.directory(catalog)
    manifest = corpus_recqc20.receipt(catalog)
    pool = candidate_ids(catalog, scopes, keep_unlabelled)
    ranked = []
    screened = within_weight = scored = 0
    db_path = catalog.root/'catalog.sqlite'
    with readonly(db_path) as db:
        db.execute('ATTACH DATABASE ? AS recqc', ((root/'index.sqlite').as_uri()+'?mode=ro',))
        lower, upper = settings.carbon_count_range
        if mode != 'hsqc' and not settings.merge_carbon:
            upper = min(upper, len(carbon))
        sql = ('SELECT p.row_id,c.source_id,p.payload FROM recqc.projections p '
               'CROSS JOIN compounds c ON c.row_id=p.row_id WHERE p.payload IS NOT NULL '
               'AND c.carbon_count BETWEEN ? AND ?')
        limits = [lower,upper]
        if pool is None:
            cursor = db.execute(sql+' ORDER BY p.row_id', limits)
            pages = iter(lambda: cursor.fetchmany(512), [])
        else:
            ids = sorted(pool)
            pages = (db.execute(sql+' AND p.row_id IN ('+','.join('?' for _ in ids[offset:offset+512])+') '
                                'ORDER BY p.row_id', (*limits, *ids[offset:offset+512])).fetchall()
                     for offset in range(0,len(ids),512))
        for rows in pages:
            if stop.is_set():raise InterruptedError()
            references, source_rows = [], {}
            screened += len(rows)
            for row in rows:
                weight, atoms = json.loads(zlib.decompress(row['payload']))
                if settings.formula_weight_range[0] <= weight <= settings.formula_weight_range[1]:
                    identifier = row['source_id']
                    source_rows[identifier] = row['row_id']
                    references.append(AssignedSpectrum(identifier,weight,tuple(
                        CarbonAssignment(i,s,tuple(h),tuple(n)) for i,s,h,n in atoms)))
            within_weight += len(references)
            batch = rank_assigned(carbon,hsqc,references,settings,mode=mode)
            scored += len(batch)
            ranked.extend({**row,'row_id':source_rows[row['sample_id']]} for row in batch[:EXPORT_LIMIT])
            ranked.sort(key=lambda row: (-row['score'],-row['carbon_count'],row['row_id']))
            del ranked[EXPORT_LIMIT:]
            progress(screened, scored)
        for rank, row in enumerate(ranked,1):
            meta = db.execute('SELECT name,formula,smiles FROM compounds WHERE row_id=?',(row['row_id'],)).fetchone()
            row.update(rank=rank, name=meta['name'], formula=meta['formula'], smiles=meta['smiles'])
    return {'mode':mode, 'index_records':manifest['prepared'], 'index_revision':manifest['revision'],
            'scope_records':manifest['catalog_records'] if pool is None else len(pool),
            'screened':screened, 'formula_eligible':within_weight, 'scored':scored,
            'elapsed_seconds':monotonic()-started, 'scopes':scopes, 'candidates':ranked,
            'settings':{**asdict(settings), 'effective_carbon_count_range':[lower,upper],
                        'keep_unlabelled':keep_unlabelled}}


class Hierarchy:
    def __init__(self, app):
        self.app = app
        self.root = app.root/'storage/hierarchy'
        self.root.mkdir(parents=True, exist_ok=True)
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='pfn-hierarchy')
        self.active = {}

    def _file(self, identifier):
        if not isinstance(identifier,str) or not re.fullmatch('[a-f0-9]{32}',identifier):
            raise ValueError('逐级任务编号无效')
        return self.root/f'{identifier}.json'

    def _write(self, flow):
        from .service import atomic_json
        atomic_json(self._file(flow['id']),flow)

    def get(self, identifier):
        with self.app.lock:
            path = self._file(identifier)
            if not path.is_file():raise ValueError('找不到此逐级任务')
            value = json.loads(path.read_text('utf-8'))
            if value['status']=='running' and identifier not in self.active:
                value.update(status='paused', active_job=None)
                self._write(value)
            return value

    def list(self):
        with self.app.lock:
            return [{key: flow[key] for key in ('id','name','status')}
                    for path in sorted(self.root.glob('*.json'), key=lambda item:item.stat().st_mtime, reverse=True)
                    if re.fullmatch('[a-f0-9]{32}',path.stem) for flow in [self.get(path.stem)]]

    def save(self, body):
        if not isinstance(body,dict) or set(body)-{'id','revision','name','records','stages','match'}:
            raise ValueError('逐级任务字段无效')
        name = str(body['name']).strip()
        if not name or len(name)>100:
            raise ValueError('请输入任务名称')
        stages = validate_stages(body['stages'])
        records = body['records']
        validate_nmr_records(records)
        if len(records)!=1:
            raise ValueError('一个逐级任务对应一份样品或混合峰表')
        settings = body['match']
        if (not isinstance(settings,dict) or set(settings)-MATCH_DEFAULTS.keys()!=MATCH_FIELDS
                or any(type(settings.get(key,False)) is not bool
                       for key in ('enabled','keep_unlabelled','merge_carbon'))):
            raise ValueError('谱库匹配设置无效')
        settings = {**MATCH_DEFAULTS, **settings}
        self._settings(settings, records[0])
        with self.app.lock:
            if body.get('id'):
                old = self.get(body['id'])
                if old['id'] in self.active or old['revision']!=body.get('revision'):
                    raise ValueError('任务正在运行或已有更新，请重新打开')
                results = []
                if old['records']==records:
                    for before, after, result in zip(old['stages'],stages,old['results']):
                        if before != after:break
                        results.append(result)
                identifier = old['id']
                revision = old['revision']+1
            else:
                results, identifier, revision = [], uuid4().hex, 1
            matching = (old['matching'] if body.get('id') and settings=={**MATCH_DEFAULTS, **old['match']}
                        and stages==old['stages'] and records==old['records'] else None)
            flow = {'id':identifier, 'revision':revision, 'name':name, 'stages':stages,
                    'records':records, 'match':settings, 'results':results, 'status':'ready',
                    'matching':matching,'active_job':None,'progress':None,'error':''}
            self._write(flow)
            return flow

    @staticmethod
    def _settings(settings, record):
        low, high = settings['c_min'], settings['c_max']
        if any(type(n) is not int or not 1<=n<=512 for n in (low,high)):
            raise ValueError('参考碳数须为 1 至 512 的整数')
        settings = {**MATCH_DEFAULTS, **settings}
        if (any(type(settings[key]) not in (int,float) for key in ('fw_min','fw_max','yellow'))
                or not 0 < settings['yellow'] <= 10 or not 0 <= settings['fw_min'] <= settings['fw_max'] <= 10000):
            raise ValueError('请输入数值匹配参数')
        if (settings['mode'] not in ('auto','carbon','hsqc','joint')
                or (settings['typed'] is not None and type(settings['typed']) is not bool)
                or type(settings['hsqc_mode']) is not int or not 0 <= settings['hsqc_mode'] <= 3
                or type(settings['merge_hsqc']) is not bool):
            raise ValueError('谱库匹配设置无效')
        controls = scoring_controls(settings)
        carbon, hsqc = query_peaks(record)
        has_carbon_types = all(kind in (0,1,2,3) for _,kind in carbon)
        has_hsqc_types = all(kind in (1,2,3) for kind,_ in hsqc)
        typed = settings['typed'] if settings['typed'] is not None else has_carbon_types
        hsqc_mode = settings['hsqc_mode'] or (2 if has_hsqc_types else 1)
        if settings['enabled']:
            if settings['mode'] != 'hsqc' and typed and not has_carbon_types:
                raise ValueError('样品含未知碳型，请采用自动或无分型碳谱匹配。')
            if settings['mode'] in ('joint','hsqc') and not hsqc:
                raise ValueError('样品没有碳氢关联，请选择自动或碳谱评分。')
            if settings['mode'] != 'carbon' and hsqc_mode != 1 and not has_hsqc_types:
                raise ValueError('碳氢关联含未知碳型，请采用自动或无分型 HSQC 匹配。')
        return ScoreSettings(carbon_count_range=(low, high),
                             formula_weight_range=(settings['fw_min'],settings['fw_max']),
                             carbon_thresholds=(settings['green'],settings['yellow']),
                             merge_carbon=settings['merge_carbon'],
                             typed_carbon=typed, hsqc_mode=hsqc_mode,
                             merge_hsqc=settings['merge_hsqc'], **controls)

    def options(self, body):
        stage, = validate_stages([body['stage']])
        return choices(self.app.corpus.catalog(), stage, scopes_for(stage,body.get('previous',[])))

    def retain(self, body):
        with self.app.lock:
            flow = self.get(body['id'])
            if flow['id'] in self.active or flow['revision']!=body['revision']:
                raise ValueError('请停止运行或重新打开已更新的任务')
            index, branch_index, targets = body['index'],body['branch'],body['targets']
            if (type(index) is not int or not 0<=index<len(flow['results'])
                    or not isinstance(targets,list) or any(not isinstance(t,str) for t in targets)
                    or len(set(targets))!=len(targets)):
                raise ValueError('保留标签设置无效')
            result = flow['results'][index]
            if type(branch_index) is not int or not 0<=branch_index<len(result['branches']):
                raise ValueError('选择的判别分支无效')
            branch = result['branches'][branch_index]
            known = {row['id'] for row in branch['ranking']}
            if branch['status']=='fallback' or not set(targets)<=known:
                raise ValueError('请从本级结果选择要保留的标签')
            branch['retained'] = targets
            result['scopes'] = retained_scopes(result['kind'],result['branches'])
            if not result['scopes']:
                raise ValueError('至少保留一个范围后才能继续')
            flow.update(results=flow['results'][:index+1], matching=None, status='paused',
                        revision=flow['revision']+1,error='')
            self._write(flow)
            return flow

    def start(self, body):
        identifier = body['id']
        continuous = body.get('continuous',True)
        if type(continuous) is not bool:raise ValueError('运行方式无效')
        with self.app.lock:
            flow = self.get(identifier)
            if self.active:
                raise ValueError('已有逐级任务正在运行')
            if flow['revision']!=body.get('revision'):
                raise ValueError('任务已有更新，请重新打开')
            stop = self.active[identifier] = Event()
            flow.update(status='running',error='',progress=None)
            self._write(flow)
            self.pool.submit(self._run, flow, stop, continuous)
            return deepcopy(flow)

    def stop(self, identifier):
        with self.app.lock:
            if event := self.active.get(identifier):
                event.set()
            return self.get(identifier)

    def close(self):
        with self.app.lock:
            for event in self.active.values():event.set()
        self.pool.shutdown(wait=True)

    def _run(self, flow, stop, continuous):
        identifier = flow['id']
        try:
            for index in range(len(flow['results']),len(flow['stages'])):
                if stop.is_set():raise InterruptedError()
                flow['results'].append(self._stage(flow,index,stop))
                self._write(flow)
                if not continuous:
                    flow['status']='paused'
                    return
            if flow['match']['enabled']:
                scopes = flow['results'][-1]['scopes']
                last_update = 0
                def update(screened,scored):
                    nonlocal last_update
                    now = monotonic()
                    if now-last_update<.7:return
                    last_update = now
                    flow['progress'] = {'stage':'match','screened':screened,'scored':scored}
                    self._write(flow)
                flow['matching'] = match(self.app.corpus.catalog(),flow['records'][0],scopes,
                    self._settings(flow['match'],flow['records'][0]),flow['match']['keep_unlabelled'], stop,update,
                    mode=flow['match'].get('mode','auto'))
            flow['status']='done'
        except InterruptedError:
            flow['status']='paused'
        except Exception as error:
            flow.update(status='failed',error=str(error))
        finally:
            with self.app.lock:
                self.active.pop(identifier,None)
                flow.update(active_job=None,progress=None)
                self._write(flow)

    def _stage(self, flow, index, stop):
        stage = flow['stages'][index]
        previous = flow['results'][-1]['scopes'] if flow['results'] else []
        catalog = self.app.corpus.catalog()
        options = choices(catalog,stage,scopes_for(stage,previous))
        branches = []
        kind = stage['kind']
        for parent, labels in options.items():
            if stop.is_set():raise InterruptedError()
            wanted = set(stage['targets'])
            selected = [label for label in labels if (label['id'] in wanted if wanted else not label.get('curated'))]
            if wanted and not selected:
                continue
            if not selected or kind=='scaffold' and len(labels)<2:
                if parent:
                    branches.append({'parent':parent,'status':'fallback','options':labels,'ranking':[]})
                continue
            targets = [label['id'] for label in selected]
            if len(selected)==1:
                ranking=[{**selected[0],'score':None,'rank':1}]
                status, job = 'fixed', None
            else:
                if kind=='scaffold':
                    case=corpus_tasks.create_scope(self.app, {'space':'skeleton584','scope':parent})['case']
                else:
                    case=tax.create(self.app,{'nodes':targets,'domain':parent,'other':False})['case']
                model = stage['model_id'] or next((m['model_id'] for m in self.app.models.snapshot()['models']
                    if m.get('ready') and m.get('deployment',{}).get('role')=='taxonomy'),'official_tabpfn3')
                request={'case':case,'targets':targets,'records':flow['records'],'variant':stage['variant'],
                         'context_per_class':stage['context_per_class'],'model_id':model,
                         'class_strategy':'manyclass' if len(targets)>160 else 'native',
                         'title':f"{flow['name']} · {kind}"}
                source = canonical_hash([flow['id'],flow['revision'],index,parent,request])
                with self.app.lock:
                    existing = next((j for j in self.app.jobs.values() if j['request_key']==source),None)
                if existing and existing['status'] in ('failed','cancelled','interrupted'):
                    source = uuid4().hex
                job = self.app.submit({**request,'request_key':source})
                probabilities = self._await(flow,index,job['id'],stop)
                ordered=sorted(zip(selected,probabilities,strict=True),key=lambda row:-row[1])
                ranking=[{**label,'score':score,'rank':rank} for rank,(label,score) in enumerate(ordered,1)]
                status = 'predicted'
            top=[item['id'] for item in ranking[:stage['top']]]
            branches.append({'parent':parent,'status':status, 'job_id':job['id'] if job else None,
                             'options':selected,'ranking':ranking,'retained':top})
        scopes = retained_scopes(kind,branches)
        if not scopes:
            raise ValueError('当前范围内没有所选标签的可用参考，请编辑该级范围或目标')
        return {'kind':kind,'branches':branches,'scopes':scopes}

    def _await(self, flow, index, identifier, stop):
        flow.update(active_job=identifier,progress={'stage':index})
        self._write(flow)
        while True:
            if stop.wait(.25):
                self.app.cancel(identifier)
                raise InterruptedError()
            with self.app.lock:
                job = dict(self.app.jobs[identifier])
            if job['status']=='succeeded':
                flow['active_job']=None
                result=self.app.result(identifier)
                return result['predictions'][0]['probabilities']
            if job['status'] in ('failed','cancelled','interrupted'):
                raise ValueError(job.get('error') or '本级模型运行未完成')
