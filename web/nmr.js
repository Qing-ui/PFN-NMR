/* UI_LOCALE_V1 */
'use strict';
const nmrView={key:'',peak:0,page:0,search:'',undo:null,fullPrecision:false};
const nmrEditor={epoch:0,busy:false,index:null,key:'',initialTable:'',initialRecord:null,signature:'',version:0};
const nmrTypes={get '-1'(){return tx("未知");},0:'C',1:'CH',2:'CH₂',3:'CH₃'};
const nmrClone=value=>JSON.parse(JSON.stringify(value));
const nmrLinkCache=new WeakMap();
function resetNmrInputState(){nmrView.key='';nmrView.undo=null;}
function nmrAssociated(record,row){
 let entry=nmrLinkCache.get(record);
 if(!entry||entry.rows!==record.proton_rows){
  const links=new Map();for(const [shift,parent] of record.proton_rows){if(!links.has(parent))links.set(parent,[]);links.get(parent).push(shift);}
  entry={rows:record.proton_rows,links};nmrLinkCache.set(record,entry);
 }
 return entry.links.get(row[0])||[];
}
function nmrHydrogenCells(values){
 const tokens=[];
 for(let i=0;i<values.length;){
  let end=i+1;while(end<values.length&&values[end]===values[i])end++;
  let count=end-i;while(count){const n=Math.min(count,4);tokens.push(String(values[i])+(n>1?'×'+n:''));count-=n;}
  i=end;
 }
 return tokens.join(';')||'—';
}
function nmrTableText(record){return record.carbon_rows.map(row=>[String(row[1]),nmrTypes[row[2]],nmrHydrogenCells(nmrAssociated(record,row))].join('\t')).join('\n');}
function nmrValue(value){return nmrView.fullPrecision?String(value):Number(value).toFixed(3);}
function nmrDisplayHydrogens(values){
 const counts=new Map();for(const value of values)counts.set(value,(counts.get(value)||0)+1);
 return [...counts].map(([value,count])=>nmrValue(value)+(count>1?' × '+count:'')).join('；')||'—';
}
function nmrKeepScroll(){
 const positions=['.main-work','.nmr-peak-scroll','.nmr-sample-list'].map(s=>[s,$(s)?.scrollTop||0]);render();
 for(const [s,top] of positions)if($(s))$(s).scrollTop=top;
}
function nmrInputSignature(){return JSON.stringify([state.case,state.records]);}
function nmrCanUndo(){return !!nmrView.undo&&nmrView.undo.after===nmrInputSignature();}
function nmrCommit(records,sample,description){
 const before={records:nmrClone(state.records),sample:state.sample};
 state.records=records;state.sample=sample;state.mode='query';state.querySource=tx('用户编辑峰表');
 invalidate();nmrView.key='';nmrView.undo={...before,description,after:nmrInputSignature()};render();
}
function nmrSpectrum(record){
 const width=850,left=42,right=22,base=140,x=v=>left+(230-v)/230*(width-left-right);
 return ui`<svg class="nmr-spectrum" viewBox="0 0 ${width} 185" role="group" aria-label="¹³C观测峰图，δC由230至0 ppm，点击可定位谱表行"><line x1="${left}" y1="${base}" x2="${width-right}" y2="${base}" stroke="#afb8c4"/>${[0,50,100,150,200,230].map(v=>`<line x1="${x(v)}" y1="${base}" x2="${x(v)}" y2="${base+5}" stroke="#9da8b8"/><text x="${x(v)}" y="${base+23}" text-anchor="middle" fill="#647080" font-size="12">${v}</text>`).join('')}${record.carbon_rows.map((row,index)=>{
  if(row[1]<0||row[1]>=230)return '';
  const focused=index===nmrView.peak;
  return ui`<g data-action="nmr-peak" data-value="${index}" tabindex="0" role="button" aria-label="查看第${index+1}行 ${row[1]} ppm" aria-pressed="${focused}"><title>第${index+1}行 · ${row[1]} ppm · ${nmrTypes[row[2]]}</title><rect x="${x(row[1])-6}" y="24" width="12" height="${base-24}" fill="transparent"/><line x1="${x(row[1])}" x2="${x(row[1])}" y1="${focused?27:43}" y2="${base}" stroke="${focused?'#9a6519':'#3e536e'}" stroke-width="${focused?3:1.5}"/>${focused?`<circle cx="${x(row[1])}" cy="23" r="4" fill="#ce9b47"/>`:''}</g>`;
 }).join('')}<text x="${width-15}" y="181" text-anchor="end" fill="#647080" font-size="12">δC / ppm</text></svg>`;
}
function nmrInputWarning(warning){return state.feature_recipe&&warning.code==='outside_fixed_grid'?tx('存在常用范围外位移，原值保留在峰表。特征按当前分箱规则处理，不按峰图范围裁剪。'):uiMessage(warning.message);}
function nmrWarnings(records){
 const missing=state.variant==='c_shift_only'?[]:records.filter(r=>!r.proton_rows.length),outside=records.filter(r=>r.carbon_rows.some(c=>c[1]<0||c[1]>=230)||r.proton_rows.some(h=>h[0]<0||h[0]>=14));
 if(!missing.length&&!outside.length)return '';
 const affected=[...new Set([...missing,...outside])];
 return `<div class="nmr-observation-note" role="status">${missing.length?ui`<p>${missing.length} 个样本未录入关联氢。系统不会按碳类型补全氢计数；请核对所选特征需要的观测。</p>`:''}${outside.length?(state.feature_recipe?ui`<p>${outside.length} 个样本：${nmrInputWarning({code:'outside_fixed_grid'})}</p>`:ui`<p>${outside.length} 个样本存在固定网格外位移（δC 0–230、δH 0–14 ppm，右端不含）。网格外观测不进入分箱计数，仍计入统计特征；请核对单位与原始峰表。</p>`):''}<div>${affected.slice(0,5).map(r=>ui`<button class="text-button" data-action="input-sample" data-value="${records.indexOf(r)}">查看 ${escapeHtml(r.sample_id)}</button>`).join('')}${affected.length>5?ui`<span>另有 ${affected.length-5} 个样本，见样本列表</span>`:''}</div></div>`;
}
function renderMolecularInput(matrix=''){
 const current=state.records[state.sample],key=current?JSON.stringify([state.case,current]):'';
 if(nmrView.key!==key){nmrView.key=key;nmrView.peak=0;nmrView.page=0;nmrView.search='';}
 const normalize=v=>String(v).toLowerCase().replace(/[₀₁₂₃]/g,c=>'0123'['₀₁₂₃'.indexOf(c)]);
 const rows=current?current.carbon_rows.map((row,index)=>({row,index})).filter(({row})=>normalize([row[1],Number(row[1]).toFixed(3),nmrTypes[row[2]],...nmrAssociated(current,row)].join(' ')).includes(normalize(nmrView.search.trim()))):[];
 const pages=Math.max(1,Math.ceil(rows.length/50));nmrView.page=Math.min(nmrView.page,pages-1);
 const visible=rows.slice(nmrView.page*50,(nmrView.page+1)*50);
 const example=!dataset().fragment_preparation?.context_per_sign||dataset().fragment_preparation.independent_holdout;
 const evaluation=countRole('evaluation')&&!state.selectionInfo?.prediction_only;
 const loadExample=example?ui`<button class="text-button" data-action="load-example">加载留出示例</button>`:'';

 const extra=ui`<details class="nmr-extra-input"><summary>更多输入方式</summary><div>
  ${evaluation?ui`<button data-action="input-mode" data-value="evaluation">独立评估</button>`:''}
  <button data-action="upload">导入 JSON</button><button data-action="edit-json">高级 JSON</button>${matrix}
  ${state.records.length?ui`<button data-action="clear-input">清空输入</button>`: ''}
 </div></details>`;
 return ui`${current?ui`<div class="input-tools nmr-tools"><button data-action="batch-open">导入谱表</button><button data-action="nmr-table-new">录入 / 粘贴峰表</button>${batchUndoControl()}${nmrCanUndo()?ui`<button class="quiet" data-action="nmr-undo">撤销${escapeHtml(nmrView.undo.description)}</button>`:''}${loadExample}${extra}</div>`:''}
 ${nmrWarnings(state.records)}
 ${current?ui`<section class="nmr-workspace"><aside class="nmr-samples"><header><h3>输入样本</h3><span>${state.records.length}</span></header><div class="nmr-sample-list">${state.records.map((r,i)=>ui`<button class="nmr-sample ${i===state.sample?'current':''}" data-action="input-sample" data-value="${i}"><b>${escapeHtml(r.sample_id)}</b><span>${r.carbon_rows.length} 个碳峰 · ${r.proton_rows.length} 条关联氢</span></button>`).join('')}</div><button class="text-button" data-action="nmr-table-new">＋ 添加样本</button></aside><div class="nmr-observations"><header class="nmr-sample-heading"><div><h3>${escapeHtml(current.sample_id)}</h3></div><div><button class="quiet" data-action="nmr-table-edit">编辑峰表</button><button class="quiet" data-action="nmr-export">导出峰表</button><button class="quiet" data-action="nmr-remove">移除样本</button></div></header>
 ${nmrSpectrum(current)}<div class="nmr-focus"><strong>第 ${nmrView.peak+1} 行 · δC ${nmrValue(current.carbon_rows[nmrView.peak][1])} ppm</strong><span>${nmrTypes[current.carbon_rows[nmrView.peak][2]]} · 关联 δH ${escapeHtml(nmrDisplayHydrogens(nmrAssociated(current,current.carbon_rows[nmrView.peak])))}</span></div>
 <div class="nmr-table-toolbar"><input id="nmr-peak-search" type="search" placeholder="查找位移或碳类型" aria-label="查找观测峰" value="${escapeHtml(nmrView.search)}"><span>${rows.length} / ${current.carbon_rows.length} 行</span><button class="text-button" data-action="nmr-precision">${nmrView.fullPrecision?tx('显示三位小数'):tx('显示完整数值')}</button></div>
 <div class="nmr-peak-scroll"><table class="nmr-peak-table"><thead><tr><th>谱表行</th><th>δC / ppm</th><th>碳类型</th><th>关联 δH / ppm</th></tr></thead><tbody>${visible.map(({row,index})=>ui`<tr id="nmr-peak-row-${index}" class="${index===nmrView.peak?'current':''}"><td><button class="nmr-row-button" data-action="nmr-peak" data-value="${index}" aria-label="查看第${index+1}行">${index+1}</button></td><td><button class="nmr-shift-button" data-action="nmr-peak" data-value="${index}" title="原始值 ${row[1]} ppm">${nmrValue(row[1])}</button></td><td>${nmrTypes[row[2]]}</td><td title="原始值 ${escapeHtml(nmrAssociated(current,row).map(String).join(';'))}">${escapeHtml(nmrDisplayHydrogens(nmrAssociated(current,row)))}</td></tr>`).join('')||tx('<tr><td colspan="4" class="muted">没有匹配的观测。搜索不会修改峰表。</td></tr>')}</tbody></table></div>
 ${pages>1?ui`<div class="nmr-pagination"><button data-action="nmr-page" data-value="${nmrView.page-1}" ${nmrView.page?'':'disabled'}>上一页</button><span>${nmrView.page+1} / ${pages}</span><button data-action="nmr-page" data-value="${nmrView.page+1}" ${nmrView.page+1<pages?'':'disabled'}>下一页</button></div>`:''}<p class="nmr-table-caption">${nmrView.fullPrecision?tx('当前显示原始数值。'):tx('位移显示三位小数，录入、编辑与导出保留原值。')}谱表行号用于浏览，内部关联由系统管理。</p></div></section>`:
 ui`<section class="nmr-empty" id="dropzone"><div><h3>添加一份 NMR 峰表</h3><p>导入Excel、CSV或TSV，多样品可放在同一张谱表中。</p><button class="primary" data-action="batch-open">选择谱表文件 →</button><button class="text-button" data-action="nmr-table-new">录入 / 粘贴峰表</button></div><div><b>δC / ppm</b><p>可只粘贴一列碳位移。碳类型和关联氢可留空。</p></div></section>`}
 ${current?'':ui`<div class="input-tools nmr-tools-secondary">${loadExample}${extra}${batchUndoControl()}</div>`}
 <div class="nmr-input-summary" ${current?'':'hidden'}><strong>${state.records.length} 个样本 · ${state.records.reduce((sum,r)=>sum+r.carbon_rows.length,0)} 个碳峰</strong></div>
 <div class="bottom-bar"><p>输入自动保存为草稿；提交后另存运行记录。<br><span id="draft-save-status"></span></p></div>`;
}
function nmrReadDrafts(){try{return JSON.parse(sessionStorage.getItem('pfn-nmr-table-drafts-v016')||'{}')}catch{return {}}}
function nmrSaveEditorDraft(){
 if(!$('#nmr-table-dialog').open||!nmrEditor.key)return;
 try{const drafts=nmrReadDrafts();delete drafts[nmrEditor.key];drafts[nmrEditor.key]={base:nmrEditor.initialRecord,name:$('#nmr-sample-name').value,table:$('#nmr-table-text').value};const entries=Object.entries(drafts).slice(-10);sessionStorage.setItem('pfn-nmr-table-drafts-v016',JSON.stringify(Object.fromEntries(entries)));}catch{if(!nmrEditor.storageWarned){setUiText($('#nmr-editor-note'),tx('草稿超过浏览器会话容量，请在关闭前保存峰表或原始文件。'));nmrEditor.storageWarned=true;}}
}
function nmrDiscardEditorDraft(){try{const drafts=nmrReadDrafts();delete drafts[nmrEditor.key];sessionStorage.setItem('pfn-nmr-table-drafts-v016',JSON.stringify(drafts));}catch{}}
function nmrSetBusy(busy){nmrEditor.busy=busy;for(const id of ['apply-nmr-table','nmr-sample-name','nmr-table-text','nmr-load-file'])$('#'+id).disabled=busy;}
function openNmrEditor(edit=false){
 const record=edit?state.records[state.sample]:null;
 nmrEditor.epoch++;nmrEditor.index=record?state.sample:null;nmrEditor.initialRecord=record?nmrClone(record):null;
 nmrEditor.initialTable=record?nmrTableText(record):'';nmrEditor.signature=JSON.stringify(requestBody());nmrEditor.version=state.draftVersion||0;
 nmrEditor.key=JSON.stringify([state.case,record?.sample_id||null]);nmrEditor.storageWarned=false;
 const saved=nmrReadDrafts()[nmrEditor.key],canRestore=saved&&JSON.stringify(saved.base)===JSON.stringify(nmrEditor.initialRecord)&&typeof saved.name==='string'&&typeof saved.table==='string';
 setUiText($('#nmr-table-title'),record?tx('编辑样本峰表'):tx('录入 / 粘贴 NMR 峰表'));
 let suffix=state.records.length+1;while(state.records.some(r=>r.sample_id===tx('样本-')+suffix))suffix++;
 $('#nmr-sample-name').value=canRestore?saved.name:record?.sample_id||tx('样本-')+suffix;
 $('#nmr-table-text').value=canRestore?saved.table:nmrEditor.initialTable;
 setUiText($('#nmr-editor-note'),canRestore?tx('已恢复未保存的峰表草稿。'):tx('可只粘贴一列碳位移，每行一个共振。'));
 setUiText($('#nmr-table-error'),'');nmrSetBusy(false);$('#nmr-table-dialog').showModal();
 const input=$('#nmr-table-text'),line=record&&!canRestore?nmrView.peak:0;
 const offset=input.value.split('\n').slice(0,line).reduce((n,row)=>n+row.length+1,0);
 input.focus();input.setSelectionRange(offset,offset);input.scrollLeft=0;input.scrollTop=Math.max(0,(line-2)*parseFloat(getComputedStyle(input).lineHeight));
}
window.handleNmrAction=async function(action,value){
 if(!action.startsWith('nmr-')&&action!=='clear-input')return false;
 if(isAtomic())return false;
 if(state.step!==2||state.mode!=='query'||state.submitBusy)return action.startsWith('nmr-');
 if(action==='nmr-table-new')openNmrEditor();
 if(action==='nmr-table-edit')openNmrEditor(true);
 if(action==='nmr-remove'){
  const records=nmrClone(state.records);records.splice(state.sample,1);nmrCommit(records,Math.max(0,Math.min(state.sample,records.length-1)),tx('移除样本'));
 }
 if(action==='clear-input')nmrCommit([],0,tx('清空输入'));
 if(action==='nmr-undo'&&nmrCanUndo()){
  const undo=nmrView.undo;state.records=undo.records;state.sample=undo.sample;state.querySource=tx('已恢复的输入');nmrView.undo=null;nmrView.key='';invalidate();render();
 }
 if(action==='nmr-peak'){
  const index=Number(value),record=state.records[state.sample];if(!record||!Number.isInteger(index)||index<0||index>=record.carbon_rows.length)return true;
  nmrView.peak=index;nmrView.search='';nmrView.page=Math.floor(index/50);nmrKeepScroll();$('#nmr-peak-row-'+index)?.scrollIntoView({block:'nearest'});
 }
 if(action==='nmr-precision'){nmrView.fullPrecision=!nmrView.fullPrecision;nmrKeepScroll();}
 if(action==='nmr-page'){nmrView.page=Math.max(0,Number(value));nmrKeepScroll();$('.nmr-peak-scroll').scrollTop=0;}
 if(action==='nmr-export'){
  const current=state.records[state.sample],url=URL.createObjectURL(new Blob([tx('δC\t碳类型\t关联δH\n')+nmrTableText(current)],{type:'text/tab-separated-values;charset=utf-8'}));
  const link=document.createElement('a');link.href=url;link.download=current.sample_id.replace(/[\\/:*?"<>|]/g,'_').slice(0,100)+'-NMR.tsv';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
 }
 return true;
};
document.addEventListener('input',event=>{
 if(event.target.id==='nmr-peak-search'){nmrView.search=event.target.value;nmrView.page=0;nmrKeepScroll();}
 if(['nmr-sample-name','nmr-table-text'].includes(event.target.id))nmrSaveEditorDraft();
});
document.addEventListener('keydown',event=>{if(event.target.matches('g[data-action="nmr-peak"]')&&['Enter',' '].includes(event.key)){event.preventDefault();handleAction('nmr-peak',event.target.dataset.value).catch(e=>notify(e.message));}});
$('#nmr-table-dialog').addEventListener('close',()=>{if($('#nmr-table-dialog').open)return;nmrEditor.epoch++;nmrSetBusy(false);});
$('#nmr-load-file').addEventListener('click',()=>$('#nmr-table-file').click());
$('#nmr-table-file').addEventListener('change',async event=>{
 try{
  const file=event.target.files[0];if(!file)return;if(file.size>8*1024*1024)throw new Error('峰表文件上限8 MB，请拆分。');
  const epoch=nmrEditor.epoch,signature=JSON.stringify([$('#nmr-sample-name').value,$('#nmr-table-text').value]),text=await file.text();
  if(!$('#nmr-table-dialog').open||epoch!==nmrEditor.epoch)return;
  if(signature!==JSON.stringify([$('#nmr-sample-name').value,$('#nmr-table-text').value]))throw new Error('读取文件期间峰表已有编辑，当前内容已保留。请重新选择文件。');
  $('#nmr-table-text').value=text.replace(/^\uFEFF/,'');setUiText($('#nmr-editor-note'),tx('已载入 ')+file.name+tx('；检查并保存后才进入当前输入。'));setUiText($('#nmr-table-error'),'');nmrSaveEditorDraft();
 }catch(error){setUiText($('#nmr-table-error'),error.message);}finally{event.target.value='';}
});
$('#apply-nmr-table').addEventListener('click',async()=>{
 if(nmrEditor.busy)return;
 const epoch=nmrEditor.epoch,rawName=$('#nmr-sample-name').value,table=$('#nmr-table-text').value;
 const name=rawName===nmrEditor.initialRecord?.sample_id?rawName:rawName.trim();
 nmrSetBusy(true);setUiText($('#nmr-table-error'),'');
 try{
  const unchanged=nmrEditor.initialRecord&&table===nmrEditor.initialTable;
  const report=unchanged?await api('/api/nmr-input',{records:[{...nmrEditor.initialRecord,sample_id:name}]}):await api('/api/nmr-table',{sample_id:name,table});
  if(epoch!==nmrEditor.epoch||!$('#nmr-table-dialog').open)return;
  if(nmrEditor.signature!==JSON.stringify(requestBody())||nmrEditor.version!==(state.draftVersion||0)||isAtomic()||state.step!==2)throw new Error('当前输入或方案已变化，峰表草稿已保留，请重新打开编辑器。');
  const record=report.records[0];
  if(state.records.some((r,i)=>i!==nmrEditor.index&&r.sample_id===record.sample_id))throw new Error('样本名称已存在，请使用不同名称。');
  const records=nmrClone(state.records);let sample=nmrEditor.index;
  if(sample===null){if(records.length>=128)throw new Error('当前批次最多128个样本。');records.push(record);sample=records.length-1;}
  else records[sample]=record;
  nmrDiscardEditorDraft();
  const changed=JSON.stringify(records)!==JSON.stringify(state.records);
  if(changed)nmrCommit(records,sample,nmrEditor.index===null?tx('添加样本'):tx('编辑峰表'));
  $('#nmr-table-dialog').close();notify(changed?tx('峰表已保存。检查本次输入后即可分析。'):tx('峰表没有变化，保留原输入与检查状态。'));
 }catch(error){if(epoch===nmrEditor.epoch)setUiText($('#nmr-table-error'),error.message);}
 finally{if(epoch===nmrEditor.epoch)nmrSetBusy(false);}
});
