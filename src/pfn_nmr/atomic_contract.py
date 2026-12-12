"""Frozen carbon-task semantics, read from owned block metadata, never from X."""
from __future__ import annotations

import html
import json
import math
import re

from .atomic import schema_hash
from .features import canonical_hash

COUNTS = {0:80, 1:44, 2:17, 3:7}
LEGACY_CLASSES = [178,10,2,50,46,18,43]
LEGACY_NEIGHBORS = [('C','sp'),('C','sp2'),('C','sp3'),('N','sp2'),('N','sp3'),('O','sp2'),('O','sp3')]


def parse_environment(text):
    if not isinstance(text,str):raise ValueError('原子环境缺少冻结定义')
    match=re.fullmatch(r'C\((sp|sp2|sp3)\) : (.+)',text)
    if not match:raise ValueError('不支持的中心碳环境定义')
    neighbors=[]
    for token in match[2].split(', '):
        if token=='single-H':neighbors.append(('single','H','h'));continue
        part=re.fullmatch(r'(single|unsaturated|triple)-([CNO])\((sp|sp2|sp3)\)',token)
        if not part:raise ValueError('原子环境邻居超出冻结CHON规则')
        neighbors.append(tuple(part.groups()))
    if not 2<=len(neighbors)<=4:raise ValueError('原子环境邻居数量无效')
    return match[1],neighbors


def make_contract(hydrogen_count, definitions, source_sha256):
    if type(hydrogen_count) is not int or hydrogen_count not in COUNTS:
        raise ValueError('逐碳任务氢数必须明确为0、1、2或3')
    if not isinstance(definitions,list) or len(definitions)!=COUNTS[hydrogen_count]:
        raise ValueError('逐碳冻结词表数量不符')
    if not isinstance(source_sha256,str) or not re.fullmatch('[a-f0-9]{64}',source_sha256):
        raise ValueError('逐碳词表缺少来源SHA256')
    ids=[];texts=[]
    for definition in definitions:
        if not isinstance(definition,dict) or type(definition.get('class_index')) is not int or definition['class_index']<0:
            raise ValueError('逐碳来源类别编号无效')
        hybridization,neighbors=parse_environment(definition.get('local_environment'))
        if sum(e=='H' for _,e,_ in neighbors)!=hydrogen_count or definition.get('center_hybridization')!=hybridization:
            raise ValueError('逐碳词表与任务氢数或中心杂化不符')
        ids.append(f'CH{hydrogen_count}:source_class_{definition["class_index"]}')
        texts.append(definition['local_environment'])
    if len(set(ids))!=len(ids) or len(set(texts))!=len(texts) or texts!=sorted(texts):
        raise ValueError('逐碳冻结词表的身份、顺序或定义无效')
    return {'version':'historical-carbon-task-v1','family':f'carbon_CH{hydrogen_count}',
        'hydrogen_count':hydrogen_count,'classes':ids,'definitions':definitions,
        'definitions_sha256':canonical_hash(definitions),'upstream_classes_sha256':source_sha256}


def task_contract(store, owner, specification, protocol):
    if specification['entity']!='carbon_resonance' or specification['schema_hash']!=schema_hash(protocol):
        raise ValueError('逐碳任务的语义或特征协议不兼容')
    with store.connect() as db:
        block=store._block(db,owner,specification['block_id'])
        descriptor=json.loads(block['manifest_json'])
        vocabulary=[r[0] for r in db.execute('SELECT class_id FROM vocabulary WHERE block_id=? ORDER BY code',(block['block_id'],))]
    if canonical_hash({**descriptor,'matrix_sha256':block['matrix_sha256']})!=block['block_id']:
        raise ValueError('逐碳任务元信息校验失败')
    if descriptor['entity']!='carbon_resonance' or descriptor['schema_hash']!=schema_hash(protocol) or descriptor['shape'][1]!=5324:
        raise ValueError('逐碳参考特征契约不兼容')
    provenance=descriptor['provenance'];contract=provenance.get('atomic_task')
    if contract is None:
        # Compatibility is deliberately limited to the previously installed
        # CH3 vocabulary and source protocol; dimension or an ID prefix is not enough.
        expected=[f'CH3:source_class_{i}' for i in LEGACY_CLASSES]
        if provenance.get('case')!='carbon_CH3' or vocabulary!=expected or provenance.get('base_protocol_hash')!=canonical_hash(protocol):
            raise ValueError('逐碳参考缺少明确的任务氢数与冻结词表契约')
        definitions=[]
        for index,(element,hybridization) in zip(LEGACY_CLASSES,LEGACY_NEIGHBORS):
            tokens=sorted([f'single-{element}({hybridization})']+['single-H']*3)
            definitions.append({'class_index':index,'center_hybridization':'sp3','local_environment':'C(sp3) : '+', '.join(tokens)})
        return {'version':'legacy-ch3-installed-v1','family':'carbon_CH3','hydrogen_count':3,'classes':expected,'definitions':definitions}
    checked=make_contract(contract.get('hydrogen_count'),contract.get('definitions'),contract.get('upstream_classes_sha256'))
    if checked!=contract or vocabulary!=checked['classes'] or not set(specification['targets'])<=set(vocabulary):
        raise ValueError('逐碳参考词表与不可变任务契约不符')
    if provenance.get('base_protocol_hash')!=canonical_hash(protocol):raise ValueError('逐碳参考基础协议不符')
    return checked


def environment_svg(definition, locale='zh'):
    """A coarse first shell, not a fabricated valence-complete SMILES/molecule."""
    center,neighbors=parse_environment(definition['local_environment'])
    hybrid=lambda value:value.replace('2','²').replace('3','³')
    pieces=['<svg xmlns="http://www.w3.org/2000/svg" width="480" height="300" viewBox="0 0 480 300" role="img">',
        '<title>'+html.escape(definition['local_environment'])+'</title>']
    colors={'C':'#293645','H':'#697482','N':'#2857a4','O':'#ba3333'}
    for i,(bond,element,hyb) in enumerate(neighbors):
        angle=-math.pi/2+2*math.pi*i/len(neighbors)
        dx,dy=math.cos(angle),math.sin(angle);px,py=-dy,dx
        x,y=240+95*dx,133+80*dy
        x1,y1=240+29*dx,133+29*dy;x2,y2=x-25*dx,y-25*dy
        offsets=[0] if bond=='single' else [-3,3] if bond=='unsaturated' else [-5,0,5]
        for j,offset in enumerate(offsets):
            dashed=' stroke-dasharray="5 3"' if bond=='unsaturated' and j==1 else ''
            pieces.append(f'<line data-bond-kind="{bond}" x1="{x1+px*offset:.2f}" y1="{y1+py*offset:.2f}" x2="{x2+px*offset:.2f}" y2="{y2+py*offset:.2f}" stroke="#3b4653" stroke-width="1.8"{dashed}/>')
        pieces.append(f'<text x="{x:.2f}" y="{y+6:.2f}" text-anchor="middle" fill="{colors[element]}" font-family="Arial,sans-serif" font-size="24">{element}</text>')
        if element!='H':pieces.append(f'<text x="{x:.2f}" y="{y+25:.2f}" text-anchor="middle" fill="#697482" font-family="Arial,sans-serif" font-size="14">{hybrid(hyb)}</text>')
    pieces.extend(['<circle cx="240" cy="133" r="27" fill="#f5d991"/>',
        '<text x="240" y="138" text-anchor="middle" fill="#293645" font-family="Arial,sans-serif" font-size="25">C</text>',
        f'<text x="240" y="156" text-anchor="middle" fill="#654d20" font-family="Arial,sans-serif" font-size="13">{hybrid(center)}</text>'])
    note=('Unsaturated = aromatic or double bond' if locale=='en' else '不饱和键＝芳香键或双键') if any(b=='unsaturated' for b,_,_ in neighbors) else ('Frozen first-shell environment' if locale=='en' else '冻结的第一壳环境')
    pieces.append(f'<text x="240" y="282" text-anchor="middle" fill="#697482" font-family="Arial,Microsoft YaHei,sans-serif" font-size="14">{note}</text></svg>')
    return ''.join(pieces)


def validate_query_mapping(records, mapping, row_ids, encoder, contract):
    """Validate saved facts without re-encoding spectra or reading reference X."""
    nh=contract['hydrogen_count']
    if not isinstance(encoder,dict) or encoder.get('required_center_h_count')!=nh:
        raise ValueError('逐碳编码结果与任务类型不一致')
    if contract['version']!='legacy-ch3-installed-v1' and encoder.get('task_contract_sha256')!=canonical_hash(contract):
        raise ValueError('逐碳编码结果与冻结任务契约不一致')
    selected=[(r,t) for r in records for t in r.get('target_resonance_ids',[])]
    if not isinstance(mapping,list) or len(mapping)!=len(row_ids) or len(selected)!=len(row_ids):
        raise ValueError('逐碳结果与原样品或所选峰不一致')
    for i,((record,target),item) in enumerate(zip(selected,mapping)):
        peak=next((p for p in record['carbon_rows'] if p[0]==target),None)
        identity=record['sample_id']+':C'+str(target)
        if (not isinstance(item,dict) or item.get('row_id')!=identity or identity!=row_ids[i] or
            item.get('sample_id')!=record['sample_id'] or item.get('target_resonance_id')!=target or
            peak is None or peak[1]!=item.get('delta_c_ppm') or peak[2]!=nh or
            item.get('carbon_type')!=nh or item.get('associated_protons')!=nh or
            sum(h[1]==target for h in record['proton_rows'])!=nh):
            raise ValueError('逐碳结果与原样品或所选峰不一致')
