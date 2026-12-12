"""Explicit one-time preparation of original 412 labels over an owned snapshot.

Daily selection and reference highlighting use stored labels/occurrences only.
The feature matrix, NMR snapshot and its declared roles remain unchanged.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
from rdkit import Chem, rdBase
from . import fragment_rules
from .features import canonical_hash
from .store import ROLES, file_hash

MATCHING='ring_safe_induced_fragment_v1'
PREPARER_SHA=file_hash(Path(__file__))


def definition(entry):
    rule={'class_id':entry['id'],'graph_key':entry['graph_key'],'nheavy':entry['nheavy'],
          'vocabulary_sha256':fragment_rules.VOCABULARY_SHA256,'engine_sha256':fragment_rules.ORIGINAL_ENGINE_SHA256,
          'implementation_sha256':fragment_rules.IMPLEMENTATION_SHA256}
    value={'id':entry['id'],'owner':'builtin','format':'smarts','expression':Chem.MolToSmarts(fragment_rules.query_from_key(entry['graph_key'])),
           'canonical_smarts':Chem.MolToSmarts(fragment_rules.query_from_key(entry['graph_key'])),'alias':'',
           'matching':MATCHING,'use_chirality':False,'allow_disconnected':False,'rdkit':rdBase.rdkitVersion,
           'source':'original frozen 412 dictionary; ring-system-preserving induced graph','fragment':rule}
    return {**value,'revision':canonical_hash(value)}


def validate_definition(value):
    rule=value.get('fragment',{})
    if (value.get('owner')!='builtin' or value.get('matching')!=MATCHING or value.get('use_chirality') or value.get('allow_disconnected') or
        rule.get('vocabulary_sha256')!=fragment_rules.VOCABULARY_SHA256 or rule.get('engine_sha256')!=fragment_rules.ORIGINAL_ENGINE_SHA256 or
        rule.get('implementation_sha256')!=fragment_rules.IMPLEMENTATION_SHA256 or value.get('rdkit')!=rdBase.rdkitVersion or
        canonical_hash({k:v for k,v in value.items() if k!='revision'})!=value.get('revision')):
        raise ValueError('冻结片段规则版本或来源不一致，请保留旧任务并准备新版本')
    query=fragment_rules.query_from_key(rule['graph_key'])
    if (value.get('id')!=rule.get('class_id') or query.GetNumAtoms()!=rule.get('nheavy') or not 2<=query.GetNumAtoms()<=10 or
        Chem.MolToSmarts(query)!=value.get('expression') or value.get('canonical_smarts')!=value['expression']):
        raise ValueError('冻结片段图身份与词表定义不一致')
    return query


class FragmentIndex:
    def __init__(self,store,snapshots,root):
        self.store,self.snapshots,self.root=store,snapshots,Path(root)
        with store.connect() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS fragment_preparations (
                owner TEXT NOT NULL,snapshot_id TEXT NOT NULL,binding_hash TEXT NOT NULL,compilation_id TEXT NOT NULL,
                PRIMARY KEY(owner,snapshot_id,binding_hash));
                CREATE TABLE IF NOT EXISTS fragment_occurrences (
                owner TEXT NOT NULL,binding_hash TEXT NOT NULL,target TEXT NOT NULL,sample_id TEXT NOT NULL,
                graph_hash TEXT NOT NULL,payload_json TEXT NOT NULL,payload_hash TEXT NOT NULL,
                PRIMARY KEY(owner,binding_hash,target,sample_id));''')

    def prepare(self,owner,snapshot_id):
        snapshot=self.snapshots.get(owner,snapshot_id);source=snapshot['block_id'];self.store.require_ready(owner,source)
        with self.store.connect() as db:
            block=self.store._block(db,owner,source)
            record_index=db.execute('SELECT content_hash FROM reference_record_indexes WHERE block_id=?',(source,)).fetchone()
        if block['entity']!='molecule' or record_index is None or block['rows']>5000:
            raise ValueError('片段准备需要已索引的分子参考快照，最多5000条')
        binding={'source_block_id':source,'source_record_index':record_index[0],'snapshot_id':snapshot_id,
                 'rules':fragment_rules.IMPLEMENTATION_SHA256,'vocabulary':fragment_rules.VOCABULARY_SHA256,
                 'preparer':PREPARER_SHA,'rdkit':rdBase.rdkitVersion}
        digest=canonical_hash(binding)
        with self.store.connect() as db:
            old=db.execute('''SELECT c.entry_json FROM fragment_preparations p JOIN compiled_tasks c
                ON p.compilation_id=c.compilation_id AND p.owner=c.owner
                WHERE p.owner=? AND p.snapshot_id=? AND p.binding_hash=?''',(owner,snapshot_id,digest)).fetchone()
        if old:
            entry=json.loads(old[0]);self.validate_entry(owner,entry)
            for item in entry['binary_tasks'].values():self.store.require_ready(owner,item['block_id'])
            return {'entry':entry,'reused':True,'new_nmr_records':0,'features_copied':0,'models_run':0}
        with self.store.connect() as db:
            members=[dict(r) for r in db.execute('SELECT * FROM members WHERE block_id=? ORDER BY row_number',(source,))]
        records={r['sample_id']:r for r in self.snapshots.records(owner,snapshot_id)}
        if set(records)!={r['sample_id'] for r in members}:raise ValueError('参考记录与特征行身份不一致')
        ordered=[records[m['sample_id']] for m in members]
        rules=fragment_rules.FrozenFragment412Rules(self.root/'configs/libraries/historical_fragment412.json')
        # Complete every known-reference enumeration before publishing any label space.
        results=[rules.label_reference(r) for r in ordered]
        binary={};support={role:{} for role in ROLES};occurrences=[]
        for col,item in enumerate(rules._entries):
            key=item['id'];target=definition(item)
            labels=['present' if r['labels'][col] else 'absent' for r in results]
            label_block=self.store.register_labels(owner=owner,source_block_id=source,labels=labels,vocabulary=['absent','present','unknown'],
                provenance={'label_rule':MATCHING,'target_revision':target['revision'],'fragment_binding':digest,
                            'vocabulary_sha256':fragment_rules.VOCABULARY_SHA256,'rule_sha256':fragment_rules.IMPLEMENTATION_SHA256})
            task=self.store.create_subset(owner=owner,block_id=label_block,targets=['absent','present'])
            preflight=self.store.preflight(owner,task)
            binary[key]={'block_id':label_block,'task_id':task,'definition':target,'preflight':preflight}
            for role in ROLES:
                support[role][key]={'positive':preflight['rows'][role]['present'],'negative':preflight['rows'][role]['absent'],
                    'positive_groups':preflight['groups'][role]['present'],'negative_groups':preflight['groups'][role]['absent'],'unknown':0}
            for record,result in zip(ordered,results):
                if not result['labels'][col]:continue
                payload=[{'atom_ids':hit['atoms'],'bond_ids':hit['bonds']} for hit in result['occurrences'][key]]
                occurrences.append((owner,digest,key,record['sample_id'],hashlib.sha256(record['canonical_smiles'].encode()).hexdigest(),
                                    json.dumps(payload,separators=(',',':')),canonical_hash(payload)))
        available=[key for key in rules.classes if binary[key]['preflight']['context_ready']]
        entry={'title':'联合片段 · 冻结412词表','asset_kind':'frozen_fragment412','snapshot_id':snapshot_id,
            'source_kind':snapshot['source_kind'],'source_block_id':source,'block_id':source,'entity':'molecule','raw_query':True,
            'target_kind':'multilabel','classes':rules.classes,'binary_tasks':binary,'implementation':'independent_binary_tasks',
            'decision_policy':'probabilities_only','total_rows':snapshot['report']['counts'],
            'fragment_preparation':{'binding':binding,'binding_hash':digest,'context_supported_targets':len(available),
                'default_targets':[x for x in ['F001','F003'] if x in available] or available[:2],
                'max_targets_per_run':16,'reference_scope':'existing_local_validation_snapshot','original_benchmark_split':False},
            'preflight':{'context_ready':len(available)==412,'label_support':support,'total_rows':snapshot['report']['counts'],
                'rows':{role:{key:support[role][key]['positive'] for key in rules.classes} for role in ROLES},
                'calibration_fitted':False,'evaluation_performed':False}}
        compilation=canonical_hash({'owner':owner,**entry});entry['compilation_id']=compilation
        with self.store.connect() as db:
            db.executemany('INSERT OR IGNORE INTO fragment_occurrences VALUES (?,?,?,?,?,?,?)',occurrences)
            db.execute('INSERT OR IGNORE INTO compiled_tasks VALUES (?,?,?,?)',(compilation,owner,snapshot_id,json.dumps(entry,ensure_ascii=False)))
            db.execute('INSERT INTO fragment_preparations VALUES (?,?,?,?)',(owner,snapshot_id,digest,compilation))
        return {'entry':entry,'reused':False,'new_nmr_records':0,'features_copied':0,'models_run':0}

    def validate_entry(self,owner,entry):
        if canonical_hash({'owner':owner,**{k:v for k,v in entry.items() if k!='compilation_id'}})!=entry.get('compilation_id'):
            raise ValueError('片段准备任务内容校验失败')
        self.store.require_ready(owner,entry['source_block_id'])
        return entry

    def evidence(self,owner,entry,target,record):
        self.validate_entry(owner,entry)
        if target not in entry['classes']:raise ValueError('片段不属于当前冻结任务')
        digest=entry['fragment_preparation']['binding_hash']
        with self.store.connect() as db:
            row=db.execute('SELECT graph_hash,payload_json,payload_hash FROM fragment_occurrences WHERE owner=? AND binding_hash=? AND target=? AND sample_id=?',
                           (owner,digest,target,record['sample_id'])).fetchone()
        if row is None:raise ValueError('该参考缺少已准备的片段阳性位置')
        hits=json.loads(row['payload_json'])
        if (not hits or canonical_hash(hits)!=row['payload_hash'] or
            hashlib.sha256(record['canonical_smiles'].encode()).hexdigest()!=row['graph_hash']):raise ValueError('片段位置与参考结构身份不一致')
        return {'known':True,'matches':hits,'truncated':False,'source':'prepared_occurrence_index'}


def main():
    from .store import LocalFeatureStore
    from .datasets import DatasetSnapshots
    parser=argparse.ArgumentParser();parser.add_argument('--root',type=Path,required=True);parser.add_argument('--snapshot-id',required=True);args=parser.parse_args()
    root=args.root.resolve();store=LocalFeatureStore(root/'storage/local')
    protocol=json.loads((root/'configs/features/historical_2662.json').read_text(encoding='utf-8'))
    index=FragmentIndex(store,DatasetSnapshots(store,protocol),root);result=index.prepare('local',args.snapshot_id);entry=result.pop('entry')
    print(json.dumps({**result,'case':'fragment412','compilation_id':entry['compilation_id'],'classes':len(entry['classes']),
        'context_supported_targets':entry['fragment_preparation']['context_supported_targets'],'matrix_shared':True},ensure_ascii=False,indent=2))

if __name__=='__main__':main()
