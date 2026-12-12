"""Loopback-only desktop workbench, with persistent jobs and owned subprocesses."""
from __future__ import annotations

import argparse
import csv
import io
import importlib.metadata
import itertools
import json
import math
import os
import re
import secrets
import subprocess
import sys
import threading
import tempfile
import time
import uuid
import zipfile
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse, quote

import numpy as np
from rdkit import Chem, rdBase

from .features import VARIANTS, canonical_hash
from .store import LocalFeatureStore
from .store import file_hash
from .plans import SavedAnalysisPlans, PlanConflict
from .datasets import DatasetSnapshots
from .chemistry import TargetLibrary, matches, query_from_definition, source_from_definition, normalize_target
from .depiction import draw, draw_target
from .target_sets import TargetSets, TargetSetConflict
from .compiler import TaskCompiler
from .system_defaults import structural_defaults
from .representatives import select_representatives, molecular_summary, coverage
from .workspace import ReferenceCatalog, WorkspaceLease
from .model_registry import ModelRegistry, OFFICIAL_ID
from .vocabularies import load_historical_vocabularies
from .atomic import encode_atomic_records, preview_atomic_input, parse_atomic_table, schema_hash as atomic_schema_hash
from .atomic_contract import task_contract as carbon_task_contract, environment_svg, validate_query_mapping
from .nmr_input import encode_nmr_records, parse_nmr_table, preview_nmr_input, describe_nmr_records, reference_observations
from .calibration import METHOD, method_name, eligibility as calibration_eligibility, upstream_manifest
from .decisions import configuration as decision_configuration, support as threshold_support
from .decision_reviews import DecisionReviews, ReviewConflict, MAX_ARTIFACT_BYTES
from .worker_runtime import LocalWorkerRuntime, RuntimeBusy
from .task_catalog import fixed_tasks, planned_model_pool
from .feature_recipes import configuration as feature_recipe_configuration, maximum_columns, supports as feature_recipe_supports
from . import corpus_fragments,corpus_custom
from .adaptive_reference import ReferenceFeatureSource
from .nmr_input import validate_nmr_records
from .category_layouts import LayoutConflict
from .fragment_preparations import FragmentPreparations, PreparationBusy
from .definition_catalog import frozen_definitions, definition_summary, upgrade_visibility
from . import atomic_reference, carbon_index, recqc_carbon, reference_search

TITLES = {"carbon_CH0":"逐碳环境 · CH₀","carbon_CH1":"逐碳环境 · CH","carbon_CH2":"逐碳环境 · CH₂","broad8":"天然产物大类 · 8类","fine63":"天然产物细类 · 63类","big_subset": "天然产物大类", "fine_under_terpenoids": "萜类下的细分类", "skeleton_subset": "骨架类别子集", "carbon_CH3": "逐碳环境 · CH₃"}
TAXONOMY_LABELS={'Alkaloids':'生物碱','Amino acids and Peptides':'氨基酸与肽','Carbohydrates':'碳水化合物','Fatty acids':'脂肪酸','OTHER':'其余大类 · OTHER','Polyketides':'聚酮类','Shikimates and Phenylpropanoids':'莽草酸与苯丙烷类','Terpenoids':'萜类'}
ALIASES = {"Alkaloids": "生物碱", "Fatty acids": "脂肪酸", "Terpenoids": "萜类",
    "Terpenoids__Steroids__Androstane_steroids": "雄甾烷甾体", "Terpenoids__Steroids__Cardenolides": "强心甾烯内酯", "Terpenoids__Steroids__Cholestane_steroids": "胆甾烷甾体"}
ENVIRONMENTS = {178: "[CH3:1]C#C", 10: "[CH3:1]C=C", 2: "[CH3:1]CC", 50: "[CH3:1]N=C", 46: "[CH3:1]N", 18: "[CH3:1]OC=O", 43: "[CH3:1]O"}
ENVIRONMENT_LABELS = {178: "CH₃–C(sp)", 10: "CH₃–C(sp²)", 2: "CH₃–C(sp³)", 50: "CH₃–N(sp²)", 46: "CH₃–N(sp³)", 18: "CH₃–O(sp²)", 43: "CH₃–O(sp³)"}
TERMINAL = {"succeeded", "failed", "cancelled", "interrupted"}
REFERENCE_CARBON_LIMIT = 512
REFERENCE_SHIFT_LIMIT = 50000
_JSON_LOCKS=tuple(threading.RLock() for _ in range(64))


def atomic_json(path, value):
    lock=_JSON_LOCKS[int(canonical_hash(os.path.normcase(str(path.resolve())))[:8],16)%len(_JSON_LOCKS)]
    content=json.dumps(value,ensure_ascii=False,indent=2).encode('utf-8')
    with lock:
        if path.exists() and path.read_bytes()==content:return
        fd,temporary=tempfile.mkstemp(dir=path.parent,prefix=path.name+'.',suffix='.tmp')
        try:
            with os.fdopen(fd,'wb') as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            for attempt in range(6):
                try:
                    os.replace(temporary,path)
                    break
                except PermissionError:
                    if os.name!='nt' or attempt==5:raise
                    time.sleep(.01*2**attempt)
        finally:
            Path(temporary).unlink(missing_ok=True)


class Workbench:
    def __init__(self, root):
        self.root = Path(root).resolve()
        from .corpus_access import CorpusAccess
        self.corpus = CorpusAccess(self.root)
        self.store = LocalFeatureStore(self.root / "storage/local")
        self.saved_plans=SavedAnalysisPlans(self.store)
        self.decision_reviews=DecisionReviews(self.store,self.decision_source)
        self.reference_catalog=ReferenceCatalog(self.store,self.root)
        from .recqc20_index import AssignedReferences
        self.assigned_references=AssignedReferences(self.store)
        self.startup_warnings=self.reference_catalog.migrate_legacy('local')
        try:self.catalog=self.reference_catalog.load('local')
        except (ValueError,PermissionError,KeyError,TypeError) as error:
            self.catalog={}
            self.startup_warnings.append({'source':'reference_catalog','message':str(error)})
        self.protocol = json.loads((self.root / "configs/features/historical_2662.json").read_text(encoding="utf-8"))
        self.vocabularies=load_historical_vocabularies(self.root)
        self.snapshots = DatasetSnapshots(self.store,self.protocol)
        self.library = TargetLibrary(self.store)
        self.target_sets = TargetSets(self.store,self.library)
        self.compiler = TaskCompiler(self.store,self.snapshots,self.library)
        upgrade_visibility(self.store)
        self.catalog.update({"custom."+key:value for key,value in self.compiler.list("local").items()})
        from .fragment_index import FragmentIndex
        self.fragment_index=FragmentIndex(self.store,self.snapshots,self.root)
        prepared=[(key,value) for key,value in self.catalog.items() if value.get('asset_kind')=='frozen_fragment412'
                  and not value.get('fragment_preparation',{}).get('context_per_sign')]
        if prepared:
            key,entry=prepared[0];self.fragment_index.validate_entry('local',entry)
            self.catalog.pop(key);self.catalog['fragment412']=entry
        from .comparison_tasks import ComparisonTasks
        from .corpus_tasks import installed_entries
        self.catalog.update(installed_entries(self))
        self.catalog.update(corpus_custom.compiled_entries(self.store))
        self.comparisons = ComparisonTasks(self.store)
        scopes, warnings = self.comparisons.load('local', self.catalog)
        self.catalog.update(scopes)
        self.startup_warnings.extend(warnings)
        self.pending_imports = {}
        from .tabular_input import TabularInputs
        self.tabular_inputs=TabularInputs()
        from .reference_files import ReferenceFiles
        self.reference_files=ReferenceFiles()
        from .source_archives import SourceArchives
        self.source_archives=SourceArchives(self.store)
        self.startup_warnings.extend(self.source_archives.recover('local'))
        from .report_documents import ReportDocuments
        self.reports=ReportDocuments(self,ALIASES)
        self.jobs_root = self.root / "storage/jobs"
        self.jobs_root.mkdir(parents=True, exist_ok=True)
        self.jobs, self.processes = {}, {}
        self.lock = threading.RLock()
        self.reference_lock = threading.RLock()
        self.reference_rank_slots = threading.BoundedSemaphore(2)
        self.reference_cache = OrderedDict()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pfn-local")
        self.runtime=LocalWorkerRuntime(self.root)
        self.token = secrets.token_urlsafe(32)
        self.models=ModelRegistry(self.root)
        for path in self.jobs_root.glob("*/job.json"):
            try:
                job = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(job,dict) or job.get('id')!=path.parent.name or not isinstance(job.get('status'),str):raise ValueError('运行元数据字段不完整')
            except (ValueError,OSError) as error:
                self.startup_warnings.append({'source':path.relative_to(self.root).as_posix(),'message':'运行记录未载入：'+str(error)})
                continue
            if job["status"] not in TERMINAL:
                job.update(status="interrupted", error="上次本地服务未正常结束，请检查后新建运行。")
                atomic_json(path, job)
            self.jobs[job["id"]] = job

        self.fragment_preparations=FragmentPreparations(self.root,self.store,self.snapshots,self.fragment_index,
            self.fragment_preparation_busy,self.publish_fragment_preparation)
        self.startup_warnings.extend(self.fragment_preparations.warnings)
        from .task_preparations import TaskPreparations
        self.task_preparations=TaskPreparations(self.root,self.store,self.snapshots,self.compiler,
            self.task_preparation_busy,self.publish_task_preparation)
        self.startup_warnings.extend(self.task_preparations.warnings)
        from .matrix_jobs import MatrixWorkflows
        self.matrix_workflows=MatrixWorkflows(self)
        from .hierarchy import Hierarchy
        self.hierarchy=Hierarchy(self)

    def model_job_busy(self):
        with self.lock:return any(j['status'] not in TERMINAL for j in self.jobs.values())

    def fragment_preparation_busy(self):
        with self.lock:
            other=getattr(self,'task_preparations',None)
            return self.model_job_busy() or bool(other and other.active())

    def task_preparation_busy(self):
        with self.lock:return self.model_job_busy() or self.fragment_preparations.active()

    def publish_task_preparation(self,entry):
        with self.lock:
            if entry.get('asset_kind')!=corpus_custom.SYSTEM:
                self.compiler.structural_index.validate_entry('local',entry)
            case='custom.'+entry['compilation_id'];self.catalog[case]=entry;return case

    def prepare_task(self,body):
        with self.lock:return self.task_preparations.start('local',body)

    def preparation_activity(self):
        with self.lock:
            if self.model_job_busy():return {'kind':'model'}
            for kind,manager in [('task',self.task_preparations),('fragment',self.fragment_preparations)]:
                with manager.lock:
                    job=next((j for j in manager.jobs.values() if j['status'] not in TERMINAL),None)
                    if job:return {'kind':kind,'job':manager.get('local',job['id'])}
        return None

    def task_preparation_preview(self,body):
        return {**self.task_preparations.preview('local',body),'activity':self.preparation_activity()}

    def preparation_list(self,kind,snapshot_id):
        manager=self.task_preparations if kind=='task' else self.fragment_preparations
        value=manager.list('local',snapshot_id);activity=self.preparation_activity()
        return {**value,'model_busy':bool(activity and activity['kind']=='model'),
            'other_preparation':activity if activity and activity['kind'] not in ('model',kind) else None}

    def publish_fragment_preparation(self,entry):
        with self.lock:
            self.fragment_index.validate_entry('local',entry)
            current=self.catalog.get('fragment412')
            if not current or current.get('compilation_id')==entry['compilation_id']:
                case='fragment412'
            else:case='custom.'+entry['compilation_id']
            self.catalog[case]=entry
            return case

    def prepare_fragments(self,body):
        with self.lock:return self.fragment_preparations.start('local',body)

    def data_folder(self, case):
        if case not in self.catalog:
            raise ValueError("参考数据尚未登记")
        if self.catalog[case].get('corpus_task'):return self.corpus.catalog().root
        if self.catalog[case].get('comparison'):
            return self.data_folder(self.catalog[case]['comparison']['source']['case'])
        if self.catalog[case].get('source_relative_directory'):
            return self.reference_catalog.resolve_source(self.catalog[case]['source_relative_directory'])
        return self.root / "data/server_inspection_20261031" / case

    def atomic_contract(self, case):
        entry=self.catalog.get(case)
        if not entry or entry.get('entity')!='carbon_resonance':raise ValueError('所选任务不是已登记的逐碳任务')
        return carbon_task_contract(self.store,'local',self.store.task('local',entry['task_id']),self.protocol)

    def atomic_count(self, case=None):
        # Existing clients may parse an unselected peak table without a case.
        return 3 if case is None else self.atomic_contract(case)['hydrogen_count']

    def assets_report(self):
        return {'models':self.models.snapshot(),'reference_tasks':len(self.catalog),
                'reference_snapshots':len(self.snapshots.list('local')),
                'catalog_storage':'storage/local/catalog.sqlite','warnings':self.startup_warnings,
                'vocabularies':{k:v for k,v in self.vocabularies.items() if k not in ('skeleton','taxonomy')},
                'import_example_available':(self.root/'data/server_inspection_20261031/big_subset/raw_records.json').is_file()}

    def target_evidence(self,entry,target,record):
        if entry.get('asset_kind')==corpus_custom.SYSTEM and not target.startswith('F'):
            from .corpus_tasks import external
            with self.store.connect() as db:
                binding=external(self.store._block(db,'local',entry['binary_tasks'][target]['block_id']))
            return corpus_custom.occurrences(binding,record['row_id'])
        if entry.get('fragment_variants'):
            from .coconut_prepared import PreparedAnnotations
            revision=entry['corpus_task'].get('annotation_revision')
            if revision is None:
                from .corpus_tasks import external
                with self.store.connect() as db:
                    revision=external(self.store._block(db,'local',entry['binary_tasks'][target]['block_id']))['annotation_revision']
            hits=PreparedAnnotations(self.corpus.catalog(),corpus_fragments.SYSTEM,revision=revision).occurrence(record['row_id'],target)
            return {'known':True,'matches':[hits],'truncated':False}
        if entry.get('structural_preparation'):return self.compiler.structural_index.evidence('local',entry,target,record)
        if entry.get('asset_kind')=='frozen_fragment412':return self.fragment_index.evidence('local',entry,target,record)
        return matches(Chem.MolFromSmiles(record['canonical_smiles']),entry['binary_tasks'][target]['definition'])

    def reference_target(self, case, target):
        for _ in range(8):
            entry=self.catalog.get(case)
            if entry is None:
                raise ValueError('参考数据尚未登记')
            comparison=entry.get('comparison')
            if not comparison:
                break
            from .comparison_index import REMAINDER
            if target == REMAINDER:
                raise ValueError('其余类是明确源类别的集合，请从比较范围中选择具体类别查看参考')
            if target not in comparison['domain']:
                raise ValueError('目标不属于该比较范围')
            case=comparison['source']['case']
        else:
            raise ValueError('参考比较来源层级无效')
        self.data_folder(case)
        if target not in entry["classes"]:
            raise ValueError("目标不属于该任务")
        definition=entry.get("binary_tasks",{}).get(target,{}).get("definition")
        block=entry["binary_tasks"][target]["block_id"] if definition else entry["block_id"]
        self.store.require_ready("local",block)
        if 'records.sqlite' in entry.get('source_artifacts',{}):
            ready=self.reference_catalog.source_readiness('local',case)
            if not ready['ready']:raise ValueError(ready['reason'])
        return {'case':case,'entry':entry,'block':block,'definition':definition,'label':'present' if definition else target}

    def corpus_reference_binding(self, scope):
        from .corpus_tasks import external
        with self.store.connect() as db:
            binding=external(self.store._block(db,'local',scope['block']))
        return {**binding,'variant':'c_shift_only'} if binding else None

    def reference_members(self, scope, *, limit=-1, sample_id=None):
        if scope['entry'].get('corpus_task'):
            from .corpus_tasks import records
            binding=self.corpus_reference_binding(scope)
            return [r['sample_id'] for r in records(self,binding,target=scope['label'],
                ids=[sample_id] if sample_id else None,limit=limit,observations=False)]
        block=scope['block']
        with self.store.connect() as db:
            self.store._block(db,'local',block)
            code=db.execute('SELECT code FROM vocabulary WHERE block_id=? AND class_id=?',
                            (block,scope['label'])).fetchone()
            if code is None:
                raise ValueError('目标缺少已准备的参考标签')
            if sample_id is not None:
                rows=db.execute("""SELECT sample_id FROM members
                    WHERE block_id=? AND sample_id=? AND role='context' AND label_code=?""",
                    (block,sample_id,code[0])).fetchall()
            else:
                rows=db.execute("""SELECT sample_id FROM members INDEXED BY members_selection
                    WHERE block_id=? AND label_code=? AND role='context' ORDER BY row_number LIMIT ?""",
                    (block,code[0],limit)).fetchall()
        return [row[0] for row in rows]

    def reference_source(self, scope):
        entry=scope['entry']
        if entry.get('corpus_task'):return entry['corpus_task']['corpus_revision'],'COCONUT / Mnova default'
        if entry.get('snapshot_id'):
            manifest=self.snapshots.get('local',entry['snapshot_id'])
            return manifest['snapshot_id'],manifest['source']
        if (entry.get('reference_profile') or {}).get('profile_kind') == 'carbon_frozen_context50_v1':
            return entry['block_id'],'COCONUT / Mnova；已冻结的逐碳参考，每类 50 个结构组'
        if entry.get('reference_profile'):
            return entry['block_id'],'COCONUT / Mnova；冻结类别小样本，共享已有本机NMR'
        return 'server-inspection-20261031','COCONUT / Mnova；本机只读导出快照2026-10-31'

    def context_references(self, scope, ids):
        entry=scope['entry']
        if entry.get('corpus_task'):
            from .corpus_tasks import records
            records=records(self,self.corpus_reference_binding(scope),target=scope['label'],ids=ids,limit=-1)
        elif entry.get('private_carbon'):
            from .private_atomic import context_records
            records=context_records(self,scope,ids)
        elif entry.get('snapshot_id'):
            records=self.snapshots.records('local',entry['snapshot_id'],sample_ids=ids)
        elif 'records.sqlite' in entry.get('source_artifacts',{}):
            records=self.reference_catalog.records('local',scope['case'],ids)
        else:
            records=self.store.reference_records('local',scope['block'],ids)
        if sorted(record['sample_id'] for record in records)!=sorted(ids):
            raise ValueError('所选参考记录在索引中缺失，请离线检查')
        if any(record['role']!='context' for record in records):
            raise ValueError('参考记录角色与冻结成员不一致')
        return records

    def reference_bundle(self, case, target):
        scope=self.reference_target(case,target)
        entry,definition=scope['entry'],scope['definition']
        key=(scope['case'],target)
        with self.reference_lock:
            if key in self.reference_cache:
                self.reference_cache.move_to_end(key)
                return self.reference_cache[key]
            if entry.get('entity')=='carbon_resonance' and entry.get('corpus_task'):
                from .corpus_atomic import references
                records=references(self,scope)
            elif entry.get('private_carbon'):
                from .private_atomic import references
                records=references(self,scope)
            elif entry.get('corpus_task'):
                from .corpus_tasks import records as corpus_records
                from .reference_preview import taxonomy_page
                binding=self.corpus_reference_binding(scope)
                if binding.get('taxonomy_members'):
                    records=taxonomy_page(binding,scope['label'],limit=24)
                else:
                    records=corpus_records(self,binding,target=scope['label'],limit=24)
            else:
                records=self.context_references(scope,self.reference_members(scope))
            snapshot_id,source=self.reference_source(scope)
            pool=[]
            for record in records:
                smiles=record.get("canonical_smiles") or record.get("canonical_isomeric_smiles")
                occurrence={'match_count':len(record['hits']),'occurrence':record['hits'][0],
                            'match_truncated':False} if record.get('hits') else {}
                if definition:
                    hit=self.target_evidence(entry,target,{**record,'canonical_smiles':smiles})
                    if not hit["matches"]:
                        raise ValueError("参考结构与冻结阳性标签不一致，请重新检查来源及规则版本")
                    occurrence={"match_count":len(hit["matches"]),"occurrence":hit["matches"][0],"match_truncated":hit["truncated"]}
                pool.append({**record,"canonical_smiles":smiles,"canonical_isomeric_smiles":smiles,
                             "source_kind":entry.get("source_kind","predicted"),"source":source,**occurrence})
            selected=select_representatives(pool)
            value={"records":sorted(pool,key=lambda r:r["sample_id"]),"representatives":selected,"definition":definition,
                   "source":source,"snapshot_id":snapshot_id,
                   "selection":selected[0]["representative"]["selection"] if selected else None}
            self.reference_cache[key]=value
            while len(self.reference_cache)>8:
                self.reference_cache.popitem(last=False)
            return value

    def references(self, case, target):
        return self.reference_bundle(case,target)["representatives"]

    def carbon_index_binding(self, scope, target, *, atomic=False):
        entry=scope['entry']
        if entry.get('entity')=='carbon_resonance' and not atomic:
            raise ValueError('碳谱筛选需要分子级参考')
        snapshot,source=self.reference_source(scope)
        source_sha=entry.get('source_artifacts',{}).get('records.sqlite') or entry.get('corpus_task',{}).get('revision')
        if source_sha is None:
            block=scope['block']
            if entry.get('snapshot_id'):
                block=self.snapshots.get('local',snapshot)['block_id']
            with self.store.connect() as db:
                self.store._block(db,'local',block)
                receipt=db.execute('SELECT content_hash FROM reference_record_indexes WHERE block_id=?',(block,)).fetchone()
            if receipt is None:
                raise ValueError('参考结构／谱记录索引尚未构建；不会临时扫描原始记录')
            source_sha=receipt[0]
        return {'version':carbon_index.VERSION,'owner':'local','source_case':scope['case'],'target':target,
                'label_block_id':scope['block'],'snapshot_id':snapshot,'source':source,
                'source_kind':entry.get('source_kind','predicted'),'source_records_sha256':source_sha}

    def prepare_carbon_index(self, case, target):
        scope=self.reference_target(case,target)
        binding=self.carbon_index_binding(scope,target)
        members=self.reference_members(scope,limit=carbon_index.MEMBER_LIMIT+1)
        def read(ids):
            records=self.context_references(scope,ids)
            current=self.reference_target(case,target)
            if self.carbon_index_binding(current,target)!=binding:
                raise ValueError('参考来源在准备碳谱索引时发生变化。')
            return records
        return carbon_index.publish_index(self.root,binding,members,read)

    def rank_reference_carbon(self, job_id, target, sample_id, tolerance, method='coverage'):
        if not re.fullmatch('[a-f0-9]{32}',job_id) or not 1 <= len(sample_id) <= 200:
            raise ValueError('碳谱筛选的运行或样品标识无效。')
        with self.lock:
            job=dict(self.jobs[job_id])
        if job.get('id')!=job_id or job.get('owner','local')!='local':
            raise PermissionError('无权读取该运行')
        if job.get('status')!='succeeded' or job.get('mode')!='query' or job.get('input_kind')=='precomputed':
            raise ValueError('碳谱筛选需要已完成的分子原谱运行。')
        if target not in job.get('targets',[]):
            raise ValueError('所选目标不在本次运行中。')
        if not 0.01 <= tolerance <= 10:
            raise ValueError('请输入 0.01 到 10 ppm 之间的配对容差。')
        if method not in {'coverage','recqc'}:
            raise ValueError('碳谱排序方法无效。')
        if method=='recqc' and tolerance<=recqc_carbon.GREEN_PPM:
            raise ValueError('ReCQC 碳谱截止容差须大于 0.5 ppm，且不超过 10 ppm。')
        if not self.reference_rank_slots.acquire(blocking=False):
            raise ValueError('正在筛选其他参考，请稍后重试。')
        try:
            path=(self.jobs_root/job_id/'query.json').resolve()
            if not path.is_relative_to(self.jobs_root.resolve()):
                raise ValueError('原运行工件路径无效')
            try:
                with path.open('rb') as stream:
                    payload=stream.read(8*1024*1024+1)
                if len(payload)>8*1024*1024:
                    raise ValueError('碳谱筛选的原输入超出读取预算。')
                records=validate_nmr_records(json.loads(payload))
            except (OSError, UnicodeError, json.JSONDecodeError) as error:
                raise ValueError('原运行的碳谱文件缺失或损坏。') from error
            record=next((row for row in records if row['sample_id']==sample_id),None)
            if record is None:
                raise ValueError('所选样品不在本次运行中。')
            shifts=[row[1] for row in record['carbon_rows']]
            case=job['case']
            scope=self.reference_target(case,target)
            binding=self.carbon_index_binding(scope,target)
            if scope['entry'].get('corpus_task') and not scope['definition']:
                rank=reference_search.rank_corpus_categories(self,case,[{'target':target}],shifts,tolerance,method)
                return {**rank,'case':case,'binding':binding,'job_id':job_id,'sample_id':sample_id,'query_shifts_ppm':shifts}
            if method=='recqc' and not carbon_index.index_path(self.root,binding).is_file():
                pool=self.reference_carbon(case,target)
                values=[]
                offsets=[0]
                for row in pool['records']:
                    values.extend(sorted(row['shifts_ppm']))
                    offsets.append(len(values))
                index=([row['sample_id'] for row in pool['records']],offsets,np.asarray(values,dtype=np.float64),
                       pool['eligible_context_rows'],pool['pool_sha256'])
            else:
                index=carbon_index.load_index(self.root,binding)
            rank=(recqc_carbon if method=='recqc' else carbon_index).rank_index(index,shifts,tolerance)
            if self.carbon_index_binding(self.reference_target(case,target),target)!=binding:
                raise ValueError('参考来源在筛选时发生变化。')
            return {**rank,'case':case,'binding':binding,'job_id':job_id,'sample_id':sample_id,
                    'query_shifts_ppm':shifts}
        finally:
            self.reference_rank_slots.release()

    def reference_carbon(self, case, target):
        scope=self.reference_target(case,target)
        if scope['entry'].get('entity')=='carbon_resonance':
            raise ValueError('碳谱筛选需要分子级参考')
        if scope['entry'].get('corpus_task') and not scope['definition']:
            return {'case':case,'target':target,'provider':'prepared','binding':self.carbon_index_binding(scope,target)}
        ids=self.reference_members(scope,limit=REFERENCE_CARBON_LIMIT+1)
        if len(ids)>REFERENCE_CARBON_LIMIT:
            binding=self.carbon_index_binding(scope,target)
            if carbon_index.index_path(self.root,binding).is_file():
                return {'case':case,'target':target,'provider':'prepared','binding':binding}
            raise ValueError('当前目标的参考超过 512 条，暂不能完成完整碳谱排序。')
        records=[]
        count=0
        for start in range(0,len(ids),32):
            for record in self.context_references(scope,ids[start:start+32]):
                shifts=[peak[1] for peak in record.get('carbon_rows',[])]
                if any(type(value) not in (int,float) or not math.isfinite(value) for value in shifts):
                    raise ValueError('参考碳谱含无效位移，请检查参考来源。')
                count+=len(shifts)
                if count>REFERENCE_SHIFT_LIMIT:
                    raise ValueError('当前目标的碳峰总数超过排序预算。')
                if shifts:
                    records.append({'sample_id':record['sample_id'],'shifts_ppm':shifts})
        snapshot_id,source=self.reference_source(scope)
        value={'case':case,'source_case':scope['case'],'target':target,'label_block_id':scope['block'],
               'snapshot_id':snapshot_id,'source':source,'source_kind':scope['entry'].get('source_kind','predicted'),
               'eligible_context_rows':len(ids),'records':records}
        return {**value,'pool_sha256':canonical_hash(value)}

    def reference_detail(self, case, target, sample_id, match_index=0, *, indexed=False, projection=None):
        entry=self.catalog.get(case,{})
        if projection is not None:
            if not entry.get('corpus_task') or entry.get('entity')!='molecule' or match_index!=0:
                raise ValueError('归属谱详情请求无效。')
            scope=self.reference_target(case,target)
            row_id=self.assigned_references.corpus_row(self,scope,sample_id,projection)
            catalog=self.corpus.catalog()
            record=catalog.observations(row_id)
            smiles=catalog.compound(row_id)['smiles']
            molecule=catalog.molecule(row_id)
            snapshot,source=self.reference_source(scope)
            return {**record,'sample_id':sample_id,'canonical_smiles':smiles,'canonical_isomeric_smiles':smiles,
                    'source':source,'source_kind':'predicted','role':'search','index_projection':projection,
                    'case':case,'target':target,'label_block_id':scope['block'],'snapshot_id':snapshot,
                    'molecular_properties':molecular_summary(molecule),'availability':coverage(record)[1],
                    'graph_hash':canonical_hash({'canonical_smiles':smiles,'rdkit':rdBase.rdkitVersion}),
                    'match_count':0,'match_index':0,'match_truncated':False,'occurrence':None,
                    'representative':None,'selection':None}
        if entry.get('entity')=='carbon_resonance' and (entry.get('corpus_task') or entry.get('private_carbon')):
            from . import corpus_atomic, private_atomic
            references=(private_atomic if entry.get('private_carbon') else corpus_atomic).references
            scope=self.reference_target(case,target)
            rows=references(self,scope,identity=sample_id,limit=1)
            if not rows:
                raise PermissionError('该记录不属于当前环境的参考池')
            record=rows[0]
            hits=record.pop('hits')
            if not 0<=match_index<len(hits):
                raise ValueError('匹配序号超出范围')
            snapshot,source=self.reference_source(scope)
            return {**record,'case':case,'target':target,'label_block_id':scope['block'],'snapshot_id':snapshot,'source':source,
                    'molecular_properties':molecular_summary(Chem.MolFromSmiles(record['canonical_smiles'])),
                    'availability':coverage(record)[1],'match_count':len(hits),'match_index':match_index,
                    'graph_hash':canonical_hash({'canonical_smiles':record['canonical_smiles'],'rdkit':rdBase.rdkitVersion}),
                    'match_truncated':False,'occurrence':hits[match_index],'representative':None,'selection':None}
        if not indexed and self.reference_target(case,target)['entry'].get('corpus_task'):
            bundle=self.reference_bundle(case,target)
            indexed=not any(r['sample_id']==sample_id for r in bundle['records'])
        if indexed and self.catalog.get(case, {}).get('entity')=='carbon_resonance':
            scope=self.reference_target(case,target)
            record,hits=atomic_reference.detail(self,scope,sample_id,target,match_index)
            molecule=Chem.MolFromSmiles(record['canonical_smiles'])
            if (scope['entry'].get('reference_profile') or {}).get('profile_kind') == 'carbon_frozen_context50_v1':
                snapshot,source=atomic_reference.expanded_source(self,case)
            else:
                snapshot,source=self.reference_source(self.reference_target(atomic_reference.PARENT,'OTHER'))
            return {**record,'case':case,'target':target,'label_block_id':scope['block'],
                    'snapshot_id':snapshot,'source':source,'source_kind':self.catalog[atomic_reference.PARENT]['source_kind'],
                    'graph_hash':canonical_hash({'canonical_smiles':record['canonical_smiles'],'rdkit':rdBase.rdkitVersion}),
                    'molecular_properties':molecular_summary(molecule),'availability':coverage(record)[1],
                    'match_count':len(hits),'match_index':match_index,'match_truncated':False,
                    'occurrence':hits[match_index],'representative':None,'selection':None}
        if indexed:
            scope=self.reference_target(case,target)
            ids=self.reference_members(scope,sample_id=sample_id)
            if not ids:
                raise PermissionError("该记录不属于当前目标的授权Context参考池")
            record,=self.context_references(scope,ids)
            snapshot_id,source=self.reference_source(scope)
            smiles=record.get('canonical_smiles') or record.get('canonical_isomeric_smiles')
            record={**record,'canonical_smiles':smiles,'canonical_isomeric_smiles':smiles,
                    'source':source,'source_kind':scope['entry'].get('source_kind','predicted'),
                    'label_block_id':scope['block']}
            entry,definition=scope['entry'],scope['definition']
            representative=selection=None
        else:
            bundle=self.reference_bundle(case,target)
            record=next((r for r in bundle["records"] if r["sample_id"]==sample_id),None)
            if record is None:
                raise PermissionError("该记录不属于当前目标的授权Context参考池")
            entry,definition=self.catalog[case],bundle['definition']
            snapshot_id,selection=bundle['snapshot_id'],bundle['selection']
            representative=next((r["representative"] for r in bundle["representatives"] if r["sample_id"]==sample_id),None)
        molecule=Chem.MolFromSmiles(record["canonical_smiles"])
        if molecule is None:
            raise ValueError("参考结构无法解析")
        hits=self.target_evidence(entry,target,record) if definition else {'matches':[],'truncated':False}
        if definition and not hits['matches']:
            raise ValueError('参考结构与冻结阳性标签不一致，请重新检查来源及规则版本')
        if not 0<=match_index<max(1,len(hits["matches"])):
            raise ValueError("匹配序号超出范围")
        return {**record,"molecular_properties":molecular_summary(molecule),"availability":coverage(record)[1],
                "case":case,"target":target,"snapshot_id":snapshot_id,"representative":representative,
                "graph_hash":canonical_hash({"canonical_smiles":record["canonical_smiles"],"rdkit":rdBase.rdkitVersion}),
                "match_count":len(hits["matches"]),"match_index":match_index,"match_truncated":hits["truncated"],
                "occurrence":hits["matches"][match_index] if hits["matches"] else None,"selection":selection}

    def reference_page(self, case, target, offset=0, limit=24, search=""):
        if not 0<=offset<=1000000 or not 1<=limit<=48 or len(search)>100:
            raise ValueError("参考列表分页参数无效")
        scope=self.reference_target(case,target)
        bundle=self.reference_bundle(case,target)
        binding=self.corpus_reference_binding(scope) if scope['entry'].get('corpus_task') else None
        if binding and scope['entry'].get('entity')=='carbon_resonance':
            from .corpus_atomic import references,reference_count
            rows=references(self,scope,offset=offset,limit=limit,search=search)
            total=reference_count(self,scope,search)
        elif scope['entry'].get('private_carbon'):
            from .private_atomic import references,reference_count
            rows=references(self,scope,offset=offset,limit=limit,search=search)
            total=reference_count(self,scope,search)
        elif binding:
            from .corpus_tasks import records, reference_count
            if binding.get('taxonomy_members') and not search:
                from .reference_preview import taxonomy_page
                rows=taxonomy_page(binding,scope['label'],offset=offset,limit=limit)
            else:
                rows=records(self,binding,target=scope['label'],offset=offset,limit=limit,search=search)
            total=reference_count(binding,scope['label'],search)
        else:
            rows=[r for r in bundle["records"] if search.casefold() in r["sample_id"].casefold()]
            total=len(rows)
            rows=rows[offset:offset+limit]
        rank={r["sample_id"]:r["representative"] for r in bundle["representatives"]}
        values=[]
        for record in rows:
            molecule=Chem.MolFromSmiles(record["canonical_smiles"])
            if molecule is None:
                continue
            values.append({"sample_id":record["sample_id"],"source_kind":record["source_kind"],
                           "molecular_properties":molecular_summary(molecule),"availability":coverage(record)[1],
                           "representative":rank.get(record["sample_id"]),"match_count":record.get("match_count",len(record.get("hits",[])))})
        return {"records":values,"total":total,"offset":offset,"limit":limit,"selection":bundle["selection"]}

    def system_corpus_snapshot(self):
        try:
            return corpus_custom.snapshot(self.corpus.catalog())
        except (OSError,ValueError):
            return None

    def structural_targets(self, owner, snapshot_id=None):
        source=self.system_corpus_snapshot()
        if source and snapshot_id==source['snapshot_id']:
            catalog=self.corpus.catalog()
            entry=next(item for item in self.catalog.values() if item.get('asset_kind')=='frozen_fragment412' and item.get('corpus_task'))
            values=frozen_definitions(self.store,owner)
            for item in values['items']:
                prepared=entry['binary_tasks'][item['id']]['preflight']
                by_variant={variant:targets[item['id']]['preflight']['rows']['context']
                            for variant,targets in entry['fragment_variants'].items()}
                item.update(prepared=True,context_ready=prepared['context_ready'],
                            context_support=prepared['rows']['context'],support_by_variant=by_variant)
            rule_support={}
            for target in self.library.list(owner):
                try:
                    cached=corpus_custom.cached_rule(corpus_custom.rule_root(catalog,target))
                except (OSError, ValueError):
                    continue
                if cached:
                    by_variant={}
                    for role,variant,sign,rows,_ in cached['support']:
                        if role=='train' and sign in ('present','absent'):
                            by_variant.setdefault(variant,{})[sign]=rows
                    rule_support[target['revision']]=by_variant
            return {**values,'snapshot_id':snapshot_id,'ready':True,'compilation_id':snapshot_id,
                    'rule_support':rule_support}
        if snapshot_id:
            return self.compiler.structural_index.targets(owner, snapshot_id)
        return frozen_definitions(self.store, owner)

    def bootstrap(self):
        datasets = []
        with self.lock:catalog=list(self.catalog.items())
        for case, entry in sorted(catalog,key=lambda pair:(pair[0]!='skeleton584',pair[0])):
            try:
                search_kind,search_top=reference_search.policy(self,case)
                search_policy={'kind':search_kind,'top':search_top,'max_top':reference_search.MAX_TOP,
                               'min_coverage':reference_search.DEFAULT_COVERAGE if search_kind!='category' else None}
            except (KeyError,ValueError):
                search_policy=None
            classes = []
            atomic=self.atomic_contract(case) if entry.get('entity')=='carbon_resonance' else None
            definitions=dict(zip(atomic['classes'],atomic['definitions'],strict=True)) if atomic else {}
            profile=entry.get('reference_profile',{})
            taxonomy_space=profile.get('space') if entry.get('asset_kind')=='frozen_taxonomy8_63' else None
            for i, key in enumerate(entry["classes"]):
                if entry.get('comparison') and key == '__pfn_scope_remainder__':
                    label = '比较范围内的其余类别'
                elif entry.get("target_kind")=="multilabel":
                    definition=entry["binary_tasks"][key]["definition"]
                    label=definition["alias"] or definition["id"]
                elif key in entry.get('class_labels',{}):
                    label=entry['class_labels'][key]['zh']
                elif taxonomy_space:
                    label=TAXONOMY_LABELS.get(key,key) if taxonomy_space=='broad' else '其余细类 · OTHER' if key=='OTHER' else ALIASES.get(key,key.rsplit('__',1)[-1].replace('_',' '))
                elif atomic:
                    label = ENVIRONMENT_LABELS[int(key.rsplit('_',1)[1])] if case=='carbon_CH3' else ['CH₀','CH','CH₂','CH₃'][atomic['hydrogen_count']]+' · E'+str(definitions[key]['class_index']+1).zfill(3)
                else:
                    label = ENVIRONMENT_LABELS[int(key.rsplit("_", 1)[1])] if case == "carbon_CH3" else '其余骨架 · OTHER' if case=='skeleton584' and key=='OTHER' else ALIASES.get(key, key)
                classes.append({"id": key, "label": label, "index": i,"label_is_builtin": bool(key == '__pfn_scope_remainder__' or taxonomy_space or key in ALIASES or case in TITLES and not entry.get("snapshot_id") or entry.get("target_kind")=="multilabel" and definition.get("owner")=="builtin")})
                if key in entry.get('class_labels',{}):classes[-1]['label_en']=entry['class_labels'][key]['en']
                if entry.get('target_kind')=='multilabel':classes[-1].update(revision=definition['revision'],matching=definition.get('matching','substructure_presence'),scaffold=definition.get('scaffold'),
                    fragment_nheavy=definition.get('fragment',{}).get('nheavy'),context_ready=entry['binary_tasks'][key]['preflight']['context_ready'])
            report=self.current_report(entry)
            datasets.append({"id": case, "title": entry.get("title",TITLES.get(case,case)), "classes": classes,
                "entity": entry.get('entity','molecule'),
                'atomic_task':({'hydrogen_count':atomic['hydrogen_count'],'family':atomic['family'],'contract_sha256':canonical_hash(atomic)} if atomic else None),
                "preflight": report, "snapshot": entry.get("snapshot_id",entry['block_id'] if profile else "server-inspection-20261031"),
                "source_domain": "实验谱" if entry.get("source_kind")=="experimental" else "预测谱",
                "target_kind":entry.get("target_kind","single_label"),"custom":bool(case!='fragment412' and (entry.get('comparison') or entry.get("snapshot_id") and not entry.get('corpus_task'))),
                'comparison':entry.get('comparison'),
                'reference_search':search_policy,
                'asset_kind':entry.get('asset_kind'),'formal584':case=='skeleton584' or entry.get('corpus_task',{}).get('space')=='skeleton584' and len(classes)==584,
                'reference_profile':profile or None,
                'corpus_task':entry.get('corpus_task'),
                'private_carbon':entry.get('private_carbon'),
                'fragment_preparation':({**entry['fragment_preparation'],
                    'full_run_available':self.full_fragment_selection(entry,entry['classes'])
                    and report['context_ready']} if entry.get('fragment_preparation') else None),
                'reference_name':'COCONUT / Mnova default' if entry.get('fragment_variants') else
                    self.snapshots.get('local',entry['snapshot_id']).get('name','') if entry.get('asset_kind')=='frozen_fragment412' else None,
                **({'category_paths':entry.get('category_paths',{}),'annotation_layout':entry['annotation_layout']} if entry.get('annotation_layout') else {}),
                'taxonomy':({'space':taxonomy_space,'parent_by_fine':{k:v for k,v in self.vocabularies['taxonomy']['parent_by_fine_class'].items() if k!='OTHER'},
                    'broad_classes':[{'id':k,'label':TAXONOMY_LABELS.get(k,k),'label_is_builtin':True} for k in self.vocabularies['taxonomy']['broad']['classes']]} if taxonomy_space and not entry.get('comparison') and self.vocabularies.get('status')=='recovered' else None),
                'input_protocol_sha256':canonical_hash(self.protocol),'input_format':'observed_carbon_proton_v1',
                "raw_query": True})
        from .context_policy import recommendation
        for item in datasets:
            item['context_defaults']=recommendation(item,len(item['classes']))
        formal=next((d for d in datasets if (d.get('corpus_task') or {}).get('space')=='skeleton584' and not d['corpus_task']['scope']),
                    next((d for d in datasets if d['id']=='skeleton584'),None))
        formal_ready=bool(formal and formal['preflight']['context_ready'])
        return {"datasets": datasets, "fixed_tasks":fixed_tasks(datasets), "model_pool_contract":planned_model_pool(self.models.snapshot()['models']),
            "corpus":self.corpus.status(),
            "token": self.token, "workspace_id":canonical_hash({'local_workspace':str(self.root.resolve())}), "model": "官方 TabPFN 3.0","assets":self.assets_report(),
            'starter_targets':[{k:t[k] for k in ('id','revision','alias')} for t in self.library.list('local') if t['owner']=='builtin'],
            'system_structure_defaults':structural_defaults(self),'system_corpus_reference':self.system_corpus_snapshot(),
            'rule_catalog':{'frozen_fragments':definition_summary(self.store, 'local')},
            "default_target": {"id": "builtin.skeleton584", "case":formal['id'] if formal else 'skeleton584',
                "status": "available_with_limits" if formal_ready else "build_required" if formal else "unavailable",
                "reason": '584类支持已登记；本机CPU需选择Context限量；新结构自动生成骨架标签仍未接入' if formal_ready else formal['preflight']['index']['reason'] if formal else self.vocabularies['reason']}}

    def depict(self, case, index, number=0, rule_only=False, reference_only=False):
        from rdkit import Chem
        entry = self.catalog[case]
        if not 0 <= index < len(entry["classes"]) or not 0 <= number < 6:
            raise ValueError("结构索引无效")
        if reference_only and (rule_only or entry.get('target_kind')!='multilabel'):
            raise ValueError('已知结构图只用于独立结构目标')
        if rule_only and entry.get('target_kind')=='multilabel':
            return draw_target(entry['binary_tasks'][entry['classes'][index]]['definition'])
        if entry.get('comparison'):
            target = entry['classes'][index]
            if target == '__pfn_scope_remainder__':
                return '<svg xmlns="http://www.w3.org/2000/svg" width="480" height="300"><text x="240" y="140" text-anchor="middle" fill="#343b45" font-size="24">比较范围内的其余类别</text><text x="240" y="178" text-anchor="middle" fill="#656b75" font-size="17">类别集合 · 无单一结构图</text></svg>'
            origin = entry['comparison']['source']['case']
            return self.depict(origin, self.catalog[origin]['classes'].index(target), number)
        if entry.get("entity")=="carbon_resonance" and case!="carbon_CH3":
            contract=self.atomic_contract(case)
            return environment_svg(contract['definitions'][contract['classes'].index(entry['classes'][index])])
        highlights = []
        if entry.get('fragment_variants'):
            target=entry['classes'][index]
            if not reference_only:
                return draw_target(entry['binary_tasks'][target]['definition'])
            records=self.references(case,target)
            if records:
                record=records[min(number,len(records)-1)]
                from .chemistry import display_graph
                molecule,occurrence=display_graph(self.corpus.catalog().molecule(record['row_id']),record['occurrence'])
                return draw(molecule,occurrence)
            raise ValueError('暂无合格Context参考结构')
        if entry.get('corpus_task',{}).get('space')=='coconut_taxonomy':
            records=self.references(case,entry['classes'][index])
            if records:return draw(Chem.MolFromSmiles(records[min(number,len(records)-1)]['canonical_smiles']))
            return '<svg xmlns="http://www.w3.org/2000/svg" width="480" height="300"/>'
        if entry.get('corpus_task'):
            from .corpus_tasks import directory
            from .coconut_store import readonly
            target=entry['classes'][index]
            with readonly(directory(self.corpus.catalog())/'index.sqlite') as db:
                row=db.execute('SELECT smiles FROM vocabulary WHERE space=? AND class_id=?',
                    (entry['corpus_task']['space'],target)).fetchone()
            if row and row[0]:return draw(Chem.MolFromSmiles(row[0]))
            records=self.references(case,target)
            if records:return draw(Chem.MolFromSmiles(records[min(number,len(records)-1)]['canonical_smiles']))
            return '<svg xmlns="http://www.w3.org/2000/svg" width="480" height="300"><text x="240" y="150" text-anchor="middle">OTHER</text></svg>'
        if case=='skeleton584':
            manifest=json.loads((self.data_folder(case)/'manifest.json').read_text(encoding='utf-8'))
            graph=manifest['skeleton_graphs'][entry['classes'][index]]
            if graph is None:
                return '<svg xmlns="http://www.w3.org/2000/svg" width="480" height="300"><text x="240" y="140" text-anchor="middle" fill="#343b45" font-size="26" font-weight="600">OTHER</text><text x="240" y="176" text-anchor="middle" fill="#656b75" font-size="17">其余骨架集合 · 无单一结构图</text></svg>'
            molecule=Chem.MolFromSmiles(graph)
            if molecule is None:
                return '<svg xmlns="http://www.w3.org/2000/svg" width="480" height="300"><text x="240" y="140" text-anchor="middle" fill="#343b45" font-size="20">历史骨架图未通过化学校验</text><text x="240" y="176" text-anchor="middle" fill="#656b75" font-size="17">可查看该类的真实参考化合物</text></svg>'
            return draw(molecule)
        if entry.get("snapshot_id"):
            try:records=self.references(case,entry["classes"][index])
            except ValueError:records=[]
            if records:
                record=records[min(number,len(records)-1)]
                return draw(Chem.MolFromSmiles(record["canonical_smiles"]),record.get("occurrence"))
            if entry.get("target_kind")=="multilabel" and not reference_only:
                return draw_target(entry["binary_tasks"][entry["classes"][index]]["definition"])
            return '<svg xmlns="http://www.w3.org/2000/svg" width="480" height="300"><text x="240" y="150" text-anchor="middle" fill="#7a8492" font-size="17">暂无合格Context参考结构</text></svg>'
        if case == "carbon_CH3":
            source_index = int(entry["classes"][index].rsplit("_", 1)[1])
            molecule = Chem.MolFromSmiles(ENVIRONMENTS[source_index])
            highlights = [a.GetIdx() for a in molecule.GetAtoms() if a.GetAtomMapNum() == 1]
            for atom in molecule.GetAtoms():
                atom.SetAtomMapNum(0)
        else:
            try:records = self.references(case, entry["classes"][index])
            except ValueError:records=[]
            if not records:
                return '<svg xmlns="http://www.w3.org/2000/svg" width="480" height="300"><text x="240" y="150" text-anchor="middle" fill="#656b75" font-size="17">未安装原始参考结构，请检查数据来源</text></svg>'
            if number >= len(records):raise ValueError("没有该参考结构")
            molecule = Chem.MolFromSmiles(records[number]["canonical_isomeric_smiles"])
        if molecule is None:
            raise ValueError("参考结构无法解析")
        return draw(molecule, {"atom_ids": highlights}, atom_labels={center: "CH3" for center in highlights})

    def example(self, case, targets=None):
        entry=self.catalog.get(case)
        if entry and entry.get('private_carbon'):
            from .private_atomic import example
            selected=targets or entry['classes']
            if not set(selected)<=set(entry['classes']):raise ValueError('逐碳类别不属于当前任务')
            return example(self,entry,selected)
        if entry and entry.get('corpus_task') and entry['entity']=='carbon_resonance':
            from .corpus_atomic import example
            return example(self,entry,targets or entry['classes'])
        if entry and entry.get('corpus_task'):
            from .corpus_tasks import records, external
            with self.store.connect() as db:binding=external(self.store._block(db,'local',entry['block_id']))
            examples=[]
            for target in (targets or entry['classes'])[:3]:
                selected_binding=binding
                if entry.get('fragment_variants'):
                    with self.store.connect() as db:
                        selected_binding=external(self.store._block(db,'local',entry['binary_tasks'][target]['block_id']))
                examples.extend(records(self,selected_binding,target='present' if entry.get('fragment_variants') else target,
                                        limit=1,role='evaluation'))
            examples=list({r['sample_id']:r for r in examples}.values())
            if not examples:raise ValueError('当前类别没有留出示例，请输入自己的NMR')
            return {'mode':'query','records':reference_observations(examples),'source_domain':'Mnova default · 留出流程示例'}
        if entry and entry.get('comparison'):
            return self.example(entry['comparison']['source']['case'], entry['comparison']['domain'])
        if entry and entry.get("snapshot_id"):
            source=self.snapshots.get('local',entry['snapshot_id'])['block_id']
            if entry["target_kind"]=="single_label":
                selected=targets or entry["classes"]
                if not isinstance(selected,list) or not set(selected)<=set(entry['classes']):raise ValueError('示例目标无效')
                records=self.store.reference_examples('local',entry['block_id'],targets=selected,records_block_id=source)
            else:
                records=self.store.reference_examples('local',source)
            if not records:
                raise ValueError("该参考库没有独立评估示例，请导入自己的未知NMR")
            return {"mode":"query","records":reference_observations(records[:3]),
                "source_domain":("实验谱" if entry["source_kind"]=="experimental" else "预测谱")+"·隔离评估示例"}
        folder = self.data_folder(case)
        if entry.get('entity')=='carbon_resonance':
            path=folder/'raw_query_example.json'
            if not path.is_file():raise ValueError('尚未安装逐碳输入示例；请导入自己的可观测峰表')
            return {'mode':'query','records':json.loads(path.read_text(encoding='utf-8')),
                'source_domain':'Mnova预测谱 · 逐碳原留出示例' if (entry.get('reference_profile') or {}).get('profile_kind') == 'carbon_frozen_context50_v1' else 'Mnova预测谱 · 小样本调用示例，无逐碳准确率结论'}
        if case=='skeleton584' or entry.get('asset_kind')=='frozen_taxonomy8_63':
            selected=targets or entry['classes']
            if not isinstance(selected,list) or not selected or not set(selected)<=set(entry['classes']):raise ValueError('示例目标无效')
            ids=self.store.reference_example_ids('local',entry['block_id'],role='calibration',targets=selected)
            records=self.reference_catalog.records('local',case,ids)
            if not records:raise ValueError('当前类别没有原验证示例，请导入自己的未知NMR')
            return {'mode':'query','records':reference_observations(records),
                'source_domain':'Mnova预测谱 · 原验证示例，仅作调用检查，非独立评估'}
        selected = targets or self.catalog[case]["classes"]
        if not isinstance(selected, list) or not set(selected) <= set(self.catalog[case]["classes"]):
            raise ValueError("示例目标无效")
        examples = self.store.reference_examples('local',entry['block_id'],targets=selected)
        if not examples:raise ValueError('所选类别没有独立评估示例，请导入自己的未知NMR')
        return {"mode": "query", "records": reference_observations(examples[:3]), "source_domain": "Mnova预测谱·留出示例"}

    def current_report(self, entry, targets=None, variant='full'):
        targets=entry['classes'] if targets is None else targets
        if entry.get('comparison'):
            if targets != entry['classes']:
                raise ValueError('比较任务的输出已冻结，请通过编辑比较范围创建新定义')
            task=entry.get('corpus_task',{}).get('comparison_tasks',{}).get(variant,entry['task_id'])
            return self.store.preflight('local', task)
        if entry.get('target_kind')!='multilabel':
            block=entry.get('corpus_task',{}).get('blocks',{}).get(variant,entry['block_id'])
            return self.store.target_report('local',block,targets)
        if entry.get('fragment_variants'):
            items=corpus_fragments.items(entry,variant)
            with self.store.connect() as db:
                reports={}
                for target in targets:
                    item=items[target]
                    index=self.store._readiness(db,self.store._block(db,'local',item['block_id']))
                    reports[target]={**item['preflight'],'index':index,'context_ready':index['ready'] and item['preflight']['context_ready']}
            entry={**entry,'preflight':{**entry['preflight'],'total_rows':{
                role:sum(next(iter(items.values()))['preflight']['rows'][role].values()) for role in corpus_fragments.ROLE}}}
        elif entry.get('asset_kind')=='frozen_fragment412' or entry.get('structural_preparation'):
            if entry.get('asset_kind')=='frozen_fragment412':self.fragment_index.validate_entry('local',entry)
            else:self.compiler.structural_index.validate_entry('local',entry)
            reports={}
            with self.store.connect() as db:
                for target in targets:
                    item=entry['binary_tasks'][target]
                    index=self.store._readiness(db,self.store._block(db,'local',item['block_id']))
                    reports[target]={**item['preflight'],'index':index,'context_ready':index['ready'] and item['preflight']['context_ready']}
        else:reports={t:self.store.preflight('local',entry['binary_tasks'][t]['task_id']) for t in targets}
        return {**entry['preflight'],
            'context_ready':all(r['context_ready'] for r in reports.values()),
            'indexes':{t:r['index'] for t,r in reports.items()},
            'label_support':{role:{t:{'positive':r['rows'][role]['present'],'negative':r['rows'][role]['absent'],
                'positive_groups':r['groups'][role]['present'],'negative_groups':r['groups'][role]['absent'],
                'unknown':(corpus_fragments.items(entry,variant)[t].get('unknown_rows',{}).get(role,0) if entry.get('fragment_variants')
                           else entry.get('preflight',{}).get('label_support',{}).get(role,{}).get(t,{}).get('unknown',0))}
                for t,r in reports.items()} for role in ('context','calibration','evaluation')}}

    @staticmethod
    def full_fragment_selection(entry, targets):
        return (entry.get('asset_kind')=='frozen_fragment412' and len(entry['classes'])==412
                and targets==entry['classes'])

    def selection(self, request):
        """Instant target/index readiness; independent of unknown input or model."""
        case=request.get('case')
        self.data_folder(case)
        entry=self.catalog[case]
        targets=request.get('targets')
        if not isinstance(targets,list) or not 1<=len(targets)<=584 or any(not isinstance(t,str) for t in targets) or len(set(targets))!=len(targets) or not set(targets)<=set(entry['classes']):
            raise ValueError('请选择当前任务中互不重复的目标')
        if entry.get('target_kind')=='multilabel' and len(targets)>16 and not self.full_fragment_selection(entry,targets):
            raise ValueError('结构任务可选1至16个目标，冻结片段也可按原顺序选择完整412个')
        per_class=request.get('context_per_class',0)
        from .context_policy import validate_limit, allocate_rows
        validate_limit(per_class)
        report=self.current_report(entry,targets,request.get('variant','full'))
        if entry.get('target_kind')=='multilabel':
            counts={}
            allocations={}
            for target in targets:
                support=report['label_support']['context'][target]
                allocations[target]=allocate_rows({k:support[k] for k in ('positive','negative')},per_class)
                counts[target]=allocations[target]['selected_rows']
            indexes=list(report['indexes'].values())
        else:
            allocation=allocate_rows({t:report['rows']['context'][t] for t in targets},per_class)
            allocations={'task':allocation}
            counts=allocation['counts']
            indexes=[report['index']]
        rows=sum(counts.values())
        budget_rows=max(counts.values(),default=0) if entry.get('target_kind')=='multilabel' else rows
        budget={'version':'context_rows_v3','unit':'record_row','allocations':allocations,
            'budget_adjusted':False,'warning_threshold_rows':10000,'performance_warning':rows>10000,
            'shortages':{key:a['shortages'] for key,a in allocations.items() if a['shortages']}}
        index_ready=all(i['ready'] for i in indexes)
        recipe=feature_recipe_configuration(request.get('feature_recipe'))
        source_error=''
        if recipe:
            if not feature_recipe_supports(entry,targets,recipe):
                raise ValueError('该分箱方案不支持当前任务')
            try:
                if entry.get('target_kind')=='multilabel':
                    if entry.get('fragment_variants'):
                        items=corpus_fragments.items(entry,request.get('variant','full'))
                        for target in targets:ReferenceFeatureSource(self.store,self.root,'local',case,items[target]['task_id'])
                    else:
                        from .structural_features import StructuralRecordPool,StructuralFeatureSource
                        pool=StructuralRecordPool(self.store,'local',case,compilation_id=entry.get('compilation_id'))
                        for revision in targets:StructuralFeatureSource(pool,revision)
                else:ReferenceFeatureSource(self.store,self.root,'local',case,entry['task_id'])
            except (ValueError,PermissionError,OSError) as error:source_error=str(error)
        if source_error:
            return {'case':case,'targets':targets,'support':report,'context_rows':rows,'context_counts':counts,
                'max_model_context_rows':budget_rows,'execution_budget':budget,'index_ready':index_ready,'ready':False,
                'status':'raw_reference_required','reason':source_error,
                'features':{'ready':False,'columns':[],'runtime_full_scan':False,'runtime_structure_matching':False}}
        return {'case':case,'targets':targets,'support':report,
            'context_rows':rows,'context_counts':counts,'execution_budget':budget,
            'max_model_context_rows':budget_rows,'index_ready':index_ready,'ready':report['context_ready'],
            'status':'ready' if report['context_ready'] else 'build_required' if not index_ready else 'missing_context',
            'prediction_only':corpus_custom.prediction_only(entry,targets,request.get('variant','full')),
            'reason':next((i['reason'] for i in indexes if not i['ready']),
                report.get('comparison_reason') or ('所选类别没有可用参考，请移除无参考类别或更换参考库' if not report['context_ready'] else '')),
            'features':{'ready':index_ready,'columns':[maximum_columns(recipe)] if recipe else sorted({i['columns'] for i in indexes}),
                'mode':'selected_atomic_centers' if entry.get('entity')=='carbon_resonance' and entry.get('corpus_task') else 'manual_bins' if recipe and recipe['kind']=='manual_bins_v1' else 'context_adaptive' if recipe else 'precomputed',
                'access':'indexed_center_and_parent_observations' if entry.get('entity')=='carbon_resonance' and entry.get('corpus_task') else 'indexed_observations_and_cached_context_state' if recipe else 'indexed_row_numbers_and_readonly_mmap','runtime_full_scan':False,
                'runtime_structure_matching':False,'runtime_feature_rebuild':False,
                'selected_center_encoding':bool(entry.get('entity')=='carbon_resonance' and entry.get('corpus_task')),'context_feature_fit':bool(recipe and recipe['kind']=='context_quantile_v1')}}

    def plan_configuration(self, value):
        fields={'case','targets','variant','estimators','class_strategy','code_rows','context_per_class','model_id','mode','probability_method','decision','feature_recipe'}
        if not isinstance(value,dict) or set(value)-fields:
            raise ValueError('方案只保存分析配置，不能包含未知谱表或附加字段')
        result={'variant':'full','estimators':1,'class_strategy':'native','code_rows':8,'context_per_class':0,
            'model_id':OFFICIAL_ID,'mode':'query',**value}
        case=result.get('case')
        if not isinstance(case,str) or case not in self.catalog:raise ValueError('方案的参考任务尚未登记')
        entry=self.catalog[case]
        targets=result.get('targets')
        if entry.get('target_kind')=='multilabel' and result['class_strategy']!='native':
            raise ValueError('独立片段使用逐目标二分类，不能启用用于互斥多分类的ManyClass')
        minimum=1 if entry.get('target_kind')=='multilabel' else 2
        maximum=412 if self.full_fragment_selection(entry,targets) else 16 if minimum==1 else 584
        if not isinstance(targets,list) or any(not isinstance(t,str) for t in targets) or not minimum<=len(targets)<=maximum or len(set(targets))!=len(targets) or not set(targets)<=set(entry['classes']):
            raise ValueError('请从当前任务选择有效的不同目标；单标签至少两类')
        if entry.get('comparison') and targets != entry['classes']:
            raise ValueError('比较任务的输出已冻结，请通过编辑比较范围创建新定义')
        if result['variant'] not in VARIANTS or type(result['estimators']) is not int or result['estimators'] not in (1,2,4,8,10):raise ValueError('特征或模型参数无效')
        if result['class_strategy'] not in ('native','manyclass') or type(result['code_rows']) is not int or result['code_rows'] not in (4,8,16):raise ValueError('类别处理设置无效')
        from .context_policy import validate_limit
        validate_limit(result['context_per_class'])
        if not isinstance(result['model_id'],str):raise ValueError('模型ID无效')
        if result['mode'] not in ('query','evaluation'):raise ValueError('方案输入方式无效')
        method = method_name(result.pop('probability_method', 'raw'))
        if method != 'raw':result['probability_method'] = method
        decision=decision_configuration(result.pop('decision',None))
        if corpus_custom.prediction_only(entry,targets,result['variant']) and (
                result['mode']!='query' or method!='raw' or decision and decision['method']=='official'):
            raise ValueError(corpus_custom.PREDICTION_ONLY_MESSAGE)
        if decision:
            if entry.get('target_kind')!='multilabel':raise ValueError('显式阈值目前只用于独立结构事件，单标签分类仍按最大概率')
            result['decision']=decision
        recipe=feature_recipe_configuration(result.pop('feature_recipe',None))
        if recipe:
            if not feature_recipe_supports(entry,targets,recipe):raise ValueError('该分箱方案不支持当前任务')
            result['feature_recipe']=recipe
        self.validate_model_choice(result,entry)
        return result

    def validate_model_choice(self, configuration, entry):
        model_id=configuration.get('model_id',OFFICIAL_ID)
        if model_id==OFFICIAL_ID:return
        from .specialists import compatible
        info=next((m for m in self.models.snapshot()['models'] if m['model_id']==model_id),None)
        if not info or not info.get('compatibility'):raise ValueError('所选模型尚无已验证适配器，不能自动替换成官方模型')
        kind=entry.get('target_kind','single_label')
        if kind!='multilabel':
            schema=self.store.task('local',entry['task_id'])['schema_hash']
        else:
            schema=canonical_hash(self.protocol)
        compatible(info['compatibility'],case=configuration.get('case'),entity=entry.get('entity','molecule'),
            targets=configuration.get('targets',[]),target_kind=kind,schema_hash=schema,
            protocol_hash=canonical_hash(self.protocol),variant=configuration.get('variant','full'),
            feature_recipe=configuration.get('feature_recipe'),comparison=bool(entry.get('comparison')))

    def decision_readiness(self, entry, targets, decision, variant='full'):
        decision=decision_configuration(decision)
        if decision is None:return {'ready':True,'configuration':None,'per_target':{},'fallback_targets':[]}
        if entry.get('target_kind')!='multilabel':raise ValueError('显式阈值目前只用于独立结构事件')
        if decision['method']=='fixed':return {'ready':True,'configuration':decision,'per_target':{},'fallback_targets':[]}
        items=corpus_fragments.items(entry,variant)
        per_target={t:threshold_support(self.store.preflight('local',items[t]['task_id'])) for t in targets}
        blockers=[f'{t}的Calibration超过512行预算' for t,s in per_target.items() if s['eligible'] and not s['budget_ready']]
        upstream=None
        try:upstream=upstream_manifest()
        except (ValueError,OSError,importlib.metadata.PackageNotFoundError) as error:blockers.append(str(error))
        return {'ready':not blockers,'configuration':decision,'per_target':per_target,
            'fallback_targets':[t for t,s in per_target.items() if not s['eligible']],
            'blockers':blockers,'upstream':upstream}

    def plan_material(self, configuration):
        configuration=self.plan_configuration(configuration)
        case=configuration['case'];entry=self.catalog[case]
        multi=entry.get('target_kind')=='multilabel'
        source_id=(entry.get('source_block_id') or self.snapshots.get('local',entry['snapshot_id'])['block_id']) if multi else entry['block_id']
        block_ids=[source_id,*([entry['binary_tasks'][t]['block_id'] for t in configuration['targets']] if multi else [])]
        blocks=[]
        if entry.get('fragment_variants'):
            items=corpus_fragments.items(entry,configuration['variant'])
            block_ids=[items[t]['block_id'] for t in configuration['targets']]
        elif entry.get('corpus_task'):
            block_ids=[entry['corpus_task']['blocks'][configuration['variant']]]
        with self.store.connect() as db:
            for block_id in dict.fromkeys(block_ids):
                block=self.store._block(db,'local',block_id)
                blocks.append({k:block[k] for k in ('block_id','snapshot','schema_hash','entity','matrix_sha256','rows','columns')})
                blocks[-1]['membership_sha256']=json.loads(block['manifest_json'])['index_hash']
        source={'case':case,'catalog_revision':entry.get('registry_revision') or entry.get('compilation_id'),
            'classes_sha256':canonical_hash(entry['classes']),'target_kind':entry.get('target_kind','single_label'),
            'source_kind':entry.get('source_kind','predicted'),'blocks':blocks,
            'outside_policy':'independent_binary_events' if multi else 'exclude'}
        if entry.get('comparison'):
            source.update(outside_policy='explicit_remainder', comparison=entry['comparison'], task_id=entry['task_id'])
        filenames=['features.py','store.py','context_policy.py','model.py','run_open_task.py' if multi else 'run_task.py',
            'inference_device.py','session_cache.py','worker_runtime.py','worker_daemon.py']
        if configuration['model_id']!=OFFICIAL_ID:filenames.extend(['model_registry.py','specialists.py'])
        if entry.get('comparison'):filenames.extend(['comparison_index.py','comparison_tasks.py'])
        if entry.get('corpus_task'):filenames.extend(['corpus_tasks.py','coconut_store.py'])
        if entry.get('corpus_task',{}).get('space')=='coconut_taxonomy':filenames.append('corpus_taxonomy.py')
        if entry.get('fragment_variants'):filenames.append('corpus_fragments.py')
        if entry.get('asset_kind')==corpus_custom.SYSTEM:filenames.append('corpus_custom.py')
        if blocks[0]['entity']=='carbon_resonance':
            self.atomic_contract(case)
            filenames.extend(['atomic.py','atomic_contract.py'])
            if entry.get('corpus_task'):
                filenames.append('corpus_atomic.py')
            if entry.get('private_carbon'):
                filenames.append('private_atomic.py')
        if not multi and len(configuration['targets'])>160:filenames.append('manyclass.py')
        if configuration.get('probability_method') == METHOD:filenames.append('calibration.py')
        if configuration.get('decision'):filenames.append('decisions.py')
        if configuration.get('decision',{}).get('method')=='official' and 'calibration.py' not in filenames:
            filenames.append('calibration.py')
        if configuration.get('feature_recipe'):filenames.extend(['feature_recipes.py','manual_features.py','adaptive_features.py','adaptive_reference.py','nmr_input.py','workspace.py'])
        if configuration.get('feature_recipe') and entry.get('target_kind')=='multilabel':filenames.append('structural_features.py')
        if entry.get('asset_kind')=='frozen_fragment412':filenames.extend(['fragment_index.py','fragment_rules.py'])
        if entry.get('structural_preparation'):filenames.extend(['structural_index.py','compiler.py'])
        if entry.get('prepared_fragments'):filenames.extend(['fragment_index.py','fragment_rules.py'])
        expected_code={name:file_hash(Path(__file__).resolve().parent/name) for name in filenames}
        selected=self.selection(configuration)
        blockers=[]
        expected_schema=atomic_schema_hash(self.protocol) if blocks[0]['entity']=='carbon_resonance' else canonical_hash(self.protocol)
        supported_input=blocks[0]['entity'] in ('molecule','carbon_resonance') and blocks[0]['schema_hash']==expected_schema
        if not supported_input:blockers.append('当前参考特征协议尚未通过此模型的兼容验证')
        if not selected['ready']:blockers.append(selected['reason'])
        decision_info=self.decision_readiness(entry,configuration['targets'],configuration.get('decision'),configuration['variant'])
        blockers.extend(decision_info.get('blockers',[]))
        calibration_info=calibration_eligibility(selected['support'],configuration['targets'],multilabel=multi)
        method_upstream=None
        if configuration.get('probability_method') == METHOD:
            blockers.extend(calibration_info['reasons'])
            try:method_upstream=upstream_manifest()
            except (ValueError,OSError,importlib.metadata.PackageNotFoundError) as error:blockers.append(str(error))
        if not multi and len(configuration['targets'])>160 and configuration['class_strategy']!='manyclass':blockers.append('超过160类，需要明确选择官方ManyClass')
        if configuration['mode']=='evaluation':
            report=selected['support']
            count=report.get('total_rows',{}).get('evaluation',0) if multi else sum(report['rows']['evaluation'].values())
            if not count:blockers.append('该方案没有独立评估记录')
        model=None
        try:model=self.models.require_ready(configuration['model_id'])
        except ValueError as error:blockers.append(str(error))
        snapshot=self.models.snapshot()
        if not multi and len(configuration['targets'])>160:
            info=next((m for m in snapshot['models'] if m['model_id']==configuration['model_id']),{})
            if not info.get('manyclass_ready',False):blockers.append('当前ManyClass扩展尚未通过依赖校验')
        bindings={'source':source,'expected_code':expected_code,'model':model,'input_schema_hash':blocks[0]['schema_hash'],
            'input_format':'observed_carbon_proton_v1' if supported_input else None,
            'entity':blocks[0]['entity'],'protocol_sha256':canonical_hash(self.protocol),
            'probability_policy':'raw','threshold_policy':'none'}
        if configuration.get('feature_recipe'):bindings['feature_recipe']=configuration['feature_recipe']
        if configuration.get('probability_method') == METHOD:
            bindings.update(probability_policy=METHOD,calibration_upstream=method_upstream)
        if configuration.get('decision'):
            bindings.update(threshold_policy=configuration['decision'])
            if decision_info.get('upstream'):bindings['threshold_upstream']=decision_info['upstream']
        readiness={'ready':not blockers,'blockers':blockers,'data_ready':selected['ready'],
            'model_ready':model is not None,'context_rows':selected['context_rows'],
            'model_count':len(configuration['targets']) if multi else 1,
            'reference_pool_rows':selected['support'].get('total_rows',{}).get('context',0) if multi else sum(selected['support']['rows']['context'].values()),
            'context_counts':selected['context_counts'],'runtime_full_scan':False}
        return configuration,bindings,readiness

    def describe_plan(self, plan):
        if plan['configuration'].get('input_kind')=='precomputed':
            from .matrix_plans import describe
            return describe(self.matrix_workflows,plan)
        try:
            _,current,readiness=self.plan_material(plan['configuration'])
            blockers=list(readiness['blockers'])
            stored=plan['bindings']
            if stored['source']!=current['source']:blockers.append('参考任务版本已变化，请确认后保存新版本')
            if stored['expected_code']!=current['expected_code'] or stored['protocol_sha256']!=current['protocol_sha256']:
                blockers.append('特征或推理实现已变化，请确认后保存新版本')
            if any(stored.get(k)!=current.get(k) for k in ('probability_policy','threshold_policy','calibration_upstream','threshold_upstream')):
                blockers.append('概率或阈值方法的绑定已变化，请确认后保存新版本')
            if stored['model'] is None:blockers.append('此版本尚未绑定已校验模型，请就绪后保存新版本')
            elif current['model'] is not None and stored['model']!=current['model']:blockers.append('模型版本已变化，请确认后保存新版本')
            readiness={**readiness,'ready':not blockers,'blockers':list(dict.fromkeys(blockers)),'source_available':True,'source_matches':stored['source']==current['source']}
        except (ValueError,PermissionError,KeyError,OSError) as error:
            readiness={'ready':False,'data_ready':False,'model_ready':False,'source_available':False,
                'blockers':[str(error)],'runtime_full_scan':False}
        return {**plan,'readiness':readiness}

    def save_plan(self, body, plan_id=None):
        allowed={'name','configuration','request_key','base_revision'}
        if set(body)-allowed:raise ValueError('保存方案不接受谱表、所有者或其他附加字段')
        configuration=body.get('configuration')
        if isinstance(configuration,dict) and configuration.get('input_kind')=='precomputed':
            from .matrix_plans import prepare,normalize_configuration
            configuration=normalize_configuration(configuration)
            if plan_id is None:
                previous=self.saved_plans.created('local',body.get('name'),configuration,body.get('request_key'))
                if previous:return self.describe_plan(previous)
            configuration,bindings=prepare(self.matrix_workflows,configuration)
        else:
            configuration,bindings,_=self.plan_material(configuration)
        plan=self.saved_plans.save('local',name=body.get('name'),configuration=configuration,bindings=bindings,
            request_key=body.get('request_key'),plan_id=plan_id,base_revision=body.get('base_revision'))
        return self.describe_plan(plan)

    def list_plans(self, *, archived=False, query='', limit=50, offset=0):
        result=self.saved_plans.list('local',archived=archived,query=query,limit=limit,offset=offset)
        return {**result,'items':[self.describe_plan(p) for p in result['items']]}

    def check_plan_reference(self, request):
        reference=request.get('plan_ref')
        if reference is None:return None
        if not isinstance(reference,dict) or set(reference)!={'id','revision'}:raise ValueError('保存方案引用无效')
        plan=self.saved_plans.get('local',reference['id'],reference['revision'])
        configuration=self.plan_configuration({k:request[k] for k in ('case','targets','variant','estimators','class_strategy','code_rows','context_per_class','model_id','mode','probability_method','decision','feature_recipe') if k in request})
        if plan['configuration']!=configuration:raise ValueError('当前设置与所引方案版本不同，请另存方案或移除旧引用')
        described=self.describe_plan(plan)
        if not described['readiness']['ready']:raise ValueError('；'.join(described['readiness']['blockers']))
        return {'id':plan['id'],'revision':plan['revision'],'name':plan['name'],'number':plan['number']}

    def preview(self, request):
        saved_plan=self.check_plan_reference(request)
        case = request.get("case")
        self.data_folder(case)
        entry=self.catalog[case]
        if entry.get('target_kind')=='multilabel' and request.get('class_strategy','native')!='native':
            raise ValueError('独立片段使用逐目标二分类，不能启用用于互斥多分类的ManyClass')
        self.validate_model_choice(request,entry)
        decision=decision_configuration(request.get('decision'))
        recipe=feature_recipe_configuration(request.get('feature_recipe'))
        targets = request.get("targets")
        if not isinstance(targets, list) or any(not isinstance(t, str) for t in targets):
            raise ValueError("请选择要预测的类别")
        selected=self.selection(request)
        if not selected['ready']:raise ValueError(selected['reason'])
        if selected.get('prediction_only') and (request.get('mode','query')!='query'
                or method_name(request.get('probability_method','raw'))!='raw' or decision and decision['method']=='official'):
            raise ValueError(corpus_custom.PREDICTION_ONLY_MESSAGE)
        multi=entry.get("target_kind")=="multilabel"
        manyclass=not multi and len(targets)>160
        if multi:
            report=selected['support']
            items=corpus_fragments.items(entry,request.get('variant','full'))
            source=items[targets[0]]['block_id'] if entry.get('fragment_variants') else (
                entry.get('source_block_id') or self.snapshots.get('local',entry['snapshot_id'])['block_id'])
            plan={"owner":"local","snapshot_id":entry["snapshot_id"],"targets":targets,
                "source_block_id":source,
                "binary_tasks":{r:items[r] for r in targets},"target_kind":"multilabel",
                "variant":request.get("variant","full"),"estimators":request.get("estimators",1),"device":"auto"}
            if entry.get('fragment_variants'):plan['corpus_fragment_revision']=entry['corpus_task']['revision']
            if decision:plan['decision']=decision
            if request.get('context_per_class',0):plan['context_per_class']=request['context_per_class']
            if recipe:
                plan.update(feature_recipe=recipe,reference_case=case)
                if case=='fragment412':plan['reference_compilation_id']=entry['compilation_id']
            task_id=canonical_hash(plan)
            plan_folder=self.store.root/"plans"
            plan_folder.mkdir(exist_ok=True)
            atomic_json(plan_folder/(task_id+".json"),plan)
        else:
            block=entry.get('corpus_task',{}).get('blocks',{}).get(request.get('variant','full'),entry['block_id'])
            task_id = entry.get('corpus_task',{}).get('comparison_tasks',{}).get(request.get('variant','full'),entry['task_id']) if entry.get('comparison') else self.store.create_subset(owner="local", block_id=block, targets=targets)
            report = self.store.preflight("local", task_id)
        if len(targets) > 584 or not report["context_ready"]:
            raise ValueError("当前模型不支持该类别集合，或参考集中缺少类别")
        strategy=request.get('class_strategy','native')
        code_rows=request.get('code_rows',8)
        per_class=request.get('context_per_class',0)
        if strategy not in ('native','manyclass') or type(code_rows) is not int or code_rows not in (4,8,16):
            raise ValueError('类别扩展设置无效')
        if manyclass and strategy!='manyclass':
            raise ValueError('超过160类，请明确选择官方ManyClass；不会截断类别')
        from .context_policy import validate_limit
        validate_limit(per_class)
        selection=None if entry.get('target_kind')=='multilabel' else self.store.context_selection('local',task_id,per_class)
        if manyclass:
            from .manyclass import verify_dependencies
            verify_dependencies()
        variant = request.get("variant", "full")
        if variant not in VARIANTS or request.get("estimators", 1) not in (1, 2, 4, 8, 10):
            raise ValueError("特征或模型参数无效")
        mode = request.get("mode", "query")
        if mode == "query":
            if entry.get("entity")=="carbon_resonance":
                if self.store.task('local',task_id)['schema_hash']!=atomic_schema_hash(self.protocol):raise ValueError('逐碳协议与已登记任务不匹配')
                ids,x,row_mapping=encode_atomic_records(request.get('records'),self.protocol,self.atomic_count(case))
            elif recipe:
                records=validate_nmr_records(request.get('records'));ids=[r['sample_id'] for r in records];x=records
            else:
                ids, x = encode_nmr_records(request.get("records"), self.protocol)
            if len(ids) > 128:
                raise ValueError("当前本地批次上限为128个样本，请拆分批次")
            input_count = len(x)
        elif mode == "evaluation":
            input_count = report["total_rows"]["evaluation"] if entry.get("target_kind")=="multilabel" else sum(report["rows"]["evaluation"].values())
            if not input_count:
                raise ValueError("所选类别没有独立评估记录")
            if entry.get('corpus_task') and entry['entity']=='carbon_resonance' and input_count>4096:
                raise ValueError('当前选择的留出峰超过本机批量评估范围，请缩小类别范围或加载留出示例')
        else:
            raise ValueError("输入方式无效")
        if recipe and mode=='evaluation' and input_count>4096:raise ValueError('动态特征每个数据角色最多4096行，请拆分任务')
        models=self.models.snapshot()
        method=method_name(request.get('probability_method','raw'))
        decision_info=self.decision_readiness(entry,targets,decision,variant)
        if not decision_info['ready']:raise ValueError('；'.join(decision_info['blockers']))
        calibration_info=calibration_eligibility(report,targets,multilabel=entry.get('target_kind')=='multilabel')
        if method == METHOD:
            if not calibration_info['available']:raise ValueError('；'.join(calibration_info['reasons']))
            calibration_info['upstream']=upstream_manifest()
        official=next((m for m in models['models'] if m['model_id']==request.get('model_id',OFFICIAL_ID)),None)
        if official is None:raise ValueError('所选模型尚未登记')
        input_details=describe_nmr_records(request['records']) if mode=='query' and entry.get('entity')!='carbon_resonance' else None
        if recipe and input_details:
            for warning in input_details['warnings']:
                if warning['code']=='outside_fixed_grid':
                    warning['message']=('存在常用范围外位移，原值保留在峰表。特征按当前分箱规则处理，不按峰图范围裁剪。' if recipe['kind']=='manual_bins_v1' else
                        '存在配置范围外位移：动态方案将其单独计入上下溢出箱，不会剪裁到端点箱。')
        return {"task_id": task_id, 'feature_recipe':recipe, "support": report, "input_count": input_count, "ready": official['ready'],'saved_plan':saved_plan,
            'input_ready':True,'model_ready':official['ready'],'model_blockers':[] if official['ready'] else [official['reason']],
            "raw_probabilities": method=='raw', "calibration_fitted": False, "target_kind":entry.get("target_kind","single_label"),
            'probability_method':method,'calibration':calibration_info,
            'decision':decision_info,
            "binary_model_calls":len(targets) if entry.get("target_kind")=="multilabel" else 1,
            'class_strategy':'manyclass' if manyclass else 'native','code_rows':code_rows if manyclass else None,
            'context_selection':selection,
            'execution_budget':selected['execution_budget'],
            'query_row_mapping':row_mapping if mode=='query' and entry.get('entity')=='carbon_resonance' else None,
            'input_observations':input_details['samples'] if input_details else None,
            'input_warnings':input_details['warnings'] if input_details else [],
            "context_rows_by_target":selected['context_counts'] if multi else None,
            "entity": entry.get("entity","molecule")}

    @staticmethod
    def request_digest(request):
        value={k:v for k,v in request.items() if k!='request_key'}
        decision=decision_configuration(value.pop('decision',None))
        if decision:value['decision']=decision
        if value.get('probability_method')=='raw':value.pop('probability_method')
        recipe=feature_recipe_configuration(value.pop('feature_recipe',None))
        if recipe:value['feature_recipe']=recipe
        for key,default in {'model_id':OFFICIAL_ID,'class_strategy':'native','code_rows':8,'context_per_class':0,
            'mode':'query','variant':'full','estimators':1,'title':'自定义预测任务'}.items():
            value.setdefault(key,default)
        return canonical_hash(value)

    def existing_request(self, request, digest):
        """Called with the job lock. Replays do not revalidate or rerun old plans."""
        for previous in self.jobs.values():
            if previous.get('input_kind')=='precomputed':continue
            if previous.get('request_key')!=request['request_key']:continue
            matches=previous.get('request_digest')==digest if previous.get('request_schema_version')==2 else False
            if previous.get('request_schema_version')!=2:
                raw={k:v for k,v in request.items() if k!='request_key'}
                if raw.get('feature_recipe') is None:raw.pop('feature_recipe',None)
                if 'decision' in raw and decision_configuration(raw['decision']) is None:raw.pop('decision')
                defaults={'model_id':OFFICIAL_ID,'class_strategy':'native','code_rows':8,'context_per_class':0,'probability_method':'raw'}
                optional=[k for k,v in defaults.items() if k in raw and raw[k]==v]
                # Only neutral defaults introduced after the old UI may be removed.
                # Matching the original stored hash proves the old body unchanged.
                for count in range(len(optional)+1):
                    for omitted in itertools.combinations(optional,count):
                        candidate={k:v for k,v in raw.items() if k not in omitted}
                        if canonical_hash(candidate)==previous.get('request_digest'):
                            matches=True;break
                    if matches:break
            if not matches:raise ValueError('同一请求标识的配置不同，请重新检查输入')
            return self.public_job(previous)
        return None

    def submit(self, request):
        key = request.get("request_key")
        if not isinstance(key, str) or not 1 <= len(key) <= 100:
            raise ValueError("运行请求标识无效")
        digest=self.request_digest(request)
        with self.lock:
            existing=self.existing_request(request,digest)
            if existing:return existing
        preview = self.preview(request)
        with self.lock:
            existing=self.existing_request(request,digest)
            if existing:return existing
            if self.fragment_preparations.active() or getattr(self,'task_preparations',None) and self.task_preparations.active():raise PreparationBusy('正在准备结构任务索引，请完成或取消后再运行模型')
            binding=self.models.require_ready(request.get('model_id',OFFICIAL_ID))
            if request.get('model_id',OFFICIAL_ID)!=OFFICIAL_ID:binding={**binding,'task_case':request['case']}
            job_id = uuid.uuid4().hex
            folder = self.jobs_root / job_id
            folder.mkdir()
            job = {"id": job_id, "request_key": key, "request_digest": digest, "request_schema_version":2,"status": "queued", "created_at": time.time(),
                "title": str(request.get("title", "自定义预测任务"))[:100], "task_id": preview["task_id"], "case": request["case"],
                "mode": request.get("mode", "query"), "targets": request["targets"], "input_count": preview["input_count"],
                "variant": request.get("variant", "full"), "estimators": request.get("estimators", 1)}
            job.update(class_strategy=request.get('class_strategy','native'),code_rows=request.get('code_rows',8),
                context_per_class=request.get('context_per_class',0),context_selection=preview['context_selection'])
            recipe=feature_recipe_configuration(request.get('feature_recipe'))
            if recipe:
                job['feature_recipe']=recipe
                atomic_json(folder/'feature_recipe.json',recipe)
            job['model_id']=request.get('model_id',OFFICIAL_ID)
            job['probability_method']=request.get('probability_method','raw')
            if decision_configuration(request.get('decision')):job['decision']=decision_configuration(request['decision'])
            if preview.get('saved_plan'):
                saved=preview['saved_plan']
                job['plan_ref']={k:saved[k] for k in ('id','revision')}
                job['saved_plan']={k:saved[k] for k in ('name','number')}
            job["target_kind"]=preview["target_kind"]
            job['model_binding']=binding
            if job['model_id']!=OFFICIAL_ID:atomic_json(folder/'model_binding.json',binding)
            if job["mode"] == "query":
                atomic_json(folder / "query.json", request["records"])
            self.jobs[job_id] = job
            self.save(job)
            self.executor.submit(self.execute, job_id)
            return self.public_job(job)

    def save(self, job):
        atomic_json(self.jobs_root / job["id"] / "job.json", job)

    def validate_import(self, payload):
        payload=dict(payload)
        archive_token=payload.pop('source_archive_token',None)
        capture=self.source_archives.pin('local',archive_token,payload) if archive_token else None
        checked=self.snapshots.validate("local",payload)
        preview_id=canonical_hash({'snapshot_id':checked['snapshot_id'],'sources':self.source_archives._summary_files(capture['files'],'staged'),
                                   'settings':capture['settings']}) if capture else checked['snapshot_id']
        with self.lock:
            self.pending_imports={key:value for key,value in self.pending_imports.items() if time.monotonic()-value[0]<900}
            if len(self.pending_imports)>=3:
                self.pending_imports.pop(next(iter(self.pending_imports)))
            self.pending_imports[preview_id]=(time.monotonic(),checked,capture)
        return {"preview_id":preview_id,"report":checked["metadata"]["report"],
            "source_archive":self.source_archives._summary_files(capture['files'],'staged') if capture else {'status':'not_provided','files':[]},
            "name":checked["metadata"]["name"],"preview":[{k:r[k] for k in ("sample_id","canonical_smiles","role","labels")} for r in checked["records"][:20]]}

    def commit_import(self, request):
        with self.lock:
            pending=self.pending_imports.get(request.get("preview_id"))
        if pending is None or time.monotonic()-pending[0]>900:
            raise ValueError("导入预览已过期，请重新检查文件")
        accepted=request.get("accept_valid_only") is True
        capture=pending[2] if len(pending)>2 else None
        intent=self.source_archives.prepare('local',pending[1],capture,accepted) if capture else None
        snapshot=self.snapshots.commit("local",pending[1],accepted)
        if intent and not self.source_archives.publish('local',intent):
            raise ValueError('参考已保存，原文件登记尚未完成。请重试同一提交。')
        return snapshot

    def prepare_reference_files(self, body):
        result=self.reference_files.prepare('local',body)
        if result.get('valid'):
            files=[];columns={}
            for usage in ('structure','nmr'):
                source=self.reference_files.source('local',body[usage]['preview_id'],usage)
                files.append({'usage':usage,'source_name':source['name'],'format':source['kind'],'data':source['data']})
                table=self.reference_files._structure_table(source,body[usage]['options']) if usage=='structure' else self.reference_files.inputs.table(source,body[usage]['options'],annotations=True)
                columns[usage]=table[2]
            result.update(self.source_archives.stage('local',files,result['payload'],columns=columns))
        return result

    def compile_private_carbon(self, request):
        from .private_atomic import prepare
        entry,reused=prepare(self,'local',request)
        case='custom.'+entry['compilation_id']
        with self.lock:self.catalog[case]=entry
        return {'case':case,'reused':reused,'entry':{**entry,'preflight':self.current_report(entry)}}

    def compile_task(self, request):
        if not request.get('label_field') and request.get('snapshot_id')==(
                self.system_corpus_snapshot() or {}).get('snapshot_id') and request.get('snapshot_id'):
            configuration=self.task_preparations.normalize_request({**request,'request_key':'compose-cached'})
            catalog,snapshot,defs,frozen=self.task_preparations.corpus_request('local',configuration)
            entry=corpus_custom.compile_rules(self.store,catalog,snapshot['snapshot_id'],defs,configuration['title'],
                None,[d['id'] for d in frozen],cached_only=True)
            case='custom.'+entry['compilation_id']
            with self.lock:self.catalog[case]=entry
            return {'case':case,'entry':{**entry,'preflight':self.current_report(entry)},
                    'prediction_only':corpus_custom.prediction_only(entry,entry['classes'],'full')}
        if request.get('comparison_domain') is not None:
            if not request.get('label_field') or request.get('target_revisions') or request.get('prepared_fragments') is not None:
                raise ValueError('类别比较只能使用已有标签字段')
            annotation = self.snapshots.annotation_catalog('local',request.get('snapshot_id'),request['label_field'])
            domain, focus = request['comparison_domain'], request.get('annotation_targets')
            known = {c['id'] for c in annotation['classes']}
            if (not isinstance(domain,list) or not isinstance(focus,list) or
                any(not isinstance(c,str) for c in [*domain,*focus]) or
                not 1 <= len(focus) < len(domain) <= 584 or len(set(domain))!=len(domain) or len(set(focus))!=len(focus) or
                not set(focus)<=set(domain)<=known):
                raise ValueError('请选择至少一个目标及明确的其余类别；比较范围必须包含全部目标')
            source_entry = self.compiler.compile('local',request['snapshot_id'],label_field=request['label_field'],
                title=str(request.get('title') or '类别参考')[:85]+' · 源类别',annotation_targets=[c['id'] for c in annotation['classes']],annotation_layout=request.get('annotation_layout'))
            source_case = 'custom.'+source_entry['compilation_id']
            with self.lock:self.catalog[source_case]=source_entry
            return self.create_comparison({'source_case':source_case,'focus':request.get('annotation_targets'),
                'domain':request['comparison_domain'],'title':request.get('title')})
        entry=self.compiler.compile("local",request.get("snapshot_id"),label_field=request.get("label_field"),
            target_revisions=request.get("target_revisions"),title=request.get("title"),
            annotation_targets=request.get('annotation_targets'),annotation_layout=request.get('annotation_layout'),
            prepared_fragments=request.get('prepared_fragments'))
        case="custom."+entry["compilation_id"]
        with self.lock:
            self.catalog[case]=entry
        return {"case":case,"entry":entry}

    def create_comparison(self, request):
        with self.lock:
            case, entry = self.comparisons.create('local', self.catalog, request)
            self.catalog[case] = entry
        return {'case': case, 'entry': entry, 'support': self.current_report(entry), 'runtime_full_scan': False}

    def annotation_image(self, snapshot_id, field, class_id):
        catalog=self.snapshots.annotation_catalog('local',snapshot_id,field)
        category=next((c for c in catalog['classes'] if c['id']==class_id),None)
        if category is None:
            raise ValueError('类别不属于该字段')
        if not category['representative_id']:
            return '<svg xmlns="http://www.w3.org/2000/svg" width="480" height="300"><text x="240" y="150" text-anchor="middle" fill="#657181" font-size="18">暂无Context参考结构</text></svg>'
        record=self.snapshots.records('local',snapshot_id,[category['representative_id']])[0]
        if record['role']!='context' or record['labels'].get(field)!=class_id:
            raise ValueError('类别示例与冻结Context标签不一致')
        return draw(Chem.MolFromSmiles(record['canonical_smiles']))

    def import_example(self):
        path=self.root/"data/server_inspection_20261031/big_subset/raw_records.json"
        if not path.is_file():raise ValueError('当前项目未安装练习参考库。请导入自己的参考数据，或按说明安装来源样本。')
        raw=json.loads(path.read_text(encoding="utf-8"))
        return {"name":"练习参考库 · 预测谱","source_kind":"predicted","source":"COCONUT / Mnova，原始取样快照2026-10-31",
            "split_policy":"provided","seed":20261101,"records":[{"sample_id":r["sample_id"],"smiles":r["canonical_isomeric_smiles"],
                "carbon_rows":r["carbon_rows"],"proton_rows":r["proton_rows"],"role":r["role"],"labels":{"natural_product_class":r["label"]}} for r in raw]}

    def public_job(self, job):
        result = {k: v for k, v in job.items() if k not in {"request_key", "request_digest"}}
        process = self.processes.get(job["id"])
        result["worker_alive"] = bool(process and process.poll() is None)
        progress = self.jobs_root / job["id"] / "output/progress.json"
        if progress.exists():
            try:
                result["progress"] = json.loads(progress.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                pass
        return result

    def run_history(self, query):
        from .run_history import page
        allowed={'q','status','case','model','missing_model','limit','offset'}
        if set(query)-allowed or any(len(v)!=1 for v in query.values()):raise ValueError('运行记录查询字段无效')
        missing=query.get('missing_model',['0'])[0]
        if missing not in ('0','1'):raise ValueError('未登记模型筛选无效')
        # Take a small-metadata snapshot under the existing owned Job lock. No
        # per-Job public_job() call, progress/output file read, or model execution.
        with self.lock:
            jobs=[{**j} for j in self.jobs.values()]
        catalog={key:{**entry,'title':entry.get('title') or TITLES.get(key,key)} for key,entry in self.catalog.items()}
        try:limit,offset=int(query.get('limit',['25'])[0]),int(query.get('offset',['0'])[0])
        except ValueError:raise ValueError('运行记录分页参数无效') from None
        result=page(jobs,catalog,self.models.snapshot()['models'],query=query.get('q',[''])[0],
            status=query.get('status',[''])[0],case=query.get('case',[''])[0],model=query.get('model',[''])[0],
            missing_model=missing=='1',limit=limit,offset=offset)
        return {**result,'workspace_id':canonical_hash({'local_workspace':str(self.root.resolve())})}

    def execute(self, job_id):
        job = self.jobs[job_id]
        if job['status']=='cancelled':return
        if getattr(self,'matrix_workflows',None):self.matrix_workflows.runtime.release()
        folder = self.jobs_root / job_id
        structural=job.get("target_kind")=="multilabel"
        command = [sys.executable, "-m", "pfn_nmr.run_open_task" if structural else "pfn_nmr.run_task", "--store", str(self.store.root), "--plan-id" if structural else "--task-id", job["task_id"],
            "--protocol", str(self.root / "configs/features/historical_2662.json"), "--checkpoint", str(self.root / job['model_binding']['checkpoint_path']),
            "--output", str(folder / "output"), "--threads", "2", "--estimators", str(job["estimators"]), "--variant", job["variant"]]
        if job.get('feature_recipe'):command+=['--feature-recipe',str(folder/'feature_recipe.json'),'--reference-case',job['case']]
        if job.get('model_id',OFFICIAL_ID)!=OFFICIAL_ID:command+=['--model-binding',str(folder/'model_binding.json')]
        if job["mode"] == "query":
            command += ["--query-json", str(folder / "query.json")]
        if not structural:
            command += ['--class-strategy',job.get('class_strategy','native'),'--code-rows',str(job.get('code_rows',8)),
                        '--context-per-class',str(job.get('context_per_class',0)),
                        '--probability-method',job.get('probability_method','raw')]
        environment = {**os.environ, "PYTHONPATH": str(self.root / "src"), "PYTHONUTF8": "1", "TABPFN_DISABLE_TELEMETRY": "1",
            "HF_HUB_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1", "OMP_NUM_THREADS": "2", "MKL_NUM_THREADS": "2"}
        process_holder=[]
        try:
            if job.get('plan_ref'):
                self.check_plan_reference({**{k:job[k] for k in ('case','targets','variant','estimators','class_strategy','code_rows','context_per_class','model_id','mode','probability_method','decision','feature_recipe') if k in job},'plan_ref':job['plan_ref']})
            self.models.resolve_binding(job['model_binding'])
            def on_start(process,reused):
                with self.lock:
                    if job['status']=='cancelled':raise RuntimeError('Job was cancelled before dispatch')
                    process_holder.append(process);self.processes[job_id]=process
                    job.update(status='running',started_at=time.time(),runtime={'mode':'retained_worker' if self.runtime.settings['keep_alive'] else 'isolated_worker','pid':process.pid,'worker_reused':reused})
                    self.save(job)
            report=self.runtime.run(job_id,command,environment,on_start)
            with self.lock:
                job['runtime']=report
                if job['status']=='cancelling':
                    if process_holder:process_holder[0].wait(timeout=10)
                    job['status']='cancelled'
                elif job['status']!='cancelled':
                    if not (folder/'output/result.json').exists():raise ValueError('Worker did not publish a result')
                    job['status']='succeeded'
                job['finished_at']=time.time();self.save(job)
        except Exception as error:
            with self.lock:
                if job['status'] in ('cancelling','cancelled'):
                    if process_holder and process_holder[0].poll() is None:
                        process_holder[0].terminate();process_holder[0].wait(timeout=10)
                    job.update(status='cancelled',finished_at=time.time())
                else:job.update(status='failed',error=str(error),finished_at=time.time())
                self.save(job)
        finally:
            with self.lock:self.processes.pop(job_id,None)

    def runtime_report(self):
        value=self.runtime.snapshot()
        if getattr(self,'matrix_workflows',None):
            other=self.matrix_workflows.runtime.snapshot()
            if other.get('state') in ('ready','running'):value=other
        with self.lock:
            active=next((j['id'] for j in self.jobs.values() if j['status'] not in TERMINAL),None)
        return {**value,'active_job':active or value['active_job'],'controls_ready':active is None}

    def configure_runtime(self,body):
        with self.lock:
            if any(j['status'] not in TERMINAL for j in self.jobs.values()):raise RuntimeBusy('当前有排队或运行中的任务，请完成或取消后再调整')
            self.runtime.configure(body)
            if getattr(self,'matrix_workflows',None):self.matrix_workflows.runtime.configure(body)
        return self.runtime_report()

    def release_runtime(self):
        with self.lock:
            if any(j['status'] not in TERMINAL for j in self.jobs.values()):raise RuntimeBusy('当前有排队或运行中的任务，释放内存不会取消这些任务')
            self.runtime.release()
            if getattr(self,'matrix_workflows',None):self.matrix_workflows.runtime.release()
        return self.runtime_report()

    def cancel(self, job_id):
        with self.lock:
            job = self.jobs[job_id]
            if job["status"] not in TERMINAL:
                process = self.processes.get(job_id)
                if process and process.poll() is None:
                    job["status"] = "cancelling"
                    process.terminate()
                else:
                    job.update(status="cancelled", finished_at=time.time())
                self.save(job)
            return self.public_job(job)

    def decision_source(self, owner, job_id):
        if owner != 'local':
            raise PermissionError('当前本地运行不属于该用户')
        with self.lock:
            job=json.loads(json.dumps(self.jobs[job_id]))
        if job.get('input_kind')=='precomputed':raise ValueError('预计算运行请使用专用结果页面和JSON或CSV导出')
        if job.get('id') != job_id or job.get('owner','local') != owner:
            raise PermissionError('无权读取该运行')
        if job.get('status') != 'succeeded':
            raise ValueError('只能判读成功完成的运行')
        folder=(self.jobs_root/job_id/'output').resolve()
        if not folder.is_relative_to(self.jobs_root.resolve()):
            raise ValueError('原运行工件路径无效')
        def read(name):
            path=(folder/name).resolve()
            if not path.is_relative_to(folder):raise ValueError('原运行工件路径无效')
            with path.open('rb') as stream:data=stream.read(MAX_ARTIFACT_BYTES+1)
            if len(data)>MAX_ARTIFACT_BYTES:raise ValueError('原运行工件超出判读预算')
            return data
        return job,read('result.json'),read('predictions.npz')

    def result(self, job_id):
        if self.jobs.get(job_id,{}).get('input_kind')=='precomputed':return self.matrix_workflows.result(job_id)
        with self.lock:
            job=json.loads(json.dumps(self.jobs[job_id]))
        if job['status'] != 'succeeded':
            raise ValueError('该运行尚未成功完成')
        folder=self.jobs_root/job_id/'output'
        result=json.loads((folder/'result.json').read_text(encoding='utf-8'))
        if job.get('model_id',OFFICIAL_ID)!=OFFICIAL_ID:
            model=result.get('model',{})
            if (model.get('model_id')!=job['model_id'] or model.get('checkpoint_sha256')!=job['model_binding']['expected_sha256'] or
                model.get('binding')!=job['model_binding'] or model.get('weight_kind')!=job['model_binding']['weight_kind']):
                raise ValueError('结果中的模型与原运行实际绑定不一致')
        recipe=feature_recipe_configuration(job.get('feature_recipe'))
        fitted=result.get('feature_recipe')
        if recipe and job.get('target_kind')=='multilabel':
            from .structural_features import validate_result
            validate_result(fitted,job,result,result.get('specification'))
        elif recipe:
            if not isinstance(fitted,dict) or fitted.get('configuration')!=recipe or not isinstance(fitted.get('protocol'),dict):
                raise ValueError('动态特征结果与原运行配置不一致')
            if recipe['kind']=='manual_bins_v1':
                from .manual_features import validate_state
                validate_state(fitted['protocol'],current=False)
            protocol=fitted['protocol'];digest=canonical_hash(protocol)
            if (protocol.get('configuration')!=recipe or protocol.get('fit_role')!='context' or
                canonical_hash({k:v for k,v in protocol.items() if k!='state_sha256'})!=protocol.get('state_sha256') or
                fitted.get('protocol_sha256')!=digest or result.get('feature_state',{}).get('schema_hash')!=digest or
                fitted.get('source',{}).get('case')!=job['case'] or fitted.get('source',{}).get('task_id')!=job['task_id'] or
                fitted.get('query_refit') is not False):
                raise ValueError('动态特征状态、来源或协议摘要与本次运行不一致')
        elif fitted is not None:raise ValueError('原运行未选择动态特征，结果来源不一致')
        classes=result.get('classes')
        if result.get('status')!='passed' or not isinstance(classes,list) or not classes or any(not isinstance(c,str) or not c.strip() for c in classes) or len(set(classes))!=len(classes) or classes!=job.get('targets'):
            raise ValueError('结果与原运行的状态或目标顺序不一致')
        rows=result.get('rows')
        if type(rows) is not int or rows<=0 or rows!=job.get('input_count'):
            raise ValueError('结果行数与原运行不一致')
        with np.load(folder/'predictions.npz',allow_pickle=False) as predictions:
            ids,columns,probabilities=predictions['sample_ids'],predictions['classes'],predictions['probabilities']
            if columns.ndim!=1 or columns.dtype.kind!='U' or columns.tolist()!=classes:
                raise ValueError('概率矩阵的目标顺序与结果不一致')
            if ids.ndim!=1 or ids.dtype.kind!='U' or len(ids)!=rows or len(set(ids.tolist()))!=rows or any(not i.strip() for i in ids.tolist()):
                raise ValueError('概率矩阵的样品标识或行数无效')
            shape=(rows,len(classes))
            def checked_probability(value):
                if value.shape!=shape or value.dtype.kind not in 'fiu' or not np.isfinite(value).all() or (value<0).any() or (value>1).any():
                    raise ValueError('概率矩阵形状或数值无效')
                return value
            checked_probability(probabilities)
            raw=checked_probability(predictions['raw_probabilities']) if result.get('calibration_fitted') else None
            decisions=None
            if result.get('decisions'):
                decisions=predictions['decisions']
                if decisions.shape!=shape or decisions.dtype.kind not in 'iu' or not np.isin(decisions,[0,1]).all():
                    raise ValueError('结构判定矩阵形状或数值无效')
                per_target=result['decisions'].get('per_target',{})
                if set(per_target)!=set(classes) or any(type(per_target[c].get('threshold')) not in (int,float) or not np.isfinite(per_target[c]['threshold']) or not 0<=per_target[c]['threshold']<=1 for c in classes):
                    raise ValueError('结构判定线与目标不一致')
                if not np.array_equal(decisions,probabilities.astype(np.float64)>=np.asarray([per_target[c]['threshold'] for c in classes],dtype=np.float64)):
                    raise ValueError('结构判定与原概率及判定线不一致')
            result['predictions']=[dict(sample_id=str(ids[i]),probabilities=probabilities[i].tolist(),
                **({'raw_probabilities':raw[i].tolist()} if raw is not None else {}),
                **({'decisions':decisions[i].astype(int).tolist()} if decisions is not None else {})) for i in range(rows)]
        if job.get('mode')=='query':
            records=json.loads((self.jobs_root/job_id/'query.json').read_text(encoding='utf-8'))
            if not isinstance(records,list) or any(not isinstance(r,dict) or not isinstance(r.get('sample_id'),str) for r in records):
                raise ValueError('原运行的输入样品标识无效')
            record_ids=[r['sample_id'] for r in records]
            if len(set(record_ids))!=len(record_ids):raise ValueError('原运行的输入样品重复')
            mapping=result.get('query_row_mapping')
            if self.catalog.get(job['case'],{}).get('entity')=='carbon_resonance':
                contract=carbon_task_contract(self.store,'local',self.store.task('local',job['task_id']),self.protocol)
                validate_query_mapping(records,mapping,ids.tolist(),result.get('query_encoder'),contract)
            elif record_ids!=ids.tolist():raise ValueError('结果行与原输入样品不一致')
        result['job_id']=job_id
        result['model_binding']=job.get('model_binding')
        result['plan_ref']=job.get('plan_ref')
        if job.get('runtime'):result['runtime']=job['runtime']
        return result

    def close(self):
        if getattr(self,'hierarchy',None):self.hierarchy.close()
        self.corpus.close()
        self.task_preparations.close()
        self.fragment_preparations.close()
        for job_id in list(self.jobs):
            self.cancel(job_id)
        self.executor.shutdown(wait=True, cancel_futures=True)
        self.runtime.close()
        if getattr(self,'matrix_workflows',None):self.matrix_workflows.runtime.close()
        self.models.close()


def handler_for(app):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, value, status=200, content_type="application/json; charset=utf-8", *, report_policy=None, download_name=None):
            if content_type == 'image/svg+xml' and parse_qs(urlparse(self.path).query).get('ui_locale')==['en'] and isinstance(value,str):
                placeholders={
                    '比较范围内的其余类别':'Other classes in scope',
                    '不饱和键＝芳香键或双键':'Unsaturated = aromatic or double bond',
                    '冻结的第一壳环境':'Frozen first-shell environment',
                    '类别集合 · 无单一结构图':'Class collection · No single structure',
                    '历史骨架图未通过化学校验':'Historical scaffold failed chemical validation',
                    '可查看该类的真实参考化合物':'Inspect known reference compounds',
                    '其余骨架集合 · 无单一结构图':'Other scaffolds · No single structure',
                    '未安装原始参考结构，请检查数据来源':'Original reference structure is not installed',
                    '暂无Context参考结构':'No Context reference structure',
                    '暂无合格Context参考结构':'No eligible Context reference structure'}
                for original,english in placeholders.items():value=value.replace(original,english)
            body = json.dumps(value, ensure_ascii=False).encode() if isinstance(value, (dict, list)) else value.encode() if isinstance(value, str) else value
            try:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                policy = "default-src 'none'; style-src 'unsafe-inline'" if content_type == "image/svg+xml" else "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'"
                self.send_header("Content-Security-Policy", report_policy or policy)
                if download_name:
                    fallback=re.sub(r'[^a-zA-Z0-9._ -]','_',download_name)
                    self.send_header('Content-Disposition','attachment; filename="'+fallback+'"'+("; filename*=UTF-8''"+quote(download_name,safe='') if fallback!=download_name else ''))
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                # Leaving a page can cancel image/download responses. Only this
                # connection ended; a submitted model Job keeps its own lifecycle.
                self.close_connection = True

        def do_GET(self):
            try:
                if not self.valid_host():
                    return self.reply({"error": "仅支持本机访问"}, 403)
                parsed = urlparse(self.path)
                path, query = parsed.path, parse_qs(parsed.query)
                if path == '/api/corpus/taxonomy':
                    from .corpus_taxonomy import tree
                    data=tree(app.corpus.catalog())
                    if not data:raise ValueError('COCONUT 分类索引尚未准备')
                    return self.reply(data)
                if path == '/api/corpus/status':
                    return self.reply(app.corpus.status())
                if path == '/api/corpus/compounds':
                    allowed={'after','limit','label_system','label_id','variant','source_variant','source_id','np_pathway','taxonomy_node'}
                    if set(query)-allowed or any(len(v)!=1 for v in query.values()):
                        raise ValueError('总库筛选参数无效')
                    options={k:v[0] for k,v in query.items()}
                    for key in ('after','limit'):
                        if key in options:options[key]=int(options[key])
                    return self.reply(app.corpus.catalog().browse(**options))
                if path == '/api/corpus/labels':
                    return self.reply(app.corpus.catalog().label_support(query.get('label_system',[None])[0]))
                if path == '/api/corpus/annotations':
                    from .coconut_prepared import PreparedAnnotations
                    if set(query)!={'row_id','label_system'} or any(len(v)!=1 for v in query.values()):
                        raise ValueError('预标注查询需要明确记录和标签体系')
                    return self.reply(PreparedAnnotations(app.corpus.catalog(),query['label_system'][0]).detail(int(query['row_id'][0])))
                if path in ('/api/corpus/compound','/api/corpus/observations','/api/corpus/image'):
                    row_id=int(query['row_id'][0]);catalog=app.corpus.catalog()
                    if path.endswith('/compound'):return self.reply(catalog.compound(row_id))
                    if path.endswith('/observations'):
                        return self.reply(catalog.observations(row_id,query.get('source_variant',['default'])[0]))
                    molecule=catalog.molecule(row_id)
                    occurrence=None
                    if query.get('label_system') or query.get('label_id'):
                        from .coconut_prepared import PreparedAnnotations
                        if not query.get('label_system') or not query.get('label_id'):
                            raise ValueError('高亮需要明确标签体系与目标')
                        occurrence=PreparedAnnotations(catalog,query['label_system'][0]).occurrence(row_id,query['label_id'][0])
                    try:
                        from .chemistry import display_graph
                        molecule,occurrence=display_graph(molecule,occurrence)
                    except (ValueError,RuntimeError):pass
                    return self.reply(draw(molecule,occurrence),content_type='image/svg+xml')
                if path == "/api/bootstrap":
                    return self.reply(app.bootstrap())
                if path == '/api/plans':
                    archived=query.get('archived',['0'])[0]
                    if archived not in ('0','1'):raise ValueError('归档筛选无效')
                    return self.reply(app.list_plans(archived=archived=='1',query=query.get('q',[''])[0],
                        limit=int(query.get('limit',['50'])[0]),offset=int(query.get('offset',['0'])[0])))
                if path.startswith('/api/plans/'):
                    parts=path.strip('/').split('/')
                    if len(parts)==4 and parts[3]=='history':return self.reply(app.saved_plans.history('local',parts[2]))
                    if len(parts)==3:return self.reply(app.describe_plan(app.saved_plans.get('local',parts[2],query.get('revision',[None])[0])))
                    return self.reply({'error':'未找到方案操作'},404)
                if path == '/api/runtime':return self.reply(app.runtime_report())
                if path == '/api/fragment-preparations':return self.reply(app.preparation_list('fragment',query['snapshot_id'][0]))
                if re.fullmatch('/api/fragment-preparations/[a-f0-9]{32}',path):return self.reply(app.fragment_preparations.get('local',path.rsplit('/',1)[1]))
                if path == '/api/task-preparations':return self.reply(app.preparation_list('task',query['snapshot_id'][0]))
                if re.fullmatch('/api/task-preparations/[a-f0-9]{32}',path):return self.reply(app.task_preparations.get('local',path.rsplit('/',1)[1]))
                if path == '/api/target-sets':return self.reply(app.target_sets.list('local'))
                if path.startswith('/api/target-sets/'):
                    parts=path.strip('/').split('/')
                    if len(parts)==4 and parts[3]=='export':return self.reply(app.target_sets.export('local',parts[2],query.get('revision',[None])[0]))
                    if len(parts)==3:return self.reply(app.target_sets.get('local',parts[2],query.get('revision',[None])[0]))
                    return self.reply({'error':'未找到目标集合操作'},404)
                if path == '/api/assets':
                    return self.reply(app.assets_report())
                if path == '/api/vocabularies':
                    return self.reply(app.vocabularies)
                if path == "/api/snapshots":
                    return self.reply(app.snapshots.list("local"))
                if path == '/api/snapshot-quality':
                    try:report=app.snapshots.quality('local',query['snapshot_id'][0])
                    except PermissionError:raise
                    except OSError:raise ValueError('质量报告文件缺失或不可读；快照未被改写，请检查工作区工件') from None
                    return self.reply({**report,'source_archive':app.source_archives.summary('local',query['snapshot_id'][0])})
                if path == '/api/annotation-catalog':
                    return self.reply(app.compiler.layouts.catalog('local',query['snapshot_id'][0],query['field'][0],query.get('layout_revision',[None])[0]))
                if path == '/api/category-layout':
                    return self.reply(app.compiler.layouts.get('local',query['snapshot_id'][0],query['field'][0],query.get('revision',[None])[0]))
                if path == '/api/annotation-image':
                    return self.reply(app.annotation_image(query['snapshot_id'][0],query['field'][0],query['class_id'][0]),content_type='image/svg+xml')
                if path == '/api/private-carbon-example':
                    return self.reply(json.loads((app.root/'web/examples/assigned-carbon.json').read_text('utf-8')))
                if path == "/api/import-example":
                    return self.reply(app.import_example())
                if path == "/api/import-preview-image":
                    pending=app.pending_imports.get(query["preview_id"][0])
                    if pending is None or time.monotonic()-pending[0]>900:
                        raise ValueError("导入预览已过期")
                    index=int(query["index"][0])
                    if not 0<=index<min(20,len(pending[1]["records"])):
                        raise ValueError("导入预览行无效")
                    return self.reply(draw(Chem.MolFromSmiles(pending[1]["records"][index]["canonical_smiles"])),content_type="image/svg+xml")
                if path == "/api/targets":
                    return self.reply(app.library.list("local",query.get("include_hidden",["0"])[0]=="1"))
                if path == '/api/structural-targets':return self.reply(app.structural_targets('local',query.get('snapshot_id',[None])[0]))
                if path == '/api/matrix-features':
                    case=query['case'][0]
                    if case not in app.catalog:raise ValueError('请选择已登记的化学任务')
                    return self.reply(app.matrix_workflows.features.list('local',app.catalog[case]))
                if path == '/api/matrix-features/detail':
                    return self.reply(app.matrix_workflows.features.get('local',query['id'][0]))
                if path == '/api/matrix-features/exporter':
                    return self.reply((app.root/'tools/export-precomputed-features.py').read_bytes(),content_type='text/plain; charset=utf-8',download_name='export-precomputed-features.py')
                if path == '/api/matrix-features/upload':
                    value=app.matrix_workflows.features.staged('local',query['id'][0])
                    return self.reply(app.matrix_workflows.features.upload_summary(value,value['name']))
                if path == '/api/reference-sources':
                    return self.reply(app.source_archives.get('local',query['snapshot_id'][0],query.get('revision',[None])[0]))
                if path == '/api/reference-sources/download':
                    content,name=app.source_archives.download('local',query['snapshot_id'][0],query['usage'][0],query['revision'][0])
                    return self.reply(content,content_type='application/octet-stream',download_name=name)
                if path == "/api/target-image":
                    return self.reply(draw_target(app.library.get("local",query["revision"][0])),content_type="image/svg+xml")
                if path == "/api/example":
                    return self.reply(app.example(query["case"][0], json.loads(query["targets"][0]) if "targets" in query else None))
                if path == "/api/depict":
                    reference=query.get('reference',['0'])
                    if reference not in (['0'],['1']):raise ValueError('结构图读取方式无效')
                    return self.reply(app.depict(query["case"][0], int(query["index"][0]), int(query.get("n", [0])[0]),
                        rule_only=query.get('rule',['0'])==['1'],reference_only=reference==['1']), content_type="image/svg+xml")
                if path == "/api/references":
                    records = app.references(query["case"][0], query["target"][0])
                    return self.reply([{k:r[k] for k in ("sample_id","carbon_rows","proton_rows","source_kind","match_count","occurrence","representative","molecular_properties","source") if k in r} for r in records])
                if path == "/api/reference-records":
                    return self.reply(app.reference_page(query["case"][0],query["target"][0],int(query.get("offset",[0])[0]),int(query.get("limit",[24])[0]),query.get("search",[""])[0]))
                if path == '/api/reference-carbon':
                    if set(query)!={'case','target'} or any(len(values)!=1 or not values[0] for values in query.values()):
                        raise ValueError('碳谱筛选的参考范围无效。')
                    return self.reply(app.reference_carbon(query['case'][0],query['target'][0]))
                if path == '/api/reference-assigned-image':
                    required={'case','target','sample_id','projection'}
                    if not required<=set(query)<=required|{'atom'} or any(len(v)!=1 or not v[0] for v in query.values()):
                        raise ValueError('ReCQC 2.0 归属图请求无效。')
                    args=[query[key][0] for key in ('case','target','sample_id','projection')]
                    return self.reply(app.assigned_references.image(app,*args,int(query['atom'][0]) if 'atom' in query else None),
                                      content_type='image/svg+xml')
                if path in {"/api/reference-detail","/api/reference-image"}:
                    indexed=query.get('indexed',['0'])
                    if indexed not in (['0'],['1']):raise ValueError('参考读取方式无效')
                    detail=app.reference_detail(query["case"][0],query["target"][0],query["sample_id"][0],int(query.get("match",[0])[0]),indexed=indexed==['1'],projection=query.get('projection',[None])[0])
                    if path.endswith("-image"):
                        occurrence=detail['occurrence']
                        if 'coverage_target' in query:
                            if indexed!=['1']:raise ValueError('参考覆盖图需要已索引的参考。')
                            occurrence=reference_search.coverage_occurrence(app,detail['case'],detail,query['coverage_target'])
                        if app.catalog[detail['case']].get('corpus_task') and 'row_id' in detail:
                            from .chemistry import display_graph
                            molecule,occurrence=display_graph(app.corpus.catalog().molecule(detail['row_id']),occurrence)
                        else:
                            molecule=Chem.MolFromSmiles(detail['canonical_smiles'])
                        return self.reply(draw(molecule,occurrence,width=760,height=440),content_type="image/svg+xml")
                    return self.reply(detail)
                if path == '/api/run-history':return self.reply(app.run_history(query))
                if path == '/api/hierarchy':
                    return self.reply(app.hierarchy.list())
                if path.startswith('/api/hierarchy/'):
                    return self.reply(app.hierarchy.get(path.removeprefix('/api/hierarchy/')))
                if path == "/api/jobs":
                    with app.lock:
                        return self.reply([app.public_job(j) for j in sorted(app.jobs.values(), key=lambda x: x["created_at"], reverse=True)])
                if path.startswith('/api/decision-reviews/'):
                    parts=path.strip('/').split('/')
                    if len(parts) not in (3,4) or (len(parts)==4 and parts[3]!='csv'):
                        return self.reply({'error':'未找到判读操作'},404)
                    review=app.decision_reviews.get('local',parts[2])
                    if len(parts)==3:return self.reply(review)
                    stream=io.StringIO(newline='')
                    writer=csv.writer(stream)
                    def safe(value):
                        value=str(value)
                        return "'"+value if value.lstrip()[:1] in ('=','+','-','@') else value
                    writer.writerow(['review_id','source_job_id','review_name','purpose','sample_id',
                        *[safe(prefix+c) for prefix in ('probability:','decision:','threshold:') for c in review['classes']]])
                    thresholds=[r['threshold'] for r in review['thresholds']]
                    for row in review['predictions']:
                        writer.writerow([review['review_id'],review['job_id'],safe(review['name']),review['purpose'],safe(row['sample_id']),
                            *row['probabilities'],*row['decisions'],*thresholds])
                    return self.reply('\ufeff'+stream.getvalue(),content_type='text/csv; charset=utf-8')
                if path.startswith("/api/jobs/"):
                    parts = path.strip("/").split("/")
                    job_id = parts[2]
                    if len(parts)==4 and parts[3]=='reference-carbon':
                        required={'target','sample_id','tolerance'}
                        if not required<=set(query)<=required|{'method'} or any(len(v)!=1 or not v[0] for v in query.values()):
                            raise ValueError('碳谱筛选的参考范围无效。')
                        return self.reply(app.rank_reference_carbon(job_id,query['target'][0],query['sample_id'][0],
                            float(query['tolerance'][0]),query.get('method',['coverage'])[0]))
                    if len(parts)==4 and parts[3]=='reference-search':
                        required={'row_id','tolerance'}
                        if not required<=set(query)<=required|{'method','top','min_coverage','coverage_filter','recqc20'} or any(len(v)!=1 or not v[0] for v in query.values()):
                            raise ValueError('碳谱筛选的参考范围无效。')
                        return self.reply(reference_search.rank(app,job_id,query['row_id'][0],float(query['tolerance'][0]),
                            query.get('method',['coverage'])[0],int(query['top'][0]) if 'top' in query else None,
                            float(query['min_coverage'][0]) if 'min_coverage' in query else None,
                            query['coverage_filter'][0] if 'coverage_filter' in query else None,
                            query['recqc20'][0] if 'recqc20' in query else None))
                    if app.jobs[job_id].get('input_kind')=='precomputed' and len(parts)==4:
                        from .matrix_documents import job_input,query_bundle,csv_result
                        if parts[3]=='input':return self.reply(job_input(app,job_id))
                        if parts[3]=='query-bundle':return self.reply(query_bundle(app,job_id),content_type='application/octet-stream',download_name=job_id[:8]+'.pfnmatrix')
                        if parts[3]=='csv':return self.reply(csv_result(app.matrix_workflows.result(job_id)),content_type='text/csv; charset=utf-8',download_name=job_id[:8]+'.csv')
                        if parts[3]=='decision-reviews':raise ValueError('预计算运行请使用专用结果页面和JSON或CSV导出')
                    if len(parts)==4 and parts[3]=='report':
                        options=app.reports.options(query,matrix=app.jobs[job_id].get('input_kind')=='precomputed')
                        try:capture=app.reports.capture('local',job_id,options)
                        except (OSError,UnicodeError,zipfile.BadZipFile,json.JSONDecodeError) as error:raise ValueError('报告原文件缺失或损坏，请核对项目工件') from error
                        manifest=query.get('format',['html'])==['manifest'];download=query.get('download',['0'])==['1']
                        name='PFN-NMR-'+job_id[:8]+'-'+options['scope']+'-'+options['locale']+'-'+capture['manifest']['report_id'][:8]+('.json' if manifest else '.html')
                        if manifest:return self.reply(capture['manifest'],download_name=name if download else None)
                        from .report_documents import POLICY
                        return self.reply(app.reports.render(capture),content_type='text/html; charset=utf-8',report_policy=POLICY,download_name=name if download else None)
                    if len(parts)==4 and parts[3]=='decision-reviews':
                        return self.reply(app.decision_reviews.list('local',job_id))
                    if len(parts) == 4 and parts[3] == "input":
                        if app.jobs[job_id]["mode"] == "query":
                            return self.reply(json.loads((app.jobs_root / job_id / "query.json").read_text(encoding="utf-8")))
                        return self.reply([])
                    if len(parts) == 4 and parts[3] == "result":
                        return self.reply(app.result(job_id))
                    if len(parts) == 4 and parts[3] == "csv":
                        result = app.result(job_id)
                        stream = io.StringIO(newline="")
                        writer = csv.writer(stream)
                        mapping={r['row_id']:r for r in result.get('query_row_mapping',[])}
                        extra=['parent_sample_id','delta_c_ppm','carbon_type'] if mapping else []
                        columns=[("'"+c) if c.lstrip()[:1] in ('=','+','-','@') else c for c in result['classes']]
                        if result.get('calibration_fitted'):
                            columns=['selected:'+c for c in result['classes']]+['raw:'+c for c in result['classes']]
                        if result.get('decisions'):
                            columns=[prefix+c for prefix in ('probability:','decision:','threshold:') for c in result['classes']]
                        writer.writerow(["sample_id", *extra,*columns])
                        for row in result["predictions"]:
                            # Prevent spreadsheet formula injection from uploaded sample IDs.
                            sample_id = row["sample_id"]
                            meta=mapping.get(sample_id)
                            parent=meta['sample_id'] if meta else ''
                            values=[("'"+parent) if parent.lstrip()[:1] in ('=','+','-','@') else parent,meta['delta_c_ppm'],meta['carbon_type']] if meta else []
                            writer.writerow([("'" + sample_id) if sample_id.lstrip()[:1] in ('=','+','-','@') else sample_id,*values, *row["probabilities"],
                                *(row.get('raw_probabilities',[]) if result.get('calibration_fitted') else []),
                                *(row['decisions']+[result['decisions']['per_target'][t]['threshold'] for t in result['classes']] if result.get('decisions') else [])])
                        return self.reply("\ufeff" + stream.getvalue(), content_type="text/csv; charset=utf-8")
                    return self.reply(app.public_job(app.jobs[job_id]))
                files = {"/scaffolds.js":"scaffolds.js","/scaffolds.css":"scaffolds.css","/history.js":"history.js", "/history.css":"history.css", "/models.js":"models.js", "/task-scope.js":"task-scope.js", "/taxonomy.js":"taxonomy.js", "/taxonomy.css":"taxonomy.css", "/target-sets.js":"target-sets.js", "/target-sets.css":"target-sets.css", "/": "index.html", "/app.js": "app.js", "/style.css": "style.css", "/nmr.css":"nmr.css", "/quality.css":"quality.css", "/quality.js":"quality.js", "/calibration.css":"calibration.css", "/calibration.js":"calibration.js", "/decisions.css":"decisions.css", "/decisions.js":"decisions.js", "/results.css":"results.css", "/results.js":"results.js", "/comparison.css":"comparison.css", "/comparison.js":"comparison.js", "/reviews.css":"reviews.css", "/reviews.js":"reviews.js", "/navigation.js":"navigation.js", "/navigation.css":"navigation.css", "/runtime.js":"runtime.js", "/runtime.css":"runtime.css", "/drafts.js":"drafts.js", "/drafts.css":"drafts.css", "/analysis.js":"analysis.js", "/analysis.css":"analysis.css", "/typography.css":"typography.css", "/i18n-catalog.js":"i18n-catalog.js", "/i18n.js":"i18n.js", "/i18n.css":"i18n.css", "/favicon.svg": "favicon.svg",
                    "/structural-features.js":"structural-features.js","/manual-features.js":"manual-features.js","/manual-features.css":"manual-features.css","/tabular.js":"tabular.js","/tabular.css":"tabular.css","/editor.js":"editor.js","/library.js":"library.js","/annotations.js":"annotations.js","/evaluation.js":"evaluation.js","/references.js":"references.js","/assets.js":"assets.js","/atomic.js":"atomic.js","/nmr.js":"nmr.js","/plans.js":"plans.js","/vendor/openchemlib.js":"vendor/openchemlib.js"}
                files.update({'/reference-files.js':'reference-files.js','/reference-files.css':'reference-files.css'})
                files.update({'/source-archives.js':'source-archives.js','/source-archives.css':'source-archives.css'})
                files.update({'/matrix-features.js':'matrix-features.js','/matrix-features.css':'matrix-features.css'})
                files.update({'/category-layouts.js':'category-layouts.js','/category-layouts.css':'category-layouts.css'})
                files.update({'/reports.js':'reports.js','/reports.css':'reports.css'})
                files.update({'/fragment-tasks.js':'fragment-tasks.js','/fragment-tasks.css':'fragment-tasks.css'})
                files.update({'/fragment-preparations.js':'fragment-preparations.js','/fragment-preparations.css':'fragment-preparations.css',
                              '/recqc20.js':'recqc20.js'})
                files.update({'/structural-library.js':'structural-library.js','/structural-library.css':'structural-library.css'})
                files.update({'/task-builder.js':'task-builder.js','/task-builder.css':'task-builder.css',
                              '/context-defaults.js':'context-defaults.js'})
                files.update({'/task-preparations.js':'task-preparations.js','/task-preparations.css':'task-preparations.css'})
                files.update({'/corpus.js':'corpus.js','/corpus.css':'corpus.css','/private-atomic.js':'private-atomic.js'})
                files.update({'/hierarchy.js':'hierarchy.js','/hierarchy.css':'hierarchy.css'})
                if path in files:
                    file = app.root / "web" / files[path]
                    return self.reply(file.read_bytes(), content_type={".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml"}[file.suffix])
                self.reply({"error": "未找到内容"}, 404)
            except (ValueError, KeyError, IndexError) as error:
                self.reply({"error": str(error)}, 422)
            except PermissionError as error:
                self.reply({"error":str(error)},403)
            except Exception:
                self.reply({"error": "本地服务读取失败，请检查项目数据。"}, 500)

        def valid_host(self):
            return self.headers.get("Host") in {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}

        def do_POST(self):
            try:
                if not self.valid_host() or self.headers.get("X-PFN-Token") != app.token:
                    return self.reply({"error": "请求来源无效，请刷新本地工作台"}, 403)
                length = int(self.headers.get("Content-Length", 0))
                matrix_upload=urlparse(self.path).path=='/api/matrix-features/upload'
                maximum=96*1024*1024 if matrix_upload else 8*1024*1024
                if not 0 < length <= maximum:
                    return self.reply({"error": "输入大小超出本地限制"}, 413)
                if matrix_upload:
                    query=parse_qs(urlparse(self.path).query)
                    if set(query)!={'source_name'} or len(query['source_name'])!=1:raise ValueError('特征包上传需要明确文件名')
                    return self.reply(app.matrix_workflows.features.stage('local',self.rfile.read(length),query['source_name'][0]))
                if urlparse(self.path).path == '/api/import-source':
                    query=parse_qs(urlparse(self.path).query)
                    if set(query)!={'source_name'} or len(query['source_name'])!=1:raise ValueError('原文件上传需要明确文件名')
                    return self.reply(app.source_archives.stage_json('local',query['source_name'][0],self.rfile.read(length)))
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict):
                    raise ValueError("请求应为对象")
                if self.path.startswith('/api/jobs/') and self.path.endswith('/decision-reviews'):
                    parts=self.path.strip('/').split('/')
                    if len(parts)!=4:return self.reply({'error':'未找到判读操作'},404)
                    return self.reply(app.decision_reviews.save('local',parts[2],body),201)
                if self.path == '/api/runtime/settings':return self.reply(app.configure_runtime(body))
                if self.path == '/api/matrix-features/import':
                    if set(body)!={'case','upload_id','name'} or body['case'] not in app.catalog:raise ValueError('参考特征登记需要明确任务、上传标识和名称')
                    return self.reply(app.matrix_workflows.features.summary(app.matrix_workflows.features.import_reference('local',app.catalog[body['case']],body['upload_id'],body['name'])),201)
                if self.path == '/api/matrix-features/release':
                    if set(body)!={'upload_id'}:raise ValueError('特征释放字段无效')
                    return self.reply(app.matrix_workflows.features.release('local',body['upload_id']))
                if self.path == '/api/matrix-jobs/preview':return self.reply(app.matrix_workflows.preview(body))
                if self.path == '/api/matrix-jobs':return self.reply(app.matrix_workflows.submit(body),201)
                if self.path == '/api/matrix-jobs/lookup':
                    if set(body)!={'request_key'} or not isinstance(body['request_key'],str) or not 1<=len(body['request_key'])<=100:raise ValueError('运行请求标识无效')
                    with app.lock:
                        found=next((app.public_job(j) for j in app.jobs.values() if j.get('input_kind')=='precomputed' and j.get('request_key')==body['request_key']),None)
                    return self.reply({'job':found})
                if self.path == '/api/matrix-features/template':
                    from .matrix_documents import template
                    return self.reply(template(app,body))
                if self.path == '/api/fragment-preparations':return self.reply(app.prepare_fragments(body),201)
                if re.fullmatch('/api/fragment-preparations/[a-f0-9]{32}/cancel',self.path):
                    if body:raise ValueError('取消准备不接受其他参数')
                    return self.reply(app.fragment_preparations.cancel('local',self.path.split('/')[3]))
                if self.path == '/api/task-preparations/preview':return self.reply(app.task_preparation_preview(body))
                if self.path == '/api/task-preparations':return self.reply(app.prepare_task(body),201)
                if re.fullmatch('/api/task-preparations/[a-f0-9]{32}/cancel',self.path):
                    if body:raise ValueError('取消准备不接受其他参数')
                    return self.reply(app.task_preparations.cancel('local',self.path.split('/')[3]))
                if self.path == '/api/category-layouts/save':return self.reply(app.compiler.layouts.save('local',body),201)
                if self.path == '/api/runtime/release':
                    if body:raise ValueError('释放空闲进程不接受其他参数')
                    return self.reply(app.release_runtime())
                if self.path == '/api/plans':return self.reply(app.save_plan(body),201)
                if self.path.startswith('/api/plans/'):
                    parts=self.path.strip('/').split('/')
                    if len(parts)==4 and parts[3]=='revisions':return self.reply(app.save_plan(body,parts[2]),201)
                    if len(parts)==4 and parts[3]=='archive':
                        if set(body)!={'archived','base_revision'}:raise ValueError('归档请求字段无效')
                        return self.reply(app.describe_plan(app.saved_plans.archive('local',parts[2],body['archived'],body['base_revision'])))
                    return self.reply({'error':'未找到方案操作'},404)
                if self.path == '/api/atomic-input':
                    return self.reply(preview_atomic_input(body.get('records'),app.protocol,app.atomic_count(body.get('case'))))
                if self.path == '/api/features/manual-preview':
                    if set(body)!={'configuration'}:raise ValueError('手动分箱预览只接受configuration')
                    from .manual_features import preview
                    return self.reply(preview(body['configuration']))
                if self.path == '/api/nmr-files/preview':return self.reply(app.tabular_inputs.upload('local',body))
                if self.path == '/api/reference-files/upload':return self.reply(app.reference_files.upload('local',body))
                if self.path == '/api/reference-files/peek':return self.reply(app.reference_files.peek('local',body))
                if self.path == '/api/reference-files/prepare':return self.reply(app.prepare_reference_files(body))
                if self.path == '/api/import-source/release':
                    if set(body)!={'source_archive_token'}:raise ValueError('原文件释放字段无效')
                    return self.reply(app.source_archives.release('local',body['source_archive_token']))
                if self.path == '/api/reference-files/release':
                    if set(body)!={'preview_id'}:raise ValueError('参考文件释放字段无效')
                    app.reference_files.inputs.release('local',body['preview_id']);return self.reply({'released':True})
                if self.path == '/api/nmr-files/peek':return self.reply(app.tabular_inputs.peek('local',body))
                if self.path == '/api/nmr-files/parse':return self.reply(app.tabular_inputs.parse('local',body))
                if self.path == '/api/nmr-files/release':
                    if set(body)!={'preview_id'}:raise ValueError('谱表释放字段无效')
                    app.tabular_inputs.release('local',body['preview_id']);return self.reply({'released':True})
                if self.path == '/api/nmr-input':
                    if set(body)!={'records'}:raise ValueError('NMR输入端点只接受records')
                    return self.reply(preview_nmr_input(body.get('records'),app.protocol))
                if self.path == '/api/nmr-table':
                    if set(body)!={'sample_id','table'}:raise ValueError('峰表端点只接受样本名称和可观测峰表')
                    return self.reply(parse_nmr_table(body.get('sample_id'),body.get('table'),app.protocol))
                if self.path == '/api/atomic-table':
                    return self.reply(parse_atomic_table(body.get('sample_id'),body.get('table'),app.protocol,app.atomic_count(body.get('case'))))
                if self.path == '/api/tasks/selection':
                    return self.reply(app.selection(body))
                if self.path == '/api/tasks/comparisons':
                    return self.reply(app.create_comparison(body),201)
                if self.path == "/api/preview":
                    return self.reply(app.preview(body))
                if self.path == '/api/assets/refresh':
                    app.models.refresh()
                    return self.reply(app.assets_report())
                if self.path == "/api/datasets/preview":
                    return self.reply(app.validate_import(body))
                if self.path == "/api/datasets/commit":
                    return self.reply(app.commit_import(body),201)
                if self.path == "/api/targets":
                    return self.reply(app.library.save("local",body),201)
                if self.path == '/api/target-sets':return self.reply(app.target_sets.save('local',body),201)
                if self.path == '/api/target-sets/import':return self.reply(app.target_sets.import_set('local',body),201)
                if self.path == "/api/target-preview":
                    import base64
                    definition=normalize_target(body);query=query_from_definition(definition)
                    result={"canonical_smarts":definition['canonical_smarts'],'matching':definition['matching'],
                        "image_data":"data:image/svg+xml;base64,"+base64.b64encode(draw(query).encode()).decode()}
                    if definition['matching']=='exact_scaffold':
                        from .scaffolds import target
                        source=source_from_definition(body);_,contract,occurrence=target(source)
                        result.update(scaffold=contract,source_image_data='data:image/svg+xml;base64,'+base64.b64encode(draw(source,occurrence).encode()).decode(),occurrence=occurrence)
                    return self.reply(result)
                if self.path.startswith("/api/targets/") and self.path.endswith("/visibility"):
                    return self.reply(app.library.visibility("local",self.path.split("/")[3],body.get("visible")))
                if self.path == "/api/targets/import":
                    values=body.get("targets")
                    if body.get("format")=="sdf":
                        content=body.get("content","")
                        if not isinstance(content,str):
                            raise ValueError("SDF内容无效")
                        parts=[]
                        for i,part in enumerate(content.split("$$$$")):
                            if not part.strip():
                                continue
                            if i:
                                part=part[2:] if part.startswith("\r\n") else part[1:] if part.startswith("\n") else part
                            parts.append(part)
                        values=[{"format":"mol","expression":p,"alias":p.splitlines()[0][:100],
                            'matching':body.get('matching','substructure_presence'),"use_chirality":False,"source":"user SDF target library"} for p in parts]
                    if not isinstance(values,list) or not 1<=len(values)<=500:
                        raise ValueError("一次可导入1至500条目标定义")
                    saved,errors=[],[]
                    for i,value in enumerate(values):
                        try:
                            saved.append(app.library.save("local",value))
                        except (ValueError,TypeError) as error:
                            errors.append({"row":i+1,"message":str(error)})
                    return self.reply({"saved":saved,"errors":errors})
                if self.path == "/api/tasks/private-carbon":
                    return self.reply(app.compile_private_carbon(body),201)
                if self.path == "/api/tasks/compile":
                    return self.reply(app.compile_task(body),201)
                if self.path == '/api/corpus/taxonomy-task':
                    from .corpus_taxonomy import create
                    return self.reply(create(app,body),201)
                if self.path == '/api/corpus/task-scope':
                    from .corpus_tasks import create_scope
                    return self.reply(create_scope(app,body),201)
                if self.path=='/api/hierarchy/options':
                    return self.reply(app.hierarchy.options(body))
                if self.path=='/api/hierarchy/save':
                    return self.reply(app.hierarchy.save(body),201)
                if self.path=='/api/hierarchy/retain':
                    return self.reply(app.hierarchy.retain(body))
                if self.path=='/api/hierarchy/start':
                    return self.reply(app.hierarchy.start(body),202)
                if self.path=='/api/hierarchy/stop':
                    return self.reply(app.hierarchy.stop(body['id']))
                if self.path == "/api/jobs":
                    return self.reply(app.submit(body), 202)
                if self.path == "/api/jobs/lookup":
                    key=body.get("request_key")
                    with app.lock:
                        found=next((app.public_job(j) for j in app.jobs.values() if j["request_key"]==key),None)
                    return self.reply({"job":found})
                if self.path.startswith("/api/jobs/") and self.path.endswith("/cancel"):
                    return self.reply(app.cancel(self.path.split("/")[3]))
                self.reply({"error": "未找到操作"}, 404)
            except (PlanConflict,ReviewConflict,TargetSetConflict,RuntimeBusy,LayoutConflict,PreparationBusy) as error:
                self.reply({'error':str(error)},409)
            except (ValueError, KeyError, TypeError) as error:
                self.reply({"error": str(error)}, 422)
            except PermissionError as error:
                self.reply({"error":str(error)},403)
            except Exception:
                self.reply({"error": "本地操作失败，请检查运行记录。"}, 500)
    return Handler


class LocalHTTPServer(ThreadingHTTPServer):
    # A structure grid requests many local scripts/SVGs at once. Windows refuses
    # connections when the stdlib's five-slot listen queue fills across tabs.
    request_queue_size = 128


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open-browser", action="store_true")
    args = parser.parse_args()
    try:
        with WorkspaceLease(args.root):
            server=LocalHTTPServer(('127.0.0.1',args.port),BaseHTTPRequestHandler)
            app=None
            try:
                app=Workbench(args.root)
                server.RequestHandlerClass=handler_for(app)
                url=f"http://127.0.0.1:{server.server_port}/"
                print(f"PFN-NMR Local: {url}",flush=True)
                if args.open_browser:
                    import webbrowser
                    webbrowser.open_new_tab(url)
                server.serve_forever()
            except KeyboardInterrupt:pass
            finally:
                server.server_close()
                if app:app.close()
    except RuntimeError as error:
        parser.exit(2,str(error)+'\n')


if __name__ == "__main__":
    main()
