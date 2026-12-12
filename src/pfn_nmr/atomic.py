"""Structure-blind carbon-resonance Query encoding, using the frozen 5324 recipe."""
from __future__ import annotations

import hashlib
import csv
import re
from pathlib import Path
import numpy as np

from .features import canonical_hash, encode_query_records, encode_observed_record

IMPLEMENTATION_SHA = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
CARBON_PROTOCOL_SHA = '1a994b5c1aa98e0193cb689584a3c3112f6f5076ea92b59896d61759885d1ba9'
RECIPE = {'version':'historical-carbon5324-v1','order':['center_occupied_bins','remaining_environment_counts'],
    'center_summary':'all zero','center_removal':'source resonance ID and attached proton parent ID before binning',
    'equal_shifts':'other resonance IDs retained','required_center_h_count':3,
    'upstream_schema_sha256':'121591e8145b777e305bcb03ddd0eb2e854e0a4408457166734d9504f976c896',
    'upstream_parent_builder_sha256':'9b5c7c89bac8edf0e574b8e0b0b20c9364c6fd1ee81d7b48917dd690e63c8361',
    'carbon_protocol_sha256':CARBON_PROTOCOL_SHA}


def schema_hash(protocol):
    return canonical_hash({'base_protocol':protocol,'carbon_protocol_sha256':CARBON_PROTOCOL_SHA})


def _validate_peak_rows(records):
    for record in records:
        for field,width,description in [('carbon_rows',3,'[共振编号, δC, 碳类型]'),('proton_rows',2,'[δH, 关联碳编号]')]:
            rows=record[field]
            if not isinstance(rows,list) or any(not isinstance(row,list) or len(row)!=width for row in rows):
                raise ValueError(f'{field}应为逐行数组，每行格式为{description}')


def _hydrogen_count(value):
    if type(value) is not int or value not in (0,1,2,3):raise ValueError('逐碳任务氢数必须明确为0、1、2或3')
    return value


def preview_atomic_input(records, protocol, hydrogen_count=3):
    """Validate observable spectra before a user selects any prediction peaks."""
    hydrogen_count=_hydrogen_count(hydrogen_count)
    if not isinstance(records,list) or not 1 <= len(records) <= 128:
        raise ValueError('逐碳输入需要1至128个样本')
    required={'sample_id','carbon_rows','proton_rows'}
    allowed=required|{'target_resonance_ids'}
    if any(not isinstance(r,dict) or not required <= set(r) or not set(r) <= allowed for r in records):
        raise ValueError('逐碳Query只允许谱学字段和目标碳峰，不能包含结构或标签')
    _validate_peak_rows(records)
    encode_query_records([{k:r[k] for k in required} for r in records],protocol)
    normalized=[{**r,'target_resonance_ids':r.get('target_resonance_ids',[])} for r in records]
    selected=[]
    for record in normalized:
        targets=record['target_resonance_ids']
        if not isinstance(targets,list) or any(type(v) is not int for v in targets) or len(set(targets))!=len(targets):
            raise ValueError('目标碳峰必须是互不重复的整数共振ID')
        if targets:selected.append(record)
    count=0
    if selected:
        count=len(encode_atomic_records(selected,protocol,hydrogen_count)[0])
    return {'records':normalized,'samples':len(normalized),'selected_peaks':count}


def parse_atomic_table(sample_id, table, protocol, hydrogen_count=3):
    """Parse observed peak rows; generate internal resonance links, never graphs."""
    if not isinstance(sample_id,str) or not sample_id.strip() or len(sample_id)>120:
        raise ValueError('请输入1至120字的样本名称')
    if not isinstance(table,str) or not table.strip():raise ValueError('请先输入峰表')
    lines=[(i+1,line) for i,line in enumerate(table.splitlines()) if line.strip()]
    if len(lines)>1001:raise ValueError('单个样本最多1000个碳峰')
    types={'C':0,'CH':1,'CH2':2,'CH3':3,'0':0,'1':1,'2':2,'3':3,'-1':-1,'未知':-1,'UNKNOWN':-1,'?':-1}
    headers={'δc','δc/ppm','delta_c','delta_c_ppm','碳位移','碳位移/ppm','¹³c','13c'}
    hydrogen=re.compile(r'([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)(?:\s*[x×*]\s*([1-4]))?')
    carbons,protons=[],[]
    for index,(line_number,line) in enumerate(lines):
        if '\t' in line:cells=line.split('\t')
        elif ',' in line:cells=next(csv.reader([line]))
        else:cells=re.split(r'\s+',line.strip(),maxsplit=2)
        cells=[c.strip() for c in cells]
        if index==0 and re.sub(r'\s+','',cells[0]).lower() in headers:continue
        if len(cells)==2:cells.append('')
        if len(cells)!=3:raise ValueError(f'第{line_number}行需有3列：δC、碳类型、关联δH；用制表符或逗号分列')
        kind=cells[1].upper().translate(str.maketrans('₀₁₂₃','0123'))
        if kind not in types:raise ValueError(f'第{line_number}行碳类型需为C、CH、CH2、CH3或未知')
        try:shift=float(cells[0])
        except ValueError:raise ValueError(f'第{line_number}行δC不是数值') from None
        if not np.isfinite(shift):raise ValueError(f'第{line_number}行δC必须是有限数值')
        resonance=len(carbons)
        carbons.append([resonance,shift,types[kind]])
        if cells[2] in ('','—','-'):continue
        tokens=re.split(r'[;；/、]+',cells[2])
        if len(tokens)>8:raise ValueError(f'第{line_number}行关联氢过多，请检查列分隔')
        for token in tokens:
            match=hydrogen.fullmatch(token.strip())
            if not match:raise ValueError(f'第{line_number}行δH格式无效；多个位移用分号分隔，等价氢可写1.20×3')
            h_shift=float(match[1])
            if not np.isfinite(h_shift):raise ValueError(f'第{line_number}行δH必须是有限数值')
            protons.extend([[h_shift,resonance]]*int(match[2] or 1))
    if not carbons:raise ValueError('峰表没有碳峰数据')
    if len(carbons)>1000:raise ValueError('单个样本最多1000个碳峰')
    record={'sample_id':sample_id.strip(),'carbon_rows':carbons,'proton_rows':protons,'target_resonance_ids':[]}
    return preview_atomic_input([record],protocol,hydrogen_count)


def encode_atomic_records(records, protocol, hydrogen_count=3):
    """One row per selected resonance of the explicitly declared CH0–CH3 task."""
    hydrogen_count=_hydrogen_count(hydrogen_count)
    label=['CH₀','CH','CH₂','CH₃'][hydrogen_count]
    if not isinstance(records,list) or not records or len(records)>128:
        raise ValueError('逐碳输入需要1至128个样本')
    allowed={'sample_id','carbon_rows','proton_rows','target_resonance_ids'}
    if any(not isinstance(r,dict) or set(r)!=allowed for r in records):
        raise ValueError('逐碳Query只允许sample_id、carbon_rows、proton_rows、target_resonance_ids；不能包含结构或标签')
    for record in records:
        selected=record['target_resonance_ids']
        if not isinstance(selected,list) or any(type(v) is not int for v in selected) or len(set(selected))!=len(selected):
            raise ValueError('目标碳峰必须是互不重复的整数共振ID')
    if sum(len(r['target_resonance_ids']) for r in records)>128:
        raise ValueError('当前逐碳批次最多128个目标共振，请拆分')
    _validate_peak_rows(records)
    observed=[{k:r[k] for k in ('sample_id','carbon_rows','proton_rows')} for r in records]
    encode_query_records(observed,protocol)  # Shared strict ID/type/finite/parent validation.
    identities, matrices, mapping=[],[],[]
    for record in records:
        selected=record['target_resonance_ids']
        carbons={int(row[0]):row for row in record['carbon_rows']}
        for target in selected:
            if target not in carbons:raise ValueError('目标碳峰不存在于当前样本：'+str(target))
            center=carbons[target]
            if center[2]!=hydrogen_count:raise ValueError(f'当前任务仅支持{label}；所选目标必须有可观测碳类型{hydrogen_count}：'+str(target))
            hydrogens=[row for row in record['proton_rows'] if int(row[1])==target]
            if len(hydrogens)!=hydrogen_count:
                raise ValueError(f'{label}目标需要{hydrogen_count}个已观测氢的关联记录；等价氢可有相同位移，不能把单个HSQC交叉峰当作完整氢计数：'+str(target))
            center_record={'carbon_rows':[center],'proton_rows':hydrogens}
            environment={'carbon_rows':[r for r in record['carbon_rows'] if int(r[0])!=target],
                'proton_rows':[r for r in record['proton_rows'] if int(r[1])!=target]}
            occupied=(encode_observed_record(center_record,protocol)>0).astype(np.float32)
            start,stop=protocol['summary_block'][3:5]
            occupied[start:stop]=0
            matrices.append(np.concatenate([occupied,encode_observed_record(environment,protocol)]))
            identity=record['sample_id']+':C'+str(target)
            identities.append(identity)
            mapping.append({'row_id':identity,'sample_id':record['sample_id'],'target_resonance_id':target,
                'delta_c_ppm':float(center[1]),'carbon_type':hydrogen_count,'associated_protons':hydrogen_count})
    if not identities:raise ValueError(f'请至少选择一个{label}目标碳峰')
    if len(identities)>128:raise ValueError('当前逐碳批次最多128个目标共振，请拆分')
    if len(set(identities))!=len(identities):raise ValueError('逐碳行身份重复')
    return identities,np.stack(matrices),mapping


def manifest(hydrogen_count=3, contract=None):
    recipe={**RECIPE,'required_center_h_count':_hydrogen_count(hydrogen_count)}
    if contract:
        if contract['hydrogen_count']!=hydrogen_count:raise ValueError('逐碳编码器与任务契约氢数不符')
        recipe['task_contract_sha256']=canonical_hash(contract)
    return {**recipe,'implementation_sha256':IMPLEMENTATION_SHA,'recipe_hash':canonical_hash(recipe)}
