/* UI_LOCALE_V1 */
'use strict';

const adaptiveDefaults={kind:'context_quantile_v1',c_bins:32,h_bins:32,hsqc_c_bins:16,hsqc_h_bins:16};
function validFeatureRecipe(recipe){return recipe?.kind==='manual_bins_v1'?validManualFeatureRecipe(recipe):recipe==null||typeof recipe==='object'&&Object.keys(recipe).sort().join(',')===Object.keys(adaptiveDefaults).sort().join(',')&&recipe.kind===adaptiveDefaults.kind&&['c_bins','h_bins','hsqc_c_bins','hsqc_h_bins'].every(k=>Number.isInteger(recipe[k])&&recipe[k]>=2&&recipe[k]<=(k.startsWith('hsqc_')?32:64));}
function featureRecipeLabel(recipe=null){return recipe?.kind==='manual_bins_v1'?tx('手动网格分箱'):recipe?tx('Context分位数分箱（实验）'):tx('归档固定网格（默认）');}
function adaptiveFeatureAvailable(){
 const task=dataset();
 return task?.entity==='molecule'&&!task.fragment_preparation?.context_per_sign&&state.selected.length<=(task.target_kind==='multilabel'?16:160);
}
function featureRecipeIssues(){
 const errors=[];if(!validFeatureRecipe(state.feature_recipe))errors.push(tx('动态分箱参数无效，请调整配置。'));
 if(state.feature_recipe&&(dataset()?.entity!=='molecule'||dataset()?.fragment_preparation?.context_per_sign||state.feature_recipe.kind!=='manual_bins_v1'&&!adaptiveFeatureAvailable()))errors.push(tx('该分箱方案不支持当前任务'));
 return errors;
}
function adaptiveMaximumColumns(recipe){return 6*(recipe.c_bins+2)+recipe.h_bins+2+(recipe.hsqc_c_bins+2)*(recipe.hsqc_h_bins+2)+20;}
function renderFeatureRecipeControls(locked){
 if(dataset()?.fragment_preparation?.context_per_sign&&!state.feature_recipe)return ui`<div class="plan-row"><span>特征方案</span><strong>归档固定网格（默认）</strong></div>`;
 if(state.feature_recipe?.kind==='manual_bins_v1')return renderManualRecipeControls(locked);
 const recipe=state.feature_recipe,available=adaptiveFeatureAvailable();
 const fields=[['c_bins','¹³C分箱数'],['h_bins','¹H分箱数'],['hsqc_c_bins','HSQC碳轴分箱数'],['hsqc_h_bins','HSQC氢轴分箱数']];
 return ui`<section class="adaptive-controls"><label for="feature-recipe-kind">分箱方式<select id="feature-recipe-kind" ${locked?'disabled':''}><option value="fixed" ${!recipe?'selected':''}>归档固定网格（默认）</option><option value="manual" ${dataset()?.entity!=='molecule'?'disabled':''}>手动网格分箱</option><option value="adaptive" ${recipe?'selected':''} ${!available&&!recipe?'disabled':''}>Context分位数分箱（实验）</option></select></label>${recipe?ui`<div class="adaptive-counts">${fields.map(([key,label])=>ui`<label>${tx(label)}<select data-adaptive-count="${key}" ${locked?'disabled':''}>${[2,4,8,16,32,...(!key.startsWith('hsqc_')?[64]:[])].map(n=>`<option value="${n}" ${recipe[key]===n?'selected':''}>${n}</option>`).join('')}</select></label>`).join('')}</div>${isMultilabel()?ui`<p class="analysis-help">每个目标用自己有标签的参考谱确定边界。未知谱、校准谱和评估谱沿用对应边界。</p><p class="analysis-help">最多 ${adaptiveMaximumColumns(recipe)} 列；重复分位点合并后可能减少。</p>`:ui`<p class="analysis-help">最多 ${adaptiveMaximumColumns(recipe)} 列；重复分位点合并后可能减少。仅用已选Context拟合，校准、评估和未知谱复用同一边界；边界与特征列随结果保存。</p>`}`:''}</section>`;
}
function renderAdaptiveFeatureResult(result){
 if(result.target_kind==='multilabel'&&result.feature_recipe)return renderStructuralFeatureResult(result);
 if(result.feature_recipe?.configuration.kind==='manual_bins_v1')return renderManualFeatureResult(result);
 const fitted=result.feature_recipe;if(!fitted)return '';
 const axes=fitted.protocol.axes,config=fitted.configuration;
 return ui`<section class="adaptive-feature-result"><h3>本次动态分箱</h3><p>仅使用 ${fitted.context_cache.context_rows} 条Context谱确定边界。${fitted.context_cache.reused?tx('本次复用已保存的分箱与Context特征。'):tx('本次首次生成并保存分箱与Context特征。')}</p><p>${fitted.protocol.features} 个原始特征列，模型实际使用 ${result.feature_state.retained_columns} 列。未知谱未重新拟合边界。</p><div class="table-scroll"><table><thead><tr><th>观测轴</th><th>目标箱数</th><th>实际范围内箱数</th></tr></thead><tbody>${[['c','c_bins','¹³C'],['h','h_bins','¹H'],['hsqc_c','hsqc_c_bins','HSQC δC'],['hsqc_h','hsqc_h_bins','HSQC δH']].map(([axis,key,label])=>`<tr><td>${label}</td><td>${config[key]}</td><td>${axes[axis].length-1}</td></tr>`).join('')}</tbody></table></div><p>各轴另设上下溢出箱；左闭右开，C_TYPE包含未知类型。完整政策与有序列定义可展开核查。</p><details><summary>查看分箱边界与特征列</summary><pre>${escapeHtml(JSON.stringify(fitted.protocol,null,2))}</pre></details></section>`;
}
document.addEventListener('change',event=>{
 const el=event.target;
 if(el.id!=='feature-recipe-kind'&&!el.dataset.adaptiveCount)return;
 if(state.step>=3||state.submitBusy)return;
 if(el.id==='feature-recipe-kind'){if(state.feature_recipe?.kind==='manual_bins_v1')manualEditor.choice=structuredClone(state.feature_recipe);else if(state.feature_recipe)analysisView.adaptiveChoice={...state.feature_recipe};if(el.value==='manual'){render();openManualFeatures();return;}if(el.value==='adaptive')state.feature_recipe={...(analysisView.adaptiveChoice||adaptiveDefaults)};else state.feature_recipe=null;}
 else if(state.feature_recipe)state.feature_recipe={...state.feature_recipe,[el.dataset.adaptiveCount]:Number(el.value)};
 invalidate();render();
});

const analysisView={key:'',methods:false,source:false,custom:false,management:false,targetReference:false};
const predictionOnlyMessage='部分骨架只在原留出集有参考。此任务仅可预测，不能校准或评估。';
UI_EN[predictionOnlyMessage]='Some scaffold references come from the original holdout. This task supports prediction only.';
function analysisKey(){return state.case+':'+(state.step===3?state.job?.id||'running':'editing')+':'+(state.analysisEpoch||0);}
function analysisSettingsIssues(){
 const errors=[...taskKindIssues(),...featureRecipeIssues()];if(modelChoiceIssue())errors.push(modelChoiceIssue());
 if(!Number.isInteger(state.context_per_class)||state.context_per_class<0||state.context_per_class>1000000)errors.push(tx('每类参考数须为 0 至 1000000 的整数；0 表示全部可用参考'));
 if(!isMultilabel()){
  if(!isMultilabel()&&state.selected.length>160&&state.class_strategy!=='manyclass')errors.push(tx('所选类别超过160类，请明确选择ManyClass扩展。'));
  if(state.selected.length>584)errors.push(tx('当前官方路径最多验证584类，请减少候选类别。'));

 }
 if(!probabilityMethodReady())errors.push(...calibrationAvailability().reasons);
 if(!decisionMethodReady())errors.push(tx('结构判定线无效或校准预算超限，请调整判定设置。'));
 if(state.selectionInfo?.prediction_only&&(state.mode!=='query'||state.decision?.method==='official'||(state.probability_method&&state.probability_method!=='raw')))errors.push(tx(predictionOnlyMessage));
 return errors;
}
function analysisSettingsReady(){return !analysisSettingsIssues().length;}
function analysisPlanProblem(){
 if(state.unresolvedPlanRef)return {title:tx('来源任务尚未恢复'),body:state.planRestoreError||tx('请检查原任务，或明确选择临时配置后继续。'),kind:'error',view:'plans',label:tx('检查来源任务')};
 if(currentPlanReference()&&state.activePlan?.readiness?.ready===false)return {title:tx('原任务版本需要更新'),body:state.activePlan.readiness.blockers.join('；'),kind:'error',action:'plan-save-current',label:tx('保存当前任务的新版本')};
 return null;
}
function analysisStatus(){
 if(taskKindPending)return {title:tx('正在切换任务类型…'),body:'',kind:'pending'};
 if(state.selected.length<minimumTargets())return {title:isMultilabel()?tx('先选择结构目标'):tx('先选择候选类别'),body:isMultilabel()?tx('至少选择一个需要判断的结构目标。'):tx('至少选择两个候选类别，模型只在选定范围内判断。'),kind:'pending'};
 if(state.step<=2){
  const info=state.selectionInfo;
  if(info&&!info.ready)return {title:info.error?tx('参考检查未完成'):tx('参考任务尚未就绪'),body:info.reason||info.error||tx('请处理参考与特征后继续。'),kind:'error',action:'analysis-recheck',label:tx('重新检查参考')};
 }
 const issues=analysisSettingsIssues();
 if(issues.length)return {title:tx('分析设置需要调整'),body:issues.join('；'),kind:'error',action:'analysis-open-methods',label:tx('调整模型与方法')};
 if(state.step===1){
  const info=state.selectionInfo;
  if(!info)return {title:tx('正在核对参考与特征'),body:tx('读取已准备的任务索引。'),kind:'pending'};
  return {title:tx('可以输入 NMR'),body:info.prediction_only?tx(predictionOnlyMessage):isMultilabel()?tx('所选目标分别判断，可同时提示含有。'):tx('仅在所选类别之间判断；范围外不会自动并入OTHER。'),kind:'ready'};
 }
 if(state.mode==='query'&&!state.records.length)return {title:tx('先添加样品谱表'),body:tx('录入或粘贴可观测NMR，无需提供未知结构。'),kind:'pending'};
 if(state.mode==='query'&&isAtomic()&&!atomicTotal())return {title:tx('选择需要预测的碳峰'),body:tx('在峰图或表格中勾选符合当前类型的目标碳峰，再检查输入。'),kind:'pending'};
 if(analysisPlanProblem())return analysisPlanProblem();
 if(inputCheck)return {title:tx('正在检查输入'),body:tx('正在核对谱表、参考版本与模型条件。'),kind:'pending'};
 if(state.error)return {title:tx('输入检查尚未通过'),body:tx('请按输入区的具体提示修正后重新检查。'),kind:'error'};
 const model=selectedModelAsset();
 if(state.preview&&state.preview.model_ready===false)return {title:tx('输入通过，模型尚未就绪'),body:state.preview.model_blockers?.join('；')||model.reason,kind:'error',view:'methods',label:tx('查看模型状态')};
 if(!state.preview)return {title:tx('等待输入检查'),body:tx('先核对谱表与参考。检查不会运行模型或拟合校准器。'),kind:'pending'};
 if(!state.preview.ready)return {title:tx('暂不能开始分析'),body:tx('请检查输入区或模型状态中的提示。'),kind:'error'};
 return {title:tx('可以开始本地分析'),body:state.mode==='evaluation'?ui`将使用 ${state.preview.input_count} 条独立测试输入，不用测试答案调整方法。`:ui`已检查 ${state.records.length} 个样品${isAtomic()?'、'+state.preview.input_count+tx('个目标碳峰'):''}。结果及原始输入将另存到本机。`,kind:'ready'};
}
function renderAnalysisReadiness(){const r=analysisStatus();return `<div class="analysis-status ${r.kind}" role="status"><b>${r.title}</b><p>${escapeHtml(uiMessage(r.body))}</p>${r.action?`<button class="text-button" data-action="${r.action}">${r.label} →</button>`:r.view?`<button class="text-button" data-view="${r.view}">${r.label} →</button>`:''}</div>`;}
function updateAnalysisReadiness(){
 const panel=document.getElementById('analysis-readiness');if(!panel)return;
 const html=renderAnalysisReadiness();if(panel.dataset.html!==html){panel.innerHTML=html;panel.dataset.html=html;}
 const summary=document.querySelector('.analysis-method-summary'),summaryHtml=renderAnalysisMethodSummary();if(summary&&summary.innerHTML!==summaryHtml)summary.innerHTML=summaryHtml;
 const button=document.getElementById('start-run');if(button)button.disabled=!state.preview?.ready||state.submitBusy||!analysisSettingsReady();
}
function renderInputFeedback(){
 if(state.error)return `<div class="error-box" role="alert">${escapeHtml(uiMessage(state.error))}</div>`;
 const report=state.preview;
 if(!report?.ready)return renderModelBlockers();
 if(state.mode==='evaluation')return ui`<div class="validation-box">✓ ${report.input_count} 行独立评估输入检查通过。</div>`;
 if(isAtomic())return ui`<div class="validation-box">✓ ${report.input_count} 个目标碳峰检查通过，可开始本地分析。</div>`;
 if(isMultilabel()&&state.selected.length===412)return ui`<div class="validation-box">✓ 输入检查通过。全部 412 个片段逐项运行，本机可能需要较长时间。</div>`;
 const output=isMultilabel()?tx('目标'):tx('类别');
 return ui`<div class="validation-box">✓ ${report.input_count} 个样品检查通过 · ${state.selected.length} 个输出${output}</div>`;
}
function updateInputCheckPresentation(){
 updateAnalysisReadiness();
 const feedback=document.getElementById('analysis-input-feedback');
 if(feedback)feedback.innerHTML=renderInputFeedback();
 const footer=document.getElementById('analysis-footer');
 if(!footer)return;
 const keepFocus=footer.contains(document.activeElement);
 footer.innerHTML=renderAnalysisAction();
 if(keepFocus)footer.querySelector('button:not(:disabled)')?.focus({preventScroll:true});
}
function renderAnalysisMethodSummary(){
 const fallback=isMultilabel()&&state.decision?.method==='official'?state.selected.filter(t=>{const s=dataset()?.preflight?.label_support?.calibration?.[t];return !s||s.positive_groups<2||s.negative_groups<2;}).length:0;
 return ui`<h3>当前方法</h3><p>${escapeHtml(selectedModelLabel())} · ${tx('本机计算')}</p><p>${featureRecipeLabel(state.feature_recipe)} · ${escapeHtml(variants[state.variant])}${state.estimators>1?' · '+state.estimators+tx('个模型视图'):''}</p><p>${state.probability_method==='official_temperature'?tx('官方温度校准'):tx('原始模型概率')} · ${analysisDecisionSummary()}</p>${fallback?ui`<p class="analysis-method-note">${fallback}个目标的校准参考组不足，将保留50%判定线。</p>`:''}`;
}
function analysisDecisionSummary(){
 const d=state.decision;
 if(!isMultilabel())return tx('候选类别排序');
 if(!d)return tx('仅输出各目标概率');
 if(d.method==='fixed')return Number.isFinite(d.threshold)&&d.threshold>=0&&d.threshold<=1?tx('达到 ')+formatProbability(d.threshold)+tx(' 提示含有'):tx('判定线待修正');
 return tx('逐目标校准判定线');
}
function renderAnalysisModelControls(){
 const locked=state.step>=3||state.submitBusy;
 const modalities={full:'¹³C · 碳类型 · ¹H · HSQC',no_c_type_full:'¹³C · ¹H · HSQC',no_hsqc:'¹³C · 碳类型 · ¹H',c_shift_only:'¹³C',hsqc_only:'HSQC'};
 return ui`<section class="analysis-model-controls quick-settings" aria-label="运行设置"><div class="quick-modality"><label for="feature-variant">输入模态<select id="feature-variant" ${locked?'disabled':''}>${Object.entries(variants).map(([k,v])=>`<option value="${k}" ${state.variant===k?'selected':''}>${v}</option>`).join('')}</select></label><p class="analysis-help modality-description">${escapeHtml(uiMessage(modalities[state.variant]))}</p></div>${renderModelSelector(locked)}${renderContextControls(locked)}</section><div id="context-usage">${renderContextUsage()}</div>`;
}
function renderAnalysisMethods(){
 const locked=state.step>=3||state.submitBusy;
 return ui`<details id="analysis-methods" data-analysis-key="${escapeHtml(analysisView.key)}" class="analysis-disclosure" ${analysisView.methods?'open':''}><summary><b>${locked?tx('特征、模型与方法'):tx('更多运行参数与后处理')}</b></summary><div class="analysis-disclosure-body"><div class="plan-settings"><label>集成视图<select id="estimators" ${locked?'disabled':''}>${[1,2,4,8,10].map(n=>ui`<option value="${n}" ${n===state.estimators?'selected':''}>${n} 个模型视图</option>`).join('')}</select></label></div>${renderFeatureRecipeControls(locked)}${!isMultilabel()?ui`<div class="plan-settings"><label>类别处理<select id="class-strategy" ${locked?'disabled':''}><option value="native" ${state.class_strategy==='native'?'selected':''}>原生 · 至多160类</option><option value="manyclass" ${state.class_strategy==='manyclass'?'selected':''}>ManyClass · 扩展至584类</option></select></label>${state.class_strategy==='manyclass'?ui`<label>ManyClass编码行<select id="code-rows" ${locked?'disabled':''}>${[4,8,16].map(n=>`<option value="${n}" ${n===state.code_rows?'selected':''}>${n}</option>`).join('')}</select></label>`:''}</div><p class="analysis-help">可用参考 ${countRole('context')} 条 · 本次选用 ${selectedContextCount()} 条${state.selected.length>160?ui` · ManyClass ${state.code_rows} 个编码行`:''}</p>`:''}${renderProbabilityMethod()}${renderDecisionMethod()}<button class="text-button" data-view="methods">查看全部模型与方法状态 →</button></div></details>`;
}
function renderAnalysisSource(){
 const d=dataset();
 return ui`<details id="analysis-source" class="analysis-disclosure" ${analysisView.source?'open':''}><summary><b>参考来源与划分</b><span>查看</span></summary><div class="analysis-disclosure-body"><h3>${escapeHtml(uiDatasetTitle(d))}</h3><p class="analysis-help">${d.formal584?tx('历史冻结的训练与原验证'):d.custom?tx('用户导入的参考快照'):d.corpus_task?tx('COCONUT 全库参考'):tx('已安装的来源样本快照')}</p>${renderHistoricalScaffoldSource(d)}${categoryLayoutSourceFact(d)}<div class="plan-row"><span>用于校准的参考</span><strong>${countRole('calibration')} 条</strong></div><div class="plan-row"><span>留出用于测试的参考</span><strong>${countRole('evaluation')} 条</strong></div><p class="analysis-help">按父分子结构组隔离。校准参考用于准备后处理，独立测试只用于报告表现，不是当前未知样品的准确率。</p>${d.formal584?tx('<p class="analysis-source-note">原验证曾用于历史模型选择，不能作为独立评估；1类骨架图未通过化学校验，OTHER没有单一结构。</p>'):''}<p class="analysis-help">${escapeHtml(uiMessage(d.source_domain))}${d.custom?tx(' · 来源由导入者声明'):tx(' · 当前调用证据不代表实验谱泛化验证')}</p><button class="text-button" data-view="datasets">查看参考数据库 →</button></div></details>`;
}
function renderAnalysisTargets(compact=false){
 const expanded=!compact&&state.selected.length<=4;
 const counts=compact?ui`<b>${state.selected.length}</b> ${isMultilabel()?tx('结构目标'):tx('候选类别')} <span aria-hidden="true">·</span> <b class="scope-context-total">${selectedContextCount().toLocaleString(uiLocaleTag())}</b> ${isMultilabel()?tx('单目标最多参考谱'):tx('所用参考谱')}`:'';
 return ui`<section class="analysis-scope ${compact?'compact':''}"><div class="analysis-scope-counts" ${compact?'hidden':''}><div><strong>${state.selected.length}</strong><span>${isMultilabel()?tx('结构目标'):tx('候选类别')}</span></div><div><strong>${selectedContextCount()}</strong><span>${isMultilabel()?tx('单目标最多参考谱'):tx('所用参考谱')}</span></div></div><p class="analysis-domain" ${compact?'hidden':''}>${escapeHtml(uiMessage(dataset().source_domain))}${dataset().custom?tx(' · 导入者声明'):''}</p><details class="analysis-targets" ${expanded?'open':''}><summary>${compact?counts:ui`本次判断范围 <span>${expanded?'':tx('展开全部目标')}</span>`}</summary><ul class="target-list">${state.selected.map(id=>{const label=classLabel(id),text=label===id&&id.length>24?id.slice(0,16)+'…':label;return `<li><span title="${escapeHtml(id)}">${escapeHtml(text)}</span>${state.step<3?ui`<button ${dataset().comparison||dataset().corpus_task?.space==='coconut_taxonomy'?'hidden':''} data-action="remove-target" data-value="${escapeHtml(id)}" aria-label="移除${escapeHtml(label)}" ${state.submitBusy?'disabled':''}>×</button>`:''}</li>`;}).join('')}</ul></details></section>`;
}
function renderAnalysisAction(){
 if(taskKindPending)return tx('<button class="primary" disabled>正在切换任务类型…</button>');
 if(state.step===1)return ui`<button class="primary" data-action="to-input" ${state.selected.length<minimumTargets()||!state.selectionInfo?.ready||!analysisSettingsReady()?'disabled':''}>下一步 · 输入 NMR →</button>`;
 if(state.step!==2)return tx('<p>可以离开页面，稍后从运行记录继续查看。</p>');
 if(state.submitBusy)return tx('<button id="start-run" class="primary" disabled>正在登记运行…</button>');
 if(!state.selectionInfo?.ready)return tx('<button class="primary" disabled>等待参考检查通过</button>');
 if(!analysisSettingsReady())return tx('<button class="primary" data-action="analysis-open-methods">先调整分析设置 →</button>');
 if(state.mode==='query'&&!state.records.length)return tx('<button class="primary" disabled>运行预测</button>');
 if(state.mode==='query'&&isAtomic()&&!atomicTotal())return tx('<button id="atomic-check-button" class="primary" data-action="check-input" disabled>先选择目标碳峰</button>');
 const problem=analysisPlanProblem();
 if(problem)return problem.action?`<button class="primary" data-action="${problem.action}">${problem.label} →</button>`:`<button class="primary" data-view="${problem.view}">${problem.label} →</button>`;
 const id=isAtomic()&&state.mode==='query'?'atomic-check-button':'analysis-check-button';
 if(inputCheck)return ui`<button id="${id}" class="primary" data-action="check-input" aria-busy="true" disabled>正在检查输入…</button><button class="text-button" data-action="cancel-input-check">取消检查</button>`;
 if(!state.preview)return ui`<button class="primary" data-action="check-and-run">${state.error?tx('重新检查并运行'):tx('检查并运行')} →</button><button id="${id}" class="text-button" data-action="check-input">只检查输入</button><p>自动检查通过后，使用当前设置在本机运行。</p>`;
 return ui`<button id="start-run" class="primary" data-action="start-run" ${!state.preview.ready?'disabled':''}>开始本地分析 →</button><p>${state.preview.ready?tx('检查已通过，由你确认开始；结果独立保存在本机。'):tx('暂不能运行，请先处理上方提示。')}</p>`;
}
const activeRunStates=['queued','running','cancelling'];
const pendingRunCancellations=new Set();

function runCancellationPending(job){return pendingRunCancellations.has(job.id)||job.status==='cancelling';}

function runPhase(job){
 const phase=job.progress?.stage;
 const stopped=['failed','cancelled','interrupted'].includes(job.status);
 const step=({checking:0,encoding_features:1,fitting_features:1,preparing_model:1,calibrating:1,thresholding:1,predicting:2,retrying_cpu:2,saving:3,complete:3})[phase]??-1;
 if(job.status==='succeeded')return {step:4,title:tx('计算已完成')};
 if(stopped||job.status==='cancelling')return {step,title:statusLabels[job.status],stopped:true};
 if(job.status==='queued')return {step:-1,title:tx('等待本机计算'),detail:tx('运行已登记。本机按队列顺序处理。')};
 const phases={
  checking:[tx('正在核对输入和参考'),tx('检查谱表、任务版本和已准备的参考索引。')],
  encoding_features:[tx('正在生成输入特征'),tx('按本次分析的特征协议处理谱表。')],
  fitting_features:[tx('正在准备分箱'),tx('使用所选 Context 确定边界或读取已保存的状态。')],
  preparing_model:[tx('正在准备本机模型'),tx('读取所选权重并准备本次预测所需的参考。')],
  calibrating:[tx('正在准备温度校准'),tx('使用独立的校准谱确定或复用温度。')],
  thresholding:[tx('正在准备目标判定线'),tx('使用独立的校准谱选择或复用判定线。')],
  predicting:[tx('正在计算预测')],
  retrying_cpu:[tx('正在改用 CPU 重新运行')],
  saving:[tx('正在保存预测结果')],
  complete:[tx('正在确认已保存的结果')]
 };
 const [title,detail]=phases[phase]||[tx('正在启动本机运行')];
 return {step,title,detail};
}

function renderRunProgress(job){
 const {step,title,detail,stopped}=runPhase(job),p=job.progress;
 let scope='';
 if(job.status==='running'&&p?.target_total&&p.target_index>0&&job.targets.includes(p.target_id)){
  scope=ui`<p class="run-counter">目标 ${p.target_index} / ${p.target_total} · ${escapeHtml(classLabel(p.target_id))}</p>`;
 }
 if(job.status==='running'&&p?.stage==='predicting'&&Number.isInteger(p.code_rows_total)&&p.code_rows_total>0&&Number.isInteger(p.code_rows_completed)&&p.code_rows_completed>=0&&p.code_rows_completed<=p.code_rows_total){
  scope+=ui`<p class="run-counter">ManyClass 已完成 ${p.code_rows_completed} / ${p.code_rows_total} 个编码行</p><progress max="${p.code_rows_total}" value="${p.code_rows_completed}" aria-label="ManyClass 编码行进度"></progress>`;
 }
 const stages=[tx('检查输入和数据'),tx('准备特征与模型'),tx('执行预测'),tx('保存运行结果')];
 return `<div class="run-activity"><h3>${title}</h3>${detail?`<p>${detail}</p>`:''}${scope}</div>
 <ol class="timeline run-timeline">${stages.map((name,index)=>`<li class="${index<step?'done':index===step?stopped?'stopped':'active':''}" ${index===step?'aria-current="step"':''}><span class="timeline-marker" aria-hidden="true">${index<step?'✓':index+1}</span><b>${name}</b></li>`).join('')}</ol>`;
}

function renderRunClock(job){
 const elapsed=Math.max(0,Math.round((job.finished_at||Date.now()/1000)-(job.started_at||job.created_at)));
 return ui`<span>${job.started_at?tx('运行用时'):tx('等待用时')}</span><b>${elapsed} 秒</b>`;
}

function renderRunInput(job){
 if(job.mode==='evaluation')return ui`<span>${job.input_count} 条独立测试输入</span>`;
 const count=isAtomic()?state.records.length:job.input_count;
 const sample=count===1&&state.records[0]?.sample_id;
 const peaks=isAtomic()?ui`<span>${job.input_count} 个目标碳峰</span>`:'';
 return ui`<span>${count} 个样品${sample?` · <b>${escapeHtml(sample)}</b>`:''}</span>${peaks}`;
}

function renderRun(){
 const job=state.job;if(!job)return tx('<p>尚未提交运行。</p>');
 const active=activeRunStates.includes(job.status),readError=state.resultReadError?.job_id===job.id;
 const error=active||job.status==='succeeded'?'':job.error||(job.status==='cancelled'?tx('运行已取消，未发布预测结果。'):tx('该运行未正常结束，请检查后重试。'));
 return ui`<section class="run-stage" data-job-id="${escapeHtml(job.id)}">
 <header class="run-header"><div><h2>${escapeHtml(uiDatasetTitle(job))}</h2><div class="run-input-summary">${renderRunInput(job)}</div></div><div class="run-clock">${renderRunClock(job)}</div></header>
 <div id="run-progress" role="status">${renderRunProgress(job)}</div>
 ${error?`<div class="error-box">${escapeHtml(uiMessage(error))}</div>`:''}${renderResultReadError(job)}
 <footer class="run-actions">${active?'':`<button class="${readError?'quiet':'primary'}" data-action="new-analysis">${readError?tx('返回输入'):tx('调整并重新分析')}</button>`}<button class="${active?'primary':'quiet'}" data-view="runs">查看运行记录</button>${active?ui`<button id="cancel-run" class="quiet" data-action="cancel-run" ${runCancellationPending(job)?'disabled':''}>${runCancellationPending(job)?tx('正在取消'):tx('取消本次运行')}</button>`:''}</footer>
 ${active?tx('<p class="run-continuity">可以离开工作台，稍后从运行记录打开这条分析。</p>'):''}</section>`;
}

function updateRunProgress(job){
 const panel=document.querySelector('.run-stage');
 if(!panel||panel.dataset.jobId!==job.id||!activeRunStates.includes(job.status))return false;
 const live=panel.querySelector('#run-progress'),markup=renderRunProgress(job);
 if(live.innerHTML!==markup)live.innerHTML=markup;
 const clock=panel.querySelector('.run-clock'),elapsed=renderRunClock(job);
 if(clock.innerHTML!==elapsed)clock.innerHTML=elapsed;
 const cancel=panel.querySelector('#cancel-run'),cancelling=runCancellationPending(job);
 if(cancel.disabled!==cancelling){
  cancel.disabled=cancelling;
  setUiText(cancel,cancelling?tx('正在取消'):tx('取消本次运行'));
 }
 return true;
}

async function cancelCurrentRun(){
 const job=state.job;
 if(!job||!activeRunStates.includes(job.status)||runCancellationPending(job))return;
 const intent=workspaceIntent;
 const current=()=>state.view==='workbench'&&state.step===3&&state.job?.id===job.id&&workspaceIntent===intent;
 pendingRunCancellations.add(job.id);
 updateRunProgress(job);
 try{
  const latest=await api(`/api/jobs/${job.id}/cancel`,{});
  if(!current())return;
  if(latest.status==='succeeded')return await openJob(job.id);
  state.job=latest;
  if(!updateRunProgress(latest))render();
 }finally{
  pendingRunCancellations.delete(job.id);
  if(current())updateRunProgress(state.job);
 }
}

function renderAnalysisSetup(){
 const d=dataset();
 return ui`<section class="editing-settings">
  ${renderAnalysisModelControls()}
  ${renderTaskKindControls()}
  <div class="task-runbar-status" id="analysis-readiness">${renderAnalysisReadiness()}</div>
  ${renderAnalysisTargets(true)}
  ${renderAnalysisMethods()}
  ${renderReferencePreset(d)}
 </section>`;
}
function renderReferencePreset(d){
 const search=d.reference_search;if(!search)return '';
 const lacksHoldout=d.fragment_preparation?.context_per_sign&&!d.fragment_preparation.independent_holdout;
 const alternate=lacksHoldout&&state.selected.length<=16&&fragmentValidationDataset();
 return alternate?ui`<button class="text-button reference-preset-action" data-action="fragment-use-validation-reference">用系统验证参考运行并筛选</button>`:'';
}
function syncAnalysisView(){
 const key=analysisKey();
 if(analysisView.key!==key){analysisView.key=key;analysisView.methods=false;analysisView.source=false;analysisView.targetReference=false;}
 else{const methods=document.getElementById('analysis-methods'),source=document.getElementById('analysis-source');if(methods?.dataset.analysisKey===key)analysisView.methods=methods.open;if(source)analysisView.source=source.open;}
}
function renderAnalysisPlan(){
 if(state.step===3)return ui`<aside class="aside-plan analysis-side"><div class="plan-scroll"><h2>运行配置</h2>${state.activePlan||state.unresolvedPlanRef?renderPlanControls():''}${renderAnalysisTargets()}<section class="analysis-method-summary">${renderAnalysisMethodSummary()}</section>${renderAnalysisMethods()}${renderAnalysisSource()}</div></aside>`;
 return ui`<aside class="aside-plan analysis-side editing-sidebar"><div class="plan-scroll">
  <h2>运行设置</h2>
  ${renderAnalysisSetup()}
  <details class="analysis-disclosure task-management" ${analysisView.management||state.unresolvedPlanRef?'open':''}>
   <summary><b>任务与名称</b></summary>
   <section class="analysis-name"><label class="page-form-label" for="task-title">本次运行名称</label><input id="task-title" class="task-title" value="${escapeHtml(uiDatasetTitle(state))}" maxlength="100" ${state.submitBusy?'readonly':''}></section>
   ${renderPlanControls()}
  </details>
  ${renderAnalysisSource()}
 </div><div class="plan-footer analysis-setup-actions" id="analysis-footer">${renderAnalysisAction()}</div></aside>`;
}
document.addEventListener('toggle',event=>{const el=event.target;if(el===document.getElementById('analysis-methods'))analysisView.methods=el.open;if(el===document.getElementById('analysis-source'))analysisView.source=el.open;if(el.isConnected&&el.matches('.custom-task-entry'))analysisView.custom=el.open;if(el.isConnected&&el.matches('.task-management'))analysisView.management=el.open;if(el.isConnected&&el.matches('.target-reference-disclosure'))analysisView.targetReference=el.open;},true);
window.handleAnalysisAction=async function(action){
 if(action==='analysis-open-methods'){const panel=document.getElementById('analysis-methods');if(panel){analysisView.methods=true;panel.open=true;panel.scrollIntoView({block:'nearest'});}return true;}
 if(action==='analysis-recheck'){await ensureSelection();updateAnalysisReadiness();return true;}return false;
};
