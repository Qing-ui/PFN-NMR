"""Read-only, standalone human reports over completed immutable predictions.

Reference examples come from verified *used* Context member IDs. No reference
matrix is read, no representative pool is rescanned, and no model is executed.
"""
from __future__ import annotations

import base64
import hashlib
import html
import io
import json
import math
from pathlib import Path
import re
from datetime import datetime, timezone
import zipfile

from rdkit import Chem, rdBase

from .atomic_contract import task_contract, environment_svg
from .chemistry import draw, matches
from .depiction import draw_target
from .features import canonical_hash
from .nmr_input import reference_observations

IMPLEMENTATION_SHA=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
MAX_BYTES=32*1024*1024
WORDS={
 'title':('NMR分析报告','NMR analysis report'),'evaluation':('已知测试谱预测报告','Predictions for held-out test spectra'),
 'sample':('当前样品','Current sample'),'carbon':('目标碳峰','Target carbon peak'),'score':('模型支持程度','Model support'),
 'candidates':('最受支持的候选类别','Leading class candidates'),'events':('所选结构目标','Selected structural targets'),
 'candidate_note':('图示为已知Context参考或候选局部环境，供核查使用。','Diagrams show known Context references or candidate local environments for inspection.'),
 'independent':('各目标独立判断，概率不要求相加为100%。','Targets are assessed independently; their probabilities need not sum to 100%.'),
 'conditional':('仅在本次所选类别之间比较；下列参考结构不代表已鉴定的未知分子。','Comparison is limited to the selected classes. Reference structures do not identify the unknown molecule.'),
 'context':('本次Context参考','Reference used in this Context'),'rule':('目标规则图','Target rule diagram'),
 'frozen_fragment':('原412 · 完整环系片段','Original 412 - complete ring-system fragment'),
 'scaffold':('Murcko骨架精确比较','Exact Murcko scaffold match'),'fragment':('子结构存在性','Substructure presence'),
 'environment':('冻结的局部环境示意','Frozen local environment diagram'),'no_ref':('此项未附参考结构','No reference structure attached'),
 'above':('达到判定线','At or above the decision threshold'),'below':('未达到判定线','Below the decision threshold'),
 'threshold':('判定线','Decision threshold'),'raw':('原始模型概率','Raw model probabilities'),'calibrated':('官方温度校准后概率','Probabilities after official temperature scaling'),
 'raw_score':('校准前','Before calibration'),'manual':('已保存的手动判读','Saved manual decision review'),
 'input':('本次保存的输入观测','Archived input observations'),'no_input':('此独立评估运行没有用户输入快照；报告展示已保存预测。','This evaluation run has no user-input snapshot. The report shows archived predictions.'),
 'peaks':('碳观测','carbon observations'),'links':('关联氢观测','linked proton observations'),
 'plot_note':('等高刻线仅表示已录入位移，不表示峰强度。','Equal-height ticks show recorded shifts, not peak intensities.'),
 'table_note':('摘要显示前12个碳峰；原始输入保留在项目中。','The summary shows the first 12 carbon peaks. The original input remains in the project.'),
 'peak':('输入峰序号','Input peak number'),'type':('碳类型','Carbon type'),'hydrogen':('实际关联δH / ppm','Observed linked δH / ppm'),
 'methods':('方法与依据','Methods and evidence'),'model':('实际调用模型','Executed model'),'placeholder':('原始权重占位，尚未微调','Original-weight placeholder; not fine-tuned'),
 'unknown_weight':('原记录未登记权重类型','Weight type was not recorded'),'features':('特征与有效列','Features and active columns'),
 'archive_features':('归档固定特征','Archived fixed features'),'manual_features':('用户明确配置的手动网格','User-configured manual grids'),
 'quantile_features':('Context分位数实验特征','Experimental Context-quantile features'),
 'probability':('概率处理','Probability processing'),'scope':('实际候选范围','Candidate scope'),'classes':('类','classes'),
 'task':('任务','Task'),'source':('参考来源','Reference source'),'predicted':('预测谱参考','Predicted-spectrum references'),
 'experimental':('实验谱参考（导入者声明）','Experimental-spectrum references (declared by importer)'),
 'layout':('固定的分类目录版本','Pinned hierarchy version'),'run':('原运行','Source run'),'utc':('运行时间（UTC）','Run time (UTC)'),
 'version':('报告渲染版本','Report renderer version'),'data':('完整来源清单','Full provenance manifest'),
 'rounding':('摘要数值作显示舍入；完整概率以原结果文件和CSV为准。','Summary values are rounded for display. Original result files and CSV retain full probabilities.'),
 'test_note':('本页对象为已知测试谱；其预测不等同于未知样品鉴定。','These are predictions for known test spectra, rather than identification of an unknown sample.'),
 'query_note':('本报告不向未知样品添加真实结构或标签。','No true structure or label is added to the unknown sample.'),
 'source_id':('报告来源摘要','Report source digest'),'document_id':('报告标识','Report identifier'),
 'used':('已核对入模参考','Verified references used'),'matches':('条匹配参考','matching references'),
 'context_rows':('条入模参考','reference rows used'),'device':('计算设备','Compute device'),
 'device_fallback':('从 CUDA 回退','CUDA fallback'),
 'nonmatches':('条不匹配参考','nonmatching references'),'columns':('原始列 / 有效列','raw / active columns'),
 'rest':('范围内其余类别集合','Other classes within scope'),'structure_target':('结构目标','Structural target'),
 'inference':('实际推理设置','Executed inference settings'),'native':('原生分类','Native classification'),
 'estimators':('模型集成数','Model estimators'),'code_rows':('ManyClass编码行数','ManyClass code rows'),
 'unknown_model':('原记录未登记模型标识','Model ID was not recorded'),
 'matrix_title':('预计算特征分析报告','Precomputed feature analysis report'),
 'matrix_evaluation':('预计算特征独立评估报告','Precomputed feature evaluation report'),
 'matrix_row':('本次特征行','Feature row'),'matrix_carbon':('目标碳峰特征行','Target carbon feature row'),
 'matrix_parent':('父样品标识','Parent sample ID'),
 'matrix_feature_protocol':('特征列协议','Feature schema'),'matrix_fit':('外部转换状态','Declared transform state'),
 'matrix_fixed':('固定转换','Fixed transform'),'matrix_fitted':('声明使用本次Context拟合','Declared fit on this Context'),
 'matrix_note':('样品和父样品标识取自本次提交的特征行。','Sample and parent IDs come from the submitted feature rows.'),
 'matrix_test_note':('评估行及指标来自该次运行保存的独立测试结果。','Evaluation rows and metrics come from the saved holdout run.'),
 'matrix_plan':('使用的方案版本','Saved plan revision'),'source_unknown':('来源类型待核对','Source type unavailable'),
 'matrix_temperature':('本次校准温度','Applied calibration temperature'),
 'matrix_threshold_fixed':('用户指定判定线','User-set threshold'),
 'matrix_threshold_optimized':('由独立校准集选定','Selected on the calibration split'),
 'matrix_threshold_retained':('校准比较后沿用基准线','Baseline retained after calibration comparison'),
 'matrix_threshold_fallback':('校准支持不足，沿用基准线','Baseline used due to limited calibration support'),
 'evaluation_summary':('本次独立测试摘要','Held-out evaluation summary'),
 'known_rows':('参与评分的已知行','Known rows scored'),'unknown_rows':('无已知标签的行','Rows without known labels'),
 'accuracy':('分类准确率','Accuracy'),'macro_f1':('宏平均F1','Macro F1'),
}

CSS="""
@page{size:A4;margin:13mm 12mm 14mm}*{box-sizing:border-box}html{background:#e9edf2}body{margin:0;color:#1f2935;font-family:'Segoe UI','Microsoft YaHei','Noto Sans CJK SC',sans-serif;font-size:13px;line-height:1.65}.report{max-width:1000px;margin:28px auto;background:#fff;padding:34px 40px}.masthead{display:flex;justify-content:space-between;gap:20px;border-bottom:2px solid #2c3e54;padding-bottom:16px;margin-bottom:20px}.brand{font-size:22px;font-weight:700;letter-spacing:.2px}.masthead h1{font-size:20px;margin:2px 0 0}.masthead p{margin:4px 0;font-size:11px;color:#586b80}.tag{font-size:11px;border:1px solid #bbc8d8;padding:4px 8px;align-self:flex-start}.sample{margin:24px 0 34px}.sample-header{border-bottom:1px solid #cbd5e1;margin-bottom:16px;padding-bottom:10px}.sample-header h2{font-size:19px;margin:3px 0;overflow-wrap:anywhere}.eyebrow{font-size:11px;color:#5e7289}.scope-note{font-size:12px;color:#52677e;line-height:1.8;margin:10px 0 16px}.candidate-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));border-top:1px solid #c3cfdd;border-left:1px solid #c3cfdd}.candidate-grid.events{grid-template-columns:repeat(2,minmax(0,1fr))}.candidate{border-right:1px solid #c3cfdd;border-bottom:1px solid #c3cfdd;padding:14px;min-width:0;break-inside:avoid}.candidate h3{font-size:14px;margin:0 0 5px;overflow-wrap:anywhere}.class-id{font-size:10px;color:#65778b;overflow-wrap:anywhere}.score{font-size:25px;font-weight:700;color:#213b5b;margin:8px 0 0}.score-label{font-size:10px;color:#5f748c}.candidate figure{margin:10px 0 0}.candidate img{display:block;width:100%;height:155px;object-fit:contain}.candidate figcaption{font-size:10px;color:#586d84;line-height:1.6;overflow-wrap:anywhere}.candidate .rule-image{height:100px}.decision{margin-top:8px;font-size:11px;font-weight:600}.decision.met{color:#285c4f}.decision.unmet{color:#805438}.section{margin-top:20px;break-inside:avoid}.section h3{font-size:14px;margin:0 0 9px}.section p{margin:5px 0}.peak-plot{width:100%;height:auto;display:block}.notes{font-size:10px;color:#5f738b;line-height:1.8}.peak-table,.methods-table{border-collapse:collapse;width:100%;font-size:11px}.peak-table th,.peak-table td,.methods-table th,.methods-table td{border-bottom:1px solid #d8e0e9;text-align:left;padding:7px 9px;vertical-align:top;overflow-wrap:anywhere}.peak-table th{background:#edf2f7}.peak-table .selected{background:#fff4df}.methods-table th{font-weight:600;width:29%;color:#435a74}.method-targets{font-size:10px;line-height:1.8;margin:8px 0}.source-footer{margin-top:22px;border-top:1px solid #c4cfdd;padding-top:12px;font-size:10px;color:#52677f}.source-footer code{font-family:Consolas,monospace;font-size:9px;overflow-wrap:anywhere}.source-footer p{margin:5px 0}.manifest{margin-top:15px;font-size:11px}.manifest pre{white-space:pre-wrap;overflow-wrap:anywhere;font:10px/1.6 Consolas,monospace;max-height:400px;overflow:auto}.empty-figure{height:125px;display:flex;align-items:center;justify-content:center;background:#f4f6f9;font-size:11px;color:#63768d;padding:12px}.raw-score{font-size:10px;color:#62758c}.keep{break-inside:avoid}
@media print{html{background:#fff}body{font-size:10pt}.report{padding:0;margin:0;max-width:none}.masthead{padding-bottom:10px;margin-bottom:14px}.brand{font-size:16pt}.masthead h1{font-size:15pt}.sample{margin:12px 0 14px}.sample+.sample{break-before:page}.sample-header h2{font-size:14pt}.candidate{padding:10px}.candidate img{height:36mm}.candidate .rule-image{height:23mm}.score{font-size:20pt}.section{margin-top:12px;break-inside:auto}.source-footer{font-size:8pt;break-inside:avoid;margin-top:14px}.manifest{display:none}.candidate-grid{break-inside:avoid}.candidate-grid.events{break-inside:auto}.peak-table tr,.methods-table tr{break-inside:avoid}.peak-table thead{display:table-header-group;break-after:avoid}.peak-table th,.peak-table td,.methods-table th,.methods-table td{padding:4px 7px}.scope-note{font-size:9pt}.notes{font-size:8pt}.sample-header,.section h3{break-after:avoid}}
"""
CSS+="\n.candidate-grid.compact-1{grid-template-columns:minmax(0,1fr)}.candidate-grid.compact-2{grid-template-columns:repeat(2,minmax(0,1fr))}\n"
CSS+="""
@media print{
 .matrix-report .masthead{padding-bottom:8px;margin-bottom:10px}
 .matrix-report .sample-header{padding-bottom:6px;margin-bottom:10px}
 .matrix-report .sample>h3{margin:6px 0}
 .matrix-report .scope-note{margin:6px 0 10px}
 .matrix-report .candidate{padding:8px}
 .matrix-report .candidate img{height:30mm}
 .matrix-report .candidate .rule-image{height:20mm}
 .matrix-report .methods-table th,.matrix-report .methods-table td{padding:3px 6px;line-height:1.45}
 .matrix-report .source-footer{padding-top:8px;margin-top:10px;line-height:1.5}
 .matrix-report .source-footer p{margin:3px 0}
}
"""
STYLE_SHA=base64.b64encode(hashlib.sha256(CSS.encode()).digest()).decode()
POLICY="default-src 'none'; style-src 'sha256-"+STYLE_SHA+"'; img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'self'"


def esc(value):return html.escape(str(value),quote=True)
def image_data(svg):return 'data:image/svg+xml;base64,'+base64.b64encode(svg.encode()).decode()
def percent(value):return f'{float(value)*100:.1f}%'
def scalar(value):return format(float(value),'.10g')


class ReportDocuments:
    def __init__(self,app,aliases=None):self.app,self.aliases=app,aliases or {}

    @staticmethod
    def options(query,*,matrix=False):
        allowed={'locale','scope','row','observations','references','review_id','format','download'}
        if not isinstance(query,dict) or set(query)-allowed or any(not isinstance(v,list) or len(v)!=1 or not isinstance(v[0],str) for v in query.values()):raise ValueError('报告参数无效')
        value={k:v[0] for k,v in query.items()}
        result={'locale':value.get('locale','zh'),'scope':value.get('scope','sample'),'row':value.get('row','0'),
            'observations':value.get('observations','none' if matrix else 'summary'),'references':value.get('references','1'),'review_id':value.get('review_id','')}
        if result['locale'] not in ('zh','en') or result['scope'] not in ('sample','all') or result['observations'] not in ('none','summary','full') or result['references'] not in ('0','1') or not re.fullmatch(r'\d{1,5}',result['row']):raise ValueError('报告参数无效')
        if result['review_id'] and not re.fullmatch('[a-f0-9]{32}',result['review_id']):raise ValueError('报告判读版本标识无效')
        if value.get('format','html') not in ('html','manifest') or value.get('download','0') not in ('0','1'):raise ValueError('报告输出格式无效')
        result['row']=int(result['row']);result['references']=result['references']=='1'
        return result

    def capture(self,owner,job_id,options):
        if not isinstance(job_id,str) or not re.fullmatch('[a-f0-9]{32}',job_id):raise ValueError('报告运行标识无效')
        if job_id not in self.app.jobs:raise PermissionError('报告运行不存在或不属于当前工作区')
        if self.app.jobs[job_id].get('status')!='succeeded':raise ValueError('只能导出成功完成的运行报告')
        if self.app.jobs[job_id].get('input_kind')=='precomputed':
            from .matrix_reports import capture_matrix_report
            return capture_matrix_report(self,owner,job_id,options)
        job,raw,npz=self.app.decision_source(owner,job_id)
        with zipfile.ZipFile(io.BytesIO(npz)) as archive:
            items=archive.infolist()
            if len(items)>16 or len({i.filename for i in items})!=len(items) or sum(i.file_size for i in items)>MAX_BYTES:raise ValueError('报告原结果超出读取预算')
        result=self.app.result(job_id)
        check,raw_after,npz_after=self.app.decision_source(owner,job_id)
        if job!=check or raw!=raw_after or npz!=npz_after:raise ValueError('报告读取期间原结果发生变化，请重新打开运行')
        predictions=result['predictions']
        if options['row']>=len(predictions):raise ValueError('报告样品序号超出本次结果范围')
        indices=list(range(len(predictions))) if options['scope']=='all' else [options['row']]
        if len(indices)>128:raise ValueError('单份报告最多128个预测条目，请选择当前样品或使用完整CSV')
        source={'job_id':job_id,'case':job['case'],'mode':job['mode'],'result_sha256':hashlib.sha256(raw).hexdigest(),
            'job_metadata_sha256':canonical_hash(job),
            'predictions_sha256':hashlib.sha256(npz).hexdigest(),'job_binding_sha256':canonical_hash({k:job.get(k) for k in ('id','case','targets','mode','request_digest','model_binding','plan_ref')}),
            'execution_fingerprint':result.get('execution_fingerprint')}
        records={};review=None
        if job['mode']=='query':
            path=self.app.jobs_root/job_id/'query.json'
            with path.open('rb') as stream:input_bytes=stream.read(8*1024*1024+1)
            if len(input_bytes)>8*1024*1024:raise ValueError('报告输入快照超出读取预算')
            original=json.loads(input_bytes);observed=reference_observations(original)
            records={r['sample_id']:r for r in observed};source['query_sha256']=hashlib.sha256(input_bytes).hexdigest()
        if options['review_id']:
            review=self.app.decision_reviews.get(owner,options['review_id'])
            if review['job_id']!=job_id or review['classes']!=result['classes'] or [r['sample_id'] for r in review['predictions']]!=[r['sample_id'] for r in predictions] or any(a['probabilities']!=b['probabilities'] for a,b in zip(review['predictions'],predictions)):
                raise ValueError('报告判读版本不属于当前原预测')
            predictions=review['predictions'];source['review_id']=review['review_id'];source['review_artifact_hash']=review['artifact_hash']
        entry=self.app.catalog.get(job['case'])
        if entry is None:raise ValueError('报告任务来源当前不可用，请核对项目资产')
        source['task_metadata_sha256']=canonical_hash(entry)
        atomic=result.get('specification',{}).get('entity')=='carbon_resonance'
        mapping={r['row_id']:r for r in result.get('query_row_mapping',[])}
        rows=[];wanted=set()
        for index in indices:
            row=predictions[index]
            order=list(range(len(result['classes']))) if result.get('target_kind')=='multilabel' else sorted(range(len(result['classes'])),key=lambda i:(-row['probabilities'][i],i))[:3]
            selected=[{'id':result['classes'][i],'index':i,'probability':row['probabilities'][i],
                **({'raw_probability':row['raw_probabilities'][i]} if 'raw_probabilities' in row else {}),
                **({'decision':row['decisions'][i]} if 'decisions' in row else {})} for i in order]
            wanted.update(c['id'] for c in selected)
            observation=mapping.get(row['sample_id'])
            parent=observation['sample_id'] if observation else row['sample_id']
            rows.append({'index':index,'sample_id':row['sample_id'],'parent_sample_id':parent,'mapping':observation,
                'record':records.get(parent),'candidates':selected,'all_probabilities':row['probabilities'],
                'all_raw_probabilities':result['predictions'][index].get('raw_probabilities'),
                'all_decisions':row.get('decisions')})
        wanted=[target for target in result['classes'] if target in wanted]
        figures,context,atomic_sha256=self._figures(owner,job,result,entry,wanted,options,atomic)
        if atomic_sha256:source['atomic_contract_sha256']=atomic_sha256
        if options['observations']=='full' and sum(len(r['record']['carbon_rows']) for r in rows if r['record'])>8192:raise ValueError('完整峰表超过报告预算，请改用摘要或分样品导出')
        per_target=result.get('decisions',{}).get('per_target',{})
        thresholds={r['target_id']:r['threshold'] for r in review['thresholds']} if review else {k:v['threshold'] for k,v in per_target.items()}
        source['renderer_sha256']=IMPLEMENTATION_SHA;source['rdkit_renderer']=rdBase.rdkitVersion
        source['model_display_label']=self.model_display_label(job,result,options['locale'])
        source['figures_sha256']=canonical_hash(figures)
        source['reference_members']={key:{k:v for k,v in value.items() if k!='record'} for key,value in context.items()}
        report_id=canonical_hash({'source':source,'options':options,'rows':[{k:r[k] for k in ('index','sample_id','all_probabilities')} for r in rows]})
        manifest={'format':'PFN-NMR-analysis-report','version':1,'report_id':report_id,'source':source,'options':options,
            'classes':result['classes'],'selected_predictions':[{k:r[k] for k in ('index','sample_id','parent_sample_id','mapping','all_probabilities','all_raw_probabilities','all_decisions')} for r in rows],
            'calibration_fitted':bool(result.get('calibration_fitted')),'thresholds':thresholds,'manual_review':({k:review[k] for k in ('review_id','name','number','artifact_hash')} if review else None),
            'executed_model':result.get('model'),'model_binding':result.get('model_binding'),
            'feature_state':result.get('feature_state'),'binary_feature_states':result.get('binary_feature_states'),
            'feature_recipe':result.get('feature_recipe'),'calibration':result.get('calibration'),
            'decision_policy':result.get('decision_policy'),'decisions':result.get('decisions'),
            'specification':result.get('specification'),'definitions':result.get('definitions'),
            'rendered_figures_sha256':{key:canonical_hash(value) for key,value in figures.items()}}
        return {'job':job,'result':result,'entry':entry,'rows':rows,'figures':figures,'context':context,'thresholds':thresholds,'review':review,'manifest':manifest,'atomic':atomic}

    def _figures(self,owner,job,result,entry,wanted,options,atomic):
        figures={};context={};atomic_sha256=None
        if atomic:
            contract=task_contract(self.app.store,owner,self.app.store.task(owner,job['task_id']),self.app.protocol)
            definitions=dict(zip(contract['classes'],contract['definitions']))
            for target in wanted:figures[target]={'environment':image_data(environment_svg(definitions[target],options['locale'])),'hydrogen_count':contract['hydrogen_count'],'environment_index':definitions[target]['class_index']}
            atomic_sha256=canonical_hash(contract)
        else:
            if options['references']:context=self._context(owner,job,result,entry,wanted)
            for target in wanted:
                definition=result.get('definitions',{}).get(target)
                figure={}
                if definition:figure.update(rule=image_data(draw_target(definition)),definition=definition)
                if target in context:
                    record=context[target]['record'];molecule=Chem.MolFromSmiles(record.get('canonical_smiles') or record.get('canonical_isomeric_smiles'))
                    if molecule is None:raise ValueError('报告Context参考结构无法解析')
                    hit=None
                    if definition:
                        evidence=(self.app.target_evidence(entry,target,record) if entry.get('structural_preparation') or entry.get('fragment_variants') or entry.get('asset_kind')=='frozen_fragment412' else matches(molecule,definition))
                        if not evidence['known'] or not evidence['matches']:raise ValueError('报告参考结构与原目标阳性标签不一致')
                        hit=evidence['matches'][0]
                    if entry.get('fragment_variants'):
                        from .chemistry import display_graph
                        molecule,hit=display_graph(self.app.corpus.catalog().molecule(record['row_id']),hit)
                    figure.update(reference=image_data(draw(molecule,hit)),reference_id=record['sample_id'])
                figures[target]=figure
        return figures,context,atomic_sha256

    def _context(self,owner,job,result,entry,wanted):
        store=self.app.store;binary=result.get('target_kind')=='multilabel';found={};groups={}
        origin=job['case'];origin_entry=entry
        for _ in range(8):
            if not origin_entry.get('comparison'):break
            origin=origin_entry['comparison']['source']['case'];origin_entry=self.app.catalog[origin]
        else:raise ValueError('报告参考来源层级无效')
        tasks=result.get('specification',{}).get('binary_tasks',{}) if binary else {None:{'task_id':job['task_id']}}
        for target in (list(result['classes']) if binary else [None]):
            if binary and target not in wanted:continue
            task=tasks[target]['task_id'];limit=result.get('specification',{}).get('context_per_class',0) if binary else job.get('context_per_class',0)
            report=store.preflight(owner,task);eligible=sum(report['rows']['context'].values())
            selected_budget=sum(min(limit,count) for count in report['rows']['context'].values()) if limit else eligible
            if selected_budget>4096:raise ValueError('报告Context成员超出读取预算，请关闭参考结构后导出')
            _,block,members,selection=store._selected_records(owner,task,'context',limit)
            if len(members)>4096:raise ValueError('报告Context成员超出读取预算，请关闭参考结构后导出')
            if binary and len(result.get('binary_feature_states',[]))!=len(result['classes']):raise ValueError('原运行缺少逐目标Context身份，请关闭参考结构后导出')
            state=result.get('binary_feature_states',[])[result['classes'].index(target)] if binary else result.get('feature_state',{})
            if state.get('context_ids_hash')!=canonical_hash([r['sample_id'] for r in members]):raise ValueError('报告Context身份与原运行不一致，不能附参考结构')
            choices=[target] if binary else wanted
            for choice in choices:
                label='present' if binary else choice
                member=next((r for r in members if r['class_id']==label),None)
                if member is None:continue
                found[choice]={'sample_id':member['sample_id'],'context_members_sha256':selection['members_sha256'],
                    'positive':sum(r['class_id']==('present' if binary else choice) for r in members),'negative':sum(r['class_id']=='absent' for r in members) if binary else None,
                    'context_rows':len(members),'label_block_id':block['block_id']}
                groups.setdefault(member['sample_id'],[]).append(choice)
        ids=list(groups)
        if ids:
            if origin_entry.get('corpus_task'):
                for choice,item in found.items():
                    from .corpus_tasks import external, records
                    with store.connect() as db:
                        binding=external(store._block(db,owner,item['label_block_id']))
                    item['record'],=records(self.app,binding,target='present' if binary else choice,
                                             ids=[item['sample_id']],limit=1)
                return found
            if origin_entry.get('snapshot_id'):records=self.app.snapshots.records(owner,origin_entry['snapshot_id'],sample_ids=ids)
            elif 'records.sqlite' in origin_entry.get('source_artifacts',{}):records=self.app.reference_catalog.records(owner,origin,ids)
            else:records=store.reference_records(owner,origin_entry['block_id'],ids)
            if {r['sample_id'] for r in records}!=set(ids):raise ValueError('报告参考索引缺少已标记的Context记录')
            for record in records:
                if record['role']!='context':raise ValueError('报告参考不属于Context角色')
                for choice in groups[record['sample_id']]:found[choice]['record']=record
        return found

    def _label(self,target,index,capture,locale):
        definition=capture['result'].get('definitions',{}).get(target)
        if definition:
            if definition.get('alias'):
                if locale=='en' and definition.get('owner')=='builtin':return {'羰基':'Carbonyl','苯环':'Benzene ring','羟基':'Hydroxyl','酯键':'Ester','非酰胺胺':'Non-amide amine','醚键':'Ether','苯环骨架':'Benzene scaffold','吡啶骨架':'Pyridine scaffold','环己烷骨架':'Cyclohexane scaffold','萘骨架':'Naphthalene scaffold','吲哚骨架':'Indole scaffold','甾体四环骨架':'Steroid four-ring scaffold'}.get(definition['alias'],definition['alias'])
                return definition['alias']
            return ('结构目标 ' if locale=='zh' else 'Structural target ')+str(index+1)
        if target=='__pfn_scope_remainder__':return WORDS['rest'][locale=='en']
        if capture['atomic']:return f'CH{capture["figures"][target]["hydrogen_count"]} - E{capture["figures"][target]["environment_index"]+1:03d}'
        label=capture['entry'].get('class_labels',{}).get(target,{}).get(locale)
        if label:return label
        return self.aliases.get(target,target) if locale=='zh' else target.rsplit('__',1)[-1].replace('_',' ')

    def model_display_label(self,job,result,locale):
        model=result.get('model') or {}
        model_id=model.get('model_id') or job.get('model_id')
        if model_id=='official_tabpfn3':return '官方 TabPFN 3.0' if locale=='zh' else 'Official TabPFN 3.0'
        registry=getattr(self.app,'models',None)
        binding=job.get('model_binding') or model.get('binding') or {}
        if model_id and registry and binding.get('manifest_sha256'):
            for item in registry.snapshot()['models']:
                if item['model_id']!=model_id or item.get('manifest_sha256')!=binding['manifest_sha256']:
                    continue
                labels={'taxonomy':('分类专业模型','Taxonomy specialist'), 'fragment':('片段专业模型','Fragment specialist'),
                        'carbon':('逐碳专业模型','Carbon specialist'), 'general':('通用模型 · 50万','General model · 500k')}
                role=item.get('deployment',{}).get('role')
                return labels[role][locale=='en'] if role in labels else item.get('label') or model_id
        return model_id

    def render(self,capture):
        job,result,options=capture['job'],capture['result'],capture['manifest']['options'];locale=options['locale'];en=locale=='en';t=lambda key:WORDS[key][en]
        estimated=len(json.dumps(capture['manifest'],ensure_ascii=False).encode())
        estimated+=sum(sum(len(value) for key,value in capture['figures'].get(c['id'],{}).items() if key in ('rule','reference','environment'))+2500 for row in capture['rows'] for c in row['candidates'])
        if estimated>MAX_BYTES:raise ValueError('报告内容超过32 MB，请改用摘要或分样品导出')
        matrix=capture.get('matrix')
        title_key=('matrix_evaluation' if job['mode']=='evaluation' else 'matrix_title') if matrix else ('evaluation' if job['mode']=='evaluation' else 'title')
        title=t(title_key)
        sections=[]
        for row in capture['rows']:
            cards=[]
            for candidate in row['candidates']:
                key=candidate['id'];figure=capture['figures'].get(key,{});definition=figure.get('definition');label=self._label(key,candidate['index'],capture,locale)
                images=''
                if figure.get('rule'):images+=f'<figure><img class="rule-image" src="{figure["rule"]}" alt="{esc(t("rule"))}"><figcaption>{esc(t("frozen_fragment") if definition.get("matching")=="ring_safe_induced_fragment_v1" else t("scaffold") if definition.get("matching")=="exact_scaffold" else t("fragment"))}</figcaption></figure>'
                if figure.get('environment'):images+=f'<figure><img src="{figure["environment"]}" alt="{esc(t("environment"))}"><figcaption>{esc(t("environment"))}</figcaption></figure>'
                if figure.get('reference'):images+=f'<figure><img src="{figure["reference"]}" alt="{esc(t("context"))}"><figcaption>{esc(t("context"))}: {esc(figure["reference_id"])}</figcaption></figure>'
                if not images:images=f'<div class="empty-figure">{esc(t("no_ref"))}</div>'
                decision=''
                if key in capture['thresholds']:
                    met=bool(candidate.get('decision',candidate['probability']>=capture['thresholds'][key]))
                    decision=f'<p class="decision {"met" if met else "unmet"}">{esc(t("above") if met else t("below"))} - {esc(t("threshold"))} {percent(capture["thresholds"][key])}</p>'
                    if matrix:
                        status=result['thresholds'][key].get('status')
                        reason={'fixed_by_user':'matrix_threshold_fixed','optimized':'matrix_threshold_optimized',
                                'fixed_baseline_retained':'matrix_threshold_retained',
                                'fallback_insufficient_support':'matrix_threshold_fallback',
                                'fallback_insufficient_matrix_support':'matrix_threshold_fallback'}.get(status)
                        if reason:decision+=f'<p class="notes">{esc(t(reason))}</p>'
                raw=f'<p class="raw-score">{esc(t("raw_score"))}: {percent(candidate["raw_probability"])}</p>' if 'raw_probability' in candidate else ''
                cards.append(f'<article class="candidate"><h3>{esc(label)}</h3><div class="score">{percent(candidate["probability"])}</div><div class="score-label">{esc(t("score"))}</div>{raw}{decision}{images}</article>')
            mapping=row['mapping'];heading=esc(row['parent_sample_id']);parent_line=''
            row_label=t('carbon') if capture['atomic'] else t('sample')
            if matrix:
                heading=esc(row['sample_id'])
                row_label=t('matrix_carbon') if capture['atomic'] else t('matrix_row')
                if row['parent_sample_id']!=row['sample_id']:
                    parent_line=f'<p class="notes">{esc(t("matrix_parent"))} · {esc(row["parent_sample_id"])}</p>'
            elif mapping:heading+=f' - δC {scalar(mapping["delta_c_ppm"])} ppm'
            grid='events' if result.get('target_kind')=='multilabel' else ''
            if matrix and len(cards)<3:grid+=' compact-'+str(len(cards))
            sections.append(f'<section class="sample"><header class="sample-header"><div class="eyebrow">{esc(row_label)}</div><h2>{heading}</h2>{parent_line}</header><h3>{esc(t("events") if result.get("target_kind")=="multilabel" else t("candidates"))}</h3><p class="scope-note">{esc(t("independent") if result.get("target_kind")=="multilabel" else t("conditional"))} {esc(t("candidate_note"))}</p><div class="candidate-grid {grid}">{"".join(cards)}</div>{self._observations(row,options,t)}</section>')
        model=result.get('model',{});kind=model.get('weight_kind') or (job.get('model_binding') or {}).get('weight_kind')
        model_id=model.get('model_id') or job.get('model_id')
        model_text=capture['manifest']['source'].get('model_display_label') or model_id or (model.get('model_version','')+' - '+t('unknown_model')).lstrip(' -')
        if kind=='original_placeholder':model_text+=' - '+t('placeholder')
        elif not kind and model_id!='official_tabpfn3':model_text+=' - '+t('unknown_weight')
        inference=('ManyClass' if model.get('class_strategy')=='manyclass' else t('native'))+'; '+t('estimators')+': '+str(model.get('estimators','?'))
        if model.get('code_rows') is not None:inference+='; '+t('code_rows')+': '+str(model['code_rows'])
        recipe=job.get('feature_recipe') or {};feature=t('manual_features') if recipe.get('kind')=='manual_bins_v1' else t('quantile_features') if recipe else t('archive_features')
        if matrix:feature=matrix['feature_set']['name']
        states=result.get('binary_feature_states',[]) if result.get('target_kind')=='multilabel' else [result.get('feature_state',{})]
        state_lines=[]
        for i,state in enumerate(states):
            prefix=self._label(result['classes'][i],i,capture,locale)+': ' if len(states)>1 else ''
            state_lines.append(esc(prefix)+str(state.get('raw_columns','?'))+' / '+str(state.get('retained_columns','?')))
        method_rows=[(t('task'),job.get('title',job['case'])),(t('scope'),str(len(result['classes']))+' '+t('classes')),(t('model'),model_text),(t('inference'),inference),
            (t('features'),feature+' - '+t('columns')+': '+('; '.join(html.unescape(v) for v in state_lines) if state_lines else ('原记录缺少完整逐目标状态' if not en else 'Complete per-target states are absent in this older record'))),
            (t('probability'),t('calibrated') if result.get('calibration_fitted') else t('raw')),
            (t('source'),t('experimental') if capture['entry'].get('source_kind')=='experimental' else t('source_unknown') if matrix and capture['entry'].get('source_kind')!='predicted' else t('predicted'))]
        compute=model.get('compute') or {}
        device=compute.get('name') or model.get('device')
        if device:
            if device=='cpu':device='CPU'
            if compute.get('reason')=='cuda_runtime_fallback':device+=' · '+t('device_fallback')
            method_rows.insert(3,(t('device'),device))
        if matrix:
            method_rows.extend([
                (t('matrix_feature_protocol'),matrix['schema']['schema_id']+' · '+matrix['schema']['version']),
                (t('matrix_fit'),t('matrix_fitted') if matrix['transform']['fit_policy']=='context' else t('matrix_fixed')),
            ])
            temperatures=[scalar(state['temperature']) for state in result.get('calibration',{}).values() if 'temperature' in state]
            if temperatures:method_rows.append((t('matrix_temperature'),', '.join(temperatures)))
            if job.get('saved_plan'):
                plan=job['saved_plan']
                method_rows.append((t('matrix_plan'),plan['name']+' · v'+str(plan['number'])))
        if capture['review']:method_rows.append((t('manual'),capture['review']['name']+' - '+str(capture['review']['number'])))
        if capture['entry'].get('annotation_layout'):method_rows.append((t('layout'),str(capture['entry']['annotation_layout']['number'])))
        context_lines=[]
        for key,info in capture['context'].items():
            text=self._label(key,result['classes'].index(key),capture,locale)+' · '
            if info['negative'] is not None:
                text+=str(info['positive'])+' '+t('matches')+' · '+str(info['negative'])+' '+t('nonmatches')
            else:text+=str(info['positive'])+' '+t('context_rows')
            context_lines.append(f'<div>{esc(text)}</div>')
        methods='<section class="section"><h3>'+esc(t('methods'))+'</h3><table class="methods-table">'+''.join(f'<tr><th>{esc(k)}</th><td>{esc(v)}</td></tr>' for k,v in method_rows)+'</table>'+('<div class="method-targets">'+esc(t('used'))+':'+''.join(context_lines)+'</div>' if context_lines else '')+'</section>'
        if matrix and job['mode']=='evaluation' and result.get('evaluation'):
            methods+=self._matrix_evaluation(capture,locale,t)
        stamp=datetime.fromtimestamp(job.get('finished_at',job.get('created_at',0)),timezone.utc).strftime('%Y-%m-%d %H:%M')
        note=('matrix_test_note' if job['mode']=='evaluation' else 'matrix_note') if matrix else ('test_note' if job['mode']=='evaluation' else 'query_note')
        manifest=capture['manifest'];footer=f'<footer class="source-footer"><p>{esc(t("rounding"))}</p><p>{esc(t(note))}</p><p>{esc(t("run"))}: <code>{esc(job["id"])}</code> - {esc(t("utc"))}: {stamp}</p><p>{esc(t("source_id"))}: <code>{canonical_hash(manifest["source"])}</code></p><p>{esc(t("document_id"))}: <code>{manifest["report_id"]}</code></p><p>{esc(t("version"))}: {manifest["version"]} - RDKit {esc(rdBase.rdkitVersion)}</p></footer><details class="manifest"><summary>{esc(t("data"))}</summary><pre>{esc(json.dumps(manifest,ensure_ascii=False,indent=2))}</pre></details>'
        intent={k:options[k] for k in ('locale','scope','row','observations','references','review_id')}
        meta_policy=POLICY.split('; frame-ancestors')[0]
        report_class='report matrix-report' if matrix else 'report'
        document=f'<!doctype html><html lang="{"en" if en else "zh-CN"}"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="{esc(meta_policy)}"><title>PFN-NMR - {esc(title)} - {esc(job.get("title",""))}</title><style>{CSS}</style></head><body><main id="pfn-report-root" class="{report_class}" data-job-id="{job["id"]}" data-report-id="{manifest["report_id"]}" data-intent="{esc(json.dumps(intent,separators=(",",":")))}"><header class="masthead"><div><div class="brand">PFN-NMR</div><h1>{esc(title)}</h1><p>{esc(job.get("title",job["case"]))}</p></div><div class="tag">{esc(t("calibrated") if result.get("calibration_fitted") else t("raw"))}</div></header>{"".join(sections)}{methods}{footer}</main></body></html>'
        if len(document.encode())>MAX_BYTES:raise ValueError('报告内容超过32 MB，请改用摘要或分样品导出')
        return document

    def _matrix_evaluation(self,capture,locale,t):
        result=capture['result'];evaluation=result['evaluation'];multi=result['target_kind']=='multilabel'
        entries=[(self._label(target,i,capture,locale),evaluation[target]) for i,target in enumerate(result['classes'])] if multi else [(t('scope'),evaluation)]
        keys=('known_rows','unknown_rows','accuracy','macro_f1') if multi else ('known_rows','accuracy','macro_f1')
        headers=''.join(f'<th>{esc(t(k))}</th>' for k in ('task',*keys))
        rows=[]
        for label,entry in entries:
            cells=[label,str(entry.get('known_rows',entry.get('rows',0)))]
            if multi:cells.append(str(entry.get('unknown_rows',0)))
            cells.extend(percent(entry[key]) if entry.get(key) is not None else '—' for key in ('accuracy','macro_f1'))
            rows.append('<tr>'+''.join(f'<td>{esc(cell)}</td>' for cell in cells)+'</tr>')
        return f'<section class="section"><h3>{esc(t("evaluation_summary"))}</h3><table class="peak-table"><thead><tr>{headers}</tr></thead><tbody>{"".join(rows)}</tbody></table></section>'

    def _observations(self,row,options,t):
        if options['observations']=='none':return ''
        record=row['record']
        if record is None:return '<section class="section"><p class="notes">'+esc(t('no_input'))+'</p></section>'
        carbons=record['carbon_rows'];target=row['mapping']['target_resonance_id'] if row['mapping'] else None
        lo=min(0,min(r[1] for r in carbons));hi=max(230,max(r[1] for r in carbons));span=hi-lo or 1
        width,height,left,right=800,126,35,770
        lines=[f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" aria-label="δC / ppm"><line x1="{left}" x2="{right}" y1="76" y2="76" stroke="#62738a"/>']
        for peak,shift,kind in carbons:
            x=right-(shift-lo)/span*(right-left);color='#b77625' if peak==target else '#334e70'
            lines.append(f'<line x1="{x:.3f}" x2="{x:.3f}" y1="{20 if peak==target else 32}" y2="76" stroke="{color}" stroke-width="{2 if peak==target else 1.2}"/>')
        for i in range(6):
            value=lo+span*i/5;x=right-i*(right-left)/5
            lines.append(f'<line x1="{x}" x2="{x}" y1="76" y2="81" stroke="#62738a"/><text x="{x}" y="99" text-anchor="middle" font-family="sans-serif" font-size="11" fill="#435b75">{esc(scalar(value))}</text>')
        lines.append('<text x="770" y="120" text-anchor="end" font-family="sans-serif" font-size="11" fill="#435b75">δC / ppm</text></svg>')
        limit=len(carbons) if options['observations']=='full' else min(12,len(carbons));types={-1:'?',0:'C',1:'CH',2:'CH2',3:'CH3'}
        rows=[]
        for index,(peak,shift,kind) in enumerate(carbons[:limit]):
            protons='; '.join(scalar(h) for h,parent in record['proton_rows'] if parent==peak)
            rows.append(f'<tr class="{"selected" if peak==target else ""}"><td>{index+1}</td><td>{esc(scalar(shift))}</td><td>{types[kind]}</td><td>{esc(protons) or "-"}</td></tr>')
        return '<section class="section"><h3>'+esc(t('input'))+'</h3><p class="notes">'+str(len(carbons))+' '+esc(t('peaks'))+' / '+str(len(record['proton_rows']))+' '+esc(t('links'))+'</p><img class="peak-plot" src="'+image_data(''.join(lines))+'" alt="δC / ppm"><p class="notes">'+esc(t('plot_note'))+'</p><table class="peak-table"><thead><tr>'+''.join('<th>'+esc(v)+'</th>' for v in (t('peak'),'δC / ppm',t('type'),t('hydrogen')))+'</tr></thead><tbody>'+''.join(rows)+'</tbody></table>'+('<p class="notes">'+esc(t('table_note'))+'</p>' if limit<len(carbons) else '')+'</section>'
