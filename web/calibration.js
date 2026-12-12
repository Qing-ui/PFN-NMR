/* UI_LOCALE_V1 */
'use strict';
function probabilityLabel(result=state.result){return result?.calibration_fitted?tx('校准概率'):tx('原始概率');}
function renderCalibrationMethods(){return ui`<section class="method-section"><div><h2>概率校准</h2><p>在工作台右侧“概率处理”显式选择，默认使用原始概率。</p></div><div class="method-list"><div class="method-item"><div><b>官方温度校准</b><small>tabpfn 8.0.8 · 原生单标签至多160类 · 独立Calibration拟合 · 原始概率保留</small><small>每类至少2个校准结构组，总量至多512行；这是运行门槛，不是统计可靠性保证。ManyClass与多标签暂不开放。</small></div><span class="tag">已接入</span></div><div class="method-item"><div><b>固定版本与独立评估</b><small>相同Context和版本复用温度。Evaluation只用于评分，同时报告校准前后log loss、Brier和分类指标。</small></div></div></div></section>`;}
function calibrationAvailability(){
 const d=dataset(),targets=state.selected,reasons=[];
 if(isMultilabel())reasons.push(tx('独立多标签的校准与阈值尚未接入'));
 else if(targets.length>160)reasons.push(tx('ManyClass的编码聚合尚未接入原生logits温度校准'));
 const p=d?.preflight,rows=isMultilabel()?0:targets.reduce((n,t)=>n+(p?.rows?.calibration?.[t]||0),0);
 const missing=isMultilabel()?[]:targets.filter(t=>(p?.groups?.calibration?.[t]||0)<2);
 if(missing.length)reasons.push(ui`${missing.length} 个类别的独立校准结构组少于 2 个`);
 if(rows>512)reasons.push(ui`当前 ${rows} 行超出本机校准预算 512 行`);
 return {available:!reasons.length,reasons,rows};
}
function probabilityMethodReady(){return state.probability_method!=='official_temperature'||calibrationAvailability().available;}
function renderProbabilityMethod(){
 const info=calibrationAvailability(),selected=state.probability_method==='official_temperature';
 return ui`<div class="probability-method"><label for="probability-method">概率处理</label><select id="probability-method" ${state.step>=3||state.submitBusy?'disabled':''}><option value="raw" ${!selected?'selected':''}>原始概率</option><option value="official_temperature" title="${escapeHtml(info.reasons.join('；'))}" ${selected?'selected':''} ${!info.available&&!selected?'disabled':''}>官方温度校准</option></select>${selected&&!info.available?ui`<p class="error-text">${info.reasons.map(escapeHtml).join('；')}。请调整方案或选择原始概率。</p>`:''}</div>`;
}
function renderCalibrationResult(result){
 const c=result.calibration;if(!result.calibration_fitted||!c)return '';
 return ui`<section class="calibration-result spectrum-panel"><header><h3>本次怎样处理模型概率</h3><small>官方温度校准 · tabpfn 8.0.8</small></header><div class="calibration-facts"><div><span>校准参数（温度 T）</span><b>${c.temperature.toFixed(4)}</b></div><div><span>用于校准的参考谱</span><b>${c.calibration_rows} 条 · ${c.calibration_groups} 个结构组</b></div><div><span>本次状态</span><b>${c.reuse==='reused'?tx('复用固定状态'):tx('完成首次拟合')}</b></div></div><p class="input-hint">${c.selection==='raw_baseline_retained'?tx('校准参考上搜索未优于原始基准，保留默认温度。'):tx('温度只用单独留出的校准参考谱选择，用于调整概率的分布。')} 未调整分类阈值。原始概率同时保留在完整结果中。</p><details class="calibration-binding"><summary>校准参数的版本与来源</summary><p>与模型、特征状态、Context、词表、参考快照和实现版本共同绑定。配置变化后不能使用该状态。</p><p class="code">${escapeHtml(c.artifact_id)}</p><p>校准参考内的概率误差（Log loss）：${c.calibration_metrics.raw.log_loss.toFixed(5)} → ${c.calibration_metrics.selected.log_loss.toFixed(5)}。这些参考用于选择参数，不能作为独立测试成绩。</p><a class="inline-link" href="https://github.com/PriorLabs/TabPFN/blob/v8.0.8/src/tabpfn/inference_tuning.py" target="_blank" rel="noreferrer">查看固定版本官方实现 ↗</a></details></section>`;
}
function renderCalibrationEvaluation(result){
 const comparison=result.calibration_fitted&&result.evaluation?.comparison;
 if(!comparison)return '';
 const metricNames={log_loss:tx('概率误差（Log loss）'),brier:tx('各类概率平方误差之和（Brier）'),accuracy:tx('分类正确的比例（Accuracy）'),macro_f1:tx('各类别平均识别得分（Macro F1）')};
 const changeText=['log_loss','brier'].map(key=>{const delta=comparison.selected[key]-comparison.raw[key];return `${key==='log_loss'?'Log loss':'Brier'} ${Math.abs(delta)<1e-7?tx('基本不变'):delta>0?tx('增加 ')+delta.toFixed(5)+tx('（变差）'):tx('减少 ')+(-delta).toFixed(5)+tx('（改善）')}`;}).join('；');
 return ui`<section class="spectrum-panel calibration-evaluation"><header><h3>校准前后的测试表现</h3><small>${comparison.raw.rows} 条独立测试谱</small></header><p class="input-hint">同一批已知测试谱比较原始概率与校准后的概率。校准可能改善某项指标，也可能使其他指标变差。</p><div class="table-scroll"><table><thead><tr><th>评价内容</th><th>使用原始概率</th><th>使用本次校准概率</th><th>怎样看</th><th>本次变化</th></tr></thead><tbody>${Object.entries(metricNames).map(([key,name])=>{const delta=comparison.selected[key]-comparison.raw[key],lower=['log_loss','brier'].includes(key),same=Math.abs(delta)<1e-7,format=v=>key==='accuracy'?(v*100).toFixed(1)+'%':v.toFixed(5);return `<tr><td>${name}</td><td title="${comparison.raw[key]}">${format(comparison.raw[key])}</td><td title="${comparison.selected[key]}">${format(comparison.selected[key])}</td><td>${lower?tx('越小越好'):key==='accuracy'?tx('越高越好'):tx('0–1，越高越好')}</td><td>${same?tx('基本不变'):(delta>0?'+':'')+(key==='accuracy'?(delta*100).toFixed(1)+tx('个百分点'):delta.toFixed(5))+'（'+((lower?delta<0:delta>0)?tx('改善'):tx('变差'))+'）'}</td></tr>`}).join('')}</tbody></table></div><p class="calibration-observation">本批独立评估：${changeText}。</p></section>`;
}

document.addEventListener('change',event=>{
 if(event.target.id!=='probability-method'||state.step>=3||state.submitBusy)return;
 state.probability_method=event.target.value;invalidate();render();
});
