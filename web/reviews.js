/* UI_LOCALE_V1 */
'use strict';

const reviewView={result:null,jobId:null,generation:0,source:null,items:[],active:null,draft:null,name:'',panelOpen:false,busy:false,error:'',dirty:false,request:null,thumbnails:[],allPercent:50};
function reviewCurrent(capture=reviewView){return state.view==='workbench'&&state.step===4&&state.result===capture.result&&state.job?.id===capture.jobId&&reviewView.generation===capture.generation;}
function reviewCapture(){return {result:reviewView.result,jobId:reviewView.jobId,generation:reviewView.generation};}
function reviewStored(key){try{return JSON.parse(sessionStorage.getItem(key));}catch{return null;}}
function ensureReviewContext(result){
 if(reviewView.result===result)return;
 Object.assign(reviewView,{result,jobId:state.job?.id,generation:reviewView.generation+1,source:null,items:[],active:null,draft:null,name:'',panelOpen:false,busy:false,error:'',dirty:false,request:null,thumbnails:[],allPercent:50});
 const saved=reviewStored('pfn-decision-review');
 if(result.target_kind==='multilabel'&&saved?.job_id===reviewView.jobId){const capture=reviewCapture();Promise.resolve().then(()=>{if(reviewCurrent(capture))return loadDecisionReviews(saved.review_id);});}
}
function manualDecisionView(result){
 ensureReviewContext(result);
 const active=reviewView.active;
 if(!active)return result;
 const thresholds=Object.fromEntries(active.thresholds.map(r=>[r.target_id,r.threshold]));
 return {...result,manual_review:active,predictions:active.predictions,
  decisions:{configuration:{method:'manual_review'},per_target:Object.fromEntries(result.classes.map(c=>[c,{threshold:thresholds[c]}]))}};
}
function reviewCompatible(data,result=state.result){
 if(data.job_id!==state.job?.id||JSON.stringify(data.classes)!==JSON.stringify(result.classes))return false;
 return JSON.stringify(data.predictions.map(r=>({sample_id:r.sample_id,probabilities:r.probabilities})))===JSON.stringify(result.predictions.map(r=>({sample_id:r.sample_id,probabilities:r.probabilities})));
}
function reviewValid(){return reviewView.draft&&state.result.classes.every(c=>Number.isFinite(reviewView.draft[c])&&reviewView.draft[c]>=0&&reviewView.draft[c]<=1);}
function reviewUniformPercent(){const values=Object.values(reviewView.draft);return values.every(t=>t===values[0])?values[0]*100:NaN;}
function reviewDraftPersist(){
 if(!reviewView.source||!reviewValid())return;
 sessionStorage.setItem('pfn-review-draft',JSON.stringify({job_id:reviewView.jobId,source_id:reviewView.source.source_id,thresholds:reviewView.draft,name:reviewView.name,request:reviewView.request}));
}
function reviewSourceCheck(data,capture){
 const rows=data.sample_ids.map((id,i)=>({sample_id:id,probabilities:data.probabilities[i]}));
 if(!reviewCompatible({job_id:data.source.job_id,classes:data.classes,predictions:rows},capture.result))throw Error(tx('当前显示的概率与原预测源不一致，请重新打开运行。'));
}
async function loadDecisionReviews(restoreId=null){
 if(!reviewCurrent()||reviewView.busy)return;
 const capture=reviewCapture();reviewView.busy=true;reviewView.error='';refreshDecisionReview();
 try{
  const data=await api(`/api/jobs/${capture.jobId}/decision-reviews`);
  if(!reviewCurrent(capture))return;
  reviewSourceCheck(data,capture);reviewView.source=data;reviewView.items=data.items;
  reviewView.draft=Object.fromEntries(data.classes.map((c,i)=>[c,data.original_thresholds?.[i]??.5]));
  reviewView.name=ui`判读 ${(data.items[0]?.number||0)+1}`;
  if(restoreId){
   const restored=await api('/api/decision-reviews/'+encodeURIComponent(restoreId));
   if(!reviewCurrent(capture))return;
   if(!reviewCompatible(restored,capture.result))throw Error(tx('保存的判读不属于当前预测源。'));
   reviewView.active=restored;reviewView.draft=Object.fromEntries(restored.thresholds.map(r=>[r.target_id,r.threshold]));
  }
  const draft=reviewStored('pfn-review-draft');
  if(draft?.job_id===capture.jobId&&draft.source_id===data.source_id&&JSON.stringify(Object.keys(draft.thresholds).sort())===JSON.stringify([...data.classes].sort())){
   reviewView.draft=draft.thresholds;reviewView.name=draft.name;reviewView.request=draft.request;reviewView.dirty=true;
  }
  reviewView.allPercent=reviewUniformPercent();
 }catch(error){if(reviewCurrent(capture)){reviewView.error=error.message;if(restoreId){reviewView.active=null;sessionStorage.removeItem('pfn-decision-review');}}}
 finally{if(reviewView.generation===capture.generation){reviewView.busy=false;if(reviewCurrent(capture))refreshDecisionReview();}}
}
function reviewIndicator(){
 const active=reviewView.active;if(!active)return '';
 return ui`<div class="decision-review-indicator"><div><b>${active.review_id?tx('判读版本 ')+active.number+' · '+escapeHtml(active.name):tx('手动判读预览 · 尚未保存')}</b><span>复用原模型得分${state.job.mode==='evaluation'?tx(' · 测试谱上的探索性判读'):''}</span></div><button class="quiet" data-review-action="original">返回原运行结果</button></div>`;
}
function renderDecisionReviewDownloads(){
 const active=reviewView.active;
 if(!active)return ui`<a class="inline-link" href="/api/jobs/${state.job.id}/csv" download>下载完整结果 ↓</a> <button class="quiet" data-action="export-json">JSON ↓</button> ${renderReportExportButton()}`;
 return (active.review_id?ui`<a class="inline-link" href="/api/decision-reviews/${active.review_id}/csv" download>下载当前判读 CSV ↓</a> <button class="quiet" data-review-action="export-json">判读 JSON ↓</button>`:tx('<span class="input-hint">保存判读版本后可导出</span>'))+' '+renderReportExportButton();
}
function reviewTargetIdentity(id,index){
 if(!reviewView.thumbnails[index]){
  const img=document.querySelector(`.event-structure-grid [data-result-column="${index}"] .event-reference-image`);
  if(img?.complete&&img.naturalWidth){
   try{
    const canvas=document.createElement('canvas');canvas.width=240;canvas.height=160;
    const scale=Math.min(240/img.naturalWidth,160/img.naturalHeight),w=img.naturalWidth*scale,h=img.naturalHeight*scale;
    canvas.getContext('2d').drawImage(img,(240-w)/2,(160-h)/2,w,h);reviewView.thumbnails[index]=canvas.toDataURL('image/png');
   }catch{/* An unloaded/undrawable existing image does not trigger another lookup. */}
  }
 }
 return `<div class="review-target-identity">${reviewView.thumbnails[index]?ui`<img src="${reviewView.thumbnails[index]}" alt="已知参考结构，${escapeHtml(classLabel(id))}片段高亮">`:''}<span>${escapeHtml(classLabel(id))}</span></div>`;
}
function renderDecisionReviewEditor(result){
 ensureReviewContext(result);
 const v=reviewView,loaded=!!v.source,disabled=v.busy?'disabled':'',active=v.active;
 const options=[...v.items];if(active?.review_id&&!options.some(r=>r.review_id===active.review_id))options.unshift(active);
 return ui`<details class="decision-review-editor" ${v.panelOpen?'open':''}><summary>调整判定线，另存判读版本<small>复用原概率，不重新运行模型</small></summary><div class="decision-review-body">
 <p>分别设置每个结构目标“判为含有”的最低得分。预览影响当前这批样品的提示，原始概率和原运行记录保留。</p>${state.job.mode==='evaluation'?tx('<p class="review-exploration">当前是已知测试谱。手动尝试判定线属于探索性分析，不作为新的独立测试成绩。</p>'):''}
 ${v.error?`<p class="error-box" role="alert">${escapeHtml(uiMessage(v.error))}</p>`:''}
 ${!loaded?`<button data-review-action="load" ${disabled}>${v.busy?tx('正在读取原预测…'):tx('读取这次预测的判读记录')}</button>`:ui`
 <label class="review-history-label">查看已保存判读<select id="review-history" ${disabled}><option value="original" ${!active?'selected':''}>原运行结果</option>${active&&!active.review_id?tx('<option value="preview" selected>尚未保存的手动预览</option>'):''}${options.map(r=>ui`<option value="${r.review_id}" ${active?.review_id===r.review_id?'selected':''}>版本 ${r.number} · ${escapeHtml(r.name)}</option>`).join('')}</select></label>
 <div class="review-apply-all"><label for="review-all">批量填入</label><input id="review-all" type="number" min="0" max="100" step="0.1" value="${Number.isFinite(v.allPercent)?v.allPercent:''}" ${disabled}><span>%</span><button data-review-action="apply-all" ${disabled}>填入所有目标</button></div>
 <div class="table-scroll"><table><thead><tr><th>结构目标 · 高亮已知参考片段</th><th>判为含有的最低得分</th></tr></thead><tbody>${result.classes.map((c,i)=>ui`<tr><td>${reviewTargetIdentity(c,i)}</td><td><label class="review-target-input"><input data-review-target="${i}" aria-label="${escapeHtml(classLabel(c))}判定线（百分比）" type="number" min="0" max="100" step="any" value="${Number.isFinite(v.draft?.[c])?Number((v.draft[c]*100).toPrecision(15)):''}" ${disabled}><span>%</span></label></td></tr>`).join('')}</tbody></table></div>
 <label class="review-name-label" for="review-name">新版本名称<input id="review-name" value="${escapeHtml(v.name)}" maxlength="100" ${disabled}></label>
 <p class="review-draft-status" aria-live="polite">${v.dirty?tx('设置有修改，点击预览或保存后应用到结果。'):tx('可预览判读，或另存一个新版本。')}</p>
 <div class="review-actions"><button data-review-action="preview" ${disabled}>预览判读</button><button class="primary" data-review-action="save" ${disabled}>${v.busy?tx('正在保存…'):tx('保存为新版本')}</button></div>
 <p class="review-source-note">${v.source.total>100?tx('最近100个版本可在这里选择。'):''}本次仅解读这条运行的概率，不将手动判定线用作已校准方案。</p>`}</div></details>`;
}
function reviewMethodWarning(){return reviewView.active&&state.result.evaluation?tx('<p class="review-original-evaluation">以下保留原运行、原判定线的独立测试成绩，不评价当前手动判读。</p>'):'';}
function renderActiveReviewBasis(){
 const active=reviewView.active;
 return ui`<p class="result-detail-explanation">以下是当前显示的手动判定线；只影响“含有”的提示，模型得分保持原值。${active.review_id?tx('已保存为判读版本 ')+active.number+'。':tx('当前预览尚未保存。')}</p><div class="table-scroll"><table class="review-active-thresholds"><thead><tr><th>结构目标</th><th>当前使用的判定线</th></tr></thead><tbody>${active.thresholds.map((r,i)=>`<tr><td>${reviewTargetIdentity(r.target_id,i)}</td><td title="${r.threshold}">${Number((r.threshold*100).toPrecision(15))}%</td></tr>`).join('')}</tbody></table></div>`;
}
function reviewReplace(selector,html){const el=document.querySelector(selector);if(!el)return;const t=document.createElement('template');t.innerHTML=html;el.replaceWith(t.content);}
function refreshDecisionReview(){
 if(!reviewCurrent())return;
 const original=state.result,result=manualDecisionView(original),row=currentResultRow(result);
 reviewReplace('.chemical-conclusion',resultInterpretation(result,row));
 const status=document.querySelector('.result-review-status');if(status)status.innerHTML=reviewIndicator();
 const downloads=document.querySelector('.result-downloads');if(downloads)setUiHtml(downloads,()=>(renderDecisionReviewDownloads()));
 document.querySelectorAll('.event-structure-grid>article').forEach(card=>{
  const index=Number(card.dataset.resultColumn);
  const id=result.classes[index];
  card.querySelector('.decision-badge').outerHTML=renderStructuralDecisionBadge(result,row,id,index);
  card.querySelector('.event-threshold').outerHTML=renderStructuralDecisionThreshold(result,id);
 });
 const batch=document.querySelector('.result-batch-overview'),open=batch?.open;
 if(batch){reviewReplace('.result-batch-overview',resultBatchOverview(result));document.querySelector('.result-batch-overview').open=open;}
 const basis=document.querySelector('.result-decision-basis');if(basis)basis.innerHTML=resultDecisionBasis(original);
 const warning=document.querySelector('.review-evaluation-warning');if(warning)warning.innerHTML=reviewMethodWarning();
}
function reviewUseOriginal(){reviewView.active=null;sessionStorage.removeItem('pfn-decision-review');refreshDecisionReview();}
function reviewMarkDirty(){
 reviewView.dirty=true;reviewView.request=null;reviewDraftPersist();
 const status=document.querySelector('.review-draft-status');if(status)setUiText(status,reviewValid()?tx('设置有修改，点击预览或保存后应用到结果。'):tx('每个目标的判定线都需要填写0至100的数值。'));
}
function reviewPreview(){
 if(!reviewValid())throw Error(tx('每个目标的判定线都需要填写0至100的数值。'));
 const result=state.result,thresholds=result.classes.map(c=>({target_id:c,threshold:reviewView.draft[c]}));
 reviewView.active={thresholds,predictions:result.predictions.map(row=>({...row,decisions:row.probabilities.map((p,i)=>Number(p>=thresholds[i].threshold))}))};
 reviewView.dirty=false;sessionStorage.removeItem('pfn-decision-review');refreshDecisionReview();
}
async function saveDecisionReview(){
 if(!reviewValid())throw Error(tx('每个目标的判定线都需要填写0至100的数值。'));
 if(!reviewView.name.trim())throw Error(tx('请填写新判读版本的名称。'));
 const capture=reviewCapture(),config={name:reviewView.name,thresholds:{...reviewView.draft},source_id:reviewView.source.source_id};
 const signature=JSON.stringify(config);
 if(reviewView.request?.signature!==signature)reviewView.request={signature,key:crypto.randomUUID()};
 const body={...config,request_key:reviewView.request.key};reviewDraftPersist();reviewView.busy=true;refreshDecisionReview();
 try{
  const saved=await api(`/api/jobs/${capture.jobId}/decision-reviews`,body);
  if(!reviewCurrent(capture))return;
  if(!reviewCompatible(saved,capture.result))throw Error(tx('保存的判读与当前预测源不一致。'));
  reviewView.active=saved;reviewView.items=[saved,...reviewView.items.filter(r=>r.review_id!==saved.review_id)];
  reviewView.source.total=reviewView.items.length;reviewView.dirty=false;reviewView.request=null;
  reviewView.name=ui`判读 ${saved.number+1}`;sessionStorage.removeItem('pfn-review-draft');
  sessionStorage.setItem('pfn-decision-review',JSON.stringify({job_id:capture.jobId,review_id:saved.review_id}));notify(tx('判读版本已保存，原模型得分保留。'));
 }finally{if(reviewView.generation===capture.generation){reviewView.busy=false;if(reviewCurrent(capture))refreshDecisionReview();}}
}
async function selectDecisionReview(id){
 if(id==='original'){reviewUseOriginal();return;}if(id==='preview')return;
 const capture=reviewCapture();reviewView.busy=true;refreshDecisionReview();
 try{
  const saved=await api('/api/decision-reviews/'+encodeURIComponent(id));
  if(!reviewCurrent(capture))return;
  if(!reviewCompatible(saved,capture.result))throw Error(tx('该判读不属于当前预测源。'));
  reviewView.active=saved;reviewView.draft=Object.fromEntries(saved.thresholds.map(r=>[r.target_id,r.threshold]));reviewView.allPercent=reviewUniformPercent();reviewView.dirty=false;reviewView.request=null;
  sessionStorage.removeItem('pfn-review-draft');sessionStorage.setItem('pfn-decision-review',JSON.stringify({job_id:capture.jobId,review_id:saved.review_id}));
 }finally{if(reviewView.generation===capture.generation){reviewView.busy=false;if(reviewCurrent(capture))refreshDecisionReview();}}
}
document.addEventListener('toggle',event=>{
 if(!event.target.isConnected||!event.target.classList?.contains('decision-review-editor')||!reviewCurrent())return;
 reviewView.panelOpen=event.target.open;
 if(event.target.open&&!reviewView.source&&!reviewView.busy)loadDecisionReviews();
},true);
document.addEventListener('input',event=>{
 if(!reviewCurrent()||reviewView.busy)return;
 if(event.target.hasAttribute('data-review-target')){const id=state.result.classes[Number(event.target.dataset.reviewTarget)];reviewView.draft[id]=event.target.valueAsNumber/100;reviewMarkDirty();}
 if(event.target.id==='review-all')reviewView.allPercent=event.target.valueAsNumber;
 if(event.target.id==='review-name'){reviewView.name=event.target.value;reviewMarkDirty();}
});
document.addEventListener('change',event=>{
 if(event.target.id==='review-history'&&reviewCurrent()&&!reviewView.busy){const capture=reviewCapture();selectDecisionReview(event.target.value).catch(error=>{if(reviewCurrent(capture)){reviewView.error=error.message;refreshDecisionReview();}});}
});
document.addEventListener('click',async event=>{
 const button=event.target.closest('[data-review-action]');if(!button||!reviewCurrent()||reviewView.busy)return;
 const capture=reviewCapture();reviewView.error='';
 try{
  const action=button.dataset.reviewAction;
  if(action==='load')await loadDecisionReviews();
  if(action==='original')reviewUseOriginal();
  if(action==='apply-all'){
   const percent=document.querySelector('#review-all').valueAsNumber;
   if(!Number.isFinite(percent)||percent<0||percent>100)throw Error(tx('统一判定线需要填写0至100的数值。'));
   reviewView.draft=Object.fromEntries(state.result.classes.map(c=>[c,percent/100]));reviewMarkDirty();refreshDecisionReview();
  }
  if(action==='preview')reviewPreview();
  if(action==='save')await saveDecisionReview();
  if(action==='export-json'){
   const url=URL.createObjectURL(new Blob([JSON.stringify(reviewView.active,null,2)],{type:'application/json'})),a=document.createElement('a');
   a.href=url;a.download='PFN-NMR-decision-review-'+reviewView.active.number+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
 }catch(error){if(reviewCurrent(capture)){reviewView.error=error.message;refreshDecisionReview();}}
});
