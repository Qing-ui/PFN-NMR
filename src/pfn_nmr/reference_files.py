"""Explicit one-to-one joins of known structures and observable NMR files.

Preparation only produces a logical DatasetSnapshots input. It never publishes
records, builds labels, reads a reference matrix, or calls a model.
"""
from __future__ import annotations

import hashlib
import base64
import io
import json
import re
from collections import Counter
from pathlib import Path

from rdkit import Chem, rdBase

from .features import canonical_hash
from .chemistry import draw
from .tabular_input import TabularInputs, normalized, scalar, cell_text, IMPLEMENTATION_SHA as TABLE_SHA

IMPLEMENTATION_SHA=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
OPTIONS={'sheet':'','header_row':1,'encoding':'utf-8-sig','delimiter':'auto'}
ALIASES={
    'sample':{'sample','sample_id','sample_name','id','compound_id','样品','样品名','样品名称','化合物编号','@title'},
    'smiles':{'smiles','canonical_smiles','canonical_isomeric_smiles','结构','@structure'},
    'role':{'role','split','数据角色','角色'},
}
ALIASES={key:{normalized(v) for v in values} for key,values in ALIASES.items()}


class ReferenceFiles:
    def __init__(self):
        self.inputs=TabularInputs()

    def upload(self,owner,body):
        if not isinstance(body,dict) or set(body)!={'usage','source_name','format','content_base64'} or body['usage'] not in ('structure','nmr'):
            raise ValueError('参考文件上传需明确structure或nmr用途')
        usage=body['usage']
        uploaded=self.inputs.upload(owner,{k:v for k,v in body.items() if k!='usage'},structure=usage=='structure')
        source=self.inputs.get(owner,uploaded['preview_id']);source['reference_usage']=usage
        return {**uploaded,'usage':usage}

    def source(self,owner,identifier,usage=None):
        source=self.inputs.get(owner,identifier)
        if usage and source['reference_usage']!=usage:raise ValueError('参考文件用途与配对设置不一致')
        return source

    def _structure_table(self,source,options):
        if source['kind']!='sdf':return self.inputs.table(source,options,annotations=True)
        if options!=OPTIONS:raise ValueError('SDF使用固定记录与属性读取，不接受工作表或表头设置')
        with self.inputs.lock:
            if source.get('structure_table') is not None:return source['structure_table']
        try:text=source['data'].decode('utf-8-sig')
        except UnicodeError:raise ValueError('SDF文本需为UTF-8，请在导出时指定编码') from None
        for index,block in enumerate(text.split('$$$$'),1):
            properties=re.findall(r'^>\s*<([^>]+)>',block,re.M)
            if len(properties)!=len(set(properties)):raise ValueError('SDF含重复属性名，请修正源记录')
            if len(properties)>126 or any(len(p)>200 or p in ('@title','@structure') for p in properties):raise ValueError('SDF属性名过多、过长或使用了保留名称')
        rows=[];properties=set()
        supplier=Chem.ForwardSDMolSupplier(io.BytesIO(text.encode('utf-8')),sanitize=True,removeHs=False,strictParsing=True)
        for index,molecule in enumerate(supplier,1):
            if index>5000:raise ValueError('结构文件一次最多5000条记录，请拆分文件')
            if molecule is None or not 1<=molecule.GetNumAtoms()<=1000:raise ValueError('SDF记录无法解析或超出1000原子上限，请核对结构文件')
            props={key:molecule.GetProp(key) for key in molecule.GetPropNames()}
            if any(len(v)>4096 for v in props.values()):raise ValueError('SDF属性值超过4096字符，请精简元数据')
            properties.update(props)
            rows.append((molecule.GetProp('_Name') if molecule.HasProp('_Name') else '',Chem.MolToSmiles(molecule,isomericSmiles=True),props))
        if not rows:raise ValueError('SDF没有可读取的结构记录')
        if len(properties)>126:raise ValueError('SDF属性列超过128列的读取上限')
        names=['@title','@structure',*sorted(properties)]
        values=[[title,smiles,*[props.get(k,'') for k in names[2:]]] for title,smiles,props in rows]
        result=(values,0,names,None)
        with self.inputs.lock:source['structure_table']=result
        return result

    def peek(self,owner,body):
        if not isinstance(body,dict) or set(body)!={'preview_id','options'}:raise ValueError('参考文件读取字段无效')
        source=self.source(owner,body['preview_id'])
        if source['reference_usage']=='nmr':return self.inputs.peek(owner,body,annotations=True)
        rows,start,names,delimiter=self._structure_table(source,body['options'])
        suggested={}
        for key,aliases in ALIASES.items():
            candidates=[i for i,name in enumerate(names) if normalized(name) in aliases]
            if source['kind']=='sdf' and key=='smiles':candidates=[1]
            suggested[key]=candidates[0] if len(candidates)==1 else None
        images=[]
        if suggested['smiles'] is not None:
            for index,row in list(enumerate(rows))[start:start+3]:
                col=suggested['smiles'];molecule=Chem.MolFromSmiles(cell_text(row[col])) if col<len(row) else None
                if molecule is not None and molecule.GetNumAtoms()<=1000:
                    images.append({'row':index+1,'image_data':'data:image/svg+xml;base64,'+base64.b64encode(draw(molecule).encode()).decode()})
        return {'headers':[{'index':i,'name':n} for i,n in enumerate(names)],'suggested_mapping':suggested,'images':images,
            'row_count':sum(any(cell_text(v).strip() for v in r) for r in rows[start:]),'delimiter':delimiter,
            'preview_rows':[{'row':i+1,'values':[cell_text(v)[:200] for v in r]} for i,r in list(enumerate(rows))[start:start+12]],
            'source_name':source['name'],'model_started':False}

    def prepare(self,owner,body):
        required={'structure','nmr','name','source_kind','split_policy','seed','default_role'}
        if not isinstance(body,dict) or set(body)!=required:raise ValueError('结构与谱表配对设置字段无效')
        structure,nmr=body['structure'],body['nmr']
        if not isinstance(structure,dict) or set(structure)!={'preview_id','options','mapping'} or not isinstance(nmr,dict) or set(nmr)!={'preview_id','options','mapping','decimal'}:raise ValueError('参考文件与映射设置无效')
        if body['source_kind'] not in ('experimental','predicted') or body['split_policy'] not in ('provided','group_hash'):raise ValueError('请明确谱来源与数据角色划分')
        if not isinstance(body['name'],str) or not body['name'].strip() or len(body['name'])>100:raise ValueError('请填写不超过100字的参考库名称')
        if type(body['seed']) is not int or not 0<=body['seed']<=2**31-1 or body['default_role'] not in ('context','calibration','evaluation'):raise ValueError('参考默认角色或分组种子无效')
        source=self.source(owner,structure['preview_id'],'structure');nmr_source=self.source(owner,nmr['preview_id'],'nmr')
        rows,start,names,delimiter=self._structure_table(source,structure['options'])
        mapping=structure['mapping']
        if not isinstance(mapping,dict) or set(mapping)!={'sample','smiles','role','labels'} or not isinstance(mapping['labels'],dict) or len(mapping['labels'])>8:raise ValueError('结构列映射需包含样品、结构、角色及至多8个标签字段')
        columns=[mapping[k] for k in ('sample','smiles','role')]+list(mapping['labels'].values())
        used=[i for i in columns if i is not None]
        if mapping['sample'] is None or mapping['smiles'] is None or any(type(i) is not int or not 0<=i<len(names) for i in used) or len(set(used))!=len(used) or any(v is None for v in mapping['labels'].values()):raise ValueError('请选择结构与配对ID列，每个字段需使用不同列')
        if any(not isinstance(k,str) or not k.strip() or k!=k.strip() or len(k)>100 for k in mapping['labels']):raise ValueError('标签字段名需非空、不含首尾空格且不超过100字')
        if not isinstance(nmr['mapping'],dict) or nmr['mapping'].get('sample') is None:raise ValueError('参考配对必须明确选择NMR谱表的样品ID列')
        parsed=self.inputs.parse(owner,{**nmr,'sample_name':'','atomic':False},reference=True)
        if not parsed['valid']:return {'valid':False,'stage':'nmr','errors':parsed['errors'],'error_count':parsed['error_count'],'model_started':False}
        errors=[];structures=[]
        def issue(row,sample,message):
            errors.append({'row':row,'column':None,'sample_id':sample,'message':message})
        for index,row in enumerate(rows[start:],start+1):
            if not any(cell_text(v).strip() for v in row):continue
            sample=''
            def value(col):return scalar(row[col] if col is not None and col<len(row) else None)
            try:
                if len(structures)>=5000:raise ValueError('结构文件一次最多5000条记录，请拆分文件')
                if len(row)>len(names) and any(cell_text(v).strip() for v in row[len(names):]):raise ValueError('结构数据列数超过表头，请核对分隔符')
                sample=value(mapping['sample'])
                if not sample or len(sample)>200:raise ValueError('配对ID需非空且不超过200字')
                role=value(mapping['role']) if mapping['role'] is not None else body['default_role']
                labels={k:value(col) for k,col in mapping['labels'].items()}
                # Empty label cells stay unknown; they never become negative or OTHER.
                structures.append({'sample_id':sample,'smiles':value(mapping['smiles']),'role':role,'labels':{k:v for k,v in labels.items() if v},'source_record':index})
            except ValueError as exc:issue(index,sample,str(exc))
        counts=Counter(r['sample_id'] for r in structures)
        for row in structures:
            if counts[row['sample_id']]>1:issue(row['source_record'],row['sample_id'],'结构文件的配对ID重复；不能按第一条记录配对')
        observed={r['sample_id']:r for r in parsed['records']};structure_ids=set(counts)
        for row in structures:
            if row['sample_id'] not in observed:issue(row['source_record'],row['sample_id'],'该结构没有同ID的NMR记录')
        for sample in observed.keys()-structure_ids:issue(None,sample,'该NMR样品没有同ID的结构记录')
        if errors:return {'valid':False,'stage':'pairing','errors':errors[:100],'error_count':len(errors),'model_started':False}
        if not 2<=len(structures)<=5000:raise ValueError('参考配对需要2至5000个样品')
        records=[{**observed[r['sample_id']],**{k:r[k] for k in ('smiles','role','labels')}} for r in structures]
        provenance={'contract':'reference_file_pairing_v1','structure':{'source_name':source['name'],'file_sha256':source['sha'],'format':source['kind'],'options':structure['options'],'mapping':mapping,'delimiter':delimiter},
            'nmr':parsed['provenance'],'pairing':'exact_case_sensitive_trimmed_id_one_to_one','default_role':body['default_role'],
            'pairs':[{'sample_id':r['sample_id'],'structure_record':r['source_record'],'nmr_rows':parsed['provenance']['sample_source_rows'][r['sample_id']]} for r in structures],
            'record_sha256':canonical_hash(records),'implementation_sha256':IMPLEMENTATION_SHA,'table_implementation_sha256':TABLE_SHA,'rdkit':rdBase.rdkitVersion,'raw_files_archived':False}
        payload={k:body[k] for k in ('name','source_kind','split_policy','seed')}
        payload.update(source=source['name']+' + '+nmr_source['name'],records=records,input_provenance=provenance)
        if len(json.dumps(payload,ensure_ascii=False).encode('utf-8'))>8*1024*1024-4096:raise ValueError('配对后的参考内容超过8 MB，请拆分文件')
        return {'valid':True,'payload':payload,'pairs':len(records),'data_rows':parsed['data_rows'],'provenance_sha256':canonical_hash(provenance),'warnings':parsed['warnings'],'model_started':False}
