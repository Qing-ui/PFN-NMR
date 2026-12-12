"""Data-only exchange for externally computed, explicitly declared NMR features.

No uploaded Python, pickle, callbacks or transformer modules are executed.
"""
from __future__ import annotations
import hashlib
import io
import json
from pathlib import Path
import re
import zipfile
import numpy as np
from .features import canonical_hash

CONTRACT='pfn_nmr_precomputed_v1'
MAX_COLUMNS=4096
MAX_REFERENCE_ROWS=5000
MAX_QUERY_ROWS=128
MAX_JSON=8*1024*1024
MAX_MATRIX=MAX_REFERENCE_ROWS*MAX_COLUMNS*4+65536
MAX_BUNDLE=96*1024*1024
IMPLEMENTATION_SHA=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
SOURCES={'carbon_shift','proton_shift','carbon_type','hsqc','observed_intensity','derived_observed_nmr'}


def sha(data):return hashlib.sha256(data).hexdigest()


def text(value,maximum=200):
    if not isinstance(value,str) or not value or value!=value.strip() or len(value)>maximum or any(ord(c)<32 or ord(c)==127 for c in value):
        raise ValueError('特征包名称或实体ID无效')
    return value


def ids(value,maximum):
    if not isinstance(value,list) or not 1<=len(value)<=maximum or any(not isinstance(v,str) for v in value):
        raise ValueError('特征包需要有界且明确的实体ID列表')
    result=[text(v) for v in value]
    if len(set(result))!=len(result):raise ValueError('特征包实体ID重复')
    return result


def validate_schema(value):
    required={'schema_id','version','entity','dtype','missing_policy','nonfinite_policy','columns'}
    if not isinstance(value,dict) or set(value)!=required:raise ValueError('特征列定义不完整')
    text(value['schema_id'],100);text(value['version'],80)
    if value['entity'] not in ('molecule','carbon_resonance') or value['dtype']!='float32' or value['missing_policy']!='reject' or value['nonfinite_policy']!='reject':
        raise ValueError('特征包仅接受明确实体、float32和拒绝缺失或非有限值的政策')
    columns=value['columns']
    if not isinstance(columns,list) or not 1<=len(columns)<=MAX_COLUMNS:raise ValueError('特征列数需为1至4096')
    names=[]
    for column in columns:
        if not isinstance(column,dict) or set(column)!={'name','semantic','unit','source'}:raise ValueError('每列需声明名称、语义、单位和观测来源')
        names.append(text(column['name'],200));text(column['semantic'],1000);text(column['unit'],80)
        if column['source'] not in SOURCES:raise ValueError('特征来源必须是可观测NMR字段或其衍生量')
    if len(set(names))!=len(names):raise ValueError('特征列名称重复')
    return value


def validate_transform(value):
    required={'producer','version','code_sha256','environment_sha256','configuration','fit_policy','fit_context_ids','state'}
    if not isinstance(value,dict) or set(value)!=required:raise ValueError('外部特征计算与状态声明不完整')
    text(value['producer'],100);text(value['version'],80)
    for key in ('code_sha256','environment_sha256'):
        if not isinstance(value[key],str) or not re.fullmatch('[a-f0-9]{64}',value[key]):raise ValueError('外部特征代码或环境摘要无效')
    if not isinstance(value['configuration'],dict) or not isinstance(value['state'],dict):raise ValueError('外部特征配置与状态必须是数据对象')
    if value['fit_policy']=='fixed':
        if value['fit_context_ids']!=[]:raise ValueError('固定转换不得声明拟合样品')
    elif value['fit_policy']=='context':ids(value['fit_context_ids'],MAX_REFERENCE_ROWS)
    else:raise ValueError('外部特征拟合角色只能是固定规则或Context')
    try:content=json.dumps(value,ensure_ascii=False,allow_nan=False).encode('utf-8')
    except (TypeError,ValueError,RecursionError):raise ValueError('外部特征状态必须是有限JSON数据') from None
    if len(content)>MAX_JSON:raise ValueError('外部特征状态超过8 MiB')
    return value


def protocol(schema,transform):
    validate_schema(schema);validate_transform(transform)
    return {'contract':CONTRACT,'schema':schema,'transform':transform}


def validate_manifest(value):
    required={'contract','kind','schema','transform','row_ids','parent_ids','matrix_sha256'}
    if not isinstance(value,dict) or set(value)!=required or value['contract']!=CONTRACT or value['kind'] not in ('reference','query'):
        raise ValueError('预计算特征包契约或字段无效')
    validate_schema(value['schema']);validate_transform(value['transform'])
    rows=ids(value['row_ids'],MAX_REFERENCE_ROWS if value['kind']=='reference' else MAX_QUERY_ROWS)
    parents=value['parent_ids']
    if value['kind']=='reference':
        if parents!=[]:raise ValueError('参考角色和分子组由本机参考索引提供，不接受特征包覆盖')
    else:
        if not isinstance(parents,list) or len(parents)!=len(rows):raise ValueError('未知特征行需要对齐的父样品ID')
        for parent in parents:text(parent)
    if value['kind']=='query' and value['schema']['entity']=='molecule' and parents!=rows:
        raise ValueError('分子特征每个实体须对应同名样品')
    if not isinstance(value['matrix_sha256'],str) or not re.fullmatch('[a-f0-9]{64}',value['matrix_sha256']):
        raise ValueError('矩阵内容摘要无效')
    return value


def unpack(data):
    if not isinstance(data,bytes) or not 0<len(data)<=MAX_BUNDLE:raise ValueError('特征包为空或超过96 MiB')
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            entries=z.infolist()
            if len(entries)!=2 or {v.filename for v in entries}!={'manifest.json','matrix.npy'} or any(v.flag_bits&1 or v.is_dir() for v in entries):
                raise ValueError('特征包只能包含manifest.json与matrix.npy')
            values={}
            for item in entries:
                maximum=MAX_JSON if item.filename=='manifest.json' else MAX_MATRIX
                if item.file_size>maximum:raise ValueError('特征包解压内容超过本机上限')
                with z.open(item) as stream:content=stream.read(maximum+1)
                if len(content)>maximum:raise ValueError('特征包解压内容超过本机上限')
                values[item.filename]=content
        def unique(pairs):
            result={}
            for key,value in pairs:
                if key in result:raise ValueError('特征包JSON含重复字段')
                result[key]=value
            return result
        manifest=json.loads(values['manifest.json'].decode('utf-8'),object_pairs_hook=unique)
        validate_manifest(manifest)
        if sha(values['matrix.npy'])!=manifest['matrix_sha256']:raise ValueError('矩阵文件SHA与特征包声明不一致')
        stream=io.BytesIO(values['matrix.npy']);version=np.lib.format.read_magic(stream)
        if version not in ((1,0),(2,0)):raise ValueError('矩阵NPY版本不受支持')
        header=np.lib.format.read_array_header_1_0 if version==(1,0) else np.lib.format.read_array_header_2_0
        shape,order,dtype=header(stream,max_header_size=65536)
        expected=(len(manifest['row_ids']),len(manifest['schema']['columns']))
        if shape!=expected or dtype!=np.dtype('float32') or stream.tell()+expected[0]*expected[1]*4!=len(values['matrix.npy']):
            raise ValueError('矩阵需为有限float32，行列须与实体及列定义逐一对齐')
        matrix=np.load(io.BytesIO(values['matrix.npy']),allow_pickle=False,max_header_size=65536)
        if matrix.dtype!=np.dtype('float32') or matrix.ndim!=2 or matrix.shape!=(len(manifest['row_ids']),len(manifest['schema']['columns'])) or not np.isfinite(matrix).all():
            raise ValueError('矩阵需为有限float32，行列须与实体及列定义逐一对齐')
        return {'manifest':manifest,'matrix':matrix,'npy':values['matrix.npy'],'bundle':data,
                'bundle_sha256':sha(data),'protocol_sha256':canonical_hash(protocol(manifest['schema'],manifest['transform']))}
    except (zipfile.BadZipFile,UnicodeError,KeyError,TypeError,OverflowError,OSError,EOFError,RecursionError) as error:
        raise ValueError('无法读取数据型特征包，请使用平台交换格式导出') from error


def pack(matrix,row_ids,schema,transform,*,kind='reference',parent_ids=None):
    """Export your own features locally. float64 is deliberately not converted."""
    matrix=np.asarray(matrix)
    validate_schema(schema);validate_transform(transform)
    row_ids=ids(list(row_ids),MAX_REFERENCE_ROWS if kind=='reference' else MAX_QUERY_ROWS)
    if matrix.dtype!=np.dtype('float32') or matrix.ndim!=2 or matrix.shape!=(len(row_ids),len(schema['columns'])) or not np.isfinite(matrix).all():
        raise ValueError('矩阵需为有限float32，行列须与实体及列定义逐一对齐')
    stream=io.BytesIO();np.save(stream,matrix,allow_pickle=False);content=stream.getvalue()
    manifest={'contract':CONTRACT,'kind':kind,'schema':schema,'transform':transform,'row_ids':list(row_ids),
              'parent_ids':list(parent_ids) if parent_ids is not None else list(row_ids) if kind=='query' and schema.get('entity')=='molecule' else [],
              'matrix_sha256':sha(content)}
    validate_manifest(manifest)
    target=io.BytesIO()
    with zipfile.ZipFile(target,'w',compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr('manifest.json',json.dumps(manifest,ensure_ascii=False,allow_nan=False).encode('utf-8'))
        z.writestr('matrix.npy',content)
    result=target.getvalue();unpack(result)
    return result
