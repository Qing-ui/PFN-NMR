"""Owner-scoped, immutable versions of reusable analysis configurations."""
from __future__ import annotations
import json
import time
import uuid
from .features import canonical_hash
from .decisions import configuration as decision_configuration


class PlanConflict(ValueError):
    pass


class SavedAnalysisPlans:
    def __init__(self, store):
        self.store=store
        with store.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS analysis_plans (
                    plan_id TEXT PRIMARY KEY, owner TEXT NOT NULL,
                    latest_revision TEXT, archived INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL, updated_at REAL NOT NULL,
                    create_key TEXT NOT NULL, create_digest TEXT NOT NULL,
                    initial_revision TEXT, UNIQUE(owner,create_key)
                );
                CREATE TABLE IF NOT EXISTS analysis_plan_revisions (
                    revision TEXT PRIMARY KEY,
                    plan_id TEXT NOT NULL REFERENCES analysis_plans(plan_id),
                    number INTEGER NOT NULL, name TEXT NOT NULL,
                    configuration_json TEXT NOT NULL, bindings_json TEXT NOT NULL,
                    created_at REAL NOT NULL, UNIQUE(plan_id,number)
                );
                CREATE INDEX IF NOT EXISTS analysis_plans_listing
                    ON analysis_plans(owner,archived,updated_at DESC);
            ''')

    @staticmethod
    def _descriptor(owner, plan_id, number, name, configuration, bindings, created_at):
        return {'owner':owner,'plan_id':plan_id,'number':number,'name':name,
            'configuration':configuration,'bindings':bindings,'created_at':created_at,'schema_version':1}

    def _get(self, db, owner, plan_id, revision=None):
        plan=db.execute('SELECT * FROM analysis_plans WHERE plan_id=? AND owner=?',(plan_id,owner)).fetchone()
        if plan is None:raise PermissionError('方案不在当前授权范围')
        row=db.execute('SELECT * FROM analysis_plan_revisions WHERE plan_id=? AND revision=?',
            (plan_id,revision or plan['latest_revision'])).fetchone()
        if row is None:raise ValueError('方案版本不存在')
        configuration,bindings=json.loads(row['configuration_json']),json.loads(row['bindings_json'])
        descriptor=self._descriptor(owner,plan_id,row['number'],row['name'],configuration,bindings,row['created_at'])
        if canonical_hash(descriptor)!=row['revision']:raise ValueError('方案版本校验失败')
        return {**descriptor,'id':plan_id,'revision':row['revision'],'latest_revision':plan['latest_revision'],
            'archived':bool(plan['archived']),'updated_at':plan['updated_at']}

    def get(self, owner, plan_id, revision=None):
        with self.store.connect() as db:return self._get(db,owner,plan_id,revision)

    def created(self, owner, name, configuration, request_key):
        """Resolve an acknowledged or retried creation from its original metadata."""
        if not isinstance(name, str) or not isinstance(request_key, str):
            return None
        with self.store.connect() as db:
            previous = db.execute('SELECT * FROM analysis_plans WHERE owner=? AND create_key=?',
                                  (owner, request_key)).fetchone()
            if previous is None:
                return None
            if previous['create_digest'] != canonical_hash({'name': name.strip(), 'configuration': configuration}):
                raise PlanConflict('同一保存请求的配置不同，请重新保存')
            return self._get(db, owner, previous['plan_id'], previous['initial_revision'])

    def save(self, owner, *, name, configuration, bindings, request_key=None, plan_id=None, base_revision=None):
        if not isinstance(name,str) or not name.strip() or len(name.strip())>100:raise ValueError('方案名称需为1至100字')
        if not isinstance(configuration,dict) or not isinstance(bindings,dict):raise ValueError('方案配置不完整')
        allowed={'case','targets','variant','estimators','class_strategy','code_rows','context_per_class','model_id','mode'}
        matrix = configuration.get('input_kind') == 'precomputed'
        if matrix:
            from .matrix_plans import validate_configuration
            validate_configuration(configuration)
        elif set(configuration)-{'probability_method','decision','feature_recipe'}!=allowed:raise ValueError('方案只保存分析配置，不能保存输入谱表或附加字段')
        if 'feature_recipe' in configuration:
            from .feature_recipes import configuration as recipe_configuration
            if recipe_configuration(configuration['feature_recipe']) is None:raise ValueError('固定特征方案应省略动态分箱字段')
        if 'decision' in configuration and (configuration['decision'] is None or decision_configuration(configuration['decision'])!=configuration['decision']):
            raise ValueError('方案需保存规范的显式阈值设置')
        if 'probability_method' in configuration and configuration['probability_method'] not in (('raw','official_temperature') if matrix else ('official_temperature',)):
            raise ValueError('方案概率处理方式无效；原始概率使用默认配置')
        def contains_input(value):
            if isinstance(value,dict):return bool(set(value)&{'records','carbon_rows','proton_rows','target_resonance_ids'}) or any(contains_input(v) for v in value.values())
            return isinstance(value,list) and any(contains_input(v) for v in value)
        if contains_input(bindings):raise ValueError('方案绑定不能包含未知输入谱表')
        name=name.strip()
        digest=canonical_hash({'name':name,'configuration':configuration})
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if plan_id is None:
                if not isinstance(request_key,str) or not 1<=len(request_key)<=100:raise ValueError('保存方案需要有效请求标识')
                previous=db.execute('SELECT * FROM analysis_plans WHERE owner=? AND create_key=?',(owner,request_key)).fetchone()
                if previous:
                    if previous['create_digest']!=digest:raise PlanConflict('同一保存请求的配置不同，请重新保存')
                    return self._get(db,owner,previous['plan_id'],previous['initial_revision'])
                plan_id=uuid.uuid4().hex
                now=time.time()
                db.execute('INSERT INTO analysis_plans VALUES (?,?,NULL,0,?,?,?,?,NULL)',
                    (plan_id,owner,now,now,request_key,digest))
                number=1
            else:
                previous=self._get(db,owner,plan_id)
                if previous['archived']:raise PlanConflict('方案已归档，请先恢复后再修改')
                if previous['configuration'].get('input_kind')!=configuration.get('input_kind'):
                    raise PlanConflict('输入类型已变化，请另存为新方案')
                if previous['name']==name and previous['configuration']==configuration and previous['bindings']==bindings:
                    return previous
                if not base_revision or previous['revision']!=base_revision:
                    raise PlanConflict('方案已在另一处更新，请重新载入；也可另存为新方案')
                number=previous['number']+1
                now=time.time()
            descriptor=self._descriptor(owner,plan_id,number,name,configuration,bindings,now)
            revision=canonical_hash(descriptor)
            db.execute('INSERT INTO analysis_plan_revisions VALUES (?,?,?,?,?,?,?)',
                (revision,plan_id,number,name,json.dumps(configuration,ensure_ascii=False),json.dumps(bindings,ensure_ascii=False),now))
            db.execute('UPDATE analysis_plans SET latest_revision=?,updated_at=?,initial_revision=COALESCE(initial_revision,?) WHERE plan_id=? AND owner=?',
                (revision,now,revision,plan_id,owner))
            return self._get(db,owner,plan_id,revision)

    def list(self, owner, *, archived=False, query='', limit=50, offset=0):
        if type(archived) is not bool or type(limit) is not int or not 1<=limit<=100 or type(offset) is not int or offset<0:
            raise ValueError('方案列表范围无效')
        if not isinstance(query,str) or len(query)>100:raise ValueError('方案搜索文字过长')
        with self.store.connect() as db:
            where='p.owner=? AND p.archived=? AND instr(lower(r.name),lower(?))>0'
            args=(owner,int(archived),query)
            total=db.execute(f'''SELECT COUNT(*) FROM analysis_plans p JOIN analysis_plan_revisions r
                ON p.latest_revision=r.revision WHERE {where}''',args).fetchone()[0]
            ids=[r[0] for r in db.execute(f'''SELECT p.plan_id FROM analysis_plans p JOIN analysis_plan_revisions r
                ON p.latest_revision=r.revision WHERE {where} ORDER BY p.updated_at DESC,p.plan_id LIMIT ? OFFSET ?''',(*args,limit,offset))]
            items,errors=[],[]
            for key in ids:
                try:items.append(self._get(db,owner,key))
                except ValueError as error:errors.append({'id':key,'error':str(error)})
            return {'items':items,'errors':errors,'total':total,'offset':offset,'limit':limit}

    def history(self, owner, plan_id):
        with self.store.connect() as db:
            self._get(db,owner,plan_id)
            return [dict(r) for r in db.execute('SELECT revision,number,name,created_at FROM analysis_plan_revisions WHERE plan_id=? ORDER BY number DESC',(plan_id,))]

    def archive(self, owner, plan_id, archived, base_revision):
        if type(archived) is not bool:raise ValueError('归档状态无效')
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            plan=self._get(db,owner,plan_id)
            if plan['latest_revision']!=base_revision:raise PlanConflict('方案已更新，请重新载入后操作')
            db.execute('UPDATE analysis_plans SET archived=?,updated_at=? WHERE plan_id=? AND owner=?',
                (int(archived),time.time(),plan_id,owner))
            return self._get(db,owner,plan_id)
