/* UI_LOCALE_V1 */
'use strict';
function structuralFeatureResultMatches(job,result){
 const f=result.feature_recipe,plan=result.specification,manual=job.feature_recipe?.kind==='manual_bins_v1';
 const mode=manual?'independent_binary_manual_v1':'independent_binary_quantile_v1';
 if(f?.mode!==mode||plan?.reference_case!==job.case||f.query_refit!==false||!f.per_target||planSignature(f.configuration)!==planSignature(job.feature_recipe)||JSON.stringify(Object.keys(f.per_target))!==JSON.stringify(job.targets)||result.binary_feature_states?.length!==job.targets.length)return false;
 return job.targets.every((revision,i)=>{
  const t=f.per_target[revision],protocol=t?.protocol;
  return t?.source?.case===job.case&&t.source.target_revision===revision&&t.source.task_id===plan.binary_tasks?.[revision]?.task_id&&t.source.snapshot_id===plan.snapshot_id&&t.source.source_block_id===plan.source_block_id&&t.source.compilation_id===plan.reference_compilation_id&&protocol?.fit_role==='context'&&(manual?protocol.boundaries_learned===false:protocol.kind==='context_quantile_v1')&&planSignature(protocol.configuration)===planSignature(job.feature_recipe)&&result.binary_feature_states[i]?.schema_hash===t.protocol_sha256;
 });
}
function renderStructuralFeatureResult(result){
 const f=result.feature_recipe,manual=f.configuration.kind==='manual_bins_v1',protocol=f.per_target[result.classes[0]].protocol;
 return ui`<section class="adaptive-feature-result ${manual?'structural-manual-result':'structural-quantile-result'}"><h3>${manual?tx('手动网格与逐目标状态'):tx('各结构目标的分位数分箱')}</h3>${manual?ui`<p>所有片段共用配置边界；每个目标分别准备自己的Context、有效列和阈值，不把其他目标的监督或状态混入。</p><p>${protocol.features} 个原始特征列 · ${protocol.grids.length} 组网格。未知谱不参与边界或列筛选。</p>`:ui`<p>每个目标用自己有标签的参考谱确定边界。未知谱、校准谱和评估谱沿用对应边界。</p>`}<div class="table-scroll"><table><thead><tr><th>结构目标</th><th>Context参考</th>${manual?'':ui`<th>¹³C / ¹H 箱数</th><th>HSQC 箱数（碳 × 氢）</th>`}<th>实际使用列</th><th>Context特征</th></tr></thead><tbody>${result.classes.map((revision,i)=>{
  const t=f.per_target[revision],axes=t.protocol.axes;
  const bins=manual?'':`<td>${axes.c.length-1} / ${axes.h.length-1}</td><td>${axes.hsqc_c.length-1} × ${axes.hsqc_h.length-1}</td>`;
  return `<tr><td>${escapeHtml(classLabel(revision))}</td><td>${t.context_cache.context_rows}</td>${bins}<td>${result.binary_feature_states[i].retained_columns}</td><td>${t.context_cache.reused?tx('复用已保存状态'):tx('本次首次准备')}</td></tr>`;
 }).join('')}</tbody></table></div><details><summary>${manual?tx('共享网格与各目标的完整来源'):tx('查看各目标的分箱边界与来源')}</summary><pre>${escapeHtml(JSON.stringify(f,null,2))}</pre></details></section>`;
}
function renderFeatureColumnsFact(result){
 if(result.target_kind==='multilabel'&&result.feature_recipe)return ui`<p>各结构目标分别筛选有效列，详见逐目标状态表；不共用一份列筛选状态。</p>`;
 if(result.target_kind==='multilabel'){
  const states=result.binary_feature_states;
  if(!Array.isArray(states)||states.length!==result.classes.length||states.some(s=>!Number.isInteger(s?.raw_columns)||!Number.isInteger(s?.retained_columns)||s.retained_columns<0||s.retained_columns>s.raw_columns))return tx('<p>各目标分别准备特征；这份旧记录缺少完整逐目标状态，请查看原始运行记录。</p>');
  return ui`<section class="structural-fixed-feature-facts"><p>每个目标只使用其已有标签的Context参考，分别筛选有效列。未知标签不当作阴性，也不共用第一项目标的状态。</p><div class="table-scroll"><table><thead><tr><th>结构目标</th><th>Context已有标签的参考</th><th>原始特征列</th><th>实际使用列</th></tr></thead><tbody>${result.classes.map((revision,i)=>{const counts=result.specification.binary_tasks?.[revision]?.preflight?.rows?.context,n=counts?counts.absent+counts.present:null;return `<tr><td>${escapeHtml(classLabel(revision))}</td><td>${Number.isInteger(n)?n:'—'}</td><td>${states[i].raw_columns}</td><td>${states[i].retained_columns}</td></tr>`;}).join('')}</tbody></table></div></section>`;
 }
 return result.feature_state?ui`<p>特征列：原始 ${result.feature_state.raw_columns} 列，实际使用 ${result.feature_state.retained_columns} 列。</p>`:'';
}
