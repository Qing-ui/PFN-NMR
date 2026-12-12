/* UI_LOCALE_V1 */
'use strict';
Object.defineProperty(labels,"plans",{get:()=>tx("已保存任务"),configurable:true,enumerable:true});
const savedPlanView={items:[],detail:null,history:[],query:'',archived:false,total:0,offset:0,loading:false,detailLoading:false,error:'',errors:[],request:0,detailRequest:0};
const savePlanDialog={configuration:null,source:null,fromWorkbench:false,busy:false,signature:''};
function currentPlanConfiguration(){return {case:state.case,targets:[...state.selected],variant:state.variant,estimators:state.estimators,class_strategy:state.class_strategy,code_rows:state.code_rows,context_per_class:state.context_per_class,model_id:selectedModelId(),mode:state.mode,...(state.probability_method==='official_temperature'?{probability_method:state.probability_method}:{}),...(state.decision?{decision:state.decision}:{}),...(state.feature_recipe?{feature_recipe:state.feature_recipe}:{})};}
function planSignature(value){return JSON.stringify(Object.keys(value).sort().reduce((out,key)=>(out[key]=value[key],out),{}));}
function currentPlanReference(){
 if(state.unresolvedPlanRef)return state.unresolvedPlanRef;
 const plan=state.activePlan;
 return plan&&planSignature(plan.configuration)===planSignature(currentPlanConfiguration())?{id:plan.id,revision:plan.revision}:undefined;
}
function persistPlanReference(){
 const plan=state.activePlan;
 if(plan)sessionStorage.setItem('pfn-active-plan-v1',JSON.stringify({id:plan.id,revision:plan.revision}));
 else if(!state.unresolvedPlanRef)sessionStorage.removeItem('pfn-active-plan-v1');
}
async function restorePlanReference(){
 let value;
 try{value=JSON.parse(sessionStorage.getItem('pfn-active-plan-v1')||'null')}catch{sessionStorage.removeItem('pfn-active-plan-v1');return;}
 if(!value)return;
 const intent=workspaceIntent,signature=planSignature(currentPlanConfiguration());
 const current=()=>intent===workspaceIntent&&signature===planSignature(currentPlanConfiguration());
 try{const plan=await api(`/api/plans/${encodeURIComponent(value.id)}?revision=${encodeURIComponent(value.revision)}`);if(!current())return;state.activePlan=plan;state.unresolvedPlanRef=null;state.planRestoreError='';}
 catch(e){if(current()){state.unresolvedPlanRef=value;state.planRestoreError=e.message;}}
}
function renderPlanControls(){
 const plan=state.activePlan,dirty=plan&&!currentPlanReference(),disabled=state.step>=3||state.submitBusy;
 const status=plan&&(state.step>=3?tx('此运行关联的任务版本'):dirty?tx('有未保存修改 · 本次将按临时配置分析'):plan.readiness.ready?tx('已保存配置 · 参考与模型版本已绑定'):escapeHtml(uiMessage(plan.readiness.blockers.join('；'))));
 return ui`<section class="preset-controls">${state.unresolvedPlanRef?ui`<b>原任务暂时无法恢复</b><p>${escapeHtml(uiMessage(state.planRestoreError))}</p>`:plan?`<b title="${escapeHtml(plan.name)}">${escapeHtml(plan.name)} <span>v${plan.number}</span></b><p>${status}</p>`:''}<div><button class="quiet" data-action="plan-save-current" ${disabled||!dataset()||state.selected.length<minimumTargets()?'disabled':''}>${plan?tx('保存新版本'):tx('保存任务')}</button><button class="text-button" data-view="plans">打开任务</button>${plan||state.unresolvedPlanRef?ui`<button class="text-button" data-action="plan-detach" ${disabled?'disabled':''}>临时配置</button>`:''}</div></section>`;
}
function planDataset(plan){return state.boot.datasets.find(d=>d.id===plan.configuration.case);}
function planTargetLabel(plan,id){const d=planDataset(plan),item=d?.classes.find(c=>c.id===id);return item?uiRegisteredClass(item,d):id;}
function planDate(value){return new Date(value*1000).toLocaleString(uiLocaleTag(),{hour12:false});}
function isMatrixPlan(plan){return plan?.configuration.input_kind==='precomputed';}
function planInputLabel(plan){
 if(plan.configuration.mode==='evaluation')return tx('独立评估');
 return isMatrixPlan(plan)?tx('未知特征包'):tx('未知 NMR');
}
function planInputReuse(plan){
 if(!state.records.length)return 'empty';
 const previous=dataset(),next=planDataset(plan);
 const schema=previous?.preflight?.index?.schema_hash||Object.values(previous?.preflight?.indexes||{})[0]?.schema_hash;
 if(previous?.entity===plan.bindings.entity&&schema===plan.bindings.input_schema_hash){
  return isAtomic(next)&&atomicHydrogenCount(previous)!==atomicHydrogenCount(next)?'reselect':'keep';
 }
 return previous?.input_format===plan.bindings.input_format&&previous?.input_protocol_sha256===plan.bindings.protocol_sha256?'project':'incompatible';
}
function renderPlanUseActions(plan){
 const matrix=isMatrixPlan(plan),evaluation=plan.configuration.mode==='evaluation';
 const reuse=matrix||evaluation?'empty':planInputReuse(plan);
 const canReuse=['keep','reselect','project'].includes(reuse);
 const disabled=!planDataset(plan)||plan.archived||savedPlanView.detailLoading;
 const label=matrix?tx('使用特征方案 →'):evaluation?tx('进入独立评估 →'):canReuse?tx('沿用当前谱表 →'):tx('输入新样品 →');
 return ui`<div class="saved-plan-primary"><button class="primary" data-action="plan-use" ${disabled||matrix&&!plan.readiness.ready?'disabled':''}>${label}</button>
 ${canReuse?ui`<button class="quiet" data-action="plan-fresh" ${disabled?'disabled':''}>从空谱表开始</button>`:''}</div>`;
}
function renderPlanInputNote(plan){
 if(isMatrixPlan(plan)||plan.configuration.mode==='evaluation')return '';
 const reuse=planInputReuse(plan),count=state.records.length,d=planDataset(plan);
 if(reuse==='reselect'||reuse==='project'&&isAtomic(d))return ui`<p class="saved-plan-input-note">可沿用当前 ${count} 份谱表。请按 ${atomicKind(d)} 重新选择目标碳峰。</p>`;
 if(reuse==='keep'||reuse==='project')return ui`<p class="saved-plan-input-note">可沿用当前 ${count} 份谱表，或从空谱表开始。</p>`;
 if(reuse==='incompatible')return tx('<p class="saved-plan-input-note">当前谱表格式与此任务不同。打开后可录入新样品，已有输入可从草稿或运行记录找回。</p>');
 return '';
}
function planContextDescription(plan){
 const ready=plan.readiness;
 if(isMatrixPlan(plan)&&ready.model_count>1)return ui`${ready.model_count} 个独立目标模型`;
 if(ready.model_count>1)return ui`${ready.model_count} 个独立目标模型 · 共 ${ready.context_rows} 条模型输入（参考池 ${ready.reference_pool_rows} 行）`;
 return ui`${ready.context_rows} 条 Context`;
}
function renderSavedPlans(){
 const p=savedPlanView.detail,d=p&&planDataset(p),config=p?.configuration,head=p&&p.revision===p.latest_revision;
 const selectedId=savedPlanView.detailLoading?savedPlanView.loadingPlanId:p?.id;
 const matrix=isMatrixPlan(p),contextDescription=p&&planContextDescription(p);
 const feature=p?.bindings.feature_set;
 const featureTitle=matrix?escapeHtml(feature.name):escapeHtml(variants[config?.variant]);
 const modelTitle=p&&escapeHtml(modelLabelForId(config.model_id||'official_tabpfn3'));
 const canAdjust=d&&!p.archived&&!savedPlanView.detailLoading;
 const images=p&&d&&p.readiness.source_matches!==false?config.targets.slice(0,6).map(id=>{const item=d.classes.find(c=>c.id===id);return item?ui`<figure><img loading="lazy" src="/api/depict?${new URLSearchParams({case:d.id,index:item.index})}&ui_locale=${uiState.locale}" alt="${escapeHtml(uiRegisteredClass(item,d))}目标结构"><figcaption>${escapeHtml(uiRegisteredClass(item,d))}</figcaption></figure>`:''}).join(''):'';
 return ui`<main class="saved-plans-page"><header class="saved-plans-heading"><div><h1>已保存任务</h1><p>复用目标、参考和方法设置。每次样品输入与运行独立保存。</p></div><button class="primary" data-action="plan-save-current" ${!dataset()||state.step>=3||state.selected.length<minimumTargets()?'disabled':''}>保存当前任务</button></header>
 <div class="saved-plan-toolbar"><label for="saved-plan-search">查找任务</label><input id="saved-plan-search" type="search" maxlength="100" value="${escapeHtml(savedPlanView.query)}" placeholder="任务名称"><label class="check-option"><input id="saved-plan-archived" type="checkbox" ${savedPlanView.archived?'checked':''}>已归档</label><button class="quiet" data-action="plans-refresh">刷新</button></div>
 ${savedPlanView.error?`<div class="error-box" role="alert">${escapeHtml(uiMessage(savedPlanView.error))}</div>`:''}${savedPlanView.errors.length?tx('<div class="error-box">部分任务版本校验失败，原记录已保留。其他任务仍可使用。</div>'):''}
 <div class="saved-plan-browser"><aside class="saved-plan-list"><header><b>${savedPlanView.archived?tx('已归档'):tx('已保存')}任务</b><span>${savedPlanView.total}</span></header>${savedPlanView.loading&&!savedPlanView.items.length?tx('<p class="saved-plan-empty-note">正在读取任务…</p>'):savedPlanView.items.length?savedPlanView.items.map(plan=>ui`<button class="saved-plan-row ${selectedId===plan.id?'current':''}" data-action="plan-select" data-value="${plan.id}"><b>${escapeHtml(plan.name)}</b><span>${escapeHtml(uiDatasetTitle(planDataset(plan))||plan.configuration.case)}</span><small>${isMatrixPlan(plan)?tx('预计算特征')+' · ':''}${plan.configuration.targets.length} 个目标 · v${plan.number} <em>${plan.readiness.ready?tx('已就绪'):tx('需检查')}</em></small></button>`).join(''):`<p class="saved-plan-empty-note">${savedPlanView.archived?tx('没有已归档任务。'):savedPlanView.query?tx('没有匹配的任务。'):tx('尚未保存任务。先在工作台选择目标与方法，再保存即可。')}</p>`}${savedPlanView.total>50?ui`<div class="saved-plan-pagination"><button data-action="plans-page" data-value="${Math.max(0,savedPlanView.offset-50)}" ${!savedPlanView.offset?'disabled':''}>上一页</button><span>${savedPlanView.offset+1}–${Math.min(savedPlanView.total,savedPlanView.offset+50)}</span><button data-action="plans-page" data-value="${savedPlanView.offset+50}" ${savedPlanView.offset+50>=savedPlanView.total?'disabled':''}>下一页</button></div>`:''}</aside>
 <section class="saved-plan-detail">${p?ui`<header class="saved-plan-title"><div><div class="eyebrow">${escapeHtml(uiDatasetTitle(d)||config.case)}</div><h2>${escapeHtml(p.name)}</h2><p>版本 ${p.number} · ${planDate(p.created_at)}${!head?tx(' · 历史版本'):''}${p.archived?tx(' · 已归档'):''}</p></div>${renderPlanUseActions(p)}</header>
 <div class="saved-plan-status ${p.readiness.ready?'ready':''}" role="status"><strong>${savedPlanView.detailLoading?tx('正在读取所选版本…'):p.readiness.ready?tx('参考与模型已就绪'):tx('该版本需要检查')}</strong><span>${p.readiness.ready?ui`${contextDescription} · ${config.targets.length} 个输出目标`:p.readiness.blockers.map(value=>escapeHtml(uiMessage(value))).join('；')}</span></div>
 ${renderPlanInputNote(p)}
 <dl class="saved-plan-method-line"><div><dt>模型</dt><dd>${modelTitle}</dd></div><div><dt>特征方案</dt><dd>${matrix?featureTitle:featureRecipeLabel(config.feature_recipe)+' · '+featureTitle}</dd></div><div><dt>输入用途</dt><dd>${planInputLabel(p)}</dd></div><div><dt>参考来源</dt><dd>${escapeHtml(uiMessage(d?.source_domain||tx('参考来源待恢复')))}</dd></div></dl>
 <div class="saved-plan-version-tools"><label>查看版本<select id="saved-plan-version" ${savedPlanView.detailLoading?'disabled':''}>${savedPlanView.history.map(h=>`<option value="${h.revision}" ${h.revision===p.revision?'selected':''}>v${h.number} · ${escapeHtml(h.name)}</option>`).join('')}</select></label><div><button class="quiet" data-action="plan-adjust" ${canAdjust?'':'disabled'}>${matrix?tx('调整特征与方法'):tx('调整目标与方法')}</button><button class="quiet" data-action="plan-copy" ${savedPlanView.detailLoading?'disabled':''}>另存为新任务</button><button class="quiet" data-action="plan-archive" ${!head||savedPlanView.detailLoading?'disabled':''}>${p.archived?tx('恢复任务'):tx('归档')}</button></div></div>
 <section class="saved-plan-targets"><header><h3>所选目标</h3><span>${config.targets.length>6?tx('展示前6项 · 完整集合保存在此版本'):config.targets.length+tx(' 个目标')}</span></header>${images?`<div class="saved-plan-structures" data-count="${Math.min(config.targets.length,3)}">${images}</div>`:tx('<p class="saved-plan-empty-note">参考版本未能匹配，恢复后可查看对应结构。</p>')}<details><summary>完整常用结构与稳定 ID</summary><ul>${config.targets.map(id=>`<li><b>${escapeHtml(planTargetLabel(p,id))}</b><span class="code">${escapeHtml(id)}</span></li>`).join('')}</ul></details></section>
 <dl class="saved-plan-facts"><dt>特征方案</dt><dd>${matrix?ui`${featureTitle} · ${feature.columns} 个原始特征列`:featureRecipeLabel(config.feature_recipe)+' · '+featureTitle}</dd><dt>模型</dt><dd>${escapeHtml(modelLabelForId(config.model_id))} · ${config.estimators} 个视图</dd><dt>Context</dt><dd>${config.context_per_class?tx('每类至多 ')+config.context_per_class+(p.bindings.expected_code?.['context_policy.py']?tx(' 条参考记录'):tx(' 个结构组')):tx('所选目标全部合格参考')}</dd><dt>类别处理</dt><dd>${config.class_strategy==='manyclass'?tx('官方 ManyClass · ')+config.code_rows+tx(' 编码行'):tx('原生分类')}</dd><dt>输入用途</dt><dd>${planInputLabel(p)}</dd><dt>概率与阈值</dt><dd>${config.probability_method==='official_temperature'?tx('官方温度校准 · 保留原始概率'):tx('原始概率 · 未校准')} · ${config.decision?escapeHtml(decisionLabel(config.decision)):tx('不自动设阈值')}</dd></dl><details class="saved-plan-binding"><summary>版本绑定与来源</summary><dl><dt>参考快照</dt><dd>${escapeHtml(matrix?p.bindings.source.snapshot:p.bindings.source.blocks[0]?.snapshot)}</dd><dt>参考源特征协议</dt><dd class="code">${escapeHtml(matrix?feature.protocol_sha256:p.bindings.input_schema_hash)}</dd><dt>模型权重 SHA</dt><dd class="code">${escapeHtml(p.bindings.model?.expected_sha256||tx('此版本尚未绑定模型'))}</dd><dt>任务版本</dt><dd class="code">${p.revision}</dd></dl></details><p class="saved-plan-note">${matrix?tx('打开后可提交新的特征包。方法修改可另存为新版本。'):tx('使用任务不会读取其他运行的未知峰表，也不会启动模型。修改后保存为新版本，旧运行继续关联原版本。')}</p>`:
 ui`<div class="saved-plan-empty-detail"><h2>${savedPlanView.total?tx('选择左侧任务'):tx('把常用分析保存下来')}</h2><p>保存常用结构、参考版本、特征与模型设置。下次打开后直接提交新样品。</p><button data-view="workbench">进入工作台 →</button></div>`}</section></div></main>`;
}
async function chooseSavedPlan(id,revision){
 const request=++savedPlanView.detailRequest;savedPlanView.detailLoading=true;savedPlanView.loadingPlanId=id;if(state.view==='plans')render();
 const suffix=revision?'?revision='+encodeURIComponent(revision):'';
 try{
  const [plan,history]=await Promise.all([api('/api/plans/'+id+suffix),api('/api/plans/'+id+'/history')]);
  if(request!==savedPlanView.detailRequest)return;
  savedPlanView.detail=plan;savedPlanView.history=history;savedPlanView.error='';
 }catch(e){if(request===savedPlanView.detailRequest)savedPlanView.error=e.message;}
 finally{if(request===savedPlanView.detailRequest){savedPlanView.detailLoading=false;if(state.view==='plans')render();}}
}
async function loadSavedPlans(preferred,revision){
 const request=++savedPlanView.request,detailRequest=savedPlanView.detailRequest;savedPlanView.loading=true;savedPlanView.error='';if(state.view==='plans')render();
 try{
  const result=await api('/api/plans?'+new URLSearchParams({q:savedPlanView.query,archived:savedPlanView.archived?'1':'0',offset:savedPlanView.offset}));
  if(request!==savedPlanView.request)return;
  Object.assign(savedPlanView,{items:result.items,total:result.total,errors:result.errors,loading:false});
  if(savedPlanView.detailRequest!==detailRequest){if(state.view==='plans')render();return;}
  const id=preferred||((result.items.some(p=>p.id===savedPlanView.detail?.id)&&savedPlanView.detail.id)||result.items[0]?.id);
  if(id)await chooseSavedPlan(id,id===preferred?revision:undefined);else{savedPlanView.detailRequest++;savedPlanView.detailLoading=false;savedPlanView.detail=null;savedPlanView.history=[];if(state.view==='plans')render();}
 }catch(e){if(request===savedPlanView.request){savedPlanView.loading=false;savedPlanView.error=e.message;if(state.view==='plans')render();}}
}
async function applySavedPlan(plan,step=2,{fresh=false}={}){
 if(isMatrixPlan(plan))return applyMatrixPlan(plan,step===1);
 if(!planDataset(plan))throw new Error('当前工作区没有此任务的参考任务，请先恢复对应资产。');
 plan=JSON.parse(JSON.stringify(plan));
 const startsFromJob=Boolean(state.job);
 const ticket=beginWorkspaceTransition('plan',plan.id+':'+plan.revision,tx('正在载入任务：')+plan.name,()=>applySavedPlan(plan,step,{fresh}));
 try{
  const c=plan.configuration,d=planDataset(plan),reuse=planInputReuse(plan);
  const clearInput=fresh||reuse==='incompatible'||reuse==='empty',forkDraft=startsFromJob||clearInput&&state.records.length>0;
  let records=state.records,querySource=state.querySource;
  const parent=state.result?.query_row_mapping?.[state.sample]?.sample_id||state.result?.predictions?.[state.sample]?.sample_id;
  if(clearInput){
   if(forkDraft&&!startsFromJob){
    saveDraft();
    await flushInputDrafts();
    if(!workspaceCurrent(ticket))return false;
    if(!inputDrafts.db||inputDrafts.failed.has(inputDrafts.current?.id))throw new Error(tx('当前谱表草稿未能保存。请先导出输入或恢复草稿保存，再打开空谱表。'));
   }
   records=[];querySource='';
  }else if(reuse==='reselect'){
   records=records.map(record=>({...record,target_resonance_ids:[]}));
  }else if(reuse==='project'){
   const projected=records.map(r=>({sample_id:r.sample_id,carbon_rows:r.carbon_rows,proton_rows:r.proton_rows,target_resonance_ids:[]}));
   const checked=await api('/api/atomic-input',{records:projected,...(isAtomic(d)?{case:d.id}:{})},{signal:ticket.controller.signal});
   if(!workspaceCurrent(ticket))return false;
   records=isAtomic(d)?checked.records:checked.records.map(({target_resonance_ids,...r})=>r);
  }
  const sample=Math.max(0,records.findIndex(r=>r.sample_id===parent));
  const committed=commitWorkspaceTransition(ticket,{records,querySource,sample:parent?sample:Math.max(0,Math.min(state.sample,records.length-1)),case:c.case,selected:[...c.targets],
   task_kind:inferredTaskKind(d,c.targets),model_id:c.model_id||'official_tabpfn3',variant:c.variant,estimators:c.estimators,class_strategy:c.class_strategy,code_rows:c.code_rows,context_per_class:c.context_per_class,contextDefaultMode:'manual',contextDefaultKey:null,
   feature_recipe:c.feature_recipe||null,probability_method:c.probability_method||'raw',decision:c.decision||null,mode:c.mode,title:plan.name,step,view:'workbench',
   targetPage:0,targetSearch:'',focusClass:Math.max(0,d.classes.findIndex(item=>item.id===c.targets[0])),refs:[],refNumber:0,refNmr:false,history:[],atomicUndo:null,
   analysisEpoch:(state.analysisEpoch||0)+1,activePlan:plan,unresolvedPlanRef:null,planRestoreError:'',resultReadError:null,
   job:null,result:null,preview:null,error:'',requestKey:null,draftVersion:(state.draftVersion||0)+1},()=>{
    if(forkDraft)newInputDraft();resetNmrInputState();persistPlanReference();sessionStorage.removeItem('pfn-active-job');saveDraft();
   });
  if(committed&&step===1)await loadRefs();return committed;
 }catch(error){return failWorkspaceTransition(ticket,error);}
 finally{if(workspaceTransition.pending===ticket){clearTimeout(ticket.timer);workspaceTransition.pending=null;updateWorkspaceTransition();}}
}
function updateSavedPlanSaveInfo(){
 const c=savePlanDialog.configuration;
 if(!c)return;
 if(c.input_kind==='precomputed'){
  const feature=savePlanDialog.feature;
  setUiText($('#saved-plan-save-info'),ui`${c.targets.length} 个目标 · ${feature?.name||tx('参考特征')}。保存参考、特征与方法版本。每次输入特征包独立提交。`);
 }else{
  setUiText($('#saved-plan-save-info'),ui`${c.targets.length} 个目标 · ${featureRecipeLabel(c.feature_recipe)} · ${variants[c.variant]} · ${c.context_per_class?tx('每类至多')+c.context_per_class+tx('条参考记录'):tx('全部合格Context')}。保存时绑定当前参考与已校验模型；不包含当前NMR输入。`);
 }
}
function openSavePlan({source=null,copy=false,matrix=false}={}){
 if(savePlanDialog.busy){notify(tx('任务正在保存，完成后可在任务库查看。'));return;}
 const fromWorkbench=!source&&!matrix;
 const origin=source||(matrix?matrixView.plan:state.activePlan);
 const configuration=source?source.configuration:matrix?matrixPlanConfiguration():currentPlanConfiguration();
 const historical=origin&&origin.revision!==origin.latest_revision;
 const update=origin&&!copy&&!historical&&!origin.archived;
 const feature=matrix?matrixView.features.find(item=>item.id===configuration.feature_set_id):source?.bindings.feature_set;
 Object.assign(savePlanDialog,{configuration:structuredClone(configuration),source:origin,fromWorkbench,fromMatrix:matrix,
  matrixGeneration:matrix?matrixView.generation:null,feature,signature:planSignature(configuration)});
 $('#saved-plan-name').value=(origin?.name||(matrix?matrixView.title:state.title)||tx('新的已保存任务'))+(copy?tx(' · 副本'):'');
 $('#saved-plan-save-mode').value=update?'revision':'create';
 $('#saved-plan-save-mode option[value="revision"]').disabled=!origin||historical||origin.archived;
 updateSavedPlanSaveInfo();
 setUiText($('#saved-plan-save-error'),'');$('#save-plan-dialog').showModal();$('#saved-plan-name').focus();
}
window.handlePlanAction=async function(action,value){
 if(action==='plan-save-current'){openSavePlan();return true;}
 if(action==='plans-refresh'){await loadSavedPlans();return true;}
 if(action==='plans-page'){savedPlanView.offset=Number(value);await loadSavedPlans();return true;}
 if(action==='plan-select'){await chooseSavedPlan(value);return true;}
 if(['plan-use','plan-adjust','plan-fresh'].includes(action)){
  if(!savedPlanView.detailLoading)await applySavedPlan(savedPlanView.detail,action==='plan-adjust'?1:2,{fresh:action==='plan-fresh'});
  return true;
 }
 if(action==='plan-copy'){if(!savedPlanView.detailLoading)openSavePlan({source:savedPlanView.detail,copy:true});return true;}
 if(action==='plan-detach'){state.activePlan=null;state.unresolvedPlanRef=null;state.planRestoreError='';persistPlanReference();invalidate();render();return true;}
 if(action==='plan-archive'){
  if(savedPlanView.detailLoading)return true;
  const p=savedPlanView.detail,updated=await api('/api/plans/'+p.id+'/archive',{archived:!p.archived,base_revision:p.latest_revision});
  if(state.activePlan?.id===p.id)state.activePlan={...state.activePlan,archived:updated.archived};
  notify(updated.archived?tx('任务已归档，历史版本和运行保留。'):tx('任务已恢复。'));savedPlanView.detail=null;await loadSavedPlans();return true;
 }
 return false;
};
let planSearchTimer;
document.addEventListener('input',event=>{if(event.target.id==='saved-plan-search'){savedPlanView.query=event.target.value;savedPlanView.offset=0;clearTimeout(planSearchTimer);planSearchTimer=setTimeout(()=>loadSavedPlans(),160)}});
document.addEventListener('change',event=>{
 if(event.target.id==='saved-plan-archived'){savedPlanView.archived=event.target.checked;savedPlanView.offset=0;savedPlanView.detail=null;loadSavedPlans();}
 if(event.target.id==='saved-plan-version')chooseSavedPlan(savedPlanView.detail.id,event.target.value).catch(e=>{savedPlanView.error=e.message;render()});
});
$('#save-plan-submit').addEventListener('click',async()=>{
 if(savePlanDialog.busy)return;savePlanDialog.busy=true;$('#save-plan-submit').disabled=true;setUiText($('#saved-plan-save-error'),'');
 $('#saved-plan-name').disabled=true;$('#saved-plan-save-mode').disabled=true;
 const initialRef=state.activePlan?.revision||null;
 try{
  if(savePlanDialog.fromWorkbench&&savePlanDialog.signature!==planSignature(currentPlanConfiguration()))throw new Error('当前分析设置已变化，请重新打开保存窗口。');
  const matrixCurrent=()=>matrixDialog().open&&matrixView.generation===savePlanDialog.matrixGeneration&&savePlanDialog.signature===planSignature(matrixPlanConfiguration());
  if(savePlanDialog.fromMatrix&&!matrixCurrent())throw new Error(tx('当前分析设置已变化，请重新打开保存窗口。'));
  const name=$('#saved-plan-name').value.trim(),configuration=savePlanDialog.configuration,mode=$('#saved-plan-save-mode').value;
  let plan;
  if(mode==='revision'){
   const original=savePlanDialog.source;
   plan=await api('/api/plans/'+original.id+'/revisions',{name,configuration,base_revision:original.revision});
  }else{
   const signature=JSON.stringify({name,configuration:planSignature(configuration)}),previous=JSON.parse(sessionStorage.getItem('pfn-plan-save-pending')||'null');
   const key=previous?.signature===signature?previous.key:crypto.randomUUID();
   sessionStorage.setItem('pfn-plan-save-pending',JSON.stringify({signature,key}));
   plan=await api('/api/plans',{name,configuration,request_key:key});sessionStorage.removeItem('pfn-plan-save-pending');
  }
  if(savePlanDialog.fromMatrix&&matrixCurrent()){
   matrixView.plan=plan;
   matrixChanged();
   renderMatrix();
   if(state.view==='plans')await loadSavedPlans(plan.id,plan.revision);
  }else if(savePlanDialog.fromWorkbench&&state.step<3&&savePlanDialog.signature===planSignature(currentPlanConfiguration())&&initialRef===(state.activePlan?.revision||null)){
   const previous=currentPlanReference();
   state.activePlan=plan;state.unresolvedPlanRef=null;persistPlanReference();
   if(previous?.id!==plan.id||previous?.revision!==plan.revision)invalidate();
   else saveDraft();
   render();
  }
  else{savedPlanView.query='';savedPlanView.offset=0;savedPlanView.archived=false;await loadSavedPlans(plan.id);}
  $('#save-plan-dialog').close();notify(ui`已保存 ${plan.name} · v${plan.number}`);
 }catch(e){setUiText($('#saved-plan-save-error'),e.message);}
 finally{savePlanDialog.busy=false;$('#save-plan-submit').disabled=false;$('#saved-plan-name').disabled=false;$('#saved-plan-save-mode').disabled=false;}
});
