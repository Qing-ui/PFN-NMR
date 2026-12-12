"""Auditable local structure+NMR snapshots; structures never enter feature encoding."""
from __future__ import annotations

import hashlib
import copy
from collections import defaultdict
import json
from pathlib import Path

import numpy as np
from rdkit import Chem, rdBase

from .features import FEATURE_IMPLEMENTATION_SHA, canonical_hash
from .nmr_input import encode_nmr_records, describe_nmr_records, OBSERVATION_IMPLEMENTATION_SHA
from .store import ROLES, file_hash
from .annotations import AnnotationCatalogs, UNKNOWN, validate_paths

IMPORTER_IMPLEMENTATION_SHA = file_hash(Path(__file__))


def connectivity(smiles):
    molecule = Chem.MolFromSmiles(smiles)
    if molecule is None or not 1 <= molecule.GetNumAtoms() <= 1000:
        raise ValueError("结构无法解析，或超出本地1000原子上限")
    canonical = Chem.MolToSmiles(molecule, isomericSmiles=True)
    grouped = Chem.Mol(molecule)
    Chem.RemoveStereochemistry(grouped)
    # A non-isomeric key already ignores isotopes in its text. Clear them before
    # removing H so [2H] does not turn into a non-idempotent explicit [H] key.
    # Atom maps are reference annotations, not molecular identity.
    for atom in grouped.GetAtoms():
        atom.SetIsotope(0)
        atom.SetAtomMapNum(0)
    grouped = Chem.RemoveHs(grouped)
    return canonical, Chem.MolToSmiles(grouped, isomericSmiles=False)


class DatasetSnapshots:
    def __init__(self, store, protocol):
        self.store, self.protocol = store, protocol
        self.root = store.root / "datasets"
        self.root.mkdir(exist_ok=True)
        with store.connect() as db:
            db.executescript("""
              CREATE TABLE IF NOT EXISTS dataset_snapshots (
                snapshot_id TEXT PRIMARY KEY, owner TEXT NOT NULL,
                manifest_json TEXT NOT NULL
              );
              CREATE TABLE IF NOT EXISTS compiled_tasks (
                compilation_id TEXT PRIMARY KEY, owner TEXT NOT NULL,
                snapshot_id TEXT NOT NULL REFERENCES dataset_snapshots(snapshot_id),
                entry_json TEXT NOT NULL
              );
            """)
        self.annotations = AnnotationCatalogs(store)

    def validate(self, owner, payload):
        if not isinstance(payload,dict) or not isinstance(payload.get("records"),list) or not 2 <= len(payload["records"]) <= 5000:
            raise ValueError("参考库JSON需包含2至5000条records")
        # Freeze the caller's logical input before deriving records and features.
        payload = copy.deepcopy(payload)
        input_files=[]
        if 'input_provenance' in payload:
            evidence=payload['input_provenance']
            if not isinstance(evidence,dict) or evidence.get('contract')!='reference_file_pairing_v1' or evidence.get('record_sha256')!=canonical_hash(payload['records']):
                raise ValueError('配对来源与当前记录不一致，请重新配对或移除失效来源后重新检查')
            for usage in ('structure','nmr'):
                item=evidence.get(usage)
                if not isinstance(item,dict) or not isinstance(item.get('source_name'),str) or not 1<=len(item['source_name'])<=200 or item.get('format') not in ('sdf','csv','tsv','xlsx') or not isinstance(item.get('file_sha256'),str) or len(item['file_sha256'])!=64 or any(c not in '0123456789abcdef' for c in item['file_sha256']):
                    raise ValueError('配对文件来源摘要无效')
                input_files.append({'usage':usage,**{k:item[k] for k in ('source_name','file_sha256','format')}})
        name = payload.get("name")
        if not isinstance(name,str) or not name.strip() or len(name)>100:
            raise ValueError("请填写不超过100字的参考库名称")
        source_kind = payload.get("source_kind")
        if source_kind not in {"experimental","predicted"}:
            raise ValueError("请明确谱数据为experimental或predicted")
        policy = payload.get("split_policy")
        if policy not in {"provided","group_hash"}:
            raise ValueError("请选择保留provided划分或新建group_hash结构组划分")
        seed = payload.get("seed",20261101)
        if type(seed) is not int or not 0 <= seed <= 2**31-1:
            raise ValueError("划分种子应为0至2147483647的整数")
        id_rows, declared_fields = defaultdict(list), {}
        for index, value in enumerate(payload['records'],1):
            if not isinstance(value,dict):continue
            sample=value.get('sample_id')
            if isinstance(sample,str):id_rows[sample].append(index)
            labels=value.get('labels',{})
            if isinstance(labels,dict):
                for key,label in labels.items():
                    if isinstance(key,str) and isinstance(label,str):declared_fields.setdefault(key,set()).add(label)
        records, features, errors, warnings, decisions = [], [], [], [], []
        for index, value in enumerate(payload["records"],1):
            field, sample = "record", ""
            decision={'row':index,'sample_id':str(value.get('sample_id',''))[:200] if isinstance(value,dict) else '',
                'status':'rejected','role':None,'observations':None,'issues':[],'warnings':[]}
            try:
                if not isinstance(value,dict):raise ValueError("记录应为对象")
                sample=value.get('sample_id');field='sample_id'
                if not isinstance(sample,str) or not sample.strip() or len(sample)>200:
                    raise ValueError("样本ID需非空且不超过200字")
                duplicate=id_rows[sample]
                if len(duplicate)>1:
                    positions='、'.join(map(str,duplicate[:10]))+('…' if len(duplicate)>10 else '')
                    raise ValueError(f'样本ID重复，记录序号{positions}（共{len(duplicate)}条）；重复ID的记录均排除，请修正原文件')
                field='smiles'
                if not isinstance(value.get('smiles'),str):raise ValueError("参考记录需要smiles，未知Query请从分析工作台导入")
                canonical,group=connectivity(value['smiles'])
                field='role'
                if policy=='provided':
                    role=value.get('role')
                    if role not in ROLES:raise ValueError("provided划分需逐行声明context/calibration/evaluation")
                else:
                    if 'role' in value:raise ValueError("已有role时请选择provided；不能隐式覆盖原划分")
                    bucket=int(canonical_hash({'group':group,'seed':seed})[:16],16)%100
                    role='context' if bucket<80 else 'calibration' if bucket<90 else 'evaluation'
                field='labels';labels=value.get('labels',{})
                if not isinstance(labels,dict) or any(not isinstance(k,str) or not isinstance(v,str) or not k.strip() or not v.strip() or len(k)>100 or len(v)>200 for k,v in labels.items()):
                    raise ValueError("labels应是标签字段到明确类别ID的字典，缺少标签请省略该键")
                if UNKNOWN in labels.values():raise ValueError('标签ID使用了保留值')
                field='nmr'
                observed={k:value.get(k) for k in ('sample_id','carbon_rows','proton_rows')}
                _,x=encode_nmr_records([observed],self.protocol)
                details=describe_nmr_records([observed])
                row_warnings=[{'row':index,'sample_id':sample,'field':'nmr',**w} for w in details['warnings']]
                record={'sample_id':sample,'smiles':value['smiles'],'canonical_smiles':canonical,'group':group,'role':role,
                    'carbon_rows':value['carbon_rows'],'proton_rows':value['proton_rows'],'labels':labels,'source_row':index}
                # Publish into all aligned collections only after every row check.
                records.append(record);features.append(x[0]);warnings.extend(row_warnings)
                decision.update(status='eligible',role=role,observations=details['samples'][0],warnings=row_warnings)
            except (ValueError,TypeError,KeyError,OverflowError) as error:
                issue={'row':index,'sample_id':decision['sample_id'],'field':field,'message':str(error)}
                errors.append(issue);decision['issues'].append(issue)
            decisions.append(decision)
        groups=defaultdict(list)
        for record in records:groups[record['group']].append(record)
        conflicts=[]
        for members in groups.values():
            if len({r['role'] for r in members})<2:continue
            for record in members:
                issue={'row':record['source_row'],'sample_id':record['sample_id'],'field':'role',
                    'message':'同一connectivity结构组跨数据角色；须一并修正这些记录的划分，不能跳过此检查'}
                conflicts.append(issue)
                decision=decisions[record['source_row']-1];decision['status']='blocked';decision['issues'].append(issue)
        fields={}
        for record in records:
            for field,label in record['labels'].items():fields.setdefault(field,set()).add(label)
        if len(fields)>32:raise ValueError('当前参考快照最多支持32个监督标签字段')
        declared_paths=validate_paths(payload.get('category_paths',{}),declared_fields)
        category_paths,excluded_paths={},[]
        for field,paths in declared_paths.items():
            kept={}
            for class_id,path in paths.items():
                if class_id in fields.get(field,set()):kept[class_id]=path
                else:excluded_paths.append({'field':field,'class_id':class_id,'reason':'该类别仅出现在被排除的记录中，没有保留其监督标签或路径'})
            if kept:category_paths[field]=kept
        blockers=[]
        if conflicts:blockers.append({'code':'group_role_conflict','message':f'{len(conflicts)}条记录所在结构组跨Context／校准／评估角色，请修正原划分。'})
        if len(records)<2:blockers.append({'code':'too_few_valid_records','message':f'只有{len(records)}条合格记录，导入至少需要2条。'})
        report={'quality_contract':'strict-reference-rows-v2','input_rows':len(payload['records']),
            'valid_rows':len(records),'invalid_rows':len(errors),'blocked_rows':len(conflicts),
            'eligible_rows':len(records)-len(conflicts),'structure_groups':len(groups),
            'counts':{role:sum(r['role']==role for r in records) for role in ROLES},
            'errors':errors,'warnings':warnings,'group_conflicts':conflicts,'fatal':bool(blockers),'blockers':blockers,
            'row_decisions':decisions,'excluded_category_paths':excluded_paths,'label_fields':sorted(fields),
            'structure_policy':'connectivity-v2: remove stereo, isotopes and atom maps; remove ordinary explicit H; source isomeric graph retained; no salt/charge/tautomer normalization',
            'source_kind':source_kind,'split_policy':policy,'seed':seed,'rdkit':rdBase.rdkitVersion}
        matrix=np.stack(features) if features else None
        if matrix is not None:matrix.setflags(write=False)
        metadata={'name':name.strip(),'source_kind':source_kind,'split_policy':policy,'seed':seed,
            'source':str(payload.get('source','user import'))[:500],'owner':owner,'original_sha256':canonical_hash(payload),
            'category_paths':category_paths,'encoded_values_sha256':hashlib.sha256(matrix).hexdigest() if matrix is not None else None,
            'feature_code_sha256':FEATURE_IMPLEMENTATION_SHA,'importer_sha256':IMPORTER_IMPLEMENTATION_SHA,
            'observation_validator_sha256':OBSERVATION_IMPLEMENTATION_SHA,'numpy':np.__version__,
            'schema_hash':canonical_hash(self.protocol),'report':report}
        if input_files:
            report['input_files']=input_files
            report['raw_files_archived']=False
            metadata['input_provenance_sha256']=canonical_hash(payload['input_provenance'])
        snapshot_id=canonical_hash({**metadata,'records':records})
        return {'snapshot_id':snapshot_id,'metadata':metadata,'records':records,'matrix':matrix,'original':payload}

    def _check_prepared(self, validated):
        metadata,records,matrix=validated['metadata'],validated['records'],validated['matrix']
        report=metadata['report']
        if metadata['schema_hash']!=canonical_hash(self.protocol):
            raise ValueError('预览与当前特征协议不一致，请重新检查')
        if report.get('quality_contract')!='strict-reference-rows-v2':
            raise ValueError('导入预览版本已过期，请重新检查原始文件')
        if canonical_hash(validated['original'])!=metadata['original_sha256'] or canonical_hash({**metadata,'records':records})!=validated['snapshot_id']:
            raise ValueError('预览后的导入内容发生变化，请重新检查；没有保存此版本')
        if not isinstance(matrix,np.ndarray) or matrix.dtype!=np.float32 or matrix.shape!=(len(records),self.protocol['features']) or not matrix.flags.c_contiguous:
            raise ValueError('预览特征与记录形状不一致，请重新检查')
        if not np.isfinite(matrix).all() or hashlib.sha256(matrix).hexdigest()!=metadata['encoded_values_sha256']:
            raise ValueError('预览特征发生变化或含非有限数值，请重新检查')
        retained=[r['source_row'] for r in records]
        rejected=[e['row'] for e in report['errors']]
        decisions=report['row_decisions']
        expected=list(range(1,len(validated['original']['records'])+1))
        if (len(retained)!=len(set(retained)) or len(rejected)!=len(set(rejected)) or set(retained)&set(rejected) or
            sorted([*retained,*rejected])!=expected or [d['row'] for d in decisions]!=expected or
            [d['row'] for d in decisions if d['status']=='eligible']!=retained or
            [d['row'] for d in decisions if d['status']=='rejected']!=rejected or
            report['valid_rows']!=len(records) or report['invalid_rows']!=len(rejected) or report['input_rows']!=len(expected)):
            raise ValueError('质量报告与保留／排除记录不一致，请重新检查')

    def commit(self, owner, validated, accept_valid_only=False):
        metadata, report = validated["metadata"], validated["metadata"]["report"]
        if metadata["owner"] != owner:
            raise PermissionError("该导入不属于当前工作区")
        if report["fatal"] or report["invalid_rows"] and accept_valid_only is not True:
            raise ValueError("请修复错误；如仅导入合格行，需明确选择该选项。结构组交叉不能跳过。")
        self._check_prepared(validated)
        records, snapshot_id = validated["records"], validated["snapshot_id"]
        block = self.store.register(owner=owner,snapshot=snapshot_id,schema_hash=metadata["schema_hash"],entity="molecule",
            matrix=validated["matrix"],sample_ids=[r["sample_id"] for r in records],groups=[r["group"] for r in records],
            roles=[r["role"] for r in records],labels=["__unlabelled__"]*len(records),vocabulary=["__unlabelled__","__reserved__"],
            provenance={"source_kind":metadata["source_kind"],"source":metadata["source"],"base_protocol_hash":metadata["schema_hash"],"feature_code_sha256":metadata["feature_code_sha256"],"importer_sha256":metadata["importer_sha256"],
                'observation_validator_sha256':metadata['observation_validator_sha256'],'quality_contract':report['quality_contract'],
                'encoded_values_sha256':metadata['encoded_values_sha256']})
        directory = self.root / snapshot_id
        directory.mkdir(exist_ok=True)
        content = "".join(json.dumps(r,ensure_ascii=False,separators=(",",":"))+"\n" for r in records)
        quality_content=json.dumps(report,ensure_ascii=False,indent=2).encode('utf-8')
        summary={k:v for k,v in report.items() if k not in {'errors','warnings','group_conflicts','row_decisions','excluded_category_paths'}}
        summary.update(warning_count=len(report['warnings']),excluded_category_path_count=len(report['excluded_category_paths']))
        manifest = {**metadata,"snapshot_id":snapshot_id,"block_id":block,"records_sha256":hashlib.sha256(content.encode()).hexdigest(),
            'report':summary,'quality_report_sha256':hashlib.sha256(quality_content).hexdigest(),
            'retained_rows':len(records),'excluded_invalid_rows':report['invalid_rows'],'excluded_source_rows':[e['row'] for e in report['errors']],
            "accepted_invalid_rows":report["invalid_rows"] if accept_valid_only else 0}
        records_path = directory/"records.jsonl"
        if records_path.exists() and file_hash(records_path) != manifest["records_sha256"]:
            raise ValueError("同名快照工件不一致")
        records_path.write_bytes(content.encode("utf-8"))
        (directory/"original.json").write_text(json.dumps(validated["original"],ensure_ascii=False),encoding="utf-8")
        (directory/"quality.json").write_bytes(quality_content)
        with self.store.connect() as db:
            db.execute("INSERT OR IGNORE INTO dataset_snapshots VALUES (?,?,?)",(snapshot_id,owner,json.dumps(manifest,ensure_ascii=False)))
        self.store.register_reference_records(owner,block,records)
        self.annotations.prepare(owner, manifest, records, metadata.get('category_paths'))
        return manifest

    def quality(self, owner, snapshot_id):
        """Explicit report read; snapshot lists keep only a bounded summary."""
        snapshot=self.get(owner,snapshot_id)
        if not snapshot.get('quality_report_sha256'):
            return {'snapshot_id':snapshot_id,'name':snapshot['name'],'status':'legacy_report',
                'report':snapshot['report'],'reason':'历史快照保留原报告，未追认为新版逐条质量检查；没有自动重校验或改写。'}
        content=(self.root/snapshot_id/'quality.json').read_bytes()
        if hashlib.sha256(content).hexdigest()!=snapshot['quality_report_sha256']:
            raise ValueError('质量报告校验失败；保留原文件，请检查工作区工件')
        return {'snapshot_id':snapshot_id,'name':snapshot['name'],'status':'verified_report',
            'report':json.loads(content),'quality_report_sha256':snapshot['quality_report_sha256']}

    def annotation_catalog(self, owner, snapshot_id, field):
        return self.annotations.get(owner, self.get(owner, snapshot_id), field)

    def prepare_annotations(self, owner, snapshot_id):
        """Explicit upgrade for pre-existing snapshots; never a read fallback."""
        snapshot = self.get(owner, snapshot_id)
        fields = snapshot['report']['label_fields']
        ready = []
        for field in fields:
            try:
                self.annotations.get(owner, snapshot, field)
                ready.append(field)
            except ValueError:
                pass
        if len(ready) == len(fields):
            return []
        return self.annotations.prepare(owner, snapshot, self.records(owner, snapshot_id), snapshot.get('category_paths'))

    def get(self, owner, snapshot_id):
        with self.store.connect() as db:
            row = db.execute("SELECT manifest_json FROM dataset_snapshots WHERE snapshot_id=? AND owner=?",(snapshot_id,owner)).fetchone()
        if row is None:
            raise PermissionError("参考快照不存在或无权访问")
        return json.loads(row[0])

    def records(self, owner, snapshot_id, sample_ids=None):
        manifest = self.get(owner,snapshot_id)
        if manifest.get("archive_reference"):
            from .workspace import ReferenceCatalog
            reference = manifest["archive_reference"]
            catalog = ReferenceCatalog(self.store,self.store.root.parents[1])
            _,revision = catalog._entry(owner,reference["case"])
            if revision != reference["revision"]:
                raise ValueError("参考档案版本与快照不一致")
            with self.store.connect() as db:
                self.store._block(db,owner,manifest["block_id"])
                if sample_ids is None:
                    sample_ids = [row[0] for row in db.execute(
                        "SELECT sample_id FROM members WHERE block_id=? ORDER BY row_number",(manifest["block_id"],))]
                else:
                    ids = sorted(set(sample_ids))
                    for start in range(0,len(ids),500):
                        chunk = ids[start:start+500]
                        marks = ",".join("?" for _ in chunk)
                        count = db.execute(f"SELECT COUNT(*) FROM members WHERE block_id=? AND sample_id IN ({marks})",
                            (manifest["block_id"],*chunk)).fetchone()[0]
                        if count != len(chunk):
                            raise PermissionError("样品不属于当前参考快照")
                    sample_ids = ids
            rows = catalog.records(owner,reference["case"],sample_ids)
            for row in rows:
                row["canonical_smiles"] = row["canonical_isomeric_smiles"]
            return rows
        if sample_ids is not None:
            return self.store.reference_records(owner,manifest['block_id'],sample_ids)
        path = self.root / manifest["snapshot_id"] / "records.jsonl"
        if file_hash(path) != manifest["records_sha256"]:
            raise ValueError("原始结构／谱记录校验失败")
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    def list(self, owner):
        with self.store.connect() as db:
            return [json.loads(r[0]) for r in db.execute("""
                SELECT manifest_json FROM dataset_snapshots WHERE owner=?
                AND json_type(manifest_json,'$.archive_reference') IS NULL ORDER BY rowid DESC
            """,(owner,))]
