/* UI_LOCALE_V1 */
'use strict';

function systemStructureDefaults(){return state.boot?.system_structure_defaults||{};}
function applySystemStructureSupport(){
 const profile=systemStructureDefaults(),support=new Map((profile.targets||[]).map(t=>[t.revision,t]));
 lib.targets=lib.targets.map(t=>originalFragment(t)?t:{...t,prepared:false,context_ready:false,context_support:null,
  ...(lib.snapshot===profile.snapshot_id&&support.has(t.revision)?support.get(t.revision):{})});
}
function renderLibraryReference(){
 const profile=systemStructureDefaults(),system=lib.snapshot===profile.snapshot_id;
 return ui`<section class="library-source"><label for="library-snapshot">参考库</label><select id="library-snapshot"><option value="">选择参考库</option>${lib.snapshots.filter(s=>lib.mode==='structure'||!s.corpus).map(s=>ui`<option value="${s.snapshot_id}" ${s.snapshot_id===lib.snapshot?'selected':''}>${s.snapshot_id===profile.snapshot_id?tx('系统参考')+' · ':''}${escapeHtml(s.name)} · ${s.report.valid_rows}条</option>`).join('')}</select><button class="quiet" data-action="open-reference-import">添加自己的参考库</button>${lib.snapshot&&!activeSnapshot()?.corpus&&(lib.kind==='frozen'||selectedTargetRows().some(originalFragment))?ui`<button class="quiet" data-action="prepare-fragments" data-value="${lib.snapshot}">准备 / 查看原412</button>`:''}</section>
 ${!system&&lib.loaded&&!lib.snapshot?ui`<div class="default-status"><b>系统参考尚未连接</b><p>${escapeHtml(uiMessage(profile.reason||tx('请检查系统参考配置，或选择已有参考库。')))}</p><button data-action="open-reference-import">连接自己的参考库</button></div>`:''}`;
}
function libraryModels(){
 const kind=lib.mode==='structure'?'multilabel':'single_label';
 const final=finalModelPoolReady();
 return (state.boot.assets?.models?.models||[]).filter(m=>m.model_id==='official_tabpfn3'||
  (!final||m.deployment?.role)&&!lib.run_settings?.feature_recipe&&
  (m.compatibility?.inherit_official_v3||m.compatibility?.context_contracts?.some(c=>c.entity==='molecule'&&c.target_kind===kind&&c.variants.includes(lib.variant))));
}
function libraryModelId(models=libraryModels()){
 if(models.some(m=>m.model_id===lib.model_id))return lib.model_id;
 const role=lib.mode==='structure'?'fragment':'taxonomy';
 return models.find(m=>m.ready&&m.deployment?.role===role)?.model_id||'official_tabpfn3';
}
function renderLibraryRunSettings(){
 const models=libraryModels(),selected=libraryModelId(models),locked=lib.compiling||lib.refreshing?'disabled':'';
 const structure=lib.mode==='structure',count=structure?lib.selected.length:annotationDraft().comparisonDomain?2:annotationTargets().length;
 const recommended=operationalContextCount({target_kind:structure?'multilabel':'single_label'},count);
 return ui`<section class="builder-model-controls" aria-label="运行设置">
 <label>输入模态<select id="library-variant" ${locked}>${Object.entries(variants).map(([key,label])=>`<option value="${key}" ${key===lib.variant?'selected':''}>${escapeHtml(label)}</option>`).join('')}</select></label>
 <label>预测模型<select id="library-model" ${locked}>${models.map(m=>`<option value="${escapeHtml(m.model_id)}" ${m.model_id===selected?'selected':''}>${escapeHtml(registeredModelLabel(m))}</option>`).join('')}</select></label>
 <label>${structure?tx('正负各取（条）'):tx('每类参考数（条）')}<input id="library-context-limit" type="number" min="0" max="1000000" step="1" value="${lib.context_per_class??recommended}" placeholder="${recommended}" title="${escapeHtml(tx(structure?'0：正负各用全部可用参考':'0：使用该类全部可用参考'))}" ${locked}></label>
 </section>`;
}
function isStructureBuilder(){const task=dataset();return !!((task?.custom||task?.asset_kind==='corpus_user_structure')&&!task.fragment_preparation&&isMultilabel()&&state.step===2);}
function renderCustomTaskEntry(){
 return ui`<details class="custom-task-entry" ${analysisView.custom?'open':''}>
  <summary>自定义任务</summary>
  <div class="custom-task-actions">
   <button class="text-button" data-action="builder-library">系统结构库</button>
   <button class="text-button" data-action="builder-draw">绘制结构</button>
   <button class="text-button" data-action="builder-import">导入结构</button>
   <button class="text-button" data-action="private-carbon">逐碳参考</button>
  </div>
 </details>`;
}
function renderBuilderProgress(stage){
 return ui`<div class="builder-progress" aria-label="结构任务流程"><span class="${stage===1?'current':'complete'}">1 · 选择或绘制结构</span><span class="${stage===2?'current':''}">2 · NMR、模型与运行</span><span>3 · 查看结构结果</span></div>`;
}
function renderBuilderTargets(){
 if(!isStructureBuilder())return '';
 return ui`${renderBuilderProgress(2)}<section class="builder-targets"><header><div><h2>本次结构任务</h2>${state.selectionInfo?.prediction_only?ui`<span class="tag neutral" title="${escapeHtml(tx(predictionOnlyMessage))}">仅预测</span>`:''}</div><button class="quiet" data-action="builder-edit-targets">修改结构与参考</button></header><div class="builder-target-strip">${state.selected.map(id=>{const c=dataset().classes.find(c=>c.id===id);return `<figure><img src="/api/target-image?revision=${encodeURIComponent(c.revision)}&ui_locale=${uiState.locale}" alt="${escapeHtml(classLabel(id))}"><figcaption>${escapeHtml(classLabel(id))}</figcaption></figure>`;}).join('')}</div></section>`;
}
async function openLibraryTask(caseId){
 const settings={...lib.run_settings,model_id:libraryModelId(),variant:lib.variant,estimators:lib.estimators};
 if(state.boot.datasets.find(d=>d.id===caseId)?.target_kind!=='multilabel')settings.decision=null;
 return setDataset(caseId,{step:2,contextPerClass:lib.context_per_class,librarySettings:settings});
}
document.addEventListener('change',event=>{
 const fields={'library-model':'model_id','library-variant':'variant','library-estimators':'estimators'},key=fields[event.target.id];
 if(key&&!lib.compiling){lib[key]=key==='estimators'?Number(event.target.value):event.target.value;saveLibraryDraft();render();}
 if(event.target.id==='library-snapshot'){applySystemStructureSupport();render();}
});

document.addEventListener('input',event=>{
 const el=event.target;
 if(el.id!=='library-context-limit'||lib.compiling||!el.validity.valid)return;
 lib.context_per_class=el.value===''?undefined:el.valueAsNumber;
 saveLibraryDraft();
});
