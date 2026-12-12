"""Explicit, bounded NMR histograms. Edges never depend on observed spectra."""
from __future__ import annotations

import hashlib
import math
from decimal import Decimal, InvalidOperation
from pathlib import Path
import numpy as np
from .features import canonical_hash
from .nmr_input import validate_nmr_records

IMPLEMENTATION_SHA=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
KIND='manual_bins_v1'
AXES=('c','h','hsqc_c','hsqc_h')
MAX_COLUMNS=4096
DEFAULT={'kind':KIND,'grids':[{'c':{'start':0.,'stop':230.,'width':10.},'h':{'start':0.,'stop':14.,'width':.5},
    'hsqc_c':{'start':0.,'stop':230.,'width':20.},'hsqc_h':{'start':0.,'stop':14.,'width':1.}}],
    'aggregation':'count','hsqc_pairs':'unique','c_type':True,'summary':True,'outside':'separate'}


def numeric(value):
    if type(value) not in (int,float) or abs(value)>100000 or not math.isfinite(value):
        raise ValueError('分箱边界和箱宽需为有限数值，绝对值不超过100000')
    return float(value)


def axis(value):
    if not isinstance(value,dict):raise ValueError('每个观测轴需要范围和箱宽，或显式边界数组')
    if set(value)=={'edges'}:
        edges=value['edges']
        if not isinstance(edges,list) or not 2<=len(edges)<=129:raise ValueError('每轴需要2至129个显式边界')
        edges=[numeric(v) for v in edges]
        if any(a>=b for a,b in zip(edges,edges[1:])):raise ValueError('显式边界必须严格递增，不能重复')
        return {'edges':edges},edges
    if set(value)!={'start','stop','width'}:raise ValueError('观测轴字段应为start、stop、width或edges')
    start,stop,width=[numeric(value[k]) for k in ('start','stop','width')]
    if start>=stop or width<=0:raise ValueError('分箱起点必须小于终点，箱宽必须大于0')
    # Decimal avoids spurious extra bins at e.g. 0.1 / 0.3. The last bin may
    # be shorter; stop is always an explicit, left-open upper endpoint.
    try:
        low,high,step=[Decimal(str(v)) for v in (start,stop,width)]
        count=int(((high-low)/step).to_integral_value(rounding='ROUND_CEILING'))
        if not 1<=count<=128:raise ValueError('每个观测轴最多128个范围内分箱，请增加箱宽')
        edges=[float(low+step*i) for i in range(count)]+[stop]
    except InvalidOperation:raise ValueError('无法生成有限分箱边界') from None
    if any(a>=b for a,b in zip(edges,edges[1:])):raise ValueError('箱宽低于数值精度，请增大箱宽')
    return {'start':start,'stop':stop,'width':width},edges


def configuration(value):
    if not isinstance(value,dict) or set(value)!=set(DEFAULT) or value.get('kind')!=KIND:raise ValueError('手动分箱配置字段或版本无效')
    if value['aggregation'] not in ('count','presence') or value['hsqc_pairs'] not in ('unique','observations') or value['outside'] not in ('separate','ignore'):
        raise ValueError('手动分箱的聚合、关联去重或范围外政策无效')
    if type(value['c_type']) is not bool or type(value['summary']) is not bool:raise ValueError('碳类型与统计特征开关需为布尔值')
    grids=value['grids']
    if not isinstance(grids,list) or not 1<=len(grids)<=3:raise ValueError('手动分箱需要1至3组网格')
    normalized=[];seen=set()
    for grid in grids:
        if not isinstance(grid,dict) or set(grid)!=set(AXES):raise ValueError('每组网格需要碳、氢及HSQC两个观测轴')
        cleaned={k:axis(grid[k])[0] for k in AXES}
        fingerprint=canonical_hash({k:axis(cleaned[k])[1] for k in AXES})
        if fingerprint in seen:raise ValueError('网格边界完全重复，请删除重复网格')
        seen.add(fingerprint);normalized.append(cleaned)
    config={'kind':KIND,'grids':normalized,**{k:value[k] for k in ('aggregation','hsqc_pairs','c_type','summary','outside')}}
    if _dimensions(config)>MAX_COLUMNS:raise ValueError('手动分箱超过4096列预算，请增加箱宽或减少网格')
    return config


def _dimensions(config):
    overflow=2 if config['outside']=='separate' else 0;total=20 if config['summary'] else 0
    for grid in config['grids']:
        widths={k:len(axis(grid[k])[1])-1+overflow for k in AXES}
        total+=widths['c']*(6 if config['c_type'] else 1)+widths['h']+widths['hsqc_c']*widths['hsqc_h']
    return total


def maximum_columns(config):return _dimensions(configuration(config))


def layout(config):
    names=[];blocks=[];grids=[];overflow=2 if config['outside']=='separate' else 0
    for number,grid in enumerate(config['grids'],1):
        axes={k:axis(grid[k])[1] for k in AXES};widths={k:len(v)-1+overflow for k,v in axes.items()}
        chunks=[('C',widths['c'])]+([('C_TYPE',5*widths['c'])] if config['c_type'] else [])
        chunks+=[('H',widths['h']),('HSQC',widths['hsqc_c']*widths['hsqc_h'])]
        grid_blocks=[]
        for modality,count in chunks:
            start=len(names);names.extend(f'grid{number}/{modality}/bin{i}' for i in range(count))
            block=[modality,None,None,start,len(names)];blocks.append(block);grid_blocks.append(block)
        grids.append({'axes':axes,'blocks':grid_blocks,'widths':widths})
    start=len(names)
    if config['summary']:
        for modality in ('C','H','HSQC_C','HSQC_H'):
            names.extend(modality+'/'+stat for stat in ('count','mean','std_ddof0','min','max'))
    return {'grids':grids,'feature_names':names,'features':len(names),'blocks':blocks,'summary_block':['SUMMARY',None,None,start,len(names)]}


def policy(config):
    return {'interval':'left_closed_right_open','last_bin':'retain_short_final_bin','outside':config['outside'],
        'aggregation':config['aggregation'],'duplicates_1d':'preserve_observations_before_aggregation',
        'hsqc_pairs':config['hsqc_pairs'],'c_type_order':[-1,0,1,2,3],
        'multiscale':'encode_each_grid_independently','summary':'raw_observations_ddof0_empty_zero' if config['summary'] else 'disabled',
        'missing_proton':'no_imputation','axis_order':'HSQC_C_major_H_minor','dtype':'float32',
        'input_precision':'float64_observations_then_float32_features','boundary_source':'explicit_configuration'}


def preview(config):
    config=configuration(config);expanded=layout(config)
    return {'configuration':config,**expanded,'policy':policy(config),'boundaries_learned':False,'model_started':False}


def _observed(records):
    if not isinstance(records,list) or not records:raise ValueError('动态特征需要非空观测谱列表')
    for start in range(0,len(records),128):validate_nmr_records(records[start:start+128])
    ids=[r['sample_id'] for r in records]
    if len(set(ids))!=len(ids):raise ValueError('动态特征样品ID需唯一且逐行对应')
    return ids


def fit(context_records,config):
    """Bind selected Context observations; no observation changes any edge."""
    config=configuration(config);identities=_observed(context_records)
    if len(identities)<2:raise ValueError('动态分箱至少需要两份Context谱')
    protocol={'kind':KIND,'configuration':config,'implementation_sha256':IMPLEMENTATION_SHA,
        'dependencies':{'numpy':np.__version__},'fit_role':'context','boundaries_learned':False,
        'context_ids_sha256':canonical_hash(identities),'context_observations_sha256':canonical_hash(context_records),
        **layout(config),'policy':policy(config)}
    protocol['state_sha256']=canonical_hash(protocol);return protocol


def validate_state(protocol,*,current=True):
    if not isinstance(protocol,dict) or protocol.get('kind')!=KIND:raise ValueError('手动分箱状态版本无效')
    if current and (protocol.get('implementation_sha256')!=IMPLEMENTATION_SHA or protocol.get('dependencies')!={'numpy':np.__version__}):
        raise ValueError('手动分箱实现或依赖已变化，请准备新版本')
    if canonical_hash({k:v for k,v in protocol.items() if k!='state_sha256'})!=protocol.get('state_sha256'):raise ValueError('手动分箱状态摘要不符')
    config=configuration(protocol.get('configuration'));expected=layout(config)
    if protocol.get('fit_role')!='context' or protocol.get('boundaries_learned') is not False or protocol.get('policy')!=policy(config):raise ValueError('手动分箱边界来源或编码政策不符')
    if any(protocol.get(k)!=v for k,v in expected.items()):raise ValueError('手动分箱边界、列数或顺序与配置不符')
    return protocol


def transform(records,protocol):
    validate_state(protocol);ids=_observed(records);config=protocol['configuration']
    output=np.zeros((len(records),protocol['features']),dtype=np.float32)
    for record,row in zip(records,output):
        carbon=np.asarray(record['carbon_rows'],dtype=np.float64).reshape(-1,3);proton=np.asarray(record['proton_rows'],dtype=np.float64).reshape(-1,2)
        by_id={int(c[0]):c[1] for c in carbon}
        pairs=[(by_id[int(h[1])],h[0]) for h in proton]
        if config['hsqc_pairs']=='unique':pairs=sorted(set(pairs))
        pairs=np.asarray(pairs,dtype=np.float64).reshape(-1,2)
        for grid in protocol['grids']:
            def indices(name,values):
                edges=grid['axes'][name];bins=np.searchsorted(edges,values,side='right')
                if config['outside']=='separate':return bins,np.ones(len(bins),dtype=bool)
                return bins-1,(values>=edges[0])&(values<edges[-1])
            cb,cv=indices('c',carbon[:,1]);hb,hv=indices('h',proton[:,0])
            pc,pcv=indices('hsqc_c',pairs[:,0]);ph,phv=indices('hsqc_h',pairs[:,1]);pv=pcv&phv
            values={'C':cb[cv],'C_TYPE':((carbon[:,2].astype(np.int64)+1)*grid['widths']['c']+cb)[cv],
                'H':hb[hv],'HSQC':(pc*grid['widths']['hsqc_h']+ph)[pv]}
            for modality,_,_,start,stop in grid['blocks']:
                counts=np.bincount(values[modality],minlength=stop-start)
                row[start:stop]=(counts>0) if config['aggregation']=='presence' else counts
        if config['summary']:
            start=protocol['summary_block'][3]
            with np.errstate(over='raise',invalid='raise'):
                try:
                    for values in (carbon[:,1],proton[:,0],pairs[:,0],pairs[:,1]):
                        row[start:start+5]=[len(values),values.mean(),values.std(ddof=0),values.min(),values.max()] if len(values) else 0
                        start+=5
                except (FloatingPointError,OverflowError):raise ValueError('观测超出动态特征的有限float32范围') from None
    if not np.isfinite(output).all():raise ValueError('动态特征包含非有限值')
    return ids,np.ascontiguousarray(output)
