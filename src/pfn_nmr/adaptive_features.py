"""Built-in Context-fitted quantile histograms; never accepts labels/structures.

This is a new feature recipe, not a variant of the historical 2662 columns.
It uses the same observable NMR DTO and exports every learned edge and column.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np

from .features import canonical_hash
from .nmr_input import validate_nmr_records

IMPLEMENTATION_SHA=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
KIND='context_quantile_v1'
DEFAULT={'kind':KIND,'c_bins':32,'h_bins':32,'hsqc_c_bins':16,'hsqc_h_bins':16}


def configuration(value):
    if value is None:return None
    if not isinstance(value,dict) or set(value)!=set(DEFAULT) or value.get('kind')!=KIND:
        raise ValueError('动态分箱配置字段或版本无效')
    for field,maximum in [('c_bins',64),('h_bins',64),('hsqc_c_bins',32),('hsqc_h_bins',32)]:
        if type(value[field]) is not int or not 2<=value[field]<=maximum:
            raise ValueError('动态分箱数量超出范围')
    return {k:value[k] for k in DEFAULT}


def maximum_columns(config):
    c=configuration(config)
    return 6*(c['c_bins']+2)+c['h_bins']+2+(c['hsqc_c_bins']+2)*(c['hsqc_h_bins']+2)+20


def _observed(records):
    if not isinstance(records,list) or not records:raise ValueError('动态特征需要非空观测谱列表')
    identities=[];observations=[]
    for start in range(0,len(records),128):validate_nmr_records(records[start:start+128])
    for record in records:
        identities.append(record['sample_id'])
        carbon=np.asarray(record['carbon_rows'],dtype=np.float64).reshape(-1,3)
        proton=np.asarray(record['proton_rows'],dtype=np.float64).reshape(-1,2)
        by_id={int(r[0]):r[1] for r in carbon}
        # Keep 1D duplicates. Deduplicate only identical observed HSQC pairs
        # within a record, as explicitly declared in the new recipe.
        pairs=np.asarray(sorted({(by_id[int(r[1])],r[0]) for r in proton}),dtype=np.float64).reshape(-1,2)
        observations.append((carbon,proton,pairs))
    if len(set(identities))!=len(identities):raise ValueError('动态特征样品ID需唯一且逐行对应')
    return identities,observations


def _edges(values,low,high,bins):
    values=np.asarray(values,dtype=np.float64)
    in_range=values[(values>=low)&(values<high)]
    interior=np.quantile(in_range,np.arange(1,bins)/bins,method='linear') if len(in_range) else []
    return sorted({float(low),float(high),*(float(v) for v in interior if low<v<high)})


def _columns(axes):
    # Each axis has an explicit underflow and overflow bin. C_TYPE includes
    # its own unknown bucket followed by C/CH/CH2/CH3.
    widths={k:len(v)+1 for k,v in axes.items()};names=[];blocks=[]
    for modality,count in [('C',widths['c']),('C_TYPE',5*widths['c']),('H',widths['h']),
                           ('HSQC',widths['hsqc_c']*widths['hsqc_h'])]:
        start=len(names);names.extend(modality+'/q'+str(i) for i in range(count))
        blocks.append([modality,None,None,start,len(names)])
    start=len(names)
    for modality in ['C','H','HSQC_C','HSQC_H']:
        names.extend(modality+'/'+stat for stat in ['count','mean','std_ddof0','min','max'])
    return names,blocks,['SUMMARY',None,None,start,len(names)]


def _policy():
    return {'interval':'left_closed_right_open','outside':'separate_underflow_overflow',
            'duplicates_1d':'preserve','hsqc_pairs':'deduplicate_per_record',
            'c_type_order':[-1,0,1,2,3],'summary':'raw_observations_ddof0_empty_zero',
            'axis_order':'HSQC_C_major_H_minor','missing_proton':'no_imputation',
            'input_precision':'float64_observations_then_float32_features','dtype':'float32'}


def fit(context_records,config):
    """Only observable, structure-free Context records can enter this function."""
    config=configuration(config)
    if config is None:raise ValueError('请显式选择动态分箱配置')
    if len(context_records)<2:raise ValueError('动态分箱至少需要两份Context谱')
    identities,observed=_observed(context_records)
    pooled=lambda index,col:np.concatenate([r[index][:,col] for r in observed])
    axes={'c':_edges(pooled(0,1),0.,230.,config['c_bins']),
          'h':_edges(pooled(1,0),0.,14.,config['h_bins']),
          'hsqc_c':_edges(pooled(2,0),0.,230.,config['hsqc_c_bins']),
          'hsqc_h':_edges(pooled(2,1),0.,14.,config['hsqc_h_bins'])}
    names,blocks,summary=_columns(axes)
    protocol={'kind':KIND,'configuration':config,'implementation_sha256':IMPLEMENTATION_SHA,
              'dependencies':{'numpy':np.__version__},
              'fit_role':'context','context_ids_sha256':canonical_hash(identities),
              'context_observations_sha256':canonical_hash(context_records),
              'axes':axes,'features':len(names),'feature_names':names,'blocks':blocks,'summary_block':summary,
              'policy':_policy()}
    protocol['state_sha256']=canonical_hash(protocol)
    return protocol


def validate_state(protocol,*,current=True):
    if not isinstance(protocol,dict) or protocol.get('kind')!=KIND or (current and protocol.get('implementation_sha256')!=IMPLEMENTATION_SHA):
        raise ValueError('动态特征状态版本与当前转换器不匹配')
    body={k:v for k,v in protocol.items() if k!='state_sha256'}
    if canonical_hash(body)!=protocol.get('state_sha256'):raise ValueError('动态分箱状态摘要不符')
    if protocol.get('fit_role')!='context' or protocol.get('policy')!=_policy():raise ValueError('动态特征拟合角色或编码政策不符')
    if current and protocol.get('dependencies')!={'numpy':np.__version__}:raise ValueError('动态特征状态依赖版本不符，请准备新版本')
    config=configuration(protocol.get('configuration'))
    for name,high,field in [('c',230.,'c_bins'),('h',14.,'h_bins'),('hsqc_c',230.,'hsqc_c_bins'),('hsqc_h',14.,'hsqc_h_bins')]:
        values=protocol.get('axes',{}).get(name)
        if not isinstance(values,list) or not 2<=len(values)<=config[field]+1 or values[0]!=0. or values[-1]!=high or any(type(v) not in (int,float) or not np.isfinite(v) for v in values) or any(a>=b for a,b in zip(values,values[1:])):
            raise ValueError('动态分箱边界无效')
    names,blocks,summary=_columns(protocol['axes'])
    if protocol.get('feature_names')!=names or protocol.get('blocks')!=blocks or protocol.get('summary_block')!=summary or protocol.get('features')!=len(names):
        raise ValueError('动态特征列与边界或顺序不一致')
    return protocol


def transform(records,protocol):
    """Transform only; heldout/Query can never update edges or the column set."""
    validate_state(protocol);identities,observed=_observed(records)
    axes=protocol['axes'];widths={k:len(v)+1 for k,v in axes.items()}
    output=np.zeros((len(records),protocol['features']),dtype=np.float32)
    def bin_index(name,values):return np.searchsorted(axes[name],values,side='right')
    for row,(carbon,proton,pairs) in zip(output,observed):
        cb=bin_index('c',carbon[:,1]);hb=bin_index('h',proton[:,0])
        pair_index=bin_index('hsqc_c',pairs[:,0])*widths['hsqc_h']+bin_index('hsqc_h',pairs[:,1])
        indices={'C':cb,'C_TYPE':(carbon[:,2].astype(np.int64)+1)*widths['c']+cb,'H':hb,'HSQC':pair_index}
        for modality,_,_,start,stop in protocol['blocks']:
            row[start:stop]=np.bincount(indices[modality],minlength=stop-start)
        start=protocol['summary_block'][3]
        with np.errstate(over='raise',invalid='raise'):
            try:
                for values in [carbon[:,1],proton[:,0],pairs[:,0],pairs[:,1]]:
                    row[start:start+5]=[len(values),values.mean(),values.std(ddof=0),values.min(),values.max()] if len(values) else 0
                    start+=5
            except (FloatingPointError,OverflowError):raise ValueError('观测超出动态特征的有限float32范围') from None
    if not np.isfinite(output).all():raise ValueError('动态特征包含非有限值')
    return identities,np.ascontiguousarray(output)
