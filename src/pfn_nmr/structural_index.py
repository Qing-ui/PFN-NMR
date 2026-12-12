"""Explicit per-rule preparation; online composition/highlights only read indexes."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import re
import time
from rdkit import Chem,rdBase
from .features import canonical_hash
from .store import ROLES,file_hash
from .chemistry import MATCHER_IMPLEMENTATION_SHA,matches,query_from_definition
from . import scaffolds,fragment_rules,reference_structures,scaffold_keys
from .fragment_index import FragmentIndex,definition as fragment_definition,MATCHING as FROZEN,PREPARER_SHA

IMPLEMENTATION_SHA=canonical_hash({
    'structural_index':file_hash(Path(__file__)),
    'reference_structures':file_hash(Path(reference_structures.__file__)),
    'scaffold_keys':scaffold_keys.IMPLEMENTATION_SHA,
})
# The earlier implementation used the identical matcher and canonical SMILES.
# Its prepared evidence remains usable for the same immutable input and rule.
LEGACY_IMPLEMENTATION_SHA='28105c69fc2d5240f78344043e7aefb3db68cb326b9c98481abf55811e4ffa5d'
PREVIOUS_IMPLEMENTATION_SHA='23d77fd39ba20563d1daad3cee00c54ea37b22f403b7ce3957571601ed8178ca'

class StructuralIndex:
    def __init__(self,store,datasets,library):
        self.store,self.datasets,self.library=store,datasets,library
        self.root=store.root.resolve().parents[1]
        with store.connect() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS frozen_fragment_rules (
                revision TEXT PRIMARY KEY,definition_json TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS structural_preparations (
                owner TEXT NOT NULL,binding_hash TEXT NOT NULL,item_json TEXT NOT NULL,item_hash TEXT NOT NULL,
                PRIMARY KEY(owner,binding_hash));
                CREATE TABLE IF NOT EXISTS structural_occurrences (
                owner TEXT NOT NULL,binding_hash TEXT NOT NULL,sample_id TEXT NOT NULL,graph_hash TEXT NOT NULL,
                payload_json TEXT NOT NULL,payload_hash TEXT NOT NULL,PRIMARY KEY(owner,binding_hash,sample_id));''')
            scaffold_keys.create_tables(db)
        path=self.root/'configs/libraries/historical_fragment412.json'
        if path.exists():
            rules=fragment_rules.FrozenFragment412Rules(path)
            values=[fragment_definition(e) for e in rules._entries]
            with store.connect() as db:
                db.executemany('INSERT OR IGNORE INTO frozen_fragment_rules VALUES (?,?)',[(d['revision'],json.dumps(d,ensure_ascii=False)) for d in values])

    def source(self,owner,snapshot_id):
        snapshot=self.datasets.get(owner,snapshot_id);source=snapshot['block_id'];self.store.require_ready(owner,source)
        with self.store.connect() as db:
            block=self.store._block(db,owner,source)
            record=db.execute('SELECT content_hash FROM reference_record_indexes WHERE block_id=?',(source,)).fetchone()
        if block['entity']!='molecule' or not 2<=block['rows']<=5000 or not record:raise ValueError('结构索引需要2至5000条已索引的已知分子参考')
        return snapshot,{'snapshot_id':snapshot_id,'source_block_id':source,'source_record_index':record[0]}

    def fragment_source(self,owner,snapshot_id,compilation_id=None):
        snapshot=self.datasets.get(owner,snapshot_id)
        if snapshot.get('archive_reference'):
            if compilation_id is not None:
                raise ValueError('请选择普通参考快照来组合自定义结构任务')
            return None
        snapshot,source=self.source(owner,snapshot_id)
        binding={**source,'rules':fragment_rules.IMPLEMENTATION_SHA256,'vocabulary':fragment_rules.VOCABULARY_SHA256,'preparer':PREPARER_SHA,'rdkit':rdBase.rdkitVersion}
        digest=canonical_hash(binding)
        with self.store.connect() as db:
            row=db.execute('''SELECT c.entry_json FROM fragment_preparations p JOIN compiled_tasks c ON c.compilation_id=p.compilation_id AND c.owner=p.owner
                WHERE p.owner=? AND p.snapshot_id=? AND p.binding_hash=?''',(owner,snapshot_id,digest)).fetchone()
        if not row:return None
        entry=json.loads(row[0]);FragmentIndex(self.store,self.datasets,self.root).validate_entry(owner,entry)
        if compilation_id is not None and compilation_id!=entry['compilation_id']:raise ValueError('原412索引不属于当前参考版本，请重新打开目标库')
        return entry

    def targets(self,owner,snapshot_id):
        entry=self.fragment_source(owner,snapshot_id)
        with self.store.connect() as db:
            rows=db.execute('''SELECT f.definition_json,COALESCE(v.visible,1) FROM frozen_fragment_rules f
                LEFT JOIN target_visibility v ON v.revision=f.revision AND v.owner=?''',(owner,)).fetchall()
        items=[]
        for row in rows:
            value=json.loads(row[0]);query_from_definition(value)
            item=entry['binary_tasks'][value['id']] if entry else None
            items.append({**value,'visible':bool(row[1]),'frozen':True,'prepared':bool(item),
                'context_ready':bool(item and item['preflight']['context_ready']),
                'context_support':item['preflight']['rows']['context'] if item else None})
        return {'snapshot_id':snapshot_id,'ready':bool(entry),'compilation_id':entry['compilation_id'] if entry else None,'items':sorted(items,key=lambda d:d['id'])}

    def cached(self,owner,binding,definition_hash):
        with self.store.connect() as db:
            for implementation in (binding['implementation'],PREVIOUS_IMPLEMENTATION_SHA,LEGACY_IMPLEMENTATION_SHA):
                candidate={**binding,'implementation':implementation}
                digest=canonical_hash(candidate)
                row=db.execute('SELECT item_json,item_hash FROM structural_preparations WHERE owner=? AND binding_hash=?',(owner,digest)).fetchone()
                if row:
                    break
            else:
                return None
        item=json.loads(row[0])
        if (canonical_hash(item)!=row[1] or canonical_hash(item['definition'])!=definition_hash
            or item['prepared_index']!={'binding':candidate,'binding_hash':digest}):
            raise ValueError('已准备结构索引内容校验失败')
        self.store.require_ready(owner,item['block_id'])
        return item

    def prepare(self,owner,snapshot_id,revisions):
        _,source=self.source(owner,snapshot_id)
        definitions=[self.library.get(owner,r) for r in revisions]
        result={};missing=[]
        for value in definitions:
            if value['matching']==FROZEN:raise ValueError('原412目标必须引用当前参考已准备的片段索引')
            query_from_definition(value)
            binding={**source,'target_revision':value['revision'],'matcher':MATCHER_IMPLEMENTATION_SHA,'implementation':IMPLEMENTATION_SHA,'rdkit':rdBase.rdkitVersion}
            digest=canonical_hash(binding)
            item=self.cached(owner,binding,canonical_hash(value))
            if item:
                result[value['revision']]=item
            else:missing.append((value,binding,digest))
        if not missing:return result
        ordered=reference_structures.for_preparation(
            self.store,owner,source['source_block_id'],source['source_record_index']
        )
        deadline=time.monotonic()+120;positions=0
        contracts=[value['scaffold'] for value,_,_ in missing if value['matching']==scaffolds.MATCHING]
        if contracts:
            scaffold_binding,graph_count=scaffold_keys.prepare(self.store,owner,source,ordered,deadline)
            scaffold_status,scaffold_hits=scaffold_keys.lookup(self.store,owner,source,scaffold_binding,len(ordered),contracts)
        for value,binding,digest in missing:
            evidence=[]
            cores=None
            if value['matching']==scaffolds.MATCHING:
                key=value['scaffold']['canonical_smiles']
                cores=scaffold_hits[key]
            for record in ordered:
                if time.monotonic()>deadline:raise ValueError('结构目标准备超过本机时间预算，请减少目标后重试')
                if cores is not None:
                    sample_id=record['sample_id']
                    known,reason=scaffold_status[sample_id]
                    occurrence=cores.get(sample_id)
                    hit=scaffolds.evidence({'known':known,'reason':reason,
                        'key':key if occurrence is not None else None,'occurrence':occurrence},value['scaffold'])
                else:
                    hit=matches(Chem.MolFromSmiles(record['canonical_smiles']),value)
                positions+=len(hit['matches'])
                if positions>250000:raise ValueError('结构目标准备超过位置预算，请缩小参考范围')
                evidence.append(hit)
            labels=['present' if hit['matches'] else 'absent' if hit['known'] else 'unknown' for hit in evidence]
            block=self.store.register_labels(owner=owner,source_block_id=source['source_block_id'],labels=labels,vocabulary=['absent','present','unknown'],
                provenance={'label_rule':value['matching'],'target_revision':value['revision'],'snapshot_id':snapshot_id,'rdkit':value['rdkit'],'structural_index_binding':digest})
            task=self.store.create_subset(owner=owner,block_id=block,targets=['absent','present'])
            item={'block_id':block,'task_id':task,'definition':value,'preflight':self.store.preflight(owner,task),
                'prepared_index':{'binding':binding,'binding_hash':digest},'unknown_rows':{r:sum(label=='unknown' and record['role']==r for label,record in zip(labels,ordered)) for r in ROLES}}
            if cores is not None:item['scaffold_graphs']=graph_count
            rows=[(owner,digest,record['sample_id'],hashlib.sha256(record['canonical_smiles'].encode()).hexdigest(),json.dumps(hit,separators=(',',':')),canonical_hash(hit)) for record,hit in zip(ordered,evidence)]
            with self.store.connect() as db:
                db.executemany('INSERT OR IGNORE INTO structural_occurrences VALUES (?,?,?,?,?,?)',rows)
                db.execute('INSERT OR IGNORE INTO structural_preparations VALUES (?,?,?,?)',(owner,digest,json.dumps(item,ensure_ascii=False),canonical_hash(item)))
            result[value['revision']]=item
        return result

    def fragments(self,owner,snapshot_id,request):
        if not isinstance(request,dict) or set(request)!={'compilation_id','targets'} or not re.fullmatch('[a-f0-9]{64}',str(request['compilation_id'])):raise ValueError('原412引用需要明确的索引版本与目标')
        targets=request['targets']
        if not isinstance(targets,list) or not 1<=len(targets)<=16 or any(not isinstance(t,str) for t in targets) or len(set(targets))!=len(targets):raise ValueError('请选择互不重复的原412片段')
        entry=self.fragment_source(owner,snapshot_id,request['compilation_id'])
        if not entry:raise ValueError('请先在当前参考中准备原412索引')
        if not set(targets)<=set(entry['classes']):raise ValueError('片段不属于原412词表')
        output={}
        for target in targets:
            item=entry['binary_tasks'][target];self.store.require_ready(owner,item['block_id'])
            if not item['preflight']['context_ready']:raise ValueError('所选原412片段缺少含有／不含两类Context参考')
            output[target]={**item,'prepared_fragment':{'compilation_id':entry['compilation_id'],'target':target}}
        return output

    def validate_entry(self,owner,entry):
        if entry.get('compilation_id')!=canonical_hash({'owner':owner,**{k:v for k,v in entry.items() if k!='compilation_id'}}):raise ValueError('结构任务内容与冻结版本不一致')
        snapshot,source=self.source(owner,entry['snapshot_id'])
        if entry['source_block_id']!=source['source_block_id']:raise ValueError('结构任务与参考来源不一致')

    def evidence(self,owner,entry,target,record):
        self.validate_entry(owner,entry)
        item=entry['binary_tasks'][target]
        if item.get('prepared_fragment'):
            ref=item['prepared_fragment'];original=self.fragment_source(owner,entry['snapshot_id'],ref['compilation_id'])
            if not original or {k:v for k,v in item.items() if k!='prepared_fragment'}!=original['binary_tasks'].get(ref['target']):raise ValueError('片段位置来源与任务不一致')
            return FragmentIndex(self.store,self.datasets,self.root).evidence(owner,original,ref['target'],record)
        reference=item.get('prepared_index')
        if not reference:raise ValueError('此结构目标未登记位置索引')
        snapshot,source=self.source(owner,entry['snapshot_id']);binding=reference['binding'];digest=reference['binding_hash']
        if canonical_hash(binding)!=digest or any(binding[k]!=v for k,v in source.items()):raise ValueError('结构位置索引与参考来源不一致')
        self.store.require_ready(owner,item['block_id'])
        with self.store.connect() as db:
            saved=db.execute('SELECT item_hash FROM structural_preparations WHERE owner=? AND binding_hash=?',(owner,digest)).fetchone()
            row=db.execute('SELECT graph_hash,payload_json,payload_hash FROM structural_occurrences WHERE owner=? AND binding_hash=? AND sample_id=?',(owner,digest,record['sample_id'])).fetchone()
        if not saved or saved[0]!=canonical_hash(item) or not row:raise ValueError('结构位置索引不存在或任务内容不一致')
        payload=json.loads(row[1])
        if row[0]!=hashlib.sha256(record['canonical_smiles'].encode()).hexdigest() or row[2]!=canonical_hash(payload):raise ValueError('结构位置索引内容校验失败')
        return {**payload,'source':'prepared_structural_occurrence_index'}
