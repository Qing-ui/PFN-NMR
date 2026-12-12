"""One shared numeric projection for exact support of custom corpus rules."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from . import corpus_fragments as fragments
from .coconut_build import BuildLease, atomic_json, file_stamp
from .coconut_store import CoconutCatalog, VARIANT_BITS, readonly
from .corpus_tasks import ROLE
from .features import canonical_hash


FORMAT = 'pfn-corpus-rule-support-v1'


def directory(catalog):
    return catalog.root/'prepared/rule_support_v1'


def binding(catalog):
    fragment_root = fragments.directory(catalog)
    return {'format':FORMAT, 'corpus':catalog.revision, 'pool':fragments.manifest(fragment_root)['revision'],
            'artifacts':file_stamp(fragment_root/'index.sqlite')}


def receipt(catalog):
    root = directory(catalog)
    target = root/'manifest.json'
    if not target.is_file():
        return None
    value = json.loads(target.read_text('utf-8'))
    if value['binding'] != binding(catalog) or value['revision'] != canonical_hash(value['binding']):
        raise ValueError('自定义任务资格索引与系统参考库不一致')
    if value['projection'] != file_stamp(root/'eligibility.npz'):
        raise ValueError('自定义任务资格索引文件已变化')
    if value.get('parse_audit') and value['parse_audit']['source']!=file_stamp(catalog.root/'catalog.sqlite'):
        raise ValueError('自定义任务结构状态来源已变化')
    return value


def prepare(catalog):
    root = directory(catalog)
    root.mkdir(parents=True, exist_ok=True)
    with BuildLease(root):
        if value := receipt(catalog):
            return _certify(catalog,root,value)
        source = binding(catalog)
        arrays = {}
        with readonly(fragments.directory(catalog)/'index.sqlite') as db:
            for role in ROLE.values():
                for variant in VARIANT_BITS:
                    rows = db.execute('SELECT row_id,group_id FROM eligible WHERE role=? AND variant=? ORDER BY row_id',
                                      (role,variant)).fetchall()
                    prefix=role+'_'+variant
                    groups={}
                    array = np.asarray([(row, groups.setdefault(group,len(groups))) for row,group in rows],
                                       dtype=np.int32).reshape(-1,2)
                    arrays[prefix+'_ids'] = array[:,0].copy()
                    arrays[prefix+'_groups'] = array[:,1].copy()
                    arrays[prefix+'_counts'] = np.bincount(array[:,1],minlength=len(groups)).astype(np.int32)
        if source!=binding(catalog):
            raise ValueError('自定义任务资格来源在准备期间变化')
        temporary = root/'eligibility.tmp.npz'
        np.savez(temporary,**arrays)
        projection = root/'eligibility.npz'
        temporary.replace(projection)
        value={'binding':source,'revision':canonical_hash(source),'projection':file_stamp(projection)}
        return _certify(catalog,root,value)


def _certify(catalog,root,value):
    if 'parse_audit' not in value:
        source=catalog.root/'catalog.sqlite'
        stamp=file_stamp(source)
        with readonly(source) as db:
            statuses=dict(db.execute('SELECT parse_status,COUNT(*) FROM compounds WHERE default_mask!=0 GROUP BY parse_status'))
        if file_stamp(source)!=stamp:
            raise ValueError('系统参考结构状态在审计期间变化')
        value['parse_audit']={'source':stamp,'eligible_statuses':statuses}
        atomic_json(root/'manifest.json',value)
    return value


def counts(arrays, rows, signs):
    output=[]
    for role in ROLE.values():
        for variant in VARIANT_BITS:
            prefix=role+'_'+variant
            eligible=arrays[prefix+'_ids']
            groups=arrays[prefix+'_groups']
            baseline=arrays[prefix+'_counts']
            if len(eligible):
                positions=np.searchsorted(eligible,rows)
                in_pool=(positions<len(eligible)) & (eligible[positions.clip(max=len(eligible)-1)]==rows)
                present=groups[positions[in_pool & (signs==1)]]
                unknown=groups[positions[in_pool & (signs==-1)]]
            else:
                present=unknown=np.empty(0,dtype=np.int32)
            known_counts=np.bincount(present,minlength=len(baseline))
            unknown_counts=np.bincount(unknown,minlength=len(baseline))
            output.extend([(role,variant,'present',len(present),int(np.count_nonzero(known_counts))),
                           (role,variant,'unknown',len(unknown),int(np.count_nonzero(unknown_counts))),
                           (role,variant,'absent',len(eligible)-len(present)-len(unknown),
                            int(np.count_nonzero(baseline>known_counts+unknown_counts)))])
    return output


def calculate(catalog,db):
    if not receipt(catalog):
        return None
    labels=np.asarray(db.execute('SELECT row_id,sign FROM labels ORDER BY row_id').fetchall(),dtype=np.int64).reshape(-1,2)
    with np.load(directory(catalog)/'eligibility.npz',allow_pickle=False) as arrays:
        return counts(arrays,labels[:,0],labels[:,1])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--catalog',required=True,type=Path)
    args=parser.parse_args()
    catalog=CoconutCatalog(args.catalog)
    try:
        print(json.dumps(prepare(catalog),indent=2))
    finally:
        catalog.close()


if __name__=='__main__':
    main()
