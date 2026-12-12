"""Import the read-only frozen train/validation export into shared local storage.

No model is run by the importer. Original validation is reserved as Calibration,
because it was used for historical model selection. Original test is excluded.
"""
from __future__ import annotations

import argparse
import io
import json
import sqlite3
import tempfile
import zipfile
from contextlib import ExitStack
from pathlib import Path

import numpy as np
from rdkit import Chem

from .features import FeatureState, canonical_hash, encode_observed_record
from .datasets import connectivity
from .store import LocalFeatureStore, file_hash
from .workspace import ReferenceCatalog
from .vocabularies import load_historical_vocabularies

EXPECTED = {
    'labels.npy':'098f474eb8492e33541bf4f12b661bbe1954fc591c3a9d6d52580522f237c343',
    'sample_ids.npy':'c9c152ddfbfefe826b5fd70a206b066c52143eff9ea1cba47da5d80af48e9f0d',
    'split.npy':'b4f3e6e1a171d6965ee181f71249b264b98c9ed0b2bfb5346b0f6ba05be7045a',
    'train_constant_mask.npy':'20c68d635e5a4ae45e8c8108b128f9cddd3040c76a2d940fdf6be76983e17428',
}


def import_export(root, archive):
    root,archive=Path(root).resolve(),Path(archive).resolve()
    vocabulary=load_historical_vocabularies(root)
    if vocabulary['status']!='recovered':raise ValueError('Verified vocabulary is required')
    classes=vocabulary['skeleton']['classes']
    protocol=json.loads((root/'configs/features/historical_2662.json').read_text(encoding='utf-8'))
    folder=root/'data/historical584_20261101'
    folder.mkdir(parents=True,exist_ok=True)
    if (folder/'records.sqlite').exists():raise ValueError('Frozen record index already exists; inspect the previous import')
    with zipfile.ZipFile(archive) as z, tempfile.TemporaryDirectory(dir=folder) as temporary, ExitStack() as cleanup:
        metadata=json.loads(z.read('export_manifest.json'))
        if metadata['source_hashes']!=EXPECTED or metadata['original_rows']!=58290 or metadata['excluded_original_test_rows']!=5826 or metadata['export_rows']!=52464:
            raise ValueError('Export does not match the frozen 584 source identity')
        def array(name):return np.load(io.BytesIO(z.read(name+'.npy')),allow_pickle=False)
        sample_ids,labels,split,original_indices=[array(name) for name in ['sample_ids','labels','split','original_indices']]
        original_mask=array('train_constant_mask')
        matrix_path=Path(temporary)/'X_raw.npy'
        with z.open('X_raw.npy') as source,matrix_path.open('wb') as destination:
            import shutil
            shutil.copyfileobj(source,destination)
        matrix=np.load(matrix_path,mmap_mode='r',allow_pickle=False)
        cleanup.callback(matrix._mmap.close)
        if matrix.shape!=(52464,2662) or set(labels)!=set(classes) or not np.array_equal(np.unique(split,return_counts=True)[1],[46609,5855]) or set(split)!={0,1}:
            raise ValueError('Export shape, role counts or label coverage mismatch')
        if len(set(sample_ids))!=len(sample_ids) or len(set(original_indices))!=len(split):raise ValueError('Duplicate source identity')
        roles,groups,canonical_changes=[],[],[]
        structures={c:set() for c in classes}
        db=sqlite3.connect(Path(temporary)/'records.sqlite')
        try:
            db.execute('CREATE TABLE records(sample_id TEXT PRIMARY KEY, label TEXT NOT NULL, role TEXT NOT NULL, record_json TEXT NOT NULL)')
            db.execute('CREATE INDEX records_class_role ON records(label,role,sample_id)')
            with z.open('records.jsonl') as stream:
                for index,line in enumerate(stream):
                    record=json.loads(line)
                    role='context' if split[index]==0 else 'calibration'
                    if record['sample_id']!=str(sample_ids[index]) or record['label']!=str(labels[index]) or record['role']!=role:
                        raise ValueError('Raw record membership mismatch at row '+str(index))
                    if not np.array_equal(encode_observed_record(record,protocol),matrix[index]):
                        raise ValueError('Raw NMR does not rebuild exactly at row '+str(index))
                    # Only known reference structure is read here; never Query.
                    molecule=Chem.MolFromSmiles(record['canonical_isomeric_smiles'])
                    old_group=Chem.MolFromSmiles(record['group_id'])
                    current=connectivity(record['canonical_isomeric_smiles'])[1] if molecule else None
                    if current is None or old_group is None or current!=connectivity(record['group_id'])[1]:
                        raise ValueError('Connectivity group semantics mismatch at row '+str(index))
                    if current!=record['group_id']:canonical_changes.append([record['sample_id'],record['group_id'],current])
                    record['historical_group_id']=record['group_id']
                    record['group_id']=current
                    record['canonical_smiles']=current
                    groups.append(current);roles.append(role)
                    if role=='context':structures[record['label']].add(record['skeleton_smiles'])
                    db.execute('INSERT INTO records VALUES (?,?,?,?)',(record['sample_id'],record['label'],role,json.dumps(record,separators=(',',':'))))
                    if index%5000==0:print(json.dumps({'stage':'validate_raw_records','rows':index,'total':len(split)}),flush=True)
            if len(groups)!=len(split):raise ValueError('Incomplete record export')
            db.commit()
        finally:db.close()
        state=FeatureState.fit(matrix[split==0],sample_ids[split==0],protocol)
        if not np.array_equal(state.mask,original_mask) or int(state.mask.sum())!=1284:
            raise ValueError('Context-fitted mask differs from frozen full-feature mask')
        if any(len(values)!=1 for values in structures.values()) or structures['OTHER']!={'NA'}:
            raise ValueError('Historical skeleton-to-graph mapping is ambiguous')
        graphs={c:None if c=='OTHER' else next(iter(values)) for c,values in structures.items()}
        # Historical abstraction strings are label metadata, not all guaranteed
        # to represent sanitizable molecules. Preserve/reveal failures instead
        # of editing charge/aromaticity or removing a prediction class.
        invalid_graphs=[c for c,smiles in graphs.items() if smiles and Chem.MolFromSmiles(smiles) is None]
        store=LocalFeatureStore(root/'storage/local')
        archive_sha=file_hash(archive)
        block=store.register(owner='local',snapshot='historical584-train-validation-20261101',schema_hash=canonical_hash(protocol),
            entity='molecule',matrix=matrix,sample_ids=sample_ids,groups=groups,roles=roles,labels=labels,vocabulary=classes,
            provenance={'base_protocol_hash':canonical_hash(protocol),'source_kind':'predicted','source':'COCONUT / Mnova; frozen584',
                'archive_sha256':archive_sha,'original_validation_role':'calibration; not independent evaluation',
                'original_test_excluded':True,'all_raw_rows_rebuilt_exactly':True,'source_manifest_sha256':vocabulary['source_manifest_sha256']})
        task=store.create_subset(owner='local',block_id=block,targets=classes)
        manifest={**metadata,'archive_sha256':archive_sha,'records':len(groups),'classes':classes,'roles':{'context':46609,'calibration':5855,'evaluation':0},
            'all_raw_rows_rebuilt_exactly':True,'context_mask_sha256':state.manifest()['mask_sha256'],
            'canonicalization_changed_rows':len(canonical_changes),'canonicalization_changes_sha256':canonical_hash(canonical_changes),
            'role_isolation_rechecked_current_rdkit':True,
            'frozen_mask_equal':True,'retained_columns':1284,'original_test_used':False,'source_kind':'predicted',
            'skeleton_graphs':graphs,'invalid_skeleton_graph_classes':invalid_graphs,'label_generation_rule_available':False}
        (Path(temporary)/'records.sqlite').replace(folder/'records.sqlite')
        (folder/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
        entry={'block_id':block,'task_id':task,'classes':classes,'title':'骨架分类 · 完整584类','asset_kind':'historical584','source_kind':'predicted'}
        revision=ReferenceCatalog(store,root).register('local','skeleton584',entry,folder.relative_to(root).as_posix())
        result={'block_id':block,'task_id':task,'registry_revision':revision,'archive_sha256':archive_sha,
            'rows':len(matrix),'context':46609,'calibration':5855,'evaluation':0,'classes':len(classes),'retained_columns':1284,
            'all_raw_rows_rebuilt_exactly':True,'original_test_used':False}
        (folder/'import_result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
        return result


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--root',type=Path,required=True)
    parser.add_argument('--archive',type=Path,required=True)
    args=parser.parse_args()
    print(json.dumps(import_export(args.root,args.archive),indent=2),flush=True)


if __name__=='__main__':main()
