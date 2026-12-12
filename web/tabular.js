/* UI_LOCALE_V1 */
'use strict';
const nmrBatch={epoch:0,request:0,source:null,table:null,report:null,mapping:{},options:{sheet:'',header_row:1,encoding:'utf-8-sig',delimiter:'auto'},decimal:'dot',sampleName:'',mode:'append',sample:0,busy:false,error:'',origin:null,undo:null};
const batchFields=[['sample','样品名称'],['delta_c','碳位移 δC / ppm'],['carbon_type','碳类型'],['protons','关联 δH / ppm'],['peak','碳峰编号']];
function batchConfig(){const data=requestBody();delete data.records;return JSON.stringify(data);}
function batchOriginValid(){return nmrBatch.origin&&state.case===nmrBatch.origin.case&&state.records===nmrBatch.origin.records&&batchConfig()===nmrBatch.origin.config&&state.view==='workbench'&&state.step===2&&!state.submitBusy;}
function batchCurrent(epoch,request){return nmrBatch.epoch===epoch&&nmrBatch.request===request&&$('#tabular-dialog').open&&batchOriginValid();}
function batchFinished(epoch,request){if(nmrBatch.epoch===epoch&&nmrBatch.request===request&&$('#tabular-dialog').open){nmrBatch.busy=false;renderBatch();}}
function batchSourceText(){return nmrBatch.source?.source_name+(nmrBatch.options.sheet?' / '+nmrBatch.options.sheet:'');}
function batchRelease(id){if(id)api('/api/nmr-files/release',{preview_id:id}).catch(()=>{});}
function batchInvalidate(){nmrBatch.report=null;nmrBatch.error='';nmrBatch.request++;}
function batchMerged(){
 const incoming=nmrBatch.report?.records||[];
 if(nmrBatch.mode==='replace')return incoming;
 if(nmrBatch.mode==='update'){const byName=new Map(incoming.map(r=>[r.sample_id,r]));return [...state.records.map(r=>byName.get(r.sample_id)||r),...incoming.filter(r=>!state.records.some(old=>old.sample_id===r.sample_id))];}
 return [...state.records,...incoming];
}
function batchMergeIssue(){
 if(!nmrBatch.report?.valid)return '';
 const incoming=nmrBatch.report.records;
 if(nmrBatch.mode==='append'){
  const duplicates=incoming.filter(r=>state.records.some(old=>old.sample_id===r.sample_id));
  if(duplicates.length)return ui`有 ${duplicates.length} 个同名样品。请选择替换同名样品、替换全部，或修改源表中的名称。`;
 }
 if(batchMerged().length>128)return tx('合并后超过128个样品，请拆分批次。');
 return '';
}
function batchMappings(){
 const headers=nmrBatch.table?.headers||[];
 return batchFields.map(([field,label])=>ui`<label>${tx(label)}${field==='delta_c'?tx('<span class="required-mark">必选</span>'):''}<select data-batch-map="${field}" ${nmrBatch.busy?'disabled':''}><option value="">${field==='sample'?tx('使用一个样品名称'):field==='delta_c'?tx('请选择位移列'):field==='carbon_type'?tx('未提供 · 保留未知'):field==='protons'?tx('未提供关联氢'):tx('每行一个碳峰')}</option>${headers.map(h=>`<option value="${h.index}" ${nmrBatch.mapping[field]===h.index?'selected':''}>${escapeHtml(h.name||tx('未命名列'))} · ${h.index+1}</option>`).join('')}</select></label>`).join('');
}
function batchSourcePreview(){
 const t=nmrBatch.table;if(!t)return tx('<div class="batch-empty"><h3>选择一份谱表文件</h3><p>一个文件可以包含多个样品。Excel先选工作表，再确认每列的用途。</p></div>');
 return ui`<section class="batch-source-table"><h3>源表预览 · ${t.row_count} 行数据</h3><div class="table-scroll"><table><thead><tr><th>表格行</th>${t.headers.map(h=>`<th>${escapeHtml(h.name||tx('未命名列'))}<small>${h.index+1}</small></th>`).join('')}</tr></thead><tbody>${t.preview_rows.map(row=>`<tr><td>${row.row}</td>${row.values.map(v=>`<td>${escapeHtml(v)}</td>`).join('')}</tr>`).join('')}</tbody></table></div><p class="input-hint">显示前12行。列对应关系仅作建议，检查前请确认单位为ppm。</p></section>`;
}
function batchParsedPreview(){
 const r=nmrBatch.report;if(!r)return batchSourcePreview();
 if(!r.valid)return ui`<section><h3>有 ${r.error_count} 处需要修改，当前输入尚未改变</h3><div class="table-scroll batch-errors"><table><thead><tr><th>行</th><th>列</th><th>样品</th><th>需要修改</th></tr></thead><tbody>${r.errors.map(e=>`<tr><td>${e.row}</td><td>${e.column??'—'}</td><td>${escapeHtml(e.sample_id||'—')}</td><td>${escapeHtml(uiMessage(e.message))}</td></tr>`).join('')}</tbody></table></div><p>修改源表或列对应关系后重新检查。错误超过100处时仅列出前100处。</p></section>`;
 nmrBatch.sample=Math.min(nmrBatch.sample,r.records.length-1);const record=r.records[nmrBatch.sample],stats=r.samples[nmrBatch.sample];
 return ui`<section class="batch-checked"><h3>已检查 ${r.records.length} 个样品 · ${r.data_rows} 行源数据</h3><label class="batch-sample-select">核查样品<select id="batch-sample">${r.records.map((s,i)=>`<option value="${i}" ${i===nmrBatch.sample?'selected':''}>${escapeHtml(s.sample_id)}</option>`).join('')}</select></label><p>${stats.carbon_peaks} 个碳峰 · ${stats.proton_observations} 条关联氢 · ${stats.unknown_carbon_types} 个未知碳类型</p><div class="table-scroll"><table><thead><tr><th>碳峰</th><th>δC / ppm</th><th>碳类型</th><th>关联 δH / ppm</th></tr></thead><tbody>${record.carbon_rows.slice(0,12).map((row,i)=>`<tr><td>${i+1}</td><td>${escapeHtml(String(row[1]))}</td><td>${escapeHtml(nmrTypes[row[2]])}</td><td>${escapeHtml(nmrHydrogenCells(nmrAssociated(record,row))||'—')}</td></tr>`).join('')}</tbody></table></div><p class="input-hint">保留原数值及重复观测；这里显示前12个碳峰。导入后可在完整峰表中核查。</p>${isAtomic()?tx('<p class="input-hint">导入后还需选择符合当前类型的目标碳峰，系统不会自动选峰或补氢。</p>'):''}${r.warnings.length?ui`<div class="batch-warnings">${r.warnings.slice(0,5).map(w=>`<p><b>${escapeHtml(w.sample_id)}</b> · ${escapeHtml(nmrInputWarning(w))}</p>`).join('')}</div>`:''}<button class="text-button" data-action="batch-source-preview">返回源表预览</button></section>`;
}
function batchDialogBody(){
 const b=nmrBatch,s=b.source,issue=batchMergeIssue();
 return ui`<div class="batch-intro"><p>将碳位移、碳类型和明确关联的氢导入当前样品输入。支持Excel工作表、CSV和TSV。</p><div><button data-action="batch-choose" ${b.busy?'disabled':''}>${s?tx('换一个文件'):tx('选择谱表文件')}</button><button class="text-button" data-action="batch-template">下载CSV模板</button></div>${s?`<strong>${escapeHtml(s.source_name)}</strong>`:tx('<small>文件上限4 MB；单批最多128个样品，每样品最多1000个碳峰。</small>')}</div>${s?ui`<div class="batch-layout"><section class="batch-settings"><h3>读取与列对应</h3>${s.format==='xlsx'?ui`<label>工作表<select id="batch-sheet" ${b.busy?'disabled':''}>${s.sheets.map(sheet=>`<option value="${escapeHtml(sheet.name)}" ${sheet.name===b.options.sheet?'selected':''}>${escapeHtml(sheet.name)}</option>`).join('')}</select></label>`:''}<label>表头行<select id="batch-header" ${b.busy?'disabled':''}>${Array.from({length:21},(_,i)=>`<option value="${i}" ${b.options.header_row===i?'selected':''}>${i?i:tx('没有表头')}</option>`).join('')}</select></label>${s.format!=='xlsx'?ui`<details><summary>文本编码与分隔符</summary><label>编码<select id="batch-encoding" ${b.busy?'disabled':''}>${['utf-8-sig','gb18030','utf-16','utf-16-le','utf-16-be'].map(v=>`<option value="${v}" ${b.options.encoding===v?'selected':''}>${v}</option>`).join('')}</select></label><label>分隔符<select id="batch-delimiter" ${b.busy?'disabled':''}>${[['auto',tx('自动识别')],[',',tx('逗号')],['\t',tx('制表符')],[';',tx('分号')]].map(([v,label])=>`<option value="${escapeHtml(v)}" ${b.options.delimiter===v?'selected':''}>${label}</option>`).join('')}</select></label></details>`:''}<div class="batch-mappings">${batchMappings()}</div>${b.mapping.sample==null?ui`<label>样品名称<input id="batch-name" maxlength="200" value="${escapeHtml(b.sampleName)}" ${b.busy?'disabled':''}></label>`:''}<details><summary>数值与峰编号规则</summary><label>文本小数符号<select id="batch-decimal" ${b.busy?'disabled':''}><option value="dot" ${b.decimal==='dot'?'selected':''}>小数点 · 18.5</option><option value="comma" ${b.decimal==='comma'?'selected':''}>小数逗号 · 18,5</option></select></label><p>未选碳峰编号时，每行保留为独立碳峰。选定编号时，只合并同一样品中编号相同且位移、类型一致的行。</p><p>关联氢按明确观测保留；一个HSQC交叉峰不扩展为多个氢。</p></details><button data-action="batch-check" ${b.busy||b.mapping.delta_c==null||!b.table?'disabled':''}>${b.busy?tx('正在读取与检查…'):tx('检查与预览')}</button></section><section class="batch-data">${b.busy?tx('<p class="batch-loading" role="status">正在读取当前文件或设置…</p>'):''}${batchParsedPreview()}</section></div>`:''}${b.error?`<div class="error-box" role="alert">${escapeHtml(uiMessage(b.error))}</div>`:''}${!batchOriginValid()?tx('<div class="error-box">当前输入或任务已变化，请关闭后重新打开导入窗口。</div>'):''}<footer class="batch-footer"><div>${state.records.length?ui`<label>加入方式<select id="batch-mode" ${b.busy?'disabled':''}><option value="append" ${b.mode==='append'?'selected':''}>追加样品 · 同名时阻止导入</option><option value="update" ${b.mode==='update'?'selected':''}>替换同名样品，保留其他样品</option><option value="replace" ${b.mode==='replace'?'selected':''}>替换当前全部输入</option></select></label><small>当前有 ${state.records.length} 个样品</small>`:tx('<small>解析后的峰表保存到当前输入，可继续检查与运行。</small>')}${issue?`<p class="batch-merge-error" role="alert">${escapeHtml(issue)}</p>`:''}</div><button class="primary" data-action="batch-apply" ${b.busy||!b.report?.valid||!!issue||!batchOriginValid()?'disabled':''}>${b.report?.valid?ui`导入 ${b.report.records.length} 个样品`:tx('先检查谱表')}</button></footer>`;
}
function renderBatch(){setUiHtml($('#tabular-content'),batchDialogBody);}
async function openNmrBatch(file=null){
 if(state.step!==2||state.view!=='workbench'||state.submitBusy)return;
 batchRelease(nmrBatch.source?.preview_id);nmrBatch.epoch++;nmrBatch.request++;
 Object.assign(nmrBatch,{source:null,table:null,report:null,error:'',busy:false,sample:0,options:{sheet:'',header_row:1,encoding:'utf-8-sig',delimiter:'auto'},mapping:{},decimal:'dot',sampleName:'',mode:'append',origin:{case:state.case,records:state.records,config:batchConfig()}});
 renderBatch();if(!$('#tabular-dialog').open)$('#tabular-dialog').showModal();if(file)await loadBatchFile(file);
}
async function loadBatchFile(file){
 if(!file)return;if(file.size>4*1024*1024)throw Error(tx('批量谱表文件最多4 MB'));
 const extension=file.name.split('.').pop().toLowerCase(),kind=extension==='txt'?'csv':extension;
 if(!['csv','tsv','xlsx'].includes(kind))throw Error(tx('请选择XLSX、CSV或TSV文件；旧版XLS请另存为XLSX。'));
 const epoch=nmrBatch.epoch,request=++nmrBatch.request;batchRelease(nmrBatch.source?.preview_id);nmrBatch.source=null;nmrBatch.table=null;nmrBatch.mapping={};nmrBatch.busy=true;nmrBatch.error='';nmrBatch.report=null;renderBatch();
 try{const bytes=new Uint8Array(await file.arrayBuffer());let binary='';for(let i=0;i<bytes.length;i+=32768)binary+=String.fromCharCode(...bytes.subarray(i,i+32768));
  if(!batchCurrent(epoch,request))return;
  const source=await api('/api/nmr-files/preview',{source_name:file.name,format:kind,content_base64:btoa(binary)});
  if(!batchCurrent(epoch,request)){batchRelease(source.preview_id);return;}
  batchRelease(nmrBatch.source?.preview_id);nmrBatch.source=source;nmrBatch.options.sheet=source.sheets[0]?.name||'';nmrBatch.sampleName=file.name.replace(/\.[^.]+$/,'');nmrBatch.busy=false;
  await peekBatch();
 }catch(error){if(nmrBatch.epoch===epoch&&nmrBatch.request===request)nmrBatch.error=error.message;}finally{batchFinished(epoch,request);}
}
async function peekBatch(){
 const epoch=nmrBatch.epoch,request=++nmrBatch.request;nmrBatch.busy=true;nmrBatch.error='';nmrBatch.report=null;nmrBatch.table=null;renderBatch();
 try{const table=await api('/api/nmr-files/peek',{preview_id:nmrBatch.source.preview_id,options:nmrBatch.options});if(!batchCurrent(epoch,request))return;nmrBatch.table=table;nmrBatch.mapping=table.suggested_mapping;nmrBatch.busy=false;renderBatch();}
 catch(error){if(nmrBatch.epoch===epoch&&nmrBatch.request===request){nmrBatch.error=error.message;nmrBatch.table=null;}}finally{batchFinished(epoch,request);}
}
async function checkBatch(){
 if(nmrBatch.busy)return;const epoch=nmrBatch.epoch,request=++nmrBatch.request;nmrBatch.busy=true;nmrBatch.error='';renderBatch();
 try{const report=await api('/api/nmr-files/parse',{preview_id:nmrBatch.source.preview_id,options:nmrBatch.options,mapping:nmrBatch.mapping,sample_name:nmrBatch.sampleName,decimal:nmrBatch.decimal,atomic:isAtomic()});if(!batchCurrent(epoch,request))return;nmrBatch.report=report;nmrBatch.busy=false;nmrBatch.sample=0;renderBatch();}
 catch(error){if(nmrBatch.epoch===epoch&&nmrBatch.request===request)nmrBatch.error=error.message;}finally{batchFinished(epoch,request);}
}
async function applyBatch(){
 if(nmrBatch.busy||!nmrBatch.report?.valid||batchMergeIssue()||!batchOriginValid())return;
 const epoch=nmrBatch.epoch,request=++nmrBatch.request,before={case:state.case,records:state.records,sample:state.sample,querySource:state.querySource};
 nmrBatch.busy=true;nmrBatch.error='';renderBatch();
 try{await applyRecords(batchMerged(),batchSourceText(),{
  isCurrent:()=>batchCurrent(epoch,request),
  onApplied:()=>{nmrBatch.undo={...before,after:state.records};}
 });
  if(nmrBatch.epoch!==epoch||!$('#tabular-dialog').open)return;
  $('#tabular-dialog').close();await checkImportedInput();notify(tx('谱表已导入。可核查样品和峰表后开始分析。'));
 }catch(error){if(nmrBatch.epoch===epoch&&$('#tabular-dialog').open){nmrBatch.error=error.message;nmrBatch.busy=false;renderBatch();}}
}
function batchUndoControl(){return nmrBatch.undo&&nmrBatch.undo.after===state.records&&nmrBatch.undo.case===state.case?tx('<button class="text-button" data-action="batch-undo">撤销本次导入</button>'):'';}
window.handleBatchAction=async function(action){
 if(!action.startsWith('batch-'))return false;
 if(action==='batch-open')await openNmrBatch();
 if(action==='batch-choose')$('#tabular-file').click();
 if(action==='batch-check')await checkBatch();
 if(action==='batch-apply')await applyBatch();
 if(action==='batch-source-preview'){nmrBatch.report=null;renderBatch();}
 if(action==='batch-undo'){const undo=nmrBatch.undo;if(undo&&undo.after===state.records&&undo.case===state.case){state.records=undo.records;state.sample=undo.sample;state.querySource=undo.querySource;nmrBatch.undo=null;resetNmrInputState();invalidate();render();}}
 if(action==='batch-template'){const text='\ufeffsample_id,delta_c_ppm,carbon_type,proton_shifts\r\nsample-1,18.5,CH3,1.20×3\r\nsample-1,68.2,CH2,3.20;3.45\r\nsample-2,170,C,\r\n',url=URL.createObjectURL(new Blob([text],{type:'text/csv;charset=utf-8'})),a=document.createElement('a');a.href=url;a.download='PFN-NMR_peak_template.csv';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
 return true;
};
document.addEventListener('change',async event=>{
 const el=event.target;
 if(el.id==='tabular-file'){try{await loadBatchFile(el.files[0]);}catch(error){nmrBatch.error=error.message;renderBatch();}finally{el.value='';}return;}
 const options={'batch-sheet':'sheet','batch-header':'header_row','batch-encoding':'encoding','batch-delimiter':'delimiter'};
 if(options[el.id]){nmrBatch.options[options[el.id]]=el.id==='batch-header'?Number(el.value):el.value;batchInvalidate();await peekBatch();return;}
 if(el.dataset.batchMap){nmrBatch.mapping[el.dataset.batchMap]=el.value===''?null:Number(el.value);batchInvalidate();renderBatch();}
 if(el.id==='batch-decimal'){nmrBatch.decimal=el.value;batchInvalidate();renderBatch();}
 if(el.id==='batch-mode'){nmrBatch.mode=el.value;renderBatch();}
 if(el.id==='batch-sample'){nmrBatch.sample=Number(el.value);renderBatch();}
 if(el.id==='batch-name')renderBatch();
});
document.addEventListener('input',event=>{if(event.target.id==='batch-name'){nmrBatch.sampleName=event.target.value;batchInvalidate();const apply=$('[data-action="batch-apply"]');if(apply){apply.disabled=true;setUiText(apply,tx('先检查谱表'));}}});
document.addEventListener('pfn-locale-change',()=>{if($('#tabular-dialog').open)renderBatch();});
document.addEventListener('DOMContentLoaded',()=>{$('#tabular-dialog').addEventListener('close',()=>{nmrBatch.epoch++;nmrBatch.request++;nmrBatch.busy=false;batchRelease(nmrBatch.source?.preview_id);nmrBatch.source=null;});});
