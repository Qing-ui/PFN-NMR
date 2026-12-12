/* UI_LOCALE_V1 */
'use strict';
const scopeRemainder='__pfn_scope_remainder__';
const scopeDialog={source:'',focus:[],domain:[],mode:'create',busy:false,generation:0,error:'',title:''};
let taskKindPending=null;
const taskKindSelections=new Map();
function inferredTaskKind(d=dataset(),targets=state.selected){
 if(d?.target_kind==='multilabel')return targets.length===1?'binary':'multilabel';
 return targets.length===2?'binary':'multiclass';
}
function selectedTaskKind(){
 return state.task_kind||inferredTaskKind();
}
function taskKindIssues(){
 if(taskKindPending)return [tx('正在切换任务类型…')];
 if(!['binary','multilabel','multiclass'].includes(selectedTaskKind()))return [tx('任务类型无效')];
 if(isMultilabel()&&selectedTaskKind()==='multiclass')return [tx('结构目标允许重叠；多分类用于互斥类别')];
 if(!isMultilabel()&&selectedTaskKind()==='multilabel')return [tx('当前类别互斥；多标签用于结构目标')];
 if(selectedTaskKind()==='binary'&&state.selected.length!==(isMultilabel()?1:2))return [isMultilabel()?tx('二分类请选择一个结构目标'):tx('二分类请选择两个候选类别')];
 return [];
}
function selectionFitsTaskKind(ids){
 if(selectedTaskKind()!=='binary'||ids.length<=(isMultilabel()?1:2))return true;
 notify(isMultilabel()?tx('要同时选择多个结构目标，请切换到多标签'):tx('要选择更多候选类别，请切换到多分类'));return false;
}
function renderTaskKindControls(){
 const d=dataset(),structural=d.target_kind==='multilabel',source=scopeSource(d)||d,current=selectedTaskKind();
 const locked=state.step>=3||state.submitBusy||!!taskKindPending;
 const options=structural?[['binary',tx('二分类')],['multilabel',tx('多标签')]]:
  [['binary',tx('二分类')],...(source.classes.length>2||current==='multiclass'?[['multiclass',tx('多分类')]]:[])];
 const positive=d.comparison?.focus.length===1?d.comparison.focus[0]:null;
 return ui`<div class="task-kind-controls"><label>任务类型<select id="analysis-task-kind" ${locked?'disabled':''}>${options.map(([kind,label])=>`<option value="${kind}" ${current===kind?'selected':''}>${label}</option>`).join('')}</select></label>
 ${positive?ui`<label>目标类别<select id="binary-positive" ${locked?'disabled':''}>${source.classes.map(c=>`<option value="${escapeHtml(c.id)}" ${c.id===positive?'selected':''}>${escapeHtml(scopeLabel(source,c.id))}</option>`).join('')}</select></label>`:''}
 </div>`;
}
async function chooseTaskKind(kind,positive=null){
 if(taskKindPending||state.submitBusy||state.step>=3)return;
 const d=dataset(),source=scopeSource(d),structural=d.target_kind==='multilabel';
 if(!['binary','multilabel','multiclass'].includes(kind))return;
 if(kind==='multilabel'&&!structural||kind==='multiclass'&&(structural||source.classes.length<3))return;
 if(kind===selectedTaskKind()&&!positive)return;
 if(structural){
  taskKindSelections.set(d.id+':'+selectedTaskKind(),[...state.selected]);
  rememberSelection();
  const first=state.selected[0]||defaultTargets(d)[0]||d.classes.find(c=>c.context_ready!==false)?.id;
  state.selected=kind==='binary'?(first?[first]:[]):taskKindSelections.get(d.id+':multilabel')||[...state.selected];
  state.task_kind=kind;invalidate();render();return;
 }
 if(isAtomic(d)){
  taskKindSelections.set(d.id+':'+selectedTaskKind(),[...state.selected]);
  rememberSelection();state.selected=kind==='binary'?state.selected.slice(0,2):d.classes.map(c=>c.id);
  if(state.selected.length<2)state.selected=d.classes.slice(0,2).map(c=>c.id);
  state.task_kind=kind;invalidate();render();return;
 }
 if(!d.comparison)taskKindSelections.set(source.id+':multiclass',[...state.selected]);
 const intent=workspaceIntent,signature=JSON.stringify(requestBody()),step=state.step,token={};taskKindPending=token;render();
 const current=()=>taskKindPending===token&&intent===workspaceIntent&&signature===JSON.stringify(requestBody())&&state.view==='workbench'&&state.step===step;
 const settings={variant:state.variant,estimators:state.estimators,model_id:selectedModelId(),feature_recipe:state.feature_recipe,probability_method:state.probability_method},limit=manualContextCount(),mode=state.mode,title=state.title;
 try{
  let nextCase=source.id;
  if(kind==='binary'){
   const focused=d.classes[state.focusClass]?.id;
   const target=positive||d.comparison?.focus[0]||(state.selected.includes(focused)?focused:null)||state.selected.find(id=>id!==scopeRemainder)||source.classes[0].id;
   const response=await api('/api/tasks/comparisons',{source_case:source.id,focus:[target],domain:d.comparison?.domain||source.classes.map(c=>c.id),title:scopeLabel(source,target)+' · '+tx('二分类')});
   if(!current())return;
   const boot=await api('/api/bootstrap');if(!current())return;state.boot=boot;nextCase=response.case;
  }
  if(!current())return;
  await setDataset(nextCase,{librarySettings:settings,taskKind:kind,contextPerClass:limit,step,mode,title,targets:kind==='multiclass'?taskKindSelections.get(source.id+':multiclass'):undefined});
 }finally{if(taskKindPending===token){taskKindPending=null;render();}}
}
function scopeSource(d=dataset()){return d?.comparison?state.boot.datasets.find(x=>x.id===d.comparison.source.case):d;}
function scopeLabel(d,id){const item=d?.classes.find(c=>c.id===id);return item?uiRegisteredClass(item,d):id;}
function renderTaskScope(d){
 if(d.target_kind==='multilabel'||d.entity==='carbon_resonance')return '';
 if(d.comparison)return ui`<section class="task-scope-summary"><div><b>目标与其余类别比较</b><p>${d.comparison.focus.length} 个目标分别输出；范围内另有 ${d.comparison.domain.length-d.comparison.focus.length} 个源类别合并为其余类。</p></div><div><button data-action="scope-inspect">查看比较范围</button><button class="quiet" data-action="scope-edit">编辑任务定义</button></div></section>`;
 if(!state.selected.length||d.corpus_task?.space==='coconut_taxonomy'&&state.selected.length>1)return '';
 return ui`<div class="task-scope-option">${state.selected.length===1?tx('可再选一类，或与其余类别比较。'):''}<button class="text-button" data-action="scope-create">与其余类别比较…</button></div>`;
}
function scopeDomainChoices(){
 const source=state.boot.datasets.find(d=>d.id===scopeDialog.source),choices=[{id:'all',label:tx('源任务的全部已知类别'),ids:source.classes.map(c=>c.id)}];
 for(const parent of source.taxonomy?.broad_classes||[]){const ids=taxonomyChildren(source,parent.id).map(c=>c.id);if(ids.length&&scopeDialog.focus.every(c=>ids.includes(c)))choices.push({id:parent.id,label:uiRegisteredClass(parent,{custom:false}),ids});}
 if(!choices.some(c=>JSON.stringify(c.ids)===JSON.stringify(scopeDialog.domain)))choices.push({id:'saved',label:tx('已保存的明确范围'),ids:scopeDialog.domain});
 return choices;
}
function scopeDialogBody(){
 const source=state.boot.datasets.find(d=>d.id===scopeDialog.source),rest=scopeDialog.domain.filter(c=>!scopeDialog.focus.includes(c)),inspect=scopeDialog.mode==='inspect';
 const list=ids=>`<div class="scope-class-list">${ids.map(id=>ui`<div><span>${escapeHtml(scopeLabel(source,id))}</span><small>${escapeHtml(id)}</small>${inspect?ui`<button class="text-button" data-action="scope-reference" data-value="${escapeHtml(id)}">参考结构与NMR →</button>`:''}</div>`).join('')}</div>`;
 return ui`<p>每个所选目标保留独立输出；明确范围内的其他已知类别合并为一类。范围外及缺失标签的记录排除。</p>${inspect?'':ui`<label class="scope-field">任务名称<input id="scope-title" maxlength="100" value="${escapeHtml(scopeDialog.title)}"></label><label class="scope-field">比较范围<select id="scope-domain">${scopeDomainChoices().map(c=>`<option value="${escapeHtml(c.id)}" ${JSON.stringify(c.ids)===JSON.stringify(scopeDialog.domain)?'selected':''}>${escapeHtml(c.label)}</option>`).join('')}</select></label>`}<div class="scope-columns"><section><h3>分别判断的目标 · ${scopeDialog.focus.length} 类</h3>${list(scopeDialog.focus,'focus')}</section><section><h3>合并为其余类 · ${rest.length} 个源类别</h3>${list(rest,'remainder')}</section></div><p class="input-hint">其余类只代表以上明确类别的集合，不代表所有未知化学空间，也不是历史584的OTHER或模型拒判。</p>${!rest.length?tx('<p class="error" role="alert">范围内没有其余类别，请扩大比较范围或返回普通类别任务。</p>'):''}${scopeDialog.error?`<p class="error" role="alert">${escapeHtml(uiMessage(scopeDialog.error))}</p>`:''}<footer><button data-action="scope-close">${inspect?tx('关闭'):tx('返回')}</button>${inspect?'':ui`<button class="primary" data-action="scope-save" ${!rest.length||scopeDialog.busy?'disabled':''}>${scopeDialog.busy?tx('正在保存…'):tx('保存定义并使用')}</button>`}</footer>`;
}
function renderScopeDialog(){setUiHtml($('#task-scope-content'),scopeDialogBody);}
function openScopeDialog(mode='create'){
 const d=dataset(),source=scopeSource(d);scopeDialog.generation++;
 Object.assign(scopeDialog,{source:source.id,focus:[...(d.comparison?.focus||state.selected)],domain:[...(d.comparison?.domain||source.classes.map(c=>c.id))],mode,busy:false,error:'',title:d.comparison?uiDatasetTitle(d):ui`${state.title} · 与其余类比较`});
 if(mode==='create'&&!d.comparison&&source.taxonomy?.space==='fine'){const ids=taxonomyChildren(source,taxonomyBranch()).map(c=>c.id);if(taxonomyBranch()&&scopeDialog.focus.every(c=>ids.includes(c)))scopeDialog.domain=ids;}
 renderScopeDialog();$('#task-scope-dialog').showModal();
}
function renderScopeReference(){return ui`<section class="scope-reference-note"><h3>其余类没有单一结构</h3><p>这是比较范围内多个已知类别的集合。请按具体源类别核查其参考结构与NMR。</p><button data-action="scope-inspect">查看范围内的具体类别 →</button></section>`;}
window.handleTaskScopeAction=async function(action,value){
 if(action==='task-kind'){await chooseTaskKind(value);return true;}
 if(!action.startsWith('scope-'))return false;
 if(action==='scope-create'){openScopeDialog();return true;}
 if(action==='scope-inspect'){openScopeDialog('inspect');return true;}
 if(action==='scope-close'){if(!scopeDialog.busy)$('#task-scope-dialog').close();return true;}
 if(action==='scope-edit'){const d=dataset();await setDataset(d.comparison.source.case,{targets:d.comparison.focus});Object.assign(scopeDialog,{domain:[...d.comparison.domain]});openScopeDialog();scopeDialog.domain=[...d.comparison.domain];renderScopeDialog();return true;}
 if(action==='scope-reference'){$('#task-scope-dialog').close();await openReferences(value);return true;}
 if(action==='scope-save'){
  if(scopeDialog.busy)return true;
  const generation=scopeDialog.generation,origin=workspaceIntent,body={source_case:scopeDialog.source,focus:[...scopeDialog.focus],domain:[...scopeDialog.domain],title:scopeDialog.title};scopeDialog.busy=true;scopeDialog.error='';renderScopeDialog();
  try{const response=await api('/api/tasks/comparisons',body);if(generation!==scopeDialog.generation||!$('#task-scope-dialog').open||origin!==workspaceIntent)return true;
   const boot=await api('/api/bootstrap');if(generation!==scopeDialog.generation||!$('#task-scope-dialog').open||origin!==workspaceIntent)return true;
   const settings={variant:state.variant,estimators:state.estimators,model_id:selectedModelId(),feature_recipe:state.feature_recipe,probability_method:state.probability_method};
   state.boot=boot;$('#task-scope-dialog').close();
   await setDataset(response.case,{title:response.entry.title,librarySettings:settings,contextPerClass:manualContextCount()});
  }catch(error){if(generation===scopeDialog.generation){scopeDialog.error=error.message;renderScopeDialog();}}
  finally{if(generation===scopeDialog.generation){scopeDialog.busy=false;if($('#task-scope-dialog').open)renderScopeDialog();}}
  return true;
 }
 return true;
};
document.addEventListener('input',event=>{if(event.target.id==='scope-title')scopeDialog.title=event.target.value;});
document.addEventListener('change',event=>{if(event.target.id==='scope-domain'){scopeDialog.domain=[...scopeDomainChoices().find(c=>c.id===event.target.value).ids];scopeDialog.error='';renderScopeDialog();}});
document.addEventListener('change',event=>{if(event.target.id==='binary-positive')chooseTaskKind('binary',event.target.value).catch(error=>notify(error.message));});
document.addEventListener('pfn-locale-change',()=>{if($('#task-scope-dialog').open)renderScopeDialog();});
document.addEventListener('DOMContentLoaded',()=>{$('#task-scope-dialog').addEventListener('close',()=>{scopeDialog.generation++;scopeDialog.busy=false;});});

document.addEventListener('change',event=>{
 if(event.target.id!=='analysis-task-kind')return;
 chooseTaskKind(event.target.value).catch(error=>{notify(error.message);render();});
});
