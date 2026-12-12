"""Observable molecular NMR input, independent of reference/model readiness."""
from __future__ import annotations

import math
import hashlib
import csv
import re
from pathlib import Path
import numpy as np

from .atomic import parse_atomic_table
from .features import encode_query_records

FIELDS = {'sample_id', 'carbon_rows', 'proton_rows'}
OBSERVATION_IMPLEMENTATION_SHA = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def validate_nmr_records(records):
    if not isinstance(records, list) or not 1 <= len(records) <= 128:
        raise ValueError('NMR输入需要1至128个样本，请拆分批次')
    identities = set()
    for index, record in enumerate(records, 1):
        if not isinstance(record, dict) or set(record) != FIELDS:
            raise ValueError(f'样本{index}只接受sample_id、carbon_rows、proton_rows；不能包含结构、标签或原子目标')
        sample = record['sample_id']
        if not isinstance(sample, str) or not sample.strip() or len(sample) > 200 or sample in identities:
            raise ValueError(f'样本{index}名称需非空、不超过200字且互不重复')
        identities.add(sample)
        for field, width in [('carbon_rows', 3), ('proton_rows', 2)]:
            rows = record[field]
            if not isinstance(rows, list) or any(not isinstance(row, list) or len(row) != width for row in rows):
                raise ValueError(f'{sample}的{field}应为逐行数组，每行{width}个数值')
            if any(type(v) not in (int, float) or abs(v) > 3.4e38 or not math.isfinite(v) for row in rows for v in row):
                raise ValueError(f'{sample}的{field}需为固定float32协议可表示的有限数值，不能用布尔值或字符串代替位移')
        if not record['carbon_rows']:
            raise ValueError(f'{sample}需要至少一个已观测碳峰')
        carbon_ids = [r[0] for r in record['carbon_rows']]
        parents = [r[1] for r in record['proton_rows']]
        if any(type(v) is not int or abs(v) > 16777215 for v in [*carbon_ids, *parents]):
            raise ValueError(f'{sample}的内部关联编号需为绝对值不超过16777215的整数，避免固定float32协议混淆编号')
        if len(set(carbon_ids)) != len(carbon_ids):
            raise ValueError(f'{sample}的碳共振关联编号重复；相同位移的不同共振应保留不同编号')
        if not set(parents) <= set(carbon_ids):
            raise ValueError(f'{sample}的关联氢引用了不存在的碳峰')
        if any(type(r[2]) is not int or r[2] not in (-1, 0, 1, 2, 3) for r in record['carbon_rows']):
            raise ValueError(f'{sample}的碳类型需为-1未知或0／1／2／3')
    return records


def reference_observations(records):
    """Project trusted reference rows into the strict, structure-free Query DTO.

    Historical arrays serialize integral IDs/types as floats. Convert only
    mathematically integral values, never round, reassign IDs or mutate sources.
    Public Query validation remains strict about integer IDs and carbon types.
    """
    projected=[]
    for record in records:
        item={'sample_id':record['sample_id']}
        for field,width,integer_columns in [('carbon_rows',3,(0,2)),('proton_rows',2,(1,))]:
            rows=record[field]
            if not isinstance(rows,list) or any(not isinstance(row,list) or len(row)!=width for row in rows):
                raise ValueError('参考谱的观测行格式无效')
            item[field]=[]
            for raw in rows:
                row=list(raw)
                for col in integer_columns:
                    value=row[col]
                    if type(value) not in (int,float) or type(value) is float and (not math.isfinite(value) or not value.is_integer()):
                        raise ValueError('参考谱的关联编号或碳类型不是可无损转换的整数')
                    row[col]=int(value)
                item[field].append(row)
        projected.append(item)
    return validate_nmr_records(projected)


def encode_nmr_records(records, protocol):
    validate_nmr_records(records)
    try:
        with np.errstate(over='raise',invalid='raise'):
            identities, matrix = encode_query_records(records, protocol)
    except (FloatingPointError, OverflowError):
        raise ValueError('观测数值超出固定特征协议的有限范围，请检查单位及异常位移') from None
    if not np.isfinite(matrix).all():
        raise ValueError('观测产生了非有限特征，请检查单位及异常位移')
    return identities, matrix


def describe_nmr_records(records):
    samples, warnings = [], []
    for record in records:
        carbons, protons = record['carbon_rows'], record['proton_rows']
        summary = {'sample_id':record['sample_id'], 'carbon_peaks':len(carbons), 'proton_observations':len(protons),
            'unknown_carbon_types':sum(r[2] == -1 for r in carbons),
            'carbons_with_proton_links':len({r[1] for r in protons}),
            'out_of_grid_carbons':sum(not 0 <= r[1] < 230 for r in carbons),
            'out_of_grid_protons':sum(not 0 <= r[0] < 14 for r in protons)}
        samples.append(summary)
        if not protons:
            warnings.append({'sample_id':record['sample_id'], 'code':'no_proton_observations',
                'message':'未录入关联氢；不会按碳类型补全氢计数。请核对所选特征需要的观测。'})
        if summary['out_of_grid_carbons'] or summary['out_of_grid_protons']:
            warnings.append({'sample_id':record['sample_id'], 'code':'outside_fixed_grid',
                'message':'存在固定网格外位移：δC范围[0,230)、δH范围[0,14) ppm；网格外观测不进入直方图，仍进入历史summary统计。'})
    return {'records':records, 'samples':samples, 'warnings':warnings, 'model_started':False}


def preview_nmr_input(records, protocol):
    encode_nmr_records(records, protocol)
    return describe_nmr_records(records)


def parse_nmr_table(sample_id, table, protocol):
    # A lone carbon shift is a complete observation. Missing types remain
    # unknown and missing hydrogen links stay empty, without inferring either.
    if isinstance(table,str):
        lines=[]
        for line in table.splitlines():
            if not line.strip():
                lines.append(line)
                continue
            cells=line.split('\t') if '\t' in line else next(csv.reader([line])) if ',' in line else re.split(r'\s+',line.strip(),maxsplit=2)
            if len(cells)==1:
                line=cells[0]+'\t未知\t'
            elif len(cells) in (2,3) and not cells[1].strip():
                cells[1]='未知'
                line='\t'.join(cells)
            lines.append(line)
        table='\n'.join(lines)
    report = parse_atomic_table(sample_id, table, protocol)
    records = [{k:r[k] for k in ('sample_id','carbon_rows','proton_rows')} for r in report['records']]
    return preview_nmr_input(records, protocol)
