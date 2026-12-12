/* UI_LOCALE_V1 */
'use strict';
function atomicRequirement(){return atomicHydrogenCount()===0?tx('仅限明确标为 C（无氢碳）且没有关联氢的碳峰；没有 HSQC 峰本身不能证明是无氢碳。'):ui`${atomicKind()} 碳峰需明确标注类型，并有 ${atomicHydrogenCount()} 个关联氢记录。HSQC 交叉峰数不等于氢数，不自动补氢。`;}
function atomicTaskDataset(hydrogenCount){
 const variant=state.boot.fixed_tasks?.find(f=>f.id==='carbon')?.variants[hydrogenCount];
 return state.boot.datasets.find(d=>d.id===(variant?.case||'carbon_CH'+hydrogenCount)&&d.preflight.context_ready);
}
function renderAtomicTaskChoices(){
 if(!isAtomic())return '';
 if(dataset().asset_kind==='private_carbon')return ui`<nav class="atomic-task-choices" aria-label="选择中心碳类型">${[0,1,2,3].map(h=>`<button data-action="private-carbon-family" data-value="${h}" aria-pressed="${h===atomicHydrogenCount()}" class="${h===atomicHydrogenCount()?'active':''}" ${privateCarbon.busy?'disabled':''}><b>${['CH₀','CH','CH₂','CH₃'][h]}</b></button>`).join('')}</nav>`;
 return ui`<nav class="atomic-task-choices" aria-label="选择中心碳类型">${[0,1,2,3].map(nh=>{const d=atomicTaskDataset(nh),current=d?.id===state.case;return ui`<button data-action="${state.step===2?'atomic-type':'dataset'}" data-value="${d?.id||'carbon_CH'+nh}" aria-pressed="${current}" class="${current?'active':''}" ${!d?'disabled':''}><b>${['CH₀','CH','CH₂','CH₃'][nh]}</b><span>${d?.classes.length||[80,44,17,7][nh]} 种环境</span></button>`;}).join('')}</nav>`;
}
const atomicEditor={index:null,signature:'',busy:false};
const atomicTypes={get '-1'(){return tx("未知");},0:'C',1:'CH',2:'CH₂',3:'CH₃'};
function atomicHydrogens(record,row){return record.proton_rows.filter(h=>Number(h[1])===Number(row[0])).map(h=>Number(h[0]));}
function atomicEligible(record,row,hydrogens){return Number(row[2])===atomicHydrogenCount()&&(hydrogens??atomicHydrogens(record,row)).length===atomicHydrogenCount();}
function atomicSelected(record,row){return (record.target_resonance_ids||[]).includes(Number(row[0]));}
function atomicTotal(){return state.records.reduce((n,r)=>n+(r.target_resonance_ids?.length||0),0);}
function atomicPlanAction(){
 if(state.preview?.ready)return ui`<button id="start-run" class="primary" data-action="start-run" ${state.submitBusy?'disabled':''}>${state.submitBusy?tx('正在登记运行…'):tx('开始本地分析 →')}</button><p>输入检查通过 · ${state.preview.input_count} 个碳峰。参考按已标记索引读取，模型在本机运行。</p>`;
 return ui`<button id="atomic-check-button" class="primary" data-action="check-input" ${!atomicTotal()||state.submitBusy?'disabled':''}>检查 ${atomicTotal()} 个目标碳峰 →</button><p>${state.preview?tx('输入已检查；模型尚未就绪，可查看下方模型状态。'):tx('检查峰表、关联与所选环境；通过后即可开始分析。')}</p>`;
}
function atomicHydrogenText(values,exact=false){
 const grouped=new Map();for(const value of values)grouped.set(value,(grouped.get(value)||0)+1);
 return [...grouped].map(([value,count])=>(exact?String(value):Number(value).toFixed(3))+(count>1?' × '+count:'')).join('；')||'—';
}

const atomicPlot={width:850,left:40,right:22,base:110,hitPadding:8};
const atomicPeakView={record:null,case:null,inspected:null,group:null};
function atomicObservedPeaks(record){
 const protons=new Map();
 for(const [shift,parent] of record.proton_rows){
  if(!protons.has(parent))protons.set(parent,[]);
  protons.get(parent).push(shift);
 }
 const selected=new Set(record.target_resonance_ids||[]);
 return record.carbon_rows.map((row,index)=>{
  const [id,shift,type]=row,hydrogens=protons.get(id)||[];
  return {id,shift,type,index,hydrogens,eligible:atomicEligible(record,row,hydrogens),selected:selected.has(id),inPlot:shift>=0&&shift<230};
 });
}
function atomicPeakState(record,peaks){
 if(atomicPeakView.record!==record||atomicPeakView.case!==state.case){
  const peak=peaks.find(item=>item.selected)||peaks.find(item=>item.eligible)||peaks[0];
  Object.assign(atomicPeakView,{record,case:state.case,inspected:peak?.id??null,group:null});
 }
 return atomicPeakView;
}
function atomicPlotX(shift){return atomicPlot.left+(230-shift)/230*(atomicPlot.width-atomicPlot.left-atomicPlot.right);}
function atomicPlotGroups(peaks){
 const groups=[];
 for(const peak of peaks.filter(item=>item.inPlot).sort((a,b)=>b.shift-a.shift||a.index-b.index)){
  const group=groups.at(-1),position=atomicPlotX(peak.shift);
  if(group&&position-group.right<2*atomicPlot.hitPadding){group.peaks.push(peak);group.right=position;}
  else groups.push({id:peak.id,left:position,right:position,peaks:[peak]});
 }
 return groups;
}
function atomicPeakDescription(peak){
 return ui`观测峰 ${peak.index+1} · δC ${peak.shift} ppm · ${atomicTypes[peak.type]}`;
}
function renderAtomicPlotLine(peak,selected,inspected=false){
 const x=atomicPlotX(peak.shift);
 return `<line x1="${x}" x2="${x}" y1="${selected?29:45}" y2="${atomicPlot.base}" stroke="${selected?'#9a6519':peak.eligible?'#344f6b':'#adb8c4'}" stroke-width="${selected?3:1.5}"/>${selected||inspected?`<circle cx="${x}" cy="${selected?27:44}" r="4" fill="${selected?'#d99d40':'#fff'}" stroke="${selected?'#9a6519':'#436b90'}"/>`:''}`;
}
function renderAtomicPlotGroup(group,view){
 const [peak]=group.peaks,cluster=group.peaks.length>1,isOpen=view.group===group.id;
 const action=cluster?'atomic-peak-cluster':peak.eligible?'atomic-peak':'atomic-inspect';
 const label=cluster?ui`查看 ${group.peaks.length} 条相邻或重叠碳峰`:atomicPeakDescription(peak);
 const {hitPadding,base}=atomicPlot;
 return `<g id="atomic-spectrum-${group.id}" class="atomic-peak-hit" data-action="${action}" data-value="${group.id}" role="button" tabindex="0" ${cluster?`aria-expanded="${isOpen}"`:peak.eligible?`aria-pressed="${peak.selected}"`:''} aria-label="${escapeHtml(label)}"><title>${escapeHtml(label)}</title><rect class="atomic-plot-hitbox" x="${group.left-hitPadding}" y="15" width="${group.right-group.left+2*hitPadding}" height="${base-15}" rx="3"/>
 ${group.peaks.map(item=>renderAtomicPlotLine(item,item.selected,item.id===view.inspected)).join('')}
 ${cluster?`<text class="atomic-cluster-count" x="${(group.left+group.right)/2}" y="21" text-anchor="middle">${group.peaks.length}</text>`:''}</g>`;
}
function atomicSpectrum(record,focus=null,interactive=true,peaks=atomicObservedPeaks(record)){
 const {width,base,left,right}=atomicPlot,x=atomicPlotX;
 return ui`<svg class="atomic-spectrum" viewBox="0 0 ${width} 153" role="${interactive?'group':'img'}" aria-label="碳峰图，横轴δC，单位ppm">
 <line x1="${left}" y1="${base}" x2="${width-right}" y2="${base}" stroke="#a7b5c4"/>
 ${[0,50,100,150,200,230].map(v=>`<line x1="${x(v)}" y1="${base}" x2="${x(v)}" y2="${base+5}" stroke="#a1a9b4"/><text x="${x(v)}" y="${base+20}" text-anchor="middle" fill="#495d71" font-size="13">${v}</text>`).join('')}
 ${interactive?atomicPlotGroups(peaks).map(group=>renderAtomicPlotGroup(group,atomicPeakView)).join(''):peaks.filter(item=>item.inPlot).sort((a,b)=>(a.id===focus)-(b.id===focus)).map(item=>renderAtomicPlotLine(item,item.id===focus)).join('')}
 <text x="${width-9}" y="149" text-anchor="end" fill="#495d71" font-size="12">δC / ppm</text></svg>`;
}
function atomicKeepScroll(){
 const selectors=['.main-work','.atomic-peaks-scroll','.atomic-sample-list','.atomic-peak-group-list'];
 const positions=selectors.map(selector=>[selector,$(selector)?.scrollTop||0]);render();
 for(const [selector,top] of positions)if($(selector))$(selector).scrollTop=top;
}
function atomicPeakEligibility(peak){
 if(peak.eligible)return tx('可预测');
 if(peak.type!==atomicHydrogenCount())return tx('与当前碳类型不符');
 return atomicHydrogenCount()===0?tx('无氢碳不能有关联氢'):ui`需明确 ${atomicHydrogenCount()} 个关联氢`;
}
function atomicObservationValue(shift){return Number(shift.toFixed(6));}
function renderAtomicPeakObservation(peak){
 if(!peak)return '';
 const grouped=new Map();
 for(const shift of peak.hydrogens)grouped.set(shift,(grouped.get(shift)||0)+1);
 const protons=[...grouped].slice(0,6).map(([shift,count])=>`<span title="${shift} ppm">${atomicObservationValue(shift)}${count>1?' × '+count:''}</span>`).join('');
 return ui`<section class="atomic-observation" aria-label="所查碳峰的观测">
 <header><h4>碳峰观测 · 峰 ${peak.index+1}</h4><span>${atomicPeakEligibility(peak)}</span></header>
 <div class="atomic-observed-link"><span class="atomic-observed-carbon"><b>${atomicTypes[peak.type]}</b><span title="${peak.shift} ppm">δC ${atomicObservationValue(peak.shift)} ppm</span></span>
 <div class="atomic-observed-hydrogens"><small>关联 δH / ppm</small><div>${protons||tx('无关联氢记录')}${grouped.size>6?tx(' · 其余见谱表') :''}</div></div></div>
 <footer><small>连接表示谱表中记录的碳氢关联。</small><button id="atomic-choose-inspected" class="text-button" data-action="atomic-peak" data-value="${peak.id}" ${peak.eligible?'':'disabled'}>${peak.selected?tx('移除此目标峰'):tx('加入目标峰')}</button></footer></section>`;
}
function atomicGroupPeaks(peaks,id){
 const items=id==='outside'?peaks.filter(peak=>!peak.inPlot):atomicPlotGroups(peaks).find(group=>group.id===id)?.peaks;
 return items?.slice().sort((a,b)=>a.index-b.index);
}
function renderAtomicPeakGroup(peaks,view){
 if(view.group===null)return '';
 const outside=view.group==='outside',items=atomicGroupPeaks(peaks,view.group);
 if(!items?.length)return '';
 return ui`<section class="atomic-peak-group" aria-labelledby="atomic-peak-group-title"><header><h4 id="atomic-peak-group-title" tabindex="-1">${outside?tx('图外观测峰'):tx('相邻或重叠的观测峰')}</h4><button id="atomic-close-peak-group" class="text-button" data-action="atomic-close-peak-group">收起</button></header>
 <p>${outside?tx('峰图显示 0 至 230 ppm。以下位移保留原值，仍可按谱表选择。'):tx('以下每条均为独立谱表行。请按峰序和关联氢选取目标。')}</p>
 <ul class="atomic-peak-group-list">${items.map(peak=>ui`<li class="${view.inspected===peak.id?'inspected':''}">
 <button id="atomic-group-peak-${peak.id}" class="atomic-inspect-button" data-action="atomic-inspect" data-value="${peak.id}" aria-pressed="${view.inspected===peak.id}"><b>${atomicPeakDescription(peak)}</b><span>关联 δH ${atomicHydrogenText(peak.hydrogens,true)} · ${atomicPeakEligibility(peak)}</span></button>
 <input id="atomic-group-check-${peak.id}" type="checkbox" data-atomic-peak="${peak.id}" aria-label="${escapeHtml(atomicPeakDescription(peak))}" ${peak.eligible?'':'disabled'} ${peak.selected?'checked':''}>
 </li>`).join('')}</ul></section>`;
}
function renderAtomicTargetGallery(){
 const previous=document.querySelector('.atomic-target-disclosure');
 const open=previous?.dataset.case===state.case&&previous.open;
 return ui`<section class="atomic-targets"><header><h3>本次比较的局部环境</h3><button class="text-button" data-action="step" data-value="1">增减环境 →</button></header>
 <details class="atomic-target-disclosure" data-case="${escapeHtml(state.case)}" ${open?'open':''}><summary>${state.selected.length} 种候选环境 · 展开核查结构</summary><div class="atomic-target-strip">${state.selected.map(id=>ui`<figure><img loading="lazy" src="${depict(dataset().classes.findIndex(c=>c.id===id))}" alt="${escapeHtml(classLabel(id))}类别环境示意"><figcaption>${escapeHtml(classLabel(id))}</figcaption></figure>`).join('')}</div></details></section>`;
}
function renderAtomicPeakTable(peaks,view){
 return ui`<div class="atomic-peaks-scroll"><table class="atomic-peak-table"><thead><tr><th>预测</th><th>δC / ppm</th><th>碳类型</th><th>关联 δH / ppm</th><th>输入状态</th></tr></thead><tbody>
 ${peaks.map(peak=>ui`<tr class="${peak.selected?'selected ':''}${view.inspected===peak.id?'inspected':''}"><td><input id="atomic-input-peak-${peak.index}" type="checkbox" data-atomic-peak="${peak.id}" ${peak.selected?'checked':''} ${peak.eligible?'':'disabled'} aria-label="预测第${peak.index+1}峰 ${peak.shift} ppm"></td><td><button id="atomic-row-peak-${peak.id}" class="atomic-ppm atomic-inspect-button" data-action="atomic-inspect" data-value="${peak.id}" aria-pressed="${view.inspected===peak.id}" title="${peak.shift} ppm">${Number(peak.shift).toFixed(3)}</button><small>峰 ${peak.index+1}</small></td><td>${atomicTypes[peak.type]}</td><td title="${atomicHydrogenText(peak.hydrogens,true)}">${atomicHydrogenText(peak.hydrogens)}</td><td><span class="${peak.eligible?'atomic-available':'muted'}">${atomicPeakEligibility(peak)}</span></td></tr>`).join('')}
 </tbody></table></div>`;
}
function renderAtomicWorkspace(record){
 const peaks=atomicObservedPeaks(record),view=atomicPeakState(record,peaks),outside=peaks.filter(p=>!p.inPlot).length;
 const eligible=peaks.filter(peak=>peak.eligible).length,selected=record.target_resonance_ids?.length||0;
 return ui`<section class="atomic-input-workspace"><aside class="atomic-samples"><header><h3>输入样本</h3><span>${state.records.length}</span></header><div class="atomic-sample-list">${state.records.map((r,i)=>ui`<button class="atomic-sample ${i===state.sample?'current':''}" data-action="input-sample" data-value="${i}"><b>${escapeHtml(r.sample_id)}</b><span>${r.carbon_rows.length} 个碳峰 · 已选 ${r.target_resonance_ids?.length||0}</span></button>`).join('')}</div><button class="text-button" data-action="atomic-table-new">＋ 添加样本</button></aside>
 <div class="atomic-peak-pane"><header class="atomic-peak-heading"><div><h3>${escapeHtml(record.sample_id)}</h3><p>已选 ${selected} 个碳峰 · ${eligible} 个具备当前输入条件</p></div><div><button class="quiet" data-action="atomic-table-edit">编辑峰表</button><button class="quiet" data-action="atomic-remove-sample">移除样本</button></div></header>
 ${atomicSpectrum(record,null,true,peaks)}<div class="atomic-peak-toolbar"><span><i></i>琥珀色：已选碳峰 · 峰高仅为示意</span>${outside?ui`<button id="atomic-outside-peaks" class="text-button" data-action="atomic-outside-peaks" aria-expanded="${view.group==='outside'}">查看 ${outside} 个图外峰</button>`:''}</div>
 ${renderAtomicPeakGroup(peaks,view)}${renderAtomicPeakObservation(peaks.find(peak=>peak.id===view.inspected))}
 <div class="atomic-peak-toolbar atomic-table-controls"><span>谱表与目标选择</span><div><button class="text-button" data-action="atomic-select-peaks" ${!eligible||eligible===selected?'disabled':''}>选择本样本可预测碳峰</button><button class="text-button" data-action="atomic-clear-peaks" ${selected?'':'disabled'}>清空所选峰</button></div></div>
 ${renderAtomicPeakTable(peaks,view)}</div></section>`;
}
function renderAtomicInput(matrix=''){
 const current=state.records[state.sample],total=atomicTotal();
 return ui`${current?ui`<div class="section-heading"><h2>选择要预测的碳峰</h2></div>`:''}
 ${renderAtomicTaskChoices()}<p class="atomic-intro">${current?tx('点击独立峰可切换选择。相邻或重叠峰会展开谱表行。'):atomicRequirement()}</p>
 ${current?ui`<div class="input-tools atomic-tools"><button data-action="batch-open">导入谱表</button><button data-action="atomic-table-new">录入 / 粘贴峰表</button>${batchUndoControl()}${state.atomicUndo?tx('<button class="quiet" data-action="atomic-undo-remove">撤销移除样本</button>'):''}</div>${renderAtomicWorkspace(current)}`:
 ui`<section class="atomic-empty"><div><h3>添加一份 NMR 峰表</h3><p>从表格粘贴碳位移、碳类型和已观测的关联氢，或导入 Excel、CSV、TSV。</p><div class="input-tools"><button class="primary" data-action="atomic-table-new">录入 / 粘贴峰表 →</button><button data-action="batch-open">导入谱表</button>${batchUndoControl()}${state.atomicUndo?tx('<button class="quiet" data-action="atomic-undo-remove">撤销移除样本</button>'):''}</div></div><div class="atomic-format"><b>δC / ppm　碳类型　关联 δH / ppm</b><p>18.50　CH₃　1.20×3</p><small>等价氢有明确计数时可写 1.20×3。</small></div></section>`}
 <div class="input-tools atomic-extra-tools"><button class="text-button" data-action="load-example">加载真实来源示例</button><details class="nmr-extra-input"><summary>更多输入方式</summary><div><button data-action="input-mode" data-value="evaluation">独立评估</button><button data-action="upload">导入 JSON</button><button class="quiet" data-action="edit-json">高级 JSON</button>${matrix}</div></details></div>
 ${renderAtomicTargetGallery()}
 <div class="atomic-input-summary"><strong>${state.records.length} 个样本 · ${total} 个目标碳峰</strong><span>${selectedContextCount()} 条已标记 Context · ${state.selected.length} 种候选环境</span></div>
 ${current?ui`<div class="bottom-bar"><p>${total?tx('峰选择与原始谱表一同保存在当前草稿。'):tx('先选择至少一个可预测碳峰。')}</p></div>`:''}`;
}
function setAtomicPeaks(next){
 const current=state.records[state.sample];if(!current)return;
 const others=atomicTotal()-(current.target_resonance_ids?.length||0);
 if(others+next.length>128)throw new Error('当前批次最多128个目标碳峰，请分批分析。');
 current.target_resonance_ids=next;invalidate();atomicKeepScroll();
}
function toggleAtomicPeak(value){
 const current=state.records[state.sample],row=current?.carbon_rows.find(r=>Number(r[0])===Number(value));
 if(!row||!atomicEligible(current,row))return;
 const selected=current.target_resonance_ids||[];
 atomicPeakView.inspected=Number(value);
 setAtomicPeaks(selected.includes(Number(value))?selected.filter(v=>v!==Number(value)):[...selected,Number(value)]);
}
function inspectAtomicPeak(value){
 const current=state.records[state.sample],id=Number(value);
 if(!current?.carbon_rows.some(row=>row[0]===id))return;
 atomicPeakView.inspected=id;
 atomicKeepScroll();
}
function showAtomicPeakGroup(value){
 const record=state.records[state.sample];
 if(!record)return;
 const items=atomicGroupPeaks(atomicObservedPeaks(record),value);
 if(!items?.length)return;
 atomicPeakView.group=value;
 if(!items.some(peak=>peak.id===atomicPeakView.inspected))atomicPeakView.inspected=items[0].id;
 atomicKeepScroll();
 $('#atomic-peak-group-title')?.focus();
}
function closeAtomicPeakGroup(){
 const id=atomicPeakView.group==='outside'?'atomic-outside-peaks':'atomic-spectrum-'+atomicPeakView.group;
 atomicPeakView.group=null;
 atomicKeepScroll();
 document.getElementById(id)?.focus();
}
function openAtomicTable(edit){
 const current=edit?state.records[state.sample]:null;
 atomicEditor.index=current?state.sample:null;atomicEditor.signature=JSON.stringify(requestBody());
 setUiText($('#atomic-table-title'),current?tx('编辑当前样本峰表'):tx('录入 / 粘贴 NMR 峰表'));
 $('#atomic-sample-name').value=current?.sample_id||tx('样本-')+(state.records.length+1);
 $('#atomic-table-text').value=current?nmrTableText(current):'';
 setUiText($('#atomic-table-error'),'');$('#atomic-table-dialog').showModal();$('#atomic-table-text').focus();
}
window.handleAtomicAction=async function(action,value){
 if(!action.startsWith('atomic-'))return false;
 if(state.step>=3||state.submitBusy)return true;
 if(action==='atomic-type'){
  if(value===state.case)return true;
  const next=state.boot.datasets.find(d=>d.id===value);if(!isAtomic(next))return true;
  await setDataset(value);if(state.case!==value)return true;
  state.step=2;saveDraft();render();return true;
 }
 if(action==='atomic-table-new')openAtomicTable(false);
 if(action==='atomic-table-edit')openAtomicTable(true);
 if(action==='atomic-peak')toggleAtomicPeak(value);
 if(action==='atomic-inspect')inspectAtomicPeak(value);
 if(action==='atomic-peak-cluster')showAtomicPeakGroup(Number(value));
 if(action==='atomic-outside-peaks')showAtomicPeakGroup('outside');
 if(action==='atomic-close-peak-group')closeAtomicPeakGroup();
 if(action==='atomic-select-peaks')setAtomicPeaks(atomicObservedPeaks(state.records[state.sample]).filter(peak=>peak.eligible).map(peak=>peak.id));
 if(action==='atomic-clear-peaks')setAtomicPeaks([]);
 if(action==='atomic-remove-sample'){
  state.atomicUndo={record:state.records[state.sample],index:state.sample};state.records.splice(state.sample,1);state.sample=Math.max(0,Math.min(state.sample,state.records.length-1));invalidate();atomicKeepScroll();
 }
 if(action==='atomic-undo-remove'&&state.atomicUndo){
  const {record,index}=state.atomicUndo;if(state.records.some(r=>r.sample_id===record.sample_id))throw new Error('已有同名样本，不能重复恢复。');
  state.records.splice(index,0,record);state.sample=index;state.atomicUndo=null;invalidate();atomicKeepScroll();
 }
 return true;
};
document.addEventListener('change',event=>{if(event.target.hasAttribute('data-atomic-peak')&&state.step===2&&!state.submitBusy)try{toggleAtomicPeak(event.target.dataset.atomicPeak)}catch(e){state.error=e.message;atomicKeepScroll()}});
document.addEventListener('keydown',event=>{
 const target=event.target;
 if(target.matches('g.atomic-peak-hit')&&['Enter',' '].includes(event.key)){
  event.preventDefault();handleAction(target.dataset.action,target.dataset.value).catch(e=>notify(e.message));
 }
 if(event.key==='Escape'&&target.closest('.atomic-peak-group')){
  event.preventDefault();closeAtomicPeakGroup();
 }
});
$('#apply-atomic-table').addEventListener('click',async()=>{
 if(atomicEditor.busy)return;atomicEditor.busy=true;$('#apply-atomic-table').disabled=true;setUiText($('#atomic-table-error'),'');
 try{
  const report=await api('/api/atomic-table',{case:state.case,sample_id:$('#atomic-sample-name').value,table:$('#atomic-table-text').value});
  if(!isAtomic()||atomicEditor.signature!==JSON.stringify(requestBody()))throw new Error('当前输入或方案已变化，请重新打开峰表编辑器。');
  const record=report.records[0];
  if(state.records.some((r,i)=>i!==atomicEditor.index&&r.sample_id===record.sample_id))throw new Error('样本名称已存在，请使用不同名称。');
  if(atomicEditor.index===null){if(state.records.length>=128)throw new Error('当前批次最多128个样本。');state.records.push(record);state.sample=state.records.length-1;}
  else{state.records[atomicEditor.index]=record;state.sample=atomicEditor.index;}
  state.querySource=tx('用户录入峰表');state.mode='query';state.atomicUndo=null;invalidate();$('#atomic-table-dialog').close();render();notify(tx('峰表已保存。请选择当前类型的目标碳峰。'));
 }catch(e){setUiText($('#atomic-table-error'),e.message);}
 finally{atomicEditor.busy=false;$('#apply-atomic-table').disabled=false;}
});

function renderAtomicResults(){
 const result=state.result,rows=result.predictions,mapping=new Map(result.query_row_mapping.map(r=>[r.row_id,r]));
 const records=new Map(state.records.map(record=>[record.sample_id,record]));
 const current=rows[state.sample]||rows[0],peak=mapping.get(current.sample_id),record=records.get(peak.sample_id);
 const peakNumber=target=>(records.get(target.sample_id)?.carbon_rows.findIndex(row=>row[0]===target.target_resonance_id)??-1)+1;
 const outside=peak.delta_c_ppm<0||peak.delta_c_ppm>=230;
 const ranked=rankResultClasses(result,current),parents=[...new Set(result.query_row_mapping.map(r=>r.sample_id))];
 return ui`<div class="result-summary"><div><h2>当前碳峰 · δC ${peak.delta_c_ppm.toFixed(3)} ppm</h2><p>${parents.length} 个样本 · ${rows.length} 个碳峰 · ${result.classes.length} 种局部环境 · ${probabilityLabel(result)}</p></div><div><a class="inline-link" href="/api/jobs/${state.job.id}/csv" download="PFN-NMR-carbon-probabilities.csv">导出完整 CSV ↓</a> <button class="quiet" data-action="export-json">JSON ↓</button> ${renderReportExportButton()}</div></div>
 <div class="atomic-result-leading"><p><b>排名最高的局部环境候选：</b>${escapeHtml(classLabel(ranked[0].id))} · ${probabilityLabel(result)} ${formatProbability(ranked[0].prob)}</p>${dataset().asset_kind==='frozen_carbon_first_shell'?tx('<p class="input-hint">当前为本机流程验证参考，每类 2 条 Context；尚未完成环境识别性能验证。</p>'):''}</div>
 <section class="atomic-result-workspace"><aside class="atomic-result-peaks"><h3>目标碳峰</h3>${parents.map(parent=>`<div class="atomic-parent"><h4>${escapeHtml(parent)}</h4>${rows.map((row,i)=>{const m=mapping.get(row.sample_id);if(m.sample_id!==parent)return '';const max=Math.max(...row.probabilities);return ui`<button class="atomic-result-peak ${state.sample===i?'current':''}" data-action="result-sample" data-value="${i}" title="${m.delta_c_ppm} ppm"><b>观测峰 ${peakNumber(m)} · δC ${m.delta_c_ppm.toFixed(3)} <small>ppm</small></b><span>${escapeHtml(classLabel(result.classes[row.probabilities.indexOf(max)]))} <strong>${formatProbability(max)}</strong></span></button>`}).join('')}</div>`).join('')}</aside>
 <div class="atomic-result-detail"><header><h3>${escapeHtml(peak.sample_id)} · ${atomicPeakDescription({index:peakNumber(peak)-1,shift:peak.delta_c_ppm,type:peak.carbon_type})}</h3><span>${atomicKind()} · ${outside?tx('目标峰超出绘图范围'):tx('目标峰已高亮')}</span></header>${record?atomicSpectrum(record,peak.target_resonance_id,false):''}
 <div class="atomic-environment-results">${ranked.slice(0,3).map((r,i)=>ui`<article><div class="atomic-rank">${i+1} / 局部环境</div><img src="${depict(dataset().classes.findIndex(c=>c.id===r.id))}" alt="${escapeHtml(classLabel(r.id))}局部环境"><h3>${escapeHtml(classLabel(r.id))}</h3><div><span>${probabilityLabel(result)}</span><strong>${formatProbability(r.prob)}</strong></div><meter min="0" max="1" value="${r.prob}" aria-label="${escapeHtml(classLabel(r.id))}概率"></meter></article>`).join('')}</div>
 <p class="atomic-result-caption">结构图是所预测的类别环境示意，琥珀色标出中心碳。当前只比较所选 ${result.classes.length} 类环境；未知样本的完整结构未被确定。</p></div></section>
 ${resultMethodDetails(result)}${renderCandidateBrowser(result,current)}<div class="bottom-bar"><p>峰表、所选碳峰及完整概率已保存于本机。</p><button class="quiet" data-action="new-analysis">调整本次碳峰</button></div>`;
}
