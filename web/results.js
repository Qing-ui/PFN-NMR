/* UI_LOCALE_V1 */
'use strict';
let resultDisclosureSource=null;
const candidateView={source:null,key:'',open:false,query:'',page:0,mode:'structures',returnTo:null};
const candidatePageSize=24;

function rankResultClasses(result,row){
 return result.classes.map((id,index)=>({id,index,prob:row.probabilities[index]}))
  .sort((a,b)=>b.prob-a.prob||a.index-b.index).map((entry,i)=>({...entry,rank:i+1}));
}
function candidateStorageKey(){return 'pfn-result-candidates-v1:'+state.boot.workspace_id;}
function ensureCandidateView(result){
 if(candidateView.source===result)return;
 const key=JSON.stringify([state.job.id,state.case,result.execution_fingerprint,result.classes]);
 Object.assign(candidateView,{source:result,key,open:false,query:'',page:0,mode:'structures',returnTo:null});
 try{
  const saved=JSON.parse(sessionStorage.getItem(candidateStorageKey())||'null');
  if(saved?.key===key&&typeof saved.open==='boolean'&&typeof saved.query==='string'&&saved.query.length<=120&&Number.isInteger(saved.page)&&saved.page>=0&&['structures','table'].includes(saved.mode)){
   Object.assign(candidateView,{open:saved.open,query:saved.query,page:saved.page,mode:saved.mode});
  }
 }catch{}
}
function persistCandidateView(){
 try{const {key,open,query,page,mode}=candidateView;sessionStorage.setItem(candidateStorageKey(),JSON.stringify({key,open,query,page,mode}));}catch{}
}
function candidateWindow(result,row){
 const term=candidateView.query.trim().toLowerCase(),catalog=new Map(dataset().classes.map(c=>[c.id,c]));
 const filtered=rankResultClasses(result,row).filter(c=>[c.id,catalog.get(c.id)?.label||'',classLabel(c.id)].join(' ').toLowerCase().includes(term));
 const pages=Math.max(1,Math.ceil(filtered.length/candidatePageSize));candidateView.page=Math.min(candidateView.page,pages-1);
 return {entries:filtered.slice(candidateView.page*candidatePageSize,(candidateView.page+1)*candidatePageSize),total:filtered.length,pages};
}
function candidateReferenceNote(id){return dataset().comparison&&id===scopeRemainder?tx('类别集合 · 无单一结构图'):dataset().entity==='carbon_resonance'?tx('局部环境示意'):dataset().formal584?(id==='OTHER'?tx(dataset().corpus_task?'OTHER 类的已知参考示例':'其余骨架集合 · 无单一结构图'):tx('类别骨架示意')):tx('类别的已知参考结构');}
function candidateReferenceButton(id){if(dataset().comparison&&id===scopeRemainder)return tx('<button class="text-button" data-action="scope-inspect">查看其余类的组成 →</button>');return dataset().entity==='molecule'?ui`<button class="text-button" data-action="result-reference" data-value="${escapeHtml(id)}">对照该类别的参考 →</button>`:'';}
function renderCandidateEntries(result,row){
 const windowed=candidateWindow(result,row),molecular=dataset().entity==='molecule';
 if(!windowed.total)return tx('<div class="candidate-empty" role="status">没有匹配类别。可修改名称／ID，或清空搜索。</div>');
 const content=candidateView.mode==='table'?ui`<div class="table-scroll"><table class="candidate-table"><thead><tr><th>排名</th><th>类别</th><th>${probabilityLabel(result)}</th><th>${molecular?tx('参考核查'):tx('类别编号')}</th></tr></thead><tbody>${windowed.entries.map(c=>ui`<tr><td>${c.rank}</td><td><b>${escapeHtml(classLabel(c.id))}</b><small class="candidate-id" title="${escapeHtml(c.id)}">${escapeHtml(c.id)}</small></td><td title="${c.prob}">${formatProbability(c.prob)}</td><td>${molecular?candidateReferenceButton(c.id):escapeHtml(c.id)}</td></tr>`).join('')}</tbody></table></div>`:
 ui`<div class="candidate-grid">${windowed.entries.map(c=>ui`<article class="candidate-card" data-candidate="${escapeHtml(c.id)}"><header><span>类别排名 ${c.rank}</span><strong title="${c.prob}">${formatProbability(c.prob)}</strong></header><img loading="lazy" src="${depict(dataset().classes.findIndex(d=>d.id===c.id))}" alt="${escapeHtml(classLabel(c.id))} · ${candidateReferenceNote(c.id)}"><h3>${escapeHtml(classLabel(c.id))}</h3><small class="candidate-id" title="${escapeHtml(c.id)}">${escapeHtml(c.id)}</small><p>${candidateReferenceNote(c.id)}</p>${candidateReferenceButton(c.id)}</article>`).join('')}</div>`;
 return ui`${content}<div class="candidate-pagination"><button data-action="candidate-page" data-value="${candidateView.page-1}" ${!candidateView.page?'disabled':''}>上一页</button><label for="candidate-page-select">页码<select id="candidate-page-select">${Array.from({length:windowed.pages},(_,i)=>`<option value="${i}" ${candidateView.page===i?'selected':''}>${i+1} / ${windowed.pages}</option>`).join('')}</select></label><span role="status">共 ${windowed.total} 类匹配</span><button data-action="candidate-page" data-value="${candidateView.page+1}" ${candidateView.page+1>=windowed.pages?'disabled':''}>下一页</button></div>`;
}
function renderCandidateBody(result,row){
 return ui`<div class="candidate-browser-toolbar"><label for="candidate-search">查找结果类别<input id="candidate-search" type="search" maxlength="120" value="${escapeHtml(candidateView.query)}" placeholder="类别名称或完整ID"></label><button class="quiet" data-action="candidate-clear" ${!candidateView.query?'disabled':''}>清空搜索</button><div class="candidate-modes" role="group" aria-label="结果显示方式">${[['structures',tx('结构图')],['table',tx('紧凑列表')]].map(([mode,label])=>`<button data-action="candidate-mode" data-value="${mode}" aria-pressed="${candidateView.mode===mode}" class="${candidateView.mode===mode?'active':''}">${label}</button>`).join('')}</div></div><p class="candidate-score-method">当前显示：${probabilityLabel(result)}</p><p class="candidate-browser-note">排名始终来自本份样品的完整输出；搜索只筛选展示，不重新归一概率或排除原结果。结构图用于辨识类别。</p><div id="candidate-results">${renderCandidateEntries(result,row)}</div>`;
}
function renderCandidateBrowser(result,row){
 ensureCandidateView(result);
 return ui`<details class="result-details result-candidate-browser" data-candidate-key="${escapeHtml(candidateView.key)}" ${candidateView.open?'open':''}><summary><span>浏览全部 ${result.classes.length} 个类别结果</span><small>搜索、结构图与参考核查</small></summary><div id="candidate-browser-body">${candidateView.open?renderCandidateBody(result,row):''}</div></details>`;
}
function updateCandidateResults(){
 const host=document.getElementById('candidate-results');if(!host||candidateView.source!==state.result)return;
 host.innerHTML=renderCandidateEntries(state.result,currentResultRow());
 document.querySelector('[data-action="candidate-clear"]').disabled=!candidateView.query;persistCandidateView();
}
function rememberCandidateReturn(){
 if(state.step!==4||candidateView.source!==state.result)return;
 candidateView.returnTo={source:state.result,job:state.job.id,sample:state.sample,top:document.querySelector('.main-work')?.scrollTop||0,documentTop:document.scrollingElement.scrollTop};
}
function restoreCandidateReturn(){
 const saved=candidateView.returnTo;
 if(!saved||state.view!=='workbench'||state.step!==4)return;
 candidateView.returnTo=null;
 if(saved.source!==state.result||saved.job!==state.job.id||saved.sample!==state.sample)return;
 const main=document.querySelector('.main-work');if(main)main.scrollTop=saved.top;document.scrollingElement.scrollTop=saved.documentTop;
}
window.handleCandidateAction=function(action,value){
 if(!action.startsWith('candidate-'))return false;
 if(state.step!==4||candidateView.source!==state.result)return true;
 if(action==='candidate-clear'){candidateView.query='';candidateView.page=0;const field=document.getElementById('candidate-search');field.value='';field.focus();updateCandidateResults();}
 if(action==='candidate-mode'&&['structures','table'].includes(value)){candidateView.mode=value;document.getElementById('candidate-browser-body').innerHTML=renderCandidateBody(state.result,currentResultRow());persistCandidateView();}
 if(action==='candidate-page'){
  const page=Number(value),windowed=candidateWindow(state.result,currentResultRow());
  if(Number.isInteger(page)&&page>=0&&page<windowed.pages){candidateView.page=page;updateCandidateResults();document.querySelector('.candidate-browser-toolbar').scrollIntoView({block:'start'});}
 }
 return true;
};
document.addEventListener('input',event=>{
 if(event.target.id!=='candidate-search'||candidateView.source!==state.result)return;
 noteWorkspaceIntent();candidateView.query=event.target.value.slice(0,120);candidateView.page=0;updateCandidateResults();
});
document.addEventListener('change',event=>{if(event.target.id==='candidate-page-select'){noteWorkspaceIntent();window.handleCandidateAction('candidate-page',event.target.value);}});
document.addEventListener('toggle',event=>{
 const host=event.target;if(!host.isConnected||!host.classList?.contains('result-candidate-browser')||host.dataset.candidateKey!==candidateView.key||candidateView.source!==state.result)return;
 if(host.open===candidateView.open)return;
 noteWorkspaceIntent();candidateView.open=host.open;document.getElementById('candidate-browser-body').innerHTML=candidateView.open?renderCandidateBody(state.result,currentResultRow()):'';persistCandidateView();
},true);

function currentResultRow(result=state.result){return result?.predictions?.[state.sample]||result?.predictions?.[0];}
function resultSamplePicker(result){
 if(result.predictions.length<2)return '';
 return ui`<div class="result-sample-picker"><label for="result-sample-picker">查看样品<select id="result-sample-picker">${result.predictions.map((row,i)=>`<option value="${i}" ${i===state.sample?'selected':''}>${escapeHtml(row.sample_id)}</option>`).join('')}</select></label><span>共 ${result.predictions.length} 个样品</span></div>`;
}
function renderResultToolbar(result,downloads){
 return `<div class="result-summary result-toolbar">${resultSamplePicker(result)}<div class="result-downloads">${downloads}</div></div>`;
}
function resultInterpretation(result,row){
 const ranked=rankResultClasses(result,row);
 let title,detail,leading='';
 if(result.target_kind==='multilabel'){
  const hit=row.decisions?result.classes.filter((id,i)=>row.decisions[i]):[];
  const named=hit.every(id=>result.definitions?.[id]?.alias);
  const mixed=result.classes.some(structuralTargetIsScaffold);
  if(!row.decisions)title=tx('当前得分最高的目标：')+classLabel(ranked[0].id);
  else if(!hit.length)title=tx('当前没有目标达到设定阈值');
  else if(hit.length>3||!mixed&&!named)title=ui`${hit.length} 个结构目标达到当前判定线`;
  else title=(mixed?tx('达到当前判定线的结构目标：'):result.manual_review?tx('按手动判定线提示含有：'):tx('模型提示含有：'))+hit.map(classLabel).join('、');
  detail=tx(row.decisions?'各目标独立评分和判定。':'各目标独立评分，可逐项对照参考谱。');
 }else{
  title=tx('模型最支持的类别：')+classLabel(ranked[0].id);
  leading=`<span class="result-leading-score">${probabilityLabel(result)} <b title="${ranked[0].prob}">${formatProbability(ranked[0].prob)}</b></span>`;
  detail=dataset().entity==='carbon_resonance'?ui`本次只比较所选的 ${result.classes.length} 类局部环境。结构图为已登记环境的示意，中心碳已标出。`:dataset().formal584?ui`本次只比较所选的 ${result.classes.length} 个自家骨架类别，使用原有584标签。下方为类别骨架示意，可打开已知参考核查NMR。`:ui`本次只在你选定的 ${result.classes.length} 类中比较。下方结构是该类别的已知参考，供你对照谱学信息。`;
  if(dataset().comparison)detail=ui`本次分别判断 ${dataset().comparison.focus.length} 个目标，并与明确范围内其余 ${dataset().comparison.domain.length-dataset().comparison.focus.length} 个源类别的合并结果比较。其余类不代表所有未知结构；可查看具体组成与参考谱。`;
 }
 const evaluation=state.job?.mode==='evaluation';
 const identity=result.predictions.length===1||evaluation?`<div class="result-sample-identity">${escapeHtml(row.sample_id)}${evaluation?tx('<span>已知测试谱的预测</span>'):''}</div>`:'';
 return `<section class="chemical-conclusion">${identity}<div class="chemical-conclusion-heading"><h2>${escapeHtml(title)}</h2>${leading}</div><p>${detail}</p></section>`;
}
function resultBatchOverview(result){
 if(result.predictions.length<2)return '';
 return ui`<details class="result-batch-overview"><summary>查看全部 ${result.predictions.length} 个样品的结果概览</summary><div class="table-scroll"><table><thead><tr><th>样品</th><th>${result.target_kind==='multilabel'?tx('达到判定阈值的目标'):tx('最支持的类别')}</th><th>最高模型得分</th></tr></thead><tbody>${result.predictions.map((row,i)=>{const max=Math.max(...row.probabilities),at=row.probabilities.indexOf(max);return `<tr><td><button class="sample-select" data-action="result-sample" data-value="${i}">${escapeHtml(row.sample_id)}</button></td><td>${row.decisions?tx('所选 ')+result.classes.length+tx(' 个目标中，')+row.decisions.reduce((a,b)=>a+b,0)+tx(' 个达到判定线'):escapeHtml(classLabel(result.classes[at]))}</td><td>${formatProbability(max)}</td></tr>`}).join('')}</tbody></table></div></details>`;
}
function resultEvaluationDetails(result){
 const scores=result.evaluation;
 if(!scores)return tx('<p class="result-evaluation-unavailable">这次是未知样品预测，没有已知答案，未计算测试成绩。</p>');
 const plainScores=result.target_kind!=='multilabel'&&!result.calibration_fitted?ui`<section class="spectrum-panel"><header><h3>类别识别表现</h3><small>只评价本批测试谱</small></header><div class="table-scroll"><table><thead><tr><th>评价内容</th><th>测试得分</th><th>怎样看</th></tr></thead><tbody><tr><td>分类正确的比例（Accuracy）</td><td>${(100*scores.accuracy).toFixed(1)}%</td><td>越高越好</td></tr><tr><td>各类别平均识别得分（Macro F1）</td><td>${scores.macro_f1.toFixed(4)}</td><td>0–1，越高越好</td></tr></tbody></table></div></section>`:'';
 return ui`<details class="result-evaluation-details" ${state.resultEvaluationOpen?'open':''}><summary><span>独立测试表现</span><small>${result.rows} 条已知测试谱 · 整批统计</small></summary><div class="review-evaluation-warning">${reviewMethodWarning()}</div><p class="result-detail-explanation">这批谱的已有标注只用于评分，未用于选择阈值或校准参数。下方分数评价整批测试，不能当作上方当前样品的结构概率；缺少标注的项目不参与评分。</p>${renderDecisionEvaluation(result)}${renderCalibrationEvaluation(result)}${renderEventEvaluation(result)}${plainScores}</details>`;
}
function resultDecisionBasis(result){
 const basis=result.decisions?renderThresholdSummary(result):result.calibration_fitted?renderCalibrationResult(result):`<p class="result-detail-explanation">${result.target_kind==='multilabel'?tx('本次只输出各目标的模型概率，没有设置“含有／不含”的判定线。各目标分别判断，概率不相加。'):tx('按本次所选类别的模型概率排序，得分最高的类别排在最前。')}</p>`;
 return `<h3>${reviewView.active?tx('当前手动判读依据'):tx('本次判定依据')}</h3>${reviewView.active?renderActiveReviewBasis():basis}${renderAdaptiveFeatureResult(result)}${result.target_kind==='multilabel'?`<div class="decision-review-host">${renderDecisionReviewEditor(result)}</div>`:''}${reviewView.active?ui`<details class="review-original-basis"><summary>查看原运行的判定依据</summary>${basis}</details>`:''}`;
}
function resultMethodDetails(result){
 ensureReviewContext(result);
 // Reset against the actual loaded result, after any earlier view's queued toggle events.
 if(resultDisclosureSource!==result){resultDisclosureSource=result;state.resultDetailsOpen=false;state.resultEvaluationOpen=false;state.resultRunOpen=false;}
 return ui`<details class="result-method-details" ${state.resultDetailsOpen?'open':''}><summary><span>方法与评估</span><small>判定依据、独立测试与运行记录</small></summary><div class="result-decision-basis">${resultDecisionBasis(result)}</div>${resultEvaluationDetails(result)}<details class="result-run-details" ${state.resultRunOpen?'open':''}><summary><span>模型与运行信息</span><small>设置、耗时与执行版本</small></summary><div class="result-run-facts"><p>模型：${escapeHtml(modelLabelForId(result.model_binding?.model_id||'official_tabpfn3'))} · 特征：${escapeHtml(variants[state.variant]||state.variant)} · ${state.estimators} 个模型视图</p><p>模型准备 ${result.timings.prepare_seconds_excluding_heavy_imports.toFixed(2)} 秒，预测 ${result.timings.first_predict_seconds.toFixed(2)} 秒。</p>${Number.isFinite(result.timings.reference_read_seconds)?ui`<p>读取已标记参考与缓存特征 ${(result.timings.reference_read_seconds*1000).toFixed(1)} ms</p>`:''}${renderFeatureColumnsFact(result)}${renderRuntimeResult(result.runtime)}<p>执行指纹</p><p class="code">${escapeHtml(result.execution_fingerprint)}</p></div></details></details>`;
}
function renderResultContext(){
 const result=state.result,row=currentResultRow(result),atomic=result.query_row_mapping?.find(r=>r.row_id===row.sample_id);
 const ordered=rankResultClasses(result,row).slice(0,3);
 const record=state.records.find(r=>r.sample_id===(atomic?.sample_id||row.sample_id));
 const canRank=state.job?.mode==='query'&&state.job.status==='succeeded'&&dataset().entity==='molecule'&&!!record?.carbon_rows?.length;
 const search=dataset().reference_search;
 const scoped=search&&state.job?.mode==='query'&&state.job.status==='succeeded'&&!!record?.carbon_rows?.length;
 const structural=result.target_kind==='multilabel';
 const needsValidation=scoped&&structural&&result.decisions?.configuration?.method!=='official';
 const alternate=needsValidation&&dataset().fragment_preparation?.context_per_sign&&!dataset().fragment_preparation.independent_holdout&&state.selected.length<=16&&fragmentValidationDataset();
 const scopeButton=!scoped?'':alternate?ui`<div class="result-reference-prerequisite"><p>当前参考只有预测用数据。可用系统验证参考保留本次目标和谱表，重新运行并筛选候选库。</p><button class="text-button" data-action="fragment-use-validation-reference">用系统验证参考运行并筛选</button></div>`:needsValidation?ui`<div class="result-reference-prerequisite">
 <p>合并检索前先运行官方阈值优化。</p>
 <button class="text-button" data-action="reference-configure-validation">打开判定设置 →</button></div>`:
 ui`<button class="result-reference-link scope-search-action" data-action="result-scope-search">${ordered[0]?.id==='OTHER'?tx('检索 OTHER 参考库'):tx('检索候选参考库')}<span>${ordered[0]?.id==='OTHER'?tx('仅 OTHER · 覆盖有限'):search.kind==='fragment'?tx('按验证达标的阳性片段选库'):search.kind==='structure'?tx('合并检索验证达标的阳性目标'):search.kind==='atomic'?ui`每峰前 ${Math.min(search.top,result.classes.length)} 个候选环境`:ui`默认前 ${Math.min(search.top,result.classes.length)} 类 →`}</span></button>`;
 return ui`<aside class="aside-plan result-context"><div class="plan-scroll"><h2>${atomic?tx('当前碳峰'):tx('当前样品')}</h2><p class="result-context-id">${escapeHtml(atomic?.sample_id||row.sample_id)}</p>${atomic?`<p class="result-current-peak">δC ${atomic.delta_c_ppm.toFixed(3)} ppm</p>`:''}${record?ui`<p class="result-observation-count">${record.carbon_rows.length} 条碳观测 · ${record.proton_rows.length} 条氢关联观测</p>`:''}<section><h3>本次判断范围</h3><p>${escapeHtml(uiDatasetTitle(dataset()))}</p><p>${result.classes.length} 个${result.target_kind==='multilabel'?tx('结构目标'):tx('候选类别')}</p></section><section><h3>${isAtomic()?tx('核查局部环境'):tx('核查参考结构与NMR')}</h3>${scopeButton}${scoped&&structural&&!needsValidation&&reviewView.active?tx('<p class="input-hint">合并检索依据原运行判定。</p>'):''}${isAtomic()||needsValidation?'':tx('<p class="input-hint">打开已知参考的结构和谱表，核查这次预测。</p>')}${dataset().entity==='carbon_resonance'?tx('<p class="input-hint">主屏显示所选类别的局部环境示意，中心碳已标出。</p>'):ordered.map(r=>{
  const rank=canRank&&r.id!==scopeRemainder;
  return ui`<button class="result-reference-link" data-action="${rank?'result-carbon-reference':'result-reference'}" data-value="${escapeHtml(r.id)}">${escapeHtml(classLabel(r.id))}<span>${rank?tx('按碳谱找参考 →'):tx('查看参考 →')}</span></button>`;
 }).join('')}</section><details class="result-setting-details"><summary>已保存任务与来源</summary>${renderPlanControls()}<p>特征：${escapeHtml(variants[state.variant])}</p><p>模型：${escapeHtml(modelLabelForId(result.model_binding?.model_id||'official_tabpfn3'))}</p><p>参考数据：${escapeHtml(uiMessage(dataset().source_domain))}</p><a class="inline-link" href="/api/jobs/${state.job.id}/csv" download>下载原预测 CSV ↓</a></details></div><div class="plan-footer"><div class="next-analysis-actions"><button class="primary" data-action="fresh-analysis">分析新样品 →</button><button class="quiet" data-action="new-analysis">调整本次输入</button></div><p>参考结构用于核查，不等于已鉴定出未知样品的完整结构。</p></div></aside>`;
}
document.addEventListener('change',event=>{
 if(event.target.id!=='result-sample-picker')return;
 state.sample=Number(event.target.value);render();
});
document.addEventListener('toggle',event=>{
 if(!event.target.isConnected)return;
 for(const [className,key] of [['result-method-details','resultDetailsOpen'],['result-evaluation-details','resultEvaluationOpen'],['result-run-details','resultRunOpen']]){
  if(event.target.classList?.contains(className))state[key]=event.target.open;
 }
},true);
// Native toggle is queued. Preserve a user's summary click before another
// synchronous render (e.g. changing language) can recreate the old open state.
document.addEventListener('click',event=>{
 const summary=event.target.closest?.('summary'),host=summary?.parentElement;
 if(!host?.isConnected||resultDisclosureSource!==state.result||state.view!=='workbench'||state.step!==4||event.defaultPrevented)return;
 for(const [className,key] of [['result-method-details','resultDetailsOpen'],['result-evaluation-details','resultEvaluationOpen'],['result-run-details','resultRunOpen']]){
  if(host.classList.contains(className))state[key]=!host.open;
 }
},true);
