/* UI_LOCALE_V1 */
'use strict';
const decisionMetrics={f1:'F1',get balanced_accuracy(){return tx("平衡准确率");},get accuracy(){return tx("准确率");}};
function thresholdReferenceAvailable(d,targets){
 if(d?.target_kind!=='multilabel')return false;
 const support=d.preflight.label_support.calibration;
 const eligible=targets.map(id=>support[id]).filter(s=>s&&s.positive_groups>=2&&s.negative_groups>=2);
 return eligible.length>0&&eligible.every(s=>s.positive+s.negative<=512);
}
const thresholdStatus={get optimized(){return tx("独立校准完成");},get fixed_baseline_retained(){return tx("保留0.5基准");},get fallback_insufficient_support(){return tx("支持不足 · 保留0.5");},get fixed_by_user(){return tx("用户固定阈值");}};
function decisionLabel(value=state.decision){return !value?tx('仅输出概率'):value.method==='fixed'?ui`固定阈值 ${value.threshold}`:ui`官方逐目标阈值 · ${decisionMetrics[value.metric]||value.metric}`;}
function renderDecisionAside(result){const c=result.evaluation?.decision_comparison;return c&&c.selected.macro_f1!==null?ui`<span class="decision-aside-metric">Macro F1 · 固定 / 所选<br><b>${c.fixed_0_5.macro_f1.toFixed(4)} / ${c.selected.macro_f1.toFixed(4)}</b></span>`:'';}
function decisionMethodReady(){
 if(!state.decision)return true;
 if(!isMultilabel())return false;
 if(state.decision.method==='fixed')return Number.isFinite(state.decision.threshold)&&state.decision.threshold>=0&&state.decision.threshold<=1;
 return !state.selected.some(t=>{const s=dataset()?.preflight?.label_support?.calibration?.[t];return s&&s.positive_groups>=2&&s.negative_groups>=2&&s.positive+s.negative>512});
}
function renderDecisionHint(){
 if(!state.decision)return '';
 if(!decisionMethodReady())return tx('当前阈值无效或校准预算超限，请调整后继续。');
 if(state.decision.method==='fixed')return '';
 const fallback=state.selected.filter(t=>{const s=dataset()?.preflight?.label_support?.calibration?.[t];return !s||s.positive_groups<2||s.negative_groups<2;});
 return fallback.length?ui`${fallback.length} 个目标校准数据不足，保留 0.5。`:'';
}
function renderDecisionMethod(){
 if(!isMultilabel())return '';
 const d=state.decision,disabled=state.step>=3||state.submitBusy;
 return ui`<div class="decision-method"><label for="decision-method">阈值调整</label><select id="decision-method" ${disabled?'disabled':''}>${[['none',tx('关闭')],['fixed',tx('固定阈值')],['official',tx('官方阈值优化')]].map(([id,name])=>`<option value="${id}" ${(d?.method||'none')===id?'selected':''}>${name}</option>`).join('')}</select>${d?.method==='fixed'?ui`<label for="decision-threshold">检出阈值（0–1）</label><input id="decision-threshold" type="number" min="0" max="1" step="0.01" value="${Number.isFinite(d.threshold)?d.threshold:''}" ${disabled?'disabled':''}>`:d?.method==='official'?ui`<label for="decision-metric">优化指标</label><select id="decision-metric" ${disabled?'disabled':''}>${Object.entries(decisionMetrics).map(([id,name])=>`<option value="${id}" ${d.metric===id?'selected':''}>${name}</option>`).join('')}</select>`:''}<p id="decision-hint" class="input-hint">${renderDecisionHint()}</p></div>`;
}
function renderDecisionMethods(){return ui`<section class="method-section"><div><h2>结构事件判定</h2><p>从概率到检出状态，用户显式选择；默认只输出概率。</p></div><div class="method-list"><div class="method-item"><div><b>固定阈值与官方逐目标优化</b><small>独立结构事件 · 固定0–1阈值或按F1／准确率／平衡准确率优化。官方搜索只读Calibration，支持不足目标明确保留0.5。</small></div><span class="tag">已接入</span></div><div class="method-item"><div><b>概率与判定分开</b><small>判定不改写原始概率；独立评估比较固定0.5与所选策略，导出保留概率、阈值与0／1判定。</small></div></div></div></section>`;}
function thresholdExplanation(row){
 const text={optimized:tx('按独立参考谱选择'),fixed_baseline_retained:tx('调阈值未改善参考表现，沿用50%判定线'),fallback_insufficient_support:tx('含有或不含的参考组不足，使用50%判定线'),fixed_by_user:tx('由用户指定')};
 return (text[row.status]||row.status)+(row.reuse==='reused'?tx('；复用已保存的判定线'):'');
}
function renderThresholdSummary(result){
 const d=result.decisions;if(!d)return '';
 return ui`<section class="spectrum-panel threshold-report"><header><h3>判为含有的最低模型得分</h3><small>${escapeHtml(decisionLabel(d.configuration))}</small></header>
 <p class="input-hint">模型得分达到下列判定线，就提示含有该片段。未达到不能直接断言结构缺失。${d.configuration.method==='official'?tx('判定线只用单独留出的参考谱选择；含有／不含该片段的参考各至少2个结构组是运行门槛，不代表已经可靠。'):tx('固定阈值由用户指定，不使用校准参考拟合。')}</p>
 <div class="table-scroll"><table><thead><tr><th>结构目标</th><th>判为含有的最低得分</th><th>判定线怎样得到</th><th>调阈值用的参考（结构组）</th></tr></thead><tbody>${result.classes.map(id=>{const r=d.per_target[id];return `<tr><td>${escapeHtml(classLabel(id))}</td><td title="${r.threshold}">${(100*r.threshold).toFixed(1)}%</td><td>${escapeHtml(thresholdExplanation(r))}</td><td>${d.configuration.method==='fixed'?tx('未使用（用户指定）'):r.support?ui`含有 ${r.support.positive_groups} 组 · 不含 ${r.support.negative_groups} 组`:tx('未记录')}</td></tr>`}).join('')}</tbody></table></div>
 <details class="threshold-bindings"><summary>判定线的版本与来源</summary><p>按模型、Context、特征状态、参考快照、有序标签、方法指标、代码和实际依赖版本绑定。</p>${result.classes.map(id=>{const r=d.per_target[id];return r.artifact_id?`<p>${escapeHtml(classLabel(id))}<br><span class="code">${escapeHtml(r.artifact_id)}</span></p>`:''}).join('')}</details></section>`;
}
function renderDecisionEvaluation(result){
 const comparison=result.evaluation?.decision_comparison;
 if(!comparison)return '';
 return ui`<section class="spectrum-panel threshold-comparison"><header><h3>按判定线识别片段的表现</h3><small>${comparison.selected.known_label_pairs} 项已有标注</small></header>
 <p class="input-hint">比较统一用50%判定线与采用本次各目标判定线后的表现。F1综合考虑误报与漏报，范围0–1，越高越好；它不是“判对比例”。</p>
 <div class="table-scroll"><table><thead><tr><th>识别得分（F1）</th><th>统一用50%判定线<br><small>全部目标取相同数值</small></th><th>采用本次判定线<br><small>各目标数值见上方</small></th></tr></thead><tbody>${[['macro_f1',tx('各目标同等权重的平均（Macro F1）')],['micro_f1',tx('合并全部目标后计算（Micro F1）')]].map(([key,name])=>`<tr><td>${name}</td><td>${comparison.fixed_0_5[key]===null?tx('不可评分'):comparison.fixed_0_5[key].toFixed(4)}</td><td>${comparison.selected[key]===null?tx('不可评分'):comparison.selected[key].toFixed(4)}</td></tr>`).join('')}</tbody></table></div>
 <details class="result-metric-breakdown"><summary>查看各目标的误报与漏报情况</summary><div class="table-scroll"><table><thead><tr><th>目标</th><th>已有标注</th><th>缺少标注</th><th>测试参考</th><th>F1 · 统一50%</th><th>F1 · 本次判定线</th><th>判为含有时判对的比例<br><small>精确率 Precision</small></th><th>实际含有时被识别的比例<br><small>召回率 Recall</small></th></tr></thead><tbody>${result.classes.map(id=>{const m=result.evaluation.per_target[id],c=m.decision_comparison;return ui`<tr><td>${escapeHtml(classLabel(id))}</td><td>${m.known_rows} 条</td><td>${m.unknown_rows} 条</td><td>含有 ${c.selected.positive_rows} 条 · 不含 ${c.selected.negative_rows} 条</td>${[c.fixed_0_5.f1,c.selected.f1,c.selected.precision,c.selected.recall].map(v=>`<td>${v===null?tx('不可评分'):v.toFixed(4)}</td>`).join('')}</tr>`}).join('')}</tbody></table></div></details></section>`;
}
function renderStructuralDecisionBadge(result,row,id,index){
 const detected=row.decisions?.[index];
 if(detected==null)return '<span class="decision-badge" hidden></span>';
 const badge=detected?(result.manual_review?tx('达到手动判定线'):structuralTargetIsScaffold(id)?tx('模型支持骨架相符'):tx('模型提示含有')):tx('未达判定阈值');
 return `<span class="decision-badge ${detected?'detected':'not-detected'}">${badge}</span>`;
}
function renderStructuralDecisionThreshold(result,id){
 const threshold=result.decisions?.per_target[id]?.threshold;
 if(!Number.isFinite(threshold))return '<small class="event-threshold" hidden></small>';
 return ui`<small class="event-threshold" title="${threshold}">判定线 ${formatProbability(threshold)}</small>`;
}
function renderStructuralResultCard(result,row,id,i){
 const index=dataset().classes.findIndex(c=>c.id===id),target=dataset().classes[index];
 const scaffold=structuralTargetIsScaffold(id),label=escapeHtml(classLabel(id)),p=row.probabilities[i];
 return ui`<article data-result-column="${i}">
 <div class="event-target-heading"><h3 title="${escapeHtml(targetRuleLabel(target))}">${label}</h3>
 ${renderStructuralDecisionBadge(result,row,id,i)}</div>
 <div class="event-prediction">${renderStructuralResultRule(id)}<div class="event-score">
 <div class="event-probability"><span>${probabilityLabel(result)}</span><strong title="${p}">${formatProbability(p)}</strong></div>
 <meter min="0" max="1" value="${p}" aria-label="${label}模型得分"></meter>
 ${renderStructuralDecisionThreshold(result,id)}</div></div>
 <div class="event-reference-heading"><b>已知参考结构</b><button class="text-button" data-action="result-reference" data-value="${escapeHtml(id)}" aria-label="查看 ${label} 的参考谱">对照 NMR →</button></div>
 <img loading="lazy" class="event-reference-image" src="${depict(index)}&reference=1" alt="${label}的参考结构" title="${escapeHtml(scaffold?tx('高亮表示整个匹配骨架'):tx('高亮表示本次检查的片段'))}"></article>`;
}
const structuralResultView={key:null,page:0};
const structuralResultPageSize=12;
function structuralResultOrder(row){
 return row.probabilities.map((p,i)=>i).sort((a,b)=>row.probabilities[b]-row.probabilities[a]||a-b);
}
function renderStructuralResultWindow(result,row){
 const ordered=structuralResultOrder(row);
 if(result.classes.length<=16)return `<div class="event-structure-grid">${ordered.map(i=>renderStructuralResultCard(result,row,result.classes[i],i)).join('')}</div>`;
 const key=JSON.stringify([state.job.id,row.sample_id]);
 if(structuralResultView.key!==key)Object.assign(structuralResultView,{key,page:0});
 const start=structuralResultView.page*structuralResultPageSize;
 const shown=ordered.slice(start,start+structuralResultPageSize);
 return ui`<div class="target-pagination">
 <label for="structure-result-jump">定位片段</label><select id="structure-result-jump">
 <option value="">选择片段 ID</option>${result.classes.map((id,i)=>`<option value="${i}">${escapeHtml(classLabel(id))}</option>`).join('')}</select>
 <button data-structure-result-page="-1" ${start?'':'disabled'}>上一页</button>
 <span>${tx('按模型概率排列')} · ${start+1}–${start+shown.length} / ${ordered.length}</span>
 <button data-structure-result-page="1" ${start+shown.length<ordered.length?'':'disabled'}>下一页</button></div>
 <div class="event-structure-grid">${shown.map(i=>renderStructuralResultCard(result,row,result.classes[i],i)).join('')}</div>`;
}
function updateStructuralResultPage(change,jump){
 const section=document.querySelector('.event-structure-results');
 if(!section||!state.result)return;
 const result=manualDecisionView(state.result),row=currentResultRow(result);
 if(jump!=null){
  const rank=structuralResultOrder(row).indexOf(jump);
  if(rank<0)return;
  structuralResultView.page=Math.floor(rank/structuralResultPageSize);
 }else{
  const last=Math.ceil(result.classes.length/structuralResultPageSize)-1;
  structuralResultView.page=Math.min(last,Math.max(0,structuralResultView.page+change));
 }
 setUiHtml(section,()=>renderStructuralResultWindow(result,row));
 if(jump!=null){
  const picker=section.querySelector('#structure-result-jump');picker.value=String(jump);picker.focus();
 }else{
  const button=section.querySelector(`[data-structure-result-page="${change}"]`);
  (button.disabled?section.querySelector(`[data-structure-result-page="${-change}"]`):button).focus();
 }
}
function renderStructuralResults(original){
 const result=manualDecisionView(original),row=currentResultRow(result);
 return ui`${renderResultToolbar(result,renderDecisionReviewDownloads())}
 ${resultInterpretation(result,row)}<div class="result-review-status">${reviewIndicator()}</div>
 <section class="event-structure-results">${renderStructuralResultWindow(result,row)}</section>
 ${resultBatchOverview(result)}${resultMethodDetails(original)}`;
}
document.addEventListener('click',event=>{
 const button=event.target.closest('[data-structure-result-page]');
 if(button)updateStructuralResultPage(Number(button.dataset.structureResultPage),null);
});
document.addEventListener('change',event=>{
 if(event.target.id==='structure-result-jump'&&event.target.value!=='')updateStructuralResultPage(0,Number(event.target.value));
 if(state.step>=3||state.submitBusy)return;
 const el=event.target;
 if(el.id==='decision-method'){state.decision=el.value==='none'?null:el.value==='fixed'?{method:'fixed',threshold:.5}:{method:'official',metric:'f1'};invalidate();render();}
 if(el.id==='decision-metric'){state.decision={method:'official',metric:el.value};invalidate();render();}
});
document.addEventListener('input',event=>{
 if(event.target.id!=='decision-threshold'||state.step>=3||state.submitBusy)return;
 state.decision={method:'fixed',threshold:event.target.valueAsNumber};invalidate();
 document.querySelectorAll('#stage-content .validation-box').forEach(el=>el.remove());
 document.querySelectorAll('[data-action="start-run"]').forEach(el=>el.disabled=true);
 const hint=document.getElementById('decision-hint');if(hint)setUiText(hint,renderDecisionHint());updateSelectionStatus();
});
