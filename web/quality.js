/* UI_LOCALE_V1 */
'use strict';
const importFlow={session:0,serial:0,fileSerial:0,previewPending:0,commit:null,signature:''};
const qualityViews={import:{report:null,query:'',filter:'all',page:0},saved:{report:null,query:'',filter:'all',page:0}};
const qualityLabels={get eligible(){return tx("可保留");},get rejected(){return tx("排除");},get blocked(){return tx("需修正划分");}};
const qualityRole={context:'Context',get calibration(){return tx("校准");},get evaluation(){return tx("评估");}};
function rawImportSignature(){return JSON.stringify(['reference-json','import-name','import-kind','import-split','import-seed'].map(id=>$('#'+id).value));}
function updateReferenceCommitState(){
 const preview=lib.importPreview,report=preview?.report,busy=!!importFlow.commit;
 for(const id of ['reference-json','reference-file','import-name','import-kind','import-split','import-seed'])$('#'+id).disabled=busy;
 for(const action of ['paired-open','reference-file','reference-example','reference-preview']){
  const button=$(`[data-action="${action}"]`);if(!button)continue;
  button.disabled=busy||(action==='reference-preview'&&!!importFlow.previewPending)||(action==='reference-example'&&!state.boot.assets?.import_example_available);
  if(action==='reference-preview')setUiText(button,importFlow.previewPending?tx('检查结构与谱表…'):tx('检查并预览'));
 }
 if($('#accept-valid-only'))$('#accept-valid-only').disabled=busy;
 $('#commit-reference').disabled=busy||!report||report.fatal||!!report.invalid_rows&&!$('#accept-valid-only')?.checked;
 setUiText($('#commit-reference'),busy?tx('正在保存参考版本…'):report&&!report.fatal?ui`导入 ${report.valid_rows} 条合格记录 →`:tx('导入本地快照 →'));
 setUiText($('#import-commit-summary'),busy?tx('保存的是点击时已检查的版本。关闭窗口不会改写其他草稿。'):report?report.fatal?tx('请先修正阻止导入的问题。'):ui`将保留 ${report.valid_rows} 条，排除 ${report.invalid_rows} 条；已有参考版本不被覆盖。`:tx('先检查文件，再确认需要保留的记录。'));
}
function invalidateReferenceImport(){
 importFlow.serial++;importFlow.fileSerial++;importFlow.previewPending=0;importFlow.signature='';
 lib.importPreview=null;qualityViews.import.report=null;$('#import-report').innerHTML='';setUiText($('#import-error'),'');updateReferenceCommitState();
}
async function openReferenceImport(){
 importFlow.session++;invalidateReferenceImport();$('#import-dialog').showModal();
 if(!$('#reference-json').value)populateImport({name:'',source_kind:'',split_policy:'provided',records:[]});
 updateReferenceCommitState();
}
function qualityIssues(report){return [...(report.errors||[]).map(e=>({...e,level:tx('错误')})),...(report.group_conflicts||[]).map(e=>({...e,level:tx('划分冲突')})),...(report.warnings||[]).map(e=>({...e,level:tx('提示')}))];}
function qualityPanel(report,host){
 const decisions=report.row_decisions||[],counts={eligible:0,rejected:0,blocked:0};for(const row of decisions)counts[row.status]++;
 const blockers=report.blockers?.length?report.blockers.map(b=>b.message):report.fatal?[tx('存在跨角色结构组或合格记录不足，请修正后再导入。')]:[];
 return ui`${referenceFilesQuality(report,qualityViews[host].sourceArchive)}<div class="import-counts"><div><strong>${report.input_rows}</strong><span>输入记录</span></div><div><strong>${report.valid_rows}</strong><span>单条检查通过</span></div><div><strong>${report.invalid_rows}</strong><span>排除记录</span></div><div><strong>${report.structure_groups}</strong><span>结构组</span></div></div>
 <div class="quality-role-counts">${['context','calibration','evaluation'].map(role=>`<span>${qualityRole[role]} <strong>${report.counts[role]}</strong></span>`).join('')}</div>
 ${blockers.length?ui`<div class="quality-blockers" role="alert"><strong>当前版本不能导入</strong>${blockers.map(message=>`<p>${escapeHtml(uiMessage(message))}</p>`).join('')}</div>`:''}
 ${report.excluded_category_paths?.length?ui`<p class="quality-note">${report.excluded_category_paths.length} 条分类路径只对应排除记录，未进入可选类别目录。</p>`:''}
 ${decisions.length?ui`<section class="quality-audit"><header><h3>逐条检查结果</h3><p>序号对应records数组顺序，从1开始；不是文件文本行号。</p></header><div class="quality-toolbar"><div>${[['all',tx('全部'),decisions.length],['eligible',host==='saved'?tx('保留'):tx('可保留'),counts.eligible],['rejected',tx('排除'),counts.rejected],['blocked',tx('划分待修正'),counts.blocked]].map(([value,label,count])=>`<button data-action="quality-filter" data-value="${host}:${value}" class="${value==='all'?'active':''}">${label} ${count}</button>`).join('')}</div><input type="search" data-quality-search="${host}" aria-label="搜索检查结果" placeholder="搜索样本、序号、字段或问题"></div><div id="quality-results-${host}"></div></section>`:
 ui`<section class="quality-legacy"><p>此历史报告没有新版逐条判定，保留原始检查事实，不自动重校验。</p>${qualityIssues(report).length?ui`<div class="table-scroll"><table><thead><tr><th>记录序号</th><th>样本</th><th>原报告问题</th></tr></thead><tbody>${qualityIssues(report).map(e=>`<tr><td>${e.row}</td><td>${escapeHtml(e.sample_id)}</td><td>${escapeHtml(uiMessage(e.message))}</td></tr>`).join('')}</tbody></table></div>`:''}</section>`}
 <div class="quality-downloads"><button class="text-button" data-action="quality-json" data-value="${host}">下载完整质量报告 JSON ↓</button><button class="text-button" data-action="quality-csv" data-value="${host}" ${qualityIssues(report).length?'':'disabled'}>下载需修正记录 CSV ↓</button></div>`;
}
function renderQualityResults(host){
 const view=qualityViews[host],report=view.report;if(!report)return;
 const root=$('#quality-results-'+host);if(!root)return;
 const query=view.query.trim().toLowerCase(),filtered=(report.row_decisions||[]).filter(row=>(view.filter==='all'||row.status===view.filter)&&[row.row,row.sample_id,row.role,...row.issues.map(e=>e.field+' '+e.message),...row.warnings.map(e=>e.message)].join(' ').toLowerCase().includes(query));
 const pages=Math.max(1,Math.ceil(filtered.length/50));view.page=Math.min(view.page,pages-1);
 const rows=filtered.slice(view.page*50,(view.page+1)*50);
 setUiHtml(root,()=>(ui`<div class="quality-table-scroll"><table class="quality-table"><thead><tr><th>记录序号</th><th>样本</th><th>判定</th><th>角色</th><th>碳峰 / 关联氢</th><th>检查信息</th></tr></thead><tbody>${rows.map(row=>`<tr class="quality-${row.status}"><td>${row.row}</td><td class="quality-sample">${escapeHtml(row.sample_id||tx('未填写样本ID'))}</td><td><span class="quality-status">${row.status==='eligible'&&host==='saved'?tx('已保留'):qualityLabels[row.status]}</span></td><td>${qualityRole[row.role]||'—'}</td><td>${row.observations?`${row.observations.carbon_peaks} / ${row.observations.proton_observations}`:'—'}</td><td>${row.issues.map(e=>`<p><b>${escapeHtml(e.field)}</b> ${escapeHtml(uiMessage(e.message))}</p>`).join('')}${row.warnings.map(e=>`<p class="quality-warning">${escapeHtml(uiMessage(e.message))}</p>`).join('')}${!row.issues.length&&!row.warnings.length?tx('<span class="quality-pass">格式、观测与角色检查通过</span>'):''}</td></tr>`).join('')||tx('<tr><td colspan="6">当前条件下没有记录；筛选不会改变保留和排除结果。</td></tr>')}</tbody></table></div><div class="quality-pagination"><span>${filtered.length} 条结果 · 第 ${view.page+1} / ${pages} 页</span><div><button data-action="quality-page" data-value="${host}:${view.page-1}" ${view.page?'':'disabled'}>上一页</button><button data-action="quality-page" data-value="${host}:${view.page+1}" ${view.page+1<pages?'':'disabled'}>下一页</button></div></div>`));
 document.querySelectorAll(`[data-action="quality-filter"][data-value^="${host}:"]`).forEach(b=>b.classList.toggle('active',b.dataset.value===host+':'+view.filter));
}
function renderReferenceQuality(preview){
 const report=preview.report;qualityViews.import={report,sourceArchive:preview.source_archive,query:'',filter:'all',page:0};
 setUiHtml($('#import-report'),()=>(`${preview.preview.length?ui`<div class="quality-preview-heading"><h3>参考结构预览</h3><span>来自单条检查通过的记录</span></div><div class="import-molecules">${preview.preview.slice(0,3).map((row,i)=>ui`<div><img src="/api/import-preview-image?preview_id=${preview.preview_id}&index=${i}" alt="已解析的参考结构"><small>${escapeHtml(row.sample_id)}</small></div>`).join('')}</div>`:tx('<p class="quality-empty-structures">暂无通过单条检查的记录可预览，请先修正下方问题。</p>')}${renderPendingSources(preview)}${qualityPanel(report,'import')}
 ${!report.fatal&&report.invalid_rows?ui`<label class="check-option quality-partial-choice"><input id="accept-valid-only" type="checkbox">仅导入 ${report.valid_rows} 条合格记录；${report.invalid_rows} 条错误记录仅留在原始导入内容和报告中</label>`:''}
 ${!report.fatal&&!report.invalid_rows?tx('<div class="validation-box">✓ 格式、可观测NMR与结构组角色检查通过。尚未训练模型或拟合特征状态。</div>'):''}`));
 renderQualityResults('import');updateReferenceCommitState();
}
async function previewReferenceImport(){
 if(importFlow.commit)return;
 const session=importFlow.session,serial=++importFlow.serial,payload=importPayload(),signature=JSON.stringify(payload);
 importFlow.previewPending=serial;setUiText($('#import-error'),'');updateReferenceCommitState();
 try{
  const current=()=>$('#import-dialog').open&&session===importFlow.session&&serial===importFlow.serial&&signature===JSON.stringify(importPayload());
  const token=await captureImportSource(payload,current);if(!current())return;
  const checked=await api('/api/datasets/preview',{...payload,source_archive_token:token});
  if(!$('#import-dialog').open||session!==importFlow.session||serial!==importFlow.serial||signature!==JSON.stringify(importPayload()))return;
  lib.importPreview=checked;importFlow.signature=signature;renderReferenceQuality(checked);
 }catch(error){if(session===importFlow.session&&serial===importFlow.serial)setUiText($('#import-error'),error.message);}
 finally{if(importFlow.previewPending===serial){importFlow.previewPending=0;updateReferenceCommitState();}}
}
async function commitReferenceImport(){
 if(importFlow.commit)return;
 if(!lib.importPreview||importFlow.signature!==JSON.stringify(importPayload()))throw new Error('导入内容已变化，请重新检查当前文件。');
 const report=lib.importPreview.report,accept=$('#accept-valid-only')?.checked||false;
 if(report.fatal||report.invalid_rows&&!accept)throw new Error('请先修正阻止导入的问题，或明确选择仅导入合格记录。');
 const session=importFlow.session,signature=importFlow.signature,origin=state.view,operation={};importFlow.commit=operation;updateReferenceCommitState();
 try{
  const snapshot=await api('/api/datasets/commit',{preview_id:lib.importPreview.preview_id,accept_valid_only:accept});
  await refreshLibraryData();
  if(session===importFlow.session&&$('#import-dialog').open&&signature===JSON.stringify(importPayload())){
   lib.snapshot=snapshot.snapshot_id;lib.labelField=snapshot.report.label_fields[0]||'';saveLibraryDraft();$('#import-dialog').close();state.view=origin==='library'?'library':'datasets';render();
   notify(ui`已保存 ${snapshot.report.valid_rows} 条参考，排除 ${snapshot.excluded_invalid_rows??snapshot.report.invalid_rows} 条；可继续定义任务。`);
  }else notify(tx('已保存提交时的参考版本；当前工作区和草稿保留。'));
 }catch(error){if(session===importFlow.session&&$('#import-dialog').open)setUiText($('#import-error'),error.message);else notify(tx('参考保存未完成：')+error.message);}
 finally{if(importFlow.commit===operation){importFlow.commit=null;updateReferenceCommitState();}}
}
async function loadReferenceExample(){
 if(importFlow.commit)return;const session=importFlow.session,serial=++importFlow.fileSerial,before=rawImportSignature();
 const payload=await api('/api/import-example');
 if(session!==importFlow.session||serial!==importFlow.fileSerial||!$('#import-dialog').open)return;
 if(before!==rawImportSignature())throw new Error('读取期间导入内容已编辑，当前草稿已保留。');
 populateImport(payload);
}
async function loadReferenceFile(event){
 try{
  const file=event.target.files[0];if(!file)return;if(importFlow.commit)return;if(file.size>8*1024*1024)throw new Error('当前参考导入上限8 MB，请分批。');
  const session=importFlow.session,serial=++importFlow.fileSerial,before=rawImportSignature(),content=await file.text();
  if(session!==importFlow.session||serial!==importFlow.fileSerial||!$('#import-dialog').open)return;
  if(before!==rawImportSignature())throw new Error('读取文件期间已有编辑，当前内容保留，请重新选择文件。');
  populateImport(parseInputJson(content.replace(/^\uFEFF/,'')));rememberImportFile(file);
 }catch(error){setUiText($('#import-error'),error.message);}finally{event.target.value='';}
}
function downloadQualityCsv(report){
 const safe=value=>{let text=String(value??'');if(/^\s*[=+\-@]/.test(text)||/^[\t\r]/.test(text))text="'"+text;return '"'+text.replaceAll('"','""')+'"';};
 const rows=[[tx('记录序号'),tx('样本'),tx('级别'),tx('字段'),tx('问题')],...qualityIssues(report).map(e=>[e.row,e.sample_id,e.level,e.field,e.message])];
 const content='\uFEFF'+rows.map(row=>row.map(safe).join(',')).join('\r\n');
 const url=URL.createObjectURL(new Blob([content],{type:'text/csv;charset=utf-8'})),a=document.createElement('a');a.href=url;a.download='PFN-NMR-reference-issues.csv';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}
Object.assign(libraryActions,{
 'quality-filter':value=>{const [host,filter]=value.split(':');qualityViews[host].filter=filter;qualityViews[host].page=0;renderQualityResults(host);$('#quality-results-'+host)?.scrollIntoView({block:'nearest'});},
 'quality-page':value=>{const [host,page]=value.split(':');qualityViews[host].page=Math.max(0,Number(page));renderQualityResults(host);},
 'quality-json':host=>downloadJson('PFN-NMR-quality-report.json',qualityViews[host].report),
 'quality-csv':host=>downloadQualityCsv(qualityViews[host].report),
 'snapshot-quality':async snapshot=>{
  const content=$('#quality-content'),epoch=qualityViews.saved.epoch=(qualityViews.saved.epoch||0)+1;
  setUiHtml(content,()=>(tx('<p>正在读取保存的质量报告…</p>')));$('#quality-dialog').showModal();
  try{
   const result=await api('/api/snapshot-quality?snapshot_id='+encodeURIComponent(snapshot));
   if(!$('#quality-dialog').open||epoch!==qualityViews.saved.epoch)return;
   Object.assign(qualityViews.saved,{report:result.report,sourceArchive:result.source_archive,query:'',filter:'all',page:0});
   setUiText($('#quality-title'),ui`${result.name} · 质量报告`);setUiHtml(content,()=>(`${result.status==='legacy_report'?`<p class="quality-note">${escapeHtml(uiMessage(result.reason))}</p>`:tx('<p class="quality-note">已核对保存报告的SHA；读取报告不重新扫描参考库或运行模型。</p>')}${qualityPanel(result.report,'saved')}`));renderQualityResults('saved');
  }catch(error){if(epoch===qualityViews.saved.epoch)setUiHtml(content,()=>(`<div class="error-box">${escapeHtml(uiMessage(error.message))}</div>`));}
 }
});
document.addEventListener('input',event=>{if(event.target.dataset.qualitySearch){const host=event.target.dataset.qualitySearch;qualityViews[host].query=event.target.value;qualityViews[host].page=0;renderQualityResults(host);}});
$('#import-dialog').addEventListener('close',()=>{if($('#import-dialog').open)return;importFlow.session++;importFlow.serial++;importFlow.fileSerial++;importFlow.previewPending=0;updateReferenceCommitState();});
$('#quality-dialog').addEventListener('close',()=>qualityViews.saved.epoch=(qualityViews.saved.epoch||0)+1);
