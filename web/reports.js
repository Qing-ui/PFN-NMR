/* UI_LOCALE_V1 */
'use strict';
const reportView={open:false,generation:0,request:0,ready:false,busy:false,error:'',source:null,options:null,reportId:null,url:null};
function renderReportExportButton(matrix=false){return ui`<button class="quiet" data-action="${matrix?'report-open-matrix':'report-open'}">导出分析报告</button>`;}
function reportSavedReview(){return typeof reviewView!=='undefined'&&reviewView.result===state.result?reviewView.active?.review_id||'':'';}
function reportCurrent(){
 const s=reportView.source;
 if(!reportView.open||!s)return false;
 if(s.matrix)return matrixDialog().open&&matrixView.job?.id===s.jobId&&matrixView.result===s.result&&matrixView.row===s.row;
 return state.job?.id===s.jobId&&state.result===s.result&&state.sample===s.row&&reportSavedReview()===s.savedReview;
}
function reportIntent(){return {...reportView.options,locale:uiState.locale};}
function reportUrl(extra={}){const q=new URLSearchParams({...reportIntent(),references:reportView.options.references?'1':'0',...extra});return `/api/jobs/${reportView.source.jobId}/report?${q}`;}
function reportObservations(o){
 return ui`<label for="report-observations">输入峰表<select id="report-observations"><option value="summary" ${o.observations==='summary'?'selected':''}>摘要 · 前12个碳峰</option><option value="full" ${o.observations==='full'?'selected':''}>完整峰表</option><option value="none" ${o.observations==='none'?'selected':''}>不附峰表</option></select></label>`;
}
function reportReviews(s,o){
 return ui`<label for="report-review">判读依据<select id="report-review"><option value="">原运行的概率与判定</option>${s.savedReview?ui`<option value="${s.savedReview}" ${o.review_id?'selected':''}>当前已保存的手动判读</option>`:''}</select></label>
 <p class="input-hint">未保存的手动改动不进入报告。参考结构用于核查，不代表已鉴定未知分子。</p>`;
}
function reportPanel(){
 const v=reportView,s=v.source,o=v.options;if(!s)return;
 setUiText($('#report-dialog>header p'),s.matrix?tx('保存特征行预测、已知参考与方法依据。'):tx('保存本次分析的化学结论、观测与依据。'));
 const host=$('#report-settings'),active=host.contains(document.activeElement)?document.activeElement:null,focusId=active?.id,focusLocale=active?.dataset.uiLocale,scroll=host.scrollTop;
 $('#report-settings').innerHTML=ui`<div class="report-language"><button data-ui-locale="zh" lang="zh-CN" aria-pressed="${uiState.locale==='zh'}">中文</button><button data-ui-locale="en" lang="en" aria-pressed="${uiState.locale==='en'}">English</button></div><div class="report-source"><span>原运行</span><b>${escapeHtml(s.title)}</b><small>${escapeHtml(s.jobId.slice(0,12))}</small></div>
 <label for="report-scope">导出范围<select id="report-scope"><option value="sample" ${o.scope==='sample'?'selected':''}>${s.matrix?tx('当前特征行'):tx('当前样品或碳峰')}</option><option value="all" ${o.scope==='all'?'selected':''} ${s.count>128?'disabled':''}>本次全部预测</option></select></label>
 <p class="input-hint">${s.count} 个预测条目；单份报告最多128个。</p>
 ${s.matrix?ui`<div class="report-input-summary"><span>当前特征行</span><b>${escapeHtml(s.rowId)}</b><p>报告包含特征列定义、转换状态摘要及原运行判定。</p></div>`:reportObservations(o)}
 <label class="report-check"><input id="report-references" type="checkbox" ${o.references?'checked':''} ${s.atomic?'disabled':''}>附入模Context中的已知参考结构</label>
 ${s.matrix?'':reportReviews(s,o)}
 <p class="input-hint">HTML内嵌结构图，可离线打开。PDF使用浏览器打印保存。</p>`;
 $('#report-status').textContent=v.error?tx(v.error):v.busy?tx('正在读取已保存的结果与参考…'):v.ready?tx('预览已就绪；下载与打印使用这份报告。'):'';
 $('#report-status').classList.toggle('error-box',!!v.error);
 $('#report-preview').classList.toggle('report-loading',!v.ready);
 for(const action of ['report-html','report-manifest','report-print'])document.querySelector(`[data-action="${action}"]`).disabled=!v.ready||v.busy||!reportCurrent();
 host.scrollTop=scroll;if(focusId)document.getElementById(focusId)?.focus({preventScroll:true});else if(focusLocale)host.querySelector(`[data-ui-locale="${focusLocale}"]`)?.focus({preventScroll:true});
}
function closeReport(){if($('#report-dialog').open)return;reportView.open=false;reportView.request++;reportView.ready=false;$('#report-preview').removeAttribute('src');}
function reportPreview(){
 if(!reportCurrent()){reportView.error='当前结果、样品或判读版本已变化，请关闭报告后重新打开。';reportView.ready=false;reportView.busy=false;reportPanel();return;}
 reportView.request++;reportView.ready=false;reportView.busy=true;reportView.error='';reportView.reportId=null;reportView.url=new URL(reportUrl(),location.href).href;
 reportPanel();$('#report-preview').src=reportView.url;
}
function openReport(matrix=false){
 if(matrix){
  const {job,result,row}=matrixView;
  if(!matrixDialog().open||!result||job?.status!=='succeeded')return;
  const atomic=job.entity==='carbon_resonance';
  Object.assign(reportView,{open:true,generation:reportView.generation+1,ready:false,busy:false,error:'',reportId:null,
   source:{matrix:true,jobId:job.id,title:job.title||job.case,result,row,rowId:result.row_ids[row],atomic,count:result.row_ids.length},
   options:{scope:'sample',row,observations:'none',references:!atomic,review_id:''}});
  $('#report-dialog').showModal();reportPreview();return;
 }
 if(!state.result||state.job?.status!=='succeeded')return;
 const result=state.result,savedReview=reportSavedReview(),atomic=result.specification?.entity==='carbon_resonance';
 Object.assign(reportView,{open:true,generation:reportView.generation+1,ready:false,busy:false,error:'',reportId:null,
  source:{jobId:state.job.id,title:state.job.title||state.job.case,result,row:state.sample||0,savedReview,atomic,count:result.predictions.length},
  options:{scope:'sample',row:state.sample||0,observations:'summary',references:!atomic&&(result.target_kind!=='multilabel'||result.binary_feature_states?.length===result.classes.length),review_id:savedReview}});
 $('#report-dialog').showModal();reportPreview();
}
async function reportDownload(format){
 if(!reportCurrent()||!reportView.ready)return;
 const generation=reportView.generation,serial=reportView.request,reportId=reportView.reportId;
 reportView.busy=true;reportPanel();
 try{
  const response=await fetch(reportUrl({format,download:'1'}),{cache:'no-store'}),body=await response.text();
  if(!response.ok){let error;try{error=JSON.parse(body).error;}catch{}throw Error(error||tx('报告下载失败，请重试。'));}
  if(!reportCurrent()||generation!==reportView.generation||serial!==reportView.request)return;
  const actual=format==='manifest'?JSON.parse(body).report_id:body.match(/<main\b[^>]*\bid="pfn-report-root"[^>]*\bdata-report-id="([a-f0-9]{64})"/)?.[1];
  if(actual!==reportId)throw Error(tx('报告来源已变化，请重新预览后下载。'));
  const name=response.headers.get('content-disposition')?.match(/filename="([A-Za-z0-9._-]+)"/)?.[1]||`PFN-NMR-report.${format==='manifest'?'json':'html'}`;
  const blob=new Blob([body],{type:format==='manifest'?'application/json;charset=utf-8':'text/html;charset=utf-8'}),url=URL.createObjectURL(blob),link=document.createElement('a');link.href=url;link.download=name;link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
 }catch(e){if(generation===reportView.generation&&serial===reportView.request){reportView.error=e.message;reportView.ready=false;}}
 finally{if(generation===reportView.generation&&serial===reportView.request){reportView.busy=false;reportPanel();}}
}
window.handleReportAction=async function(action){
 if(action==='report-open'){openReport();return true;}
 if(action==='report-open-matrix'){openReport(true);return true;}
 if(!action.startsWith('report-'))return false;
 if(action==='report-close'){$('#report-dialog').close();return true;}
 if(action==='report-retry'){reportPreview();return true;}
 if(action==='report-html')await reportDownload('html');
 if(action==='report-manifest')await reportDownload('manifest');
 if(action==='report-print'&&reportCurrent()&&reportView.ready){$('#report-preview').contentWindow.focus();$('#report-preview').contentWindow.print();}
 return true;
};
document.addEventListener('change',event=>{
 if(!reportView.open)return;const id=event.target.id;
 if(id==='report-scope')reportView.options.scope=event.target.value;
 else if(id==='report-observations')reportView.options.observations=event.target.value;
 else if(id==='report-references')reportView.options.references=event.target.checked;
 else if(id==='report-review')reportView.options.review_id=event.target.value;
 else return;
 reportPreview();
});
document.addEventListener('pfn-locale-change',()=>{if(reportView.open)reportPreview();});
document.addEventListener('DOMContentLoaded',()=>{
 $('#report-dialog').addEventListener('close',closeReport);
 $('#report-preview').addEventListener('load',()=>{
  if(!reportView.open||!reportView.url)return;
  try{
   const frame=$('#report-preview').contentWindow;if(frame.location.href!==reportView.url)return;
   if(!reportCurrent())throw Error(tx('当前结果、样品或判读版本已变化，请关闭报告后重新打开。'));
   const root=frame.document.querySelector('#pfn-report-root');
   if(!root){let error;try{error=JSON.parse(frame.document.body.innerText).error;}catch{}throw Error(error||tx('报告预览未完成，请重新读取。'));}
   const intent=JSON.parse(root.dataset.intent),expected=reportIntent();
   if(root.dataset.jobId!==reportView.source.jobId||Object.keys(expected).some(k=>intent[k]!==expected[k]))return;
   reportView.reportId=root.dataset.reportId;reportView.ready=true;reportView.error='';
  }catch(e){reportView.error=e.message;reportView.ready=false;}
  reportView.busy=false;reportPanel();
 });
});
