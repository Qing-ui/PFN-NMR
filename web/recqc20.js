/* UI_LOCALE_V1 */
'use strict';

const assignedReferenceMethod='recqc20_assigned_v1';
const assignedModes={get carbon(){return tx('碳谱评分');},get hsqc(){return tx('HSQC 评分');},get joint(){return tx('碳谱与 HSQC 联合评分');}};

function assignedDefaults(record){
 const types=new Map((record?.carbon_rows||[]).map(row=>[row[0],row[2]]));
 return {mode:'carbon',c_min:5,c_max:30,fw_min:100,fw_max:500,
  typed:[...types.values()].every(kind=>kind>=0),merge:false,
  hsqc_mode:(record?.proton_rows||[]).every(row=>[1,2,3].includes(types.get(row[1])))?2:1,hsqc_merge:false,
  green:.5,hsqc_c:1,hsqc_h:.2,carbon_weight:.7,query_by_row:false};
}

function assignedConfig(draft){
 if(!draft||!Object.hasOwn(assignedModes,draft.mode))return null;
 if(!['typed','merge','hsqc_merge'].every(key=>typeof draft[key]==='boolean')||![1,2,3].includes(draft.hsqc_mode))return null;
 const result={green:.5,hsqc_c:1,hsqc_h:.2,carbon_weight:.7,query_by_row:false,...draft};
 if(typeof result.query_by_row!=='boolean')return null;
 for(const [key,min,max] of [['green',0,10],['hsqc_c',.01,10],['hsqc_h',.01,10],['carbon_weight',0,1]]){
  const value=Number(result[key]);
  if(result[key]===''||!Number.isFinite(value)||value<min||value>max)return null;
  result[key]=value;
 }
 for(const [low,high,cap,integer] of [['c_min','c_max',512,true],['fw_min','fw_max',10000,false]]){
  for(const key of [low,high]){
   const value=Number(draft[key]);
   if(draft[key]===''||!Number.isFinite(value)||value<0||value>cap||integer&&!Number.isInteger(value))return null;
   result[key]=value;
  }
  if(result[low]>result[high])return null;
 }
 return result;
}

function renderAssignedControls(view){
 const draft=view.assignedDraft;
 const disabled=view.loading?'disabled':'';
 const numeric=(key,cap,min=0,step='any')=>`<input id="assigned-${key}" data-assigned="${key}" type="number" min="${min}" max="${cap}" step="${step}" value="${escapeHtml(draft[key])}" ${disabled}>`;
 const carbon=draft.mode!=='hsqc';
 const hsqc=draft.mode!=='carbon';
 const modeOptions=Object.entries(assignedModes).map(([value,label])=>`<option value="${value}" ${draft.mode===value?'selected':''}>${label}</option>`).join('');
 const carbonFields=carbon?ui`<fieldset><legend>参考碳原子数</legend><label>下限 ${numeric('c_min',512)}</label><label>上限 ${numeric('c_max',512)}</label></fieldset><fieldset><legend>参考分子量 / Da</legend><label>下限 ${numeric('fw_min',10000)}</label><label>上限 ${numeric('fw_max',10000)}</label></fieldset><label><input type="checkbox" data-assigned="typed" ${draft.typed?'checked':''} ${disabled}>按碳型匹配</label><label><input type="checkbox" data-assigned="merge" ${draft.merge?'checked':''} ${disabled}>合并参考等位移碳峰</label>`:'';
 const hsqcFields=hsqc?ui`<label>HSQC 分组<select data-assigned="hsqc_mode" ${disabled}><option value="1" ${draft.hsqc_mode===1?'selected':''}>无分型</option><option value="2" ${draft.hsqc_mode===2?'selected':''}>CH/CH₃ 与 CH₂</option><option value="3" ${draft.hsqc_mode===3?'selected':''}>CH、CH₂、CH₃ 分开</option></select></label><label><input type="checkbox" data-assigned="hsqc_merge" ${draft.hsqc_merge?'checked':''} ${disabled}>合并参考等坐标点</label><p>使用已保存的碳氢关联，保留观测顺序及重复行。</p>`:'';
 return ui`<div class="assigned-controls"><label for="assigned-mode">2.0 评分方式<select id="assigned-mode" data-assigned="mode" ${disabled}>${modeOptions}</select></label><details id="assigned-settings" ${view.assignedOpen?'open':''}><summary>候选范围与匹配设置</summary>${carbonFields}${carbon?ui`<label>一级碳谱容差 / ppm ${numeric('green',10)}</label>`:''}${hsqcFields}${hsqc?ui`<label>HSQC 碳维容差 / ppm ${numeric('hsqc_c',10,.01)}</label><label>HSQC 氢维容差 / ppm ${numeric('hsqc_h',10,.01)}</label>`:''}${draft.mode==='joint'?ui`<label>联合评分碳谱权重 ${numeric('carbon_weight',1,0,.01)}</label><p>HSQC 权重为 1 减碳谱权重。</p>`:''}<label><input type="checkbox" data-assigned="query_by_row" ${draft.query_by_row?'checked':''} ${disabled}>同位移的独立碳位分别匹配</label></details><p>仅对具备已核验原子归属的参考评分。</p></div>`;
}

function assignedImage(item,atom=null){
 return '/api/reference-assigned-image?'+new URLSearchParams({case:referenceView.case,target:item.target,sample_id:item.sample_id,
  projection:item.projection_sha256,...(atom===null?{}:{atom:String(atom)})});
}

function assignedEvidence(item,atom){
 const row=item.carbon?.atoms.find(entry=>entry.atom===atom);
 if(!row)return atom===null?tx('选择参考碳原子编号，在结构图上定位。'):ui`参考 C${atom+1}`;
 const neighbors=row.environment_atoms.map(index=>`C${index+1}`).join(', ')||'—';
 return ui`参考 C${row.atom+1} · 环境层内碳原子 ${neighbors}`;
}

function renderAssignedScore(detail){
 const view=referenceView,rank=view.rank;
 const item=rank?.records.find(row=>row.sample_id===detail.sample_id);
 if(!item)return '';
 const selected=view.assignedAtom;
 const metric=assignedModes[rank.recqc20.mode];
 const settings=rank.recqc20.settings;
 const scores=ui`<dl class="assigned-score-line"><div class="assigned-primary-score"><dt>${metric}</dt><dd>${item.score.toFixed(4)}</dd></div>${rank.recqc20.mode==='joint'?ui`<div><dt>碳谱分 · 权重 ${settings.joint_weights[0]}</dt><dd>${item.carbon.score.toFixed(4)}</dd></div><div><dt>HSQC 分 · 权重 ${settings.joint_weights[1]}</dt><dd>${item.hsqc.score.toFixed(4)}</dd></div>`:''}</dl>`;
 const carbon=item.carbon?ui`<section class="assigned-peak-evidence"><header><h3>实际碳峰配对</h3><p>超出评分截止线的配对，自身分记为 0。</p></header><div class="assigned-pair-table"><table><thead><tr><th>参考碳</th><th>样品 δC</th><th>参考 δC</th><th>|ΔδC|</th><th>自身分</th><th>邻接分</th></tr></thead><tbody>${item.carbon.atoms.map(row=>`<tr><td><button class="text-button" data-action="assigned-atom" data-value="${row.atom}" aria-pressed="${selected===row.atom}">C${row.atom+1}</button></td><td>${row.sample_shift.toFixed(3)}</td><td>${row.reference_shift.toFixed(3)}</td><td>${Math.abs(row.sample_shift-row.reference_shift).toFixed(3)}</td><td>${row.self_score.toFixed(2)}</td><td>${row.environment_score.toFixed(4)}</td></tr>`).join('')}</tbody></table></div></section>`:'';
 const point=coordinate=>coordinate?coordinate.map(v=>v.toFixed(3)).join(' / '):'—';
 const hsqc=item.hsqc?ui`<details class="assigned-hsqc-evidence" ${item.carbon?'':'open'}><summary>HSQC 已配对 ${item.hsqc.matched_points} 个点 · 参考共 ${item.hsqc.points.length} 个点</summary><div class="assigned-pair-table"><table><thead><tr><th>参考碳</th><th>样品 δC / δH</th><th>参考 δC / δH</th><th>分项得分</th></tr></thead><tbody>${item.hsqc.points.map(row=>`<tr><td><button class="text-button" data-action="assigned-atom" data-value="${row.atom}" aria-pressed="${selected===row.atom}">C${row.atom+1}</button></td><td>${point(row.sample)}</td><td>${point(row.reference)}</td><td>${row.score.toFixed(4)}</td></tr>`).join('')}</tbody></table></div></details>`:'';
 const method=escapeHtml(JSON.stringify({source:item.assignment_source,source_commit:rank.recqc20.source_commit,settings},null,2));
 return ui`<section class="assigned-detail">${scores}<p class="input-hint">分数来自参考谱匹配，分类概率独立显示。位移单位为 ppm。</p><div class="assigned-detail-layout"><figure><img id="assigned-structure-image" src="${escapeHtml(assignedImage(item,selected))}" alt="带原子归属的参考结构"><figcaption id="assigned-atom-evidence" aria-live="polite">${assignedEvidence(item,selected)}</figcaption></figure><div>${carbon}${hsqc}</div></div><details class="assigned-source-evidence"><summary>归属来源与评分参数</summary><pre>${method}</pre></details></section>`;
}

function selectAssignedAtom(atom){
 const view=referenceView;
 const item=view.rank?.records.find(row=>row.sample_id===view.detail?.sample_id);
 if(!item||![...(item.carbon?.atoms||[]),...(item.hsqc?.points||[])].some(row=>row.atom===atom))return;
 const selected=view.assignedAtom===atom?null:atom;
 view.assignedAtom=selected;
 $('#assigned-structure-image').src=assignedImage(item,selected);
 $('#assigned-atom-evidence').textContent=assignedEvidence(item,selected);
 for(const button of document.querySelectorAll('[data-action="assigned-atom"]'))
  button.setAttribute('aria-pressed',String(Number(button.dataset.value)===selected));
}
