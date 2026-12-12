/* UI_LOCALE_V1 */
'use strict';

function manualContextCount(){
 return state.contextDefaultMode==='manual'?state.context_per_class:undefined;
}

function recommendedContextCount(d=dataset(),count=state.selected.length){
 const policy=d?.context_defaults;
 if(d?.target_kind==='multilabel'||count===2)return policy?.binary_per_class||24;
 return policy?.multiclass_per_class||24;
}
function operationalContextCount(d=dataset(),count=state.selected.length){
 const budget=d?.context_defaults?.default_context_rows||1536,multi=d?.target_kind==='multilabel';
 if(!multi&&count>160)return 2;
 return Math.max(1,Math.min(recommendedContextCount(d,count),Math.floor(budget/(multi?2:Math.max(1,count)))));
}
function resetContextDefault(){
 state.contextDefaultMode='recommended';state.context_per_class=operationalContextCount();
 state.contextDefaultKey=JSON.stringify(['context_rows_v3',state.case,state.selected]);
}
function syncContextDefault(){
 if(state.contextDefaultMode!=='recommended')return;
 const key=JSON.stringify(['context_rows_v3',state.case,state.selected]);
 if(state.contextDefaultKey!==key){state.context_per_class=operationalContextCount();state.contextDefaultKey=key;}
}
function renderContextControls(locked=false){
 return ui`<section class="context-controls"><label for="context-limit">${isMultilabel()?tx('正负各取（条）'):tx('每类参考数（条）')}<input id="context-limit" type="number" min="0" max="1000000" step="1" value="${Number.isFinite(state.context_per_class)?state.context_per_class:''}" list="context-presets" title="${escapeHtml(tx(isMultilabel()?'0：正负各用全部可用参考':'0：使用该类全部可用参考'))}" ${locked?'disabled':''}><datalist id="context-presets">${[0,2,8,24,50,100,200].map(n=>`<option value="${n}"></option>`).join('')}</datalist></label>${!locked?ui`<button class="text-button" data-action="context-recommended" ${state.contextDefaultMode==='recommended'?'hidden':''}>恢复系统默认</button>`:''}</section>`;
}
function renderContextUsage(info=state.selectionInfo){
 if(!info?.ready)return '';
 const budget=info.execution_budget,shortages=Object.values(budget?.shortages||{}).reduce((n,items)=>n+Object.keys(items).length,0);
 if(!shortages&&!budget?.performance_warning)return '';
 const notes=[];
 if(shortages)notes.push(ui`${shortages} 组参考少于设定的 ${nativeCount(state.context_per_class)} 条`);
 if(budget?.performance_warning)notes.push(tx('参考量超过 10,000 条，可能增加运行时间。'));
 return ui`<div class="context-usage ${budget?.performance_warning?'performance-warning':''}"><p>${notes.join(' · ')}</p>${shortages?`<details><summary>${tx('查看各类参考数')}</summary><div class="context-counts">${Object.entries(budget?.allocations||{}).map(([key,a])=>ui`${isMultilabel()?`<b>${escapeHtml(classLabel(key))}</b>`:''}${Object.entries(a.counts).map(([id,n])=>ui`<div><span>${escapeHtml(isMultilabel()?(id==='positive'?tx('含有'):tx('不含')):classLabel(id))}</span><b>${n} 条</b></div>`).join('')}`).join('')}</div></details>`:''}</div>`;
}
document.addEventListener('click',event=>{
 if(event.target.closest('[data-action="context-recommended"]')){resetContextDefault();invalidate();render();}
});

// Record edits before blur, so asynchronous redraws cannot restore an old count.
document.addEventListener('input',event=>{
 const el=event.target;if(el.id!=='context-limit'||state.step>=3||state.submitBusy)return;
 state.context_per_class=el.valueAsNumber;state.contextDefaultMode='manual';invalidate();
 const reset=document.querySelector('[data-action="context-recommended"]');if(reset)reset.hidden=false;
 if(Number.isInteger(state.context_per_class)&&state.context_per_class>=0&&state.context_per_class<=1000000)scheduleSelection();
 else{state.selectionInfo=null;updateSelectionStatus();}
});
