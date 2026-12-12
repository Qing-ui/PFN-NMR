"""Compile explicit annotations or versioned structural events into reusable tasks."""
from __future__ import annotations

import json
from pathlib import Path
from rdkit import Chem

from .chemistry import MATCHER_IMPLEMENTATION_SHA, matches, rule_identity, query_from_definition
from . import scaffolds
from .features import canonical_hash
from .store import ROLES, file_hash
from .category_layouts import CategoryLayouts

COMPILER_IMPLEMENTATION_SHA = file_hash(Path(__file__))


class TaskCompiler:
    def __init__(self, store, datasets, library):
        self.store,self.datasets,self.library = store,datasets,library
        self.layouts=CategoryLayouts(store,datasets)
        from .structural_index import StructuralIndex
        self.structural_index=StructuralIndex(store,datasets,library)
        with store.connect() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS compilation_requests (
                request_hash TEXT PRIMARY KEY, owner TEXT NOT NULL, compilation_id TEXT NOT NULL)''')

    def compile(self, owner, snapshot_id, *, label_field=None, target_revisions=None, title=None, annotation_targets=None, annotation_layout=None, prepared_fragments=None):
        snapshot = self.datasets.get(owner,snapshot_id)
        revisions=[] if target_revisions is None else target_revisions
        if not label_field:
            frozen_count=len(prepared_fragments.get('targets',[])) if isinstance(prepared_fragments,dict) and isinstance(prepared_fragments.get('targets'),list) else 0
            if not isinstance(revisions,list) or any(not isinstance(r,str) for r in revisions) or len(set(revisions))!=len(revisions) or not 1<=len(revisions)+frozen_count<=16:raise ValueError('当前一次开放任务可选择1至16个不同结构目标，按目标串行执行')
        elif prepared_fragments is not None:raise ValueError('原412片段不能与互斥类别标签混合')
        if bool(label_field) == bool(target_revisions or prepared_fragments):
            raise ValueError("请选择已有标签字段或结构目标，不能同时使用两者")
        annotation = None
        if label_field:
            annotation = self.layouts.resolve(owner,snapshot_id,label_field,annotation_layout) if annotation_layout is not None else self.datasets.annotation_catalog(owner, snapshot_id, label_field)
            available = [c['id'] for c in annotation['classes']]
            known = available if annotation_targets is None else annotation_targets
            if (not isinstance(known, list) or not 2 <= len(known) <= 584 or
                any(not isinstance(c, str) for c in known) or len(set(known)) != len(known) or not set(known) <= set(available)):
                raise ValueError('请选择2至584个不同的已有类别；范围外记录排除，缺失标签不作为阴性')
        elif annotation_targets is not None or annotation_layout is not None:
            raise ValueError('类别子集只能与已有标签字段一起使用')
        request_hash=canonical_hash({'owner':owner,'snapshot_id':snapshot_id,'block_id':snapshot['block_id'],
            'label_field':label_field,'target_revisions':target_revisions,'compiler':COMPILER_IMPLEMENTATION_SHA,
            'prepared_fragments':prepared_fragments,'structural_index':self.structural_index_implementation() if not label_field else None,
            'matcher':MATCHER_IMPLEMENTATION_SHA, 'annotation_targets':known if annotation else None,
            'annotation_catalog_hash':annotation['catalog_hash'] if annotation else None})
        with self.store.connect() as db:
            cached=db.execute('''SELECT c.entry_json FROM compilation_requests r JOIN compiled_tasks c
                ON c.compilation_id=r.compilation_id AND c.owner=r.owner
                WHERE r.request_hash=? AND r.owner=?''',(request_hash,owner)).fetchone()
        if cached:
            entry=json.loads(cached[0])
            blocks=[entry['block_id']] if entry['target_kind']=='single_label' else [i['block_id'] for i in entry['binary_tasks'].values()]
            for block in blocks:self.store.require_ready(owner,block)
            wanted_title=str(title or snapshot['name'])[:100]
            if entry['title']!=wanted_title:
                entry={k:v for k,v in entry.items() if k!='compilation_id'}
                entry['title']=wanted_title
                compilation_id=canonical_hash({'owner':owner,**entry})
                entry['compilation_id']=compilation_id
                with self.store.connect() as db:
                    db.execute('INSERT OR IGNORE INTO compiled_tasks VALUES (?,?,?,?)',
                        (compilation_id,owner,snapshot_id,json.dumps(entry,ensure_ascii=False)))
            return entry
        entry = {"title":str(title or snapshot["name"])[:100],"snapshot_id":snapshot_id,"source_kind":snapshot["source_kind"],
            "compiler_sha256":COMPILER_IMPLEMENTATION_SHA,"matcher_sha256":MATCHER_IMPLEMENTATION_SHA,
            "entity":"molecule","raw_query":True,"total_rows":snapshot['report']['counts']}
        if bool(label_field) == bool(target_revisions or prepared_fragments):
            raise ValueError("请选择已有标签字段或结构目标，不能同时使用两者")
        if label_field:
            block = annotation['block_id']
            task = self.store.create_subset(owner=owner,block_id=block,targets=known)
            entry.update(target_kind="single_label",block_id=block,task_id=task,classes=known,
                preflight=self.store.preflight(owner,task),label_field=label_field,unknown_rows=annotation['unknown_rows'],
                annotation_catalog_hash=annotation['catalog_hash'],
                category_paths={c['id']:c['path'] for c in annotation['classes'] if c['id'] in known},
                outside_policy='exclude')
            if annotation.get('layout_ref'):entry['annotation_layout']=annotation['layout_ref']
        else:
            # Resolve and validate every frozen reference before preparing new rules.
            frozen=self.structural_index.fragments(owner,snapshot_id,prepared_fragments) if prepared_fragments is not None else {}
            definitions=[self.library.get(owner,r) for r in revisions]
            if len({canonical_hash(rule_identity(d)) for d in definitions})!=len(definitions):raise ValueError("所选目标含相同匹配规则的多个版本，请保留一个")
            regular=self.structural_index.prepare(owner,snapshot_id,revisions) if revisions else {}
            binary_tasks={**regular,**frozen};classes=[*revisions,*frozen];support={role:{} for role in ROLES}
            for key,item in binary_tasks.items():
                preflight=item['preflight']
                for role in ROLES:
                    support[role][key]={"positive":preflight['rows'][role]['present'],"negative":preflight['rows'][role]['absent'],
                        "positive_groups":preflight['groups'][role]['present'],"negative_groups":preflight['groups'][role]['absent'],
                        "unknown":item.get('unknown_rows',{}).get(role,0)}
            entry.update(target_kind="multilabel",classes=classes,binary_tasks=binary_tasks,source_block_id=snapshot['block_id'],
                preflight={"context_ready":all(t['preflight']['context_ready'] for t in binary_tasks.values()),
                    "rows":{role:{key:support[role][key]['positive'] for key in classes} for role in ROLES},
                    "label_support":support,"total_rows":entry['total_rows'],"calibration_fitted":False,"evaluation_performed":False},
                implementation="independent_binary_tasks",decision_policy="probabilities_only",
                structural_preparation={'implementation_sha256':self.structural_index_implementation(),'runtime_full_scan':False})
            if prepared_fragments is not None:entry['prepared_fragments']=prepared_fragments
            scaffold_items=[item for item in regular.values() if item['definition']['matching']==scaffolds.MATCHING]
            if scaffold_items:entry['scaffold_preparation']={'source_graphs':max(item['scaffold_graphs'] for item in scaffold_items),
                'shared_between_targets':True,'stage':'explicit_compile_only','runtime_full_scan':False,'implementation_sha256':scaffolds.IMPLEMENTATION_SHA}
        compilation_id = canonical_hash({"owner":owner,**entry})
        entry["compilation_id"] = compilation_id
        with self.store.connect() as db:
            db.execute("INSERT OR IGNORE INTO compiled_tasks VALUES (?,?,?,?)",(compilation_id,owner,snapshot_id,json.dumps(entry,ensure_ascii=False)))
            db.execute('INSERT OR REPLACE INTO compilation_requests VALUES (?,?,?)',(request_hash,owner,compilation_id))
        return entry

    @staticmethod
    def structural_index_implementation():
        from .structural_index import IMPLEMENTATION_SHA
        return IMPLEMENTATION_SHA

    def list(self, owner):
        with self.store.connect() as db:
            return {r[0]:json.loads(r[1]) for r in db.execute("SELECT compilation_id,entry_json FROM compiled_tasks WHERE owner=? ORDER BY rowid",(owner,))}
