"""Explicit, structure-blind NMR column mapping for CSV/TSV/XLSX inputs.

Sources are bounded, owner-scoped, expiring memory buffers. Nothing is added to
the reference database, model, or filesystem by upload/peek/parse operations.
"""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import math
import re
import secrets
import threading
import time
import unicodedata
import zipfile
from collections import OrderedDict
from pathlib import Path

from .features import canonical_hash
from .nmr_input import describe_nmr_records, validate_nmr_records

MAX_BYTES=4*1024*1024
MAX_ROWS=20000
MAX_COLUMNS=128
MAX_CELLS=200000
FIELDS=('sample','peak','delta_c','carbon_type','protons')
IMPLEMENTATION_SHA=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
NUMBER=r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?'
HYDROGEN=re.compile('('+NUMBER+r')(?:\s*[x×*]\s*([1-4]))?')
TYPES={'C':0,'CH':1,'CH1':1,'CH2':2,'CH3':3,'UNKNOWN':-1,'未知':-1,'?':-1,'':-1}


def normalized(value):
    return re.sub(r'[\s_()/\[\]{}-]','',unicodedata.normalize('NFKC',str(value)).casefold())


ALIASES={
    'sample':{'sample','sample_id','sample_name','样品','样品名','样品名称','样本名称'},
    'peak':{'peak_id','resonance_id','碳峰编号','共振编号','峰编号'},
    'delta_c':{'δC','δC/ppm','delta_c','delta_c_ppm','13C','13C_ppm','碳位移','碳位移/ppm'},
    'carbon_type':{'carbon_type','C_TYPE','碳类型','碳氢类型','multiplicity'},
    'protons':{'δH','δH/ppm','delta_h_ppm','proton_shifts','attached_protons','关联氢','关联δH','关联δH/ppm'},
}
ALIASES={k:{normalized(v) for v in values} for k,values in ALIASES.items()}
FORBIDDEN={normalized(v) for v in ['smiles','canonical_smiles','canonical_isomeric_smiles','inchi','inchikey','labels','label','target_atom_index','atom_index','true_structure','skeleton','scaffold','真实结构','标签','原子编号','骨架']}


def cell_text(value):
    if value is None:return ''
    if isinstance(value,dict):return value.get('display','')
    if type(value) is bool:return 'TRUE' if value else 'FALSE'
    return str(value)


def scalar(value):
    if isinstance(value,dict):raise ValueError('映射的单元格包含公式、日期或错误值，请先粘贴为原始数值')
    if type(value) is bool:raise ValueError('映射的单元格不能是布尔值')
    text=cell_text(value).strip()
    if '\n' in text or '\r' in text or '\t' in text:raise ValueError('映射的单元格不能包含换行或制表符')
    return text


def number(value,decimal):
    text=scalar(value)
    if decimal=='comma':
        if '.' in text and ',' in text:raise ValueError('位移含混合小数符号，请去掉千位分隔并核对小数设置')
        text=text.replace(',','.')
    if not re.fullmatch(NUMBER,text):raise ValueError('位移必须是明确的有限数值，请核对单位和小数符号')
    value=float(text)
    if not math.isfinite(value) or abs(value)>3.4e38:raise ValueError('位移必须在有限数值范围内')
    return value


def carbon_type(value):
    text=scalar(value).upper().translate(str.maketrans('₀₁₂₃','0123'))
    if text in TYPES:return TYPES[text]
    try:n=float(text)
    except ValueError:raise ValueError('碳类型需为C、CH、CH2、CH3或未知') from None
    if not math.isfinite(n) or n not in (-1,0,1,2,3):raise ValueError('碳类型需为C、CH、CH2、CH3或未知')
    return int(n)


def protons(value,decimal):
    text=scalar(value)
    if text in ('','—','-'):return []
    tokens=re.split(r'[;；/、]+',text)
    if len(tokens)>8:raise ValueError('单行关联氢过多，请核对列分隔')
    result=[]
    for token in tokens:
        if decimal=='comma':token=token.replace(',','.')
        match=HYDROGEN.fullmatch(token.strip())
        if not match:raise ValueError('关联氢格式无效；多个位移用分号，明确计数可写1.20×3')
        result.extend([number(match[1],'dot')]*int(match[2] or 1))
    return result


class TabularInputs:
    def __init__(self):
        self.lock=threading.RLock();self.sources={}

    def upload(self,owner,body,*,structure=False):
        if not isinstance(body,dict) or set(body)!={'source_name','format','content_base64'}:raise ValueError('谱表上传字段无效')
        name,kind=body['source_name'],body['format']
        if not isinstance(name,str) or not 1<=len(name)<=200 or any(c in name for c in ('/','\\','\x00')):raise ValueError('谱表文件名称无效')
        if kind not in (('csv','tsv','xlsx','sdf') if structure else ('csv','tsv','xlsx')):raise ValueError('谱表文件仅支持CSV、TSV或XLSX')
        encoded=body['content_base64']
        if not isinstance(encoded,str) or len(encoded)>((MAX_BYTES+2)//3)*4:raise ValueError('批量谱表文件最多4 MB')
        try:data=base64.b64decode(encoded,validate=True)
        except (ValueError,TypeError):raise ValueError('谱表文件内容无效') from None
        if not data or len(data)>MAX_BYTES:raise ValueError('批量谱表文件需非空且不超过4 MB')
        sheets=[]
        if kind=='xlsx':
            try:
                with zipfile.ZipFile(io.BytesIO(data)) as archive:
                    if len(archive.infolist())>1000 or sum(i.file_size for i in archive.infolist())>64*1024*1024:raise ValueError('工作簿内容过大，请仅保留谱表区域')
                workbook=self._workbook(data)
                try:sheets=[{'name':ws.title,'rows':ws.max_row,'columns':ws.max_column} for ws in workbook.worksheets]
                finally:workbook.close()
            except (zipfile.BadZipFile,KeyError,OSError):raise ValueError('无法读取XLSX工作簿，请核对文件格式') from None
            if not sheets or len(sheets)>32:raise ValueError('工作簿需包含1至32个工作表')
        sha=hashlib.sha256(data).hexdigest();identifier=secrets.token_hex(32)
        with self.lock:
            now=time.monotonic();self.sources={k:v for k,v in self.sources.items() if v['expires']>now}
            if identifier not in self.sources and len(self.sources)>=3:
                oldest=min(self.sources,key=lambda k:self.sources[k]['expires']);del self.sources[oldest]
            self.sources[identifier]={'owner':owner,'data':data,'name':name,'kind':kind,'sha':sha,'sheets':sheets,'expires':now+900,'cache':None}
        return {'preview_id':identifier,'source_name':name,'format':kind,'byte_size':len(data),'sha256':sha,'sheets':sheets,'model_started':False}

    @staticmethod
    def _workbook(data):
        try:from openpyxl import load_workbook
        except ImportError:raise ValueError('XLSX读取组件未安装，请按项目desktop依赖安装') from None
        return load_workbook(io.BytesIO(data),read_only=True,data_only=False,keep_links=False)

    def get(self,owner,identifier):
        if not isinstance(identifier,str) or not re.fullmatch('[a-f0-9]{64}',identifier):raise ValueError('谱表预览标识无效')
        with self.lock:
            value=self.sources.get(identifier)
            if value is None or value['owner']!=owner or value['expires']<time.monotonic():raise ValueError('谱表预览已过期，请重新选择文件')
            value['expires']=time.monotonic()+900
            return value

    def release(self,owner,identifier):
        if not isinstance(identifier,str) or not re.fullmatch('[a-f0-9]{64}',identifier):raise ValueError('谱表预览标识无效')
        with self.lock:
            value=self.sources.get(identifier)
            if value and value['owner']==owner:del self.sources[identifier]

    def table(self,source,options,*,annotations=False):
        if source['kind']=='sdf':raise ValueError('SDF结构文件不能作为NMR谱表读取')
        if not isinstance(options,dict) or set(options)!={'sheet','header_row','encoding','delimiter'}:raise ValueError('谱表读取设置无效')
        header=options['header_row']
        if type(header) is not int or not 0<=header<=20:raise ValueError('表头行需为0至20，0表示无表头')
        if options['encoding'] not in ('utf-8-sig','gb18030','utf-16','utf-16-le','utf-16-be') or options['delimiter'] not in ('auto',',','\t',';'):raise ValueError('谱表编码或分隔符无效')
        if not isinstance(options['sheet'],str):raise ValueError('工作表选择无效')
        key=canonical_hash({k:v for k,v in options.items() if k!='header_row'})
        cached=source['cache']
        if cached and cached[0]==key:rows,delimiter=cached[1:]
        elif source['kind']=='xlsx':
            wb=self._workbook(source['data'])
            try:
                if options['sheet'] not in wb.sheetnames:raise ValueError('请选择工作簿中的工作表')
                ws=wb[options['sheet']];height,width=ws.max_row or 0,ws.max_column or 0
                if height>MAX_ROWS+1 or width>MAX_COLUMNS or height*width>MAX_CELLS:raise ValueError('工作表区域过大，请仅保留谱表数据或拆分文件')
                rows=[]
                for row in ws.iter_rows():
                    values=[]
                    for cell in row:
                        value=cell.value
                        if cell.data_type in ('f','e') or value is not None and type(value) not in (str,int,float,bool):value={'display':str(value)}
                        values.append(value)
                    rows.append(values)
                delimiter=None
            finally:wb.close()
        else:
            try:text=source['data'].decode(options['encoding'],errors='strict').lstrip('\ufeff')
            except (UnicodeError,LookupError):raise ValueError('文件编码不匹配，请更换编码后重新读取') from None
            delimiter=options['delimiter']
            if delimiter=='auto':
                if source['kind']=='tsv':delimiter='\t'
                else:
                    try:delimiter=csv.Sniffer().sniff(text[:4096],delimiters=',;\t').delimiter
                    except csv.Error:delimiter=','
            try:
                rows=[]
                for row in csv.reader(io.StringIO(text,newline=''),delimiter=delimiter,strict=True):
                    rows.append(row)
                    if len(rows)>MAX_ROWS+1 or len(row)>MAX_COLUMNS:raise ValueError('谱表最多20000行数据、128列，请拆分文件')
            except csv.Error:raise ValueError('表格引号或分隔符无效，请核对CSV格式') from None
        if not rows:raise ValueError('所选表格没有数据')
        width=max(map(len,rows),default=0)
        if width*len(rows)>MAX_CELLS or any(len(cell_text(v))>4096 for row in rows for v in row):raise ValueError('谱表区域或单元格过大，请拆分文件')
        with self.lock:source['cache']=(key,rows,delimiter)
        if header>len(rows):raise ValueError('表头行超出所选表格范围')
        start=header if header else 0
        chosen=rows[header-1] if header else next((r for r in rows if any(cell_text(v).strip() for v in r)),[])
        width=len(chosen)
        if not width:raise ValueError('表头为空，请选择正确表头行或无表头')
        names=[cell_text(v).strip() for v in chosen] if header else ['' for _ in chosen]
        if not annotations and any(normalized(n) in FORBIDDEN for n in names):raise ValueError('未知NMR谱表不能包含结构、标签或真实原子编号列，请仅保留观测字段')
        return rows,start,names,delimiter

    def peek(self,owner,body,*,annotations=False):
        if not isinstance(body,dict) or set(body)!={'preview_id','options'}:raise ValueError('谱表预览字段无效')
        source=self.get(owner,body['preview_id']);rows,start,names,delimiter=self.table(source,body['options'],annotations=annotations)
        suggested={}
        for field,aliases in ALIASES.items():
            candidates=[i for i,name in enumerate(names) if normalized(name) in aliases]
            suggested[field]=candidates[0] if len(candidates)==1 else None
        return {'headers':[{'index':i,'name':name} for i,name in enumerate(names)],'suggested_mapping':suggested,
            'row_count':sum(any(cell_text(v).strip() for v in r) for r in rows[start:]),'delimiter':delimiter,
            'preview_rows':[{'row':i+1,'values':[cell_text(v)[:200] for v in row]} for i,row in list(enumerate(rows))[start:start+12]],
            'source_name':source['name'],'model_started':False}

    def parse(self,owner,body,*,reference=False):
        if not isinstance(body,dict) or set(body)!={'preview_id','options','mapping','sample_name','decimal','atomic'}:raise ValueError('谱表映射字段无效')
        source=self.get(owner,body['preview_id']);rows,start,names,delimiter=self.table(source,body['options'],annotations=reference)
        mapping=body['mapping']
        if not isinstance(mapping,dict) or set(mapping)!=set(FIELDS) or any(v is not None and (type(v) is not int or not 0<=v<len(names)) for v in mapping.values()):raise ValueError('列对应关系无效')
        used=[v for v in mapping.values() if v is not None]
        if mapping['delta_c'] is None or len(set(used))!=len(used):raise ValueError('请选择碳位移列，各字段不能使用同一列')
        if body['decimal'] not in ('dot','comma') or type(body['atomic']) is not bool:raise ValueError('小数符号或逐碳设置无效')
        if not isinstance(body['sample_name'],str) or len(body['sample_name'])>200:raise ValueError('样品名称需为最多200字的文本')
        if mapping['sample'] is None and (not isinstance(body['sample_name'],str) or not body['sample_name'].strip() or len(body['sample_name'])>200):raise ValueError('未选择样品列时，请填写一个样品名称')
        for key in ('delta_c','protons'):
            col=mapping[key]
            if col is not None and ('hz' in normalized(names[col]) or '赫兹' in names[col]):raise ValueError('位移列需为ppm，请先将Hz换算为ppm')
        groups=OrderedDict();errors=[];error_count=0;consumed=0
        def error(row,column,sample,message):
            nonlocal error_count
            error_count+=1
            if len(errors)<100:errors.append({'row':row,'column':column+1 if column is not None else None,'sample_id':sample,'message':message})
        for index,row in enumerate(rows[start:],start+1):
            if not any(cell_text(v).strip() for v in row):continue
            consumed+=1;sample='';field='sample'
            def value(key):
                col=mapping[key];return row[col] if col is not None and col<len(row) else None
            try:
                if len(row)>len(names) and any(cell_text(v).strip() for v in row[len(names):]):
                    error(index,len(names),sample,'数据列数超过表头，请核对分隔符和引号');continue
                sample=scalar(value('sample')) if mapping['sample'] is not None else body['sample_name'].strip()
                if not sample or len(sample)>200:raise ValueError('样品名称需非空且不超过200字')
                if sample not in groups:
                    if len(groups)>=(5000 if reference else 128):raise ValueError('参考配对一次最多5000个样品，请拆分文件' if reference else '一次最多128个样品，请拆分文件')
                    groups[sample]={'record':{'sample_id':sample,'carbon_rows':[],'proton_rows':[]},'peaks':{},'source_rows':[]}
                group=groups[sample];record=group['record']
                group['source_rows'].append(index)
                field='delta_c';shift=number(value('delta_c'),body['decimal'])
                field='carbon_type';kind=carbon_type(value('carbon_type')) if mapping['carbon_type'] is not None else -1
                field='protons';hydrogens=protons(value('protons'),body['decimal']) if mapping['protons'] is not None else []
                field='peak';peak=scalar(value('peak')) if mapping['peak'] is not None else None
                if peak is not None and not peak:raise ValueError('已选择碳峰编号列，该列每行都需有值')
                if peak is not None and peak in group['peaks']:
                    position=group['peaks'][peak]
                    if record['carbon_rows'][position][1:]!=[shift,kind]:raise ValueError('相同碳峰编号的位移或碳类型冲突，请核对源表')
                else:
                    position=len(record['carbon_rows'])
                    if position>=1000:raise ValueError('每个样品最多1000个碳峰，请拆分文件')
                    record['carbon_rows'].append([position,shift,kind])
                    if peak is not None:group['peaks'][peak]=position
                record['proton_rows'].extend([[h,position] for h in hydrogens])
            except ValueError as exc:error(index,mapping[field],sample,str(exc))
        if not consumed:raise ValueError('表头后没有谱表数据')
        if error_count:return {'valid':False,'errors':errors,'error_count':error_count,'data_rows':consumed,'model_started':False}
        records=[g['record'] for g in groups.values()]
        for offset in range(0,len(records),128):validate_nmr_records(records[offset:offset+128])
        report=describe_nmr_records(records)
        if body['atomic']:
            records=[{**r,'target_resonance_ids':[]} for r in records]
            report['records']=records
        return {**report,'valid':True,'errors':[],'error_count':0,'data_rows':consumed,
            'provenance':{'source_name':source['name'],'file_sha256':source['sha'],'format':source['kind'],'options':body['options'],
                'mapping':mapping,'decimal':body['decimal'],'record_sha256':canonical_hash(records),'implementation_sha256':IMPLEMENTATION_SHA,
                'peak_identity':'explicit_source_id' if mapping['peak'] is not None else 'each_row_is_distinct',
                **({'sample_source_rows':{sample:g['source_rows'] for sample,g in groups.items()}} if reference else {}),
                'proton_policy':'preserve_explicit_observations_only','raw_file_archived':False}}
