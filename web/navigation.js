/* UI_LOCALE_V1 */
'use strict';

let workspaceIntent=0;
const workspaceTransition={pending:null,failure:null};
function workspaceSignature(){return JSON.stringify([state.view,state.case,state.step,state.job?.id,state.sample,state.draftVersion||0,state.title,state.selected,state.variant,state.estimators,state.mode,state.class_strategy,state.code_rows,state.context_per_class,state.probability_method,state.decision,state.activePlan?.revision,state.feature_recipe,state.model_id]);}
function noteWorkspaceIntent(){
 workspaceIntent++;
 const pending=workspaceTransition.pending;
 if(pending){clearTimeout(pending.timer);pending.controller.abort();workspaceTransition.pending=null;}
 workspaceTransition.failure=null;updateWorkspaceTransition();
}
function beginWorkspaceTransition(kind,key,label,retry){
 noteWorkspaceIntent();
 clearTimeout(noticeTimer);document.getElementById('notification').hidden=true;
 const ticket={kind,key,label,retry,intent:workspaceIntent,signature:workspaceSignature(),records:state.records,controller:new AbortController()};
 ticket.timer=setTimeout(()=>{ticket.timedOut=true;ticket.controller.abort();},30000);
 workspaceTransition.pending=ticket;updateWorkspaceTransition();return ticket;
}
function workspaceCurrent(ticket){return workspaceTransition.pending===ticket&&ticket.intent===workspaceIntent&&ticket.signature===workspaceSignature()&&ticket.records===state.records;}
function finishWorkspaceTransition(ticket){
 if(!workspaceCurrent(ticket))return false;
 clearTimeout(ticket.timer);workspaceTransition.pending=null;updateWorkspaceTransition();return true;
}
function commitWorkspaceTransition(ticket,patch,persist){
 if(!workspaceCurrent(ticket))return false;
 const previous=Object.fromEntries(Object.keys(patch).map(key=>[key,state[key]]));
 const disclosure=resultDisclosureSource,review={...reviewView},nmr={...nmrView};
 if(!finishWorkspaceTransition(ticket))return false;
 try{Object.assign(state,patch);render();}
 catch(error){
  Object.assign(state,previous);resultDisclosureSource=disclosure;Object.assign(reviewView,review);Object.assign(nmrView,nmr);
  workspaceTransition.failure={label:ticket.label,message:tx('这份记录的显示数据不完整，已保留当前内容，请重试或检查原记录。'),debug:error.message,retry:ticket.retry};
  render();return false;
 }
 if(state.view!=='runs'&&typeof historyViewMarker==='function')historyViewMarker(false);
 try{persist();}
 catch(error){
  sessionStorage.removeItem('pfn-active-job');sessionStorage.removeItem('pfn-active-plan-v1');
  notify(tx('内容已打开，但浏览器会话未能保存；刷新后请从运行记录或方案库重新打开。'));
 }
 return true;
}
function failWorkspaceTransition(ticket,error){
 if(!workspaceCurrent(ticket)){
  if(workspaceTransition.pending===ticket){clearTimeout(ticket.timer);ticket.controller.abort();workspaceTransition.pending=null;updateWorkspaceTransition();}
  return false;
 }
 clearTimeout(ticket.timer);ticket.controller.abort();workspaceTransition.pending=null;
 if(error.name!=='AbortError'||ticket.timedOut)workspaceTransition.failure={label:ticket.label,message:ticket.timedOut?tx('读取超过30秒，请检查本地服务后重试。'):error.message,retry:ticket.retry};
 updateWorkspaceTransition();return false;
}
function updateWorkspaceTransition(){
 const top=document.querySelector('.topbar');if(!top)return;
 let status=document.getElementById('workspace-load-status');
 if(!status){status=document.createElement('div');status.id='workspace-load-status';status.className='workspace-load-status';status.setAttribute('role','status');status.setAttribute('aria-live','polite');top.insertBefore(status,top.querySelector('.top-meta'));}
 const pending=workspaceTransition.pending;
 status.hidden=!pending;document.body.classList.toggle('workspace-opening',!!pending);
 if(pending)setUiHtml(status,()=>(ui`<span class="workspace-loading-dot" aria-hidden="true"></span><span class="workspace-load-label" title="${escapeHtml(pending.label)}">${escapeHtml(pending.label)}</span><button data-workspace-action="cancel">取消打开</button>`));
 const planActions=['plan-use','plan-adjust','plan-fresh'];
 document.querySelectorAll('[data-action="open-run"],[data-action="plan-use"],[data-action="plan-adjust"],[data-action="plan-fresh"]').forEach(button=>{
  if(button.dataset.workspaceLabel){setUiText(button,button.dataset.workspaceLabel);button.disabled=button.dataset.workspaceDisabled==='true';button.removeAttribute('aria-busy');delete button.dataset.workspaceLabel;delete button.dataset.workspaceDisabled;}
  if(pending&&(pending.kind==='job'&&button.dataset.action==='open-run'&&button.dataset.value===pending.key||pending.kind==='plan'&&planActions.includes(button.dataset.action))){button.dataset.workspaceLabel=button.textContent;button.dataset.workspaceDisabled=String(button.disabled);button.disabled=true;setUiText(button,tx('正在打开…'));button.setAttribute('aria-busy','true');}
 });
 document.getElementById('workspace-load-error')?.remove();
 const failure=workspaceTransition.failure;
 if(failure){
  const panel=document.createElement('section');panel.id='workspace-load-error';panel.className='workspace-load-error';panel.setAttribute('role','alert');
  setUiHtml(panel,()=>(ui`<div><b>未能打开，已保留当前内容</b><p>${escapeHtml(uiMessage(failure.message))}</p></div><div><button data-workspace-action="retry">重试打开</button><button class="quiet" data-workspace-action="dismiss">关闭提示</button></div>`));
  const heading=document.querySelector('#app-content .page-heading');
  if(heading)heading.insertAdjacentElement('afterend',panel);else document.querySelector('#app-content main, #app-content')?.prepend(panel);
 }
}
function validateJobBundle(job,records,result){
 if(!job||typeof job.id!=='string'||!['query','evaluation'].includes(job.mode)||!Number.isInteger(job.input_count)||job.input_count<=0||!Array.isArray(job.targets)||!job.targets.length||new Set(job.targets).size!==job.targets.length)throw Error(tx('运行元信息不完整，未切换当前内容。'));
 const source=state.boot.datasets.find(d=>d.id===job.case);
 if(!source||job.targets.some(c=>!source.classes.some(d=>d.id===c)))throw Error(tx('此运行的参考任务或目标版本当前不可用，请恢复对应资产后重试。'));
 if(!Array.isArray(records)||job.mode==='query'&&!records.length)throw Error(tx('运行输入未完整读取，未切换当前内容。'));
 if(job.mode==='query'&&records.some(r=>!r||!Array.isArray(r.carbon_rows)||!Array.isArray(r.proton_rows)))throw Error(tx('保存的输入峰表不完整。'));
 if(job.status!=='succeeded')return;
 if(!result||result.job_id!==job.id||result.status!=='passed'||JSON.stringify(result.classes)!==JSON.stringify(job.targets)||!Array.isArray(result.predictions)||result.rows!==job.input_count||result.predictions.length!==result.rows)throw Error(tx('结果与运行的来源、目标顺序或样品数不一致，未显示这份结果。'));
 if(job.feature_recipe){const fitted=result.feature_recipe;if(!validFeatureRecipe(job.feature_recipe)||!fitted||planSignature(job.feature_recipe)!==planSignature(fitted.configuration)||fitted.query_refit!==false||(job.target_kind==='multilabel'?!structuralFeatureResultMatches(job,result):fitted.source?.case!==job.case||fitted.source?.task_id!==job.task_id))throw Error(tx('动态特征结果与原运行配置不一致'));}else if(result.feature_recipe)throw Error(tx('动态特征结果与原运行配置不一致'));
 const ids=result.predictions.map(row=>row.sample_id);
 if(!result.timings||['prepare_seconds_excluding_heavy_imports','first_predict_seconds'].some(key=>typeof result.timings[key]!=='number'||!Number.isFinite(result.timings[key])||result.timings[key]<0))throw Error(tx('结果的运行信息不完整，未显示这份结果。'));
 if(result.decisions&&job.targets.some(id=>{const t=result.decisions.per_target?.[id]?.threshold;return typeof t!=='number'||!Number.isFinite(t)||t<0||t>1;}))throw Error(tx('结构目标的原判定线不完整。'));
 if(ids.some(id=>typeof id!=='string'||!id.trim())||new Set(ids).size!==ids.length)throw Error(tx('结果的样品标识无效或重复。'));
 for(const row of result.predictions){
  for(const key of ['probabilities',...(result.calibration_fitted?['raw_probabilities']:[])]){
   if(!Array.isArray(row[key])||row[key].length!==job.targets.length||row[key].some(p=>typeof p!=='number'||!Number.isFinite(p)||p<0||p>1))throw Error(tx('结果概率的目标顺序、形状或数值无效。'));
  }
  if(result.decisions&&(!Array.isArray(row.decisions)||row.decisions.length!==job.targets.length||row.decisions.some(v=>v!==0&&v!==1)))throw Error(tx('结构判定结果不完整。'));
 }
 if(job.mode!=='query')return;
 const recordIds=records.map(r=>r.sample_id);
 if(recordIds.some(id=>typeof id!=='string'||!id.trim())||new Set(recordIds).size!==recordIds.length)throw Error(tx('保存的输入样品标识无效或重复。'));
 if(source.entity==='carbon_resonance'){
  const mapping=result.query_row_mapping,nh=atomicHydrogenCount(source),selected=records.flatMap(r=>(r.target_resonance_ids||[]).map(t=>({sample:r.sample_id,target:t})));
  if(result.query_encoder?.required_center_h_count!==nh||selected.length!==ids.length||(source.id!=='carbon_CH3'&&result.query_encoder?.task_contract_sha256!==source.atomic_task?.contract_sha256))throw Error(tx('逐碳编码结果与任务类型不一致。'));
  if(!Array.isArray(mapping)||mapping.length!==ids.length||mapping.some((m,i)=>{
   const record=records.find(r=>r.sample_id===m.sample_id),peak=record?.carbon_rows?.find(r=>r[0]===m.target_resonance_id);
   return m.row_id!==ids[i]||!peak||peak[1]!==m.delta_c_ppm||peak[2]!==nh||m.carbon_type!==nh||m.associated_protons!==nh||record.proton_rows.filter(h=>h[1]===m.target_resonance_id).length!==nh||selected[i].sample!==m.sample_id||selected[i].target!==m.target_resonance_id||m.row_id!==m.sample_id+':C'+m.target_resonance_id;
  }))throw Error(tx('逐碳结果与原样品或所选峰不一致。'));
 }else if(JSON.stringify(recordIds)!==JSON.stringify(ids))throw Error(tx('结果行与原输入样品不一致，未显示这份结果。'));
}
function renderResultReadError(job){
 const error=state.resultReadError;
 return error?.job_id===job.id?ui`<section class="run-result-read-error" role="alert"><b>计算已完成，结果尚未读入</b><p>${escapeHtml(uiMessage(error.message))}</p><button class="primary" data-action="reload-result">重新读取结果</button></section>`:'';
}
function openJob(id,{destinationView='workbench'}={}){
 const pending=workspaceTransition.pending;
 if(pending?.kind==='job'&&pending.key===id&&workspaceCurrent(pending))return pending.promise;
 const ticket=beginWorkspaceTransition('job',id,tx('正在打开分析记录…'),()=>openJob(id,{destinationView}));
 ticket.promise=(async()=>{
  try{
   const options={signal:ticket.controller.signal},job=await api(`/api/jobs/${encodeURIComponent(id)}`,undefined,options);
   if(!workspaceCurrent(ticket))return false;
   if(job.id!==id)throw Error(tx('读取到的运行标识与所选记录不一致。'));
   if(job.input_kind==='precomputed')return await openMatrixJob(job,ticket);
   ticket.label=tx('正在读取：')+(job.title||tx('分析记录'));updateWorkspaceTransition();
   const [input,output,plan]=await Promise.allSettled([
    api(`/api/jobs/${encodeURIComponent(id)}/input`,undefined,options),
    job.status==='succeeded'?api(`/api/jobs/${encodeURIComponent(id)}/result`,undefined,options):Promise.resolve(null),
    job.plan_ref?api('/api/plans/'+job.plan_ref.id+'?revision='+encodeURIComponent(job.plan_ref.revision),undefined,options):Promise.resolve(null)
   ]);
   if(!workspaceCurrent(ticket))return false;
   if(input.status==='rejected')throw input.reason;if(output.status==='rejected')throw output.reason;
   validateJobBundle(job,input.value,output.value);
   let activePlan=null,planRestoreError='';
   if(plan.status==='rejected')planRestoreError=ticket.timedOut?tx('方案来源读取超时，结果本身已完整读取。'):plan.reason.message;
   else if(job.plan_ref){if(plan.value?.id===job.plan_ref.id&&plan.value.revision===job.plan_ref.revision)activePlan=plan.value;else planRestoreError=tx('方案版本与原运行引用不一致');}
   return commitWorkspaceTransition(ticket,{job,case:job.case,task_kind:inferredTaskKind(state.boot.datasets.find(d=>d.id===job.case),job.targets),selected:[...job.targets],title:job.title,mode:job.mode,model_id:job.model_id||'official_tabpfn3',variant:job.variant,estimators:job.estimators,
    class_strategy:job.class_strategy||'native',code_rows:job.code_rows||8,context_per_class:job.context_per_class??0,contextDefaultMode:'manual',contextDefaultKey:null,feature_recipe:job.feature_recipe||null,probability_method:job.probability_method||'raw',decision:job.decision||null,
    sample:0,view:destinationView,records:input.value,querySource:tx('已保存的运行输入'),result:output.value,step:job.status==='succeeded'?4:3,
    activePlan,unresolvedPlanRef:activePlan?null:job.plan_ref||null,planRestoreError,resultReadError:null,
    resultDetailsOpen:false,resultEvaluationOpen:false,resultRunOpen:false,preview:null,error:'',refs:[],refNumber:0,refNmr:false},()=>{
    resetNmrInputState();persistPlanReference();sessionStorage.setItem('pfn-active-job',id);
   });
  }catch(error){return failWorkspaceTransition(ticket,error);}
  finally{if(workspaceTransition.pending===ticket){clearTimeout(ticket.timer);workspaceTransition.pending=null;updateWorkspaceTransition();}}
 })();return ticket.promise;
}
async function restoreWorkspaceSession(intent){
 await loadRefs();if(intent!==workspaceIntent)return;
 const pending=sessionStorage.getItem('pfn-submit-key');
 if(pending){
  const found=await api('/api/jobs/lookup',{request_key:pending});if(intent!==workspaceIntent)return;
  if(found.job){sessionStorage.setItem('pfn-active-job',found.job.id);sessionStorage.removeItem('pfn-submit-key');sessionStorage.removeItem('pfn-submit-signature');}
 }
 const job=sessionStorage.getItem('pfn-active-job');
 if(window.restoreMatrixSession&&await window.restoreMatrixSession(intent))return;
 if(intent!==workspaceIntent)return;
 if(window.restoreRunHistoryView&&await window.restoreRunHistoryView())return;
 if(job){
  const opened=await openJob(job);
  if(!opened){if(sessionStorage.getItem('pfn-active-job')===job)sessionStorage.removeItem('pfn-active-job');return;}
 }
 if(window.restoreReferenceView){try{await window.restoreReferenceView();}catch(error){notify(tx('参考视图未能恢复：')+error.message);}}
}
// Explicit user interaction wins over pending navigation, including an unsaved editor.
document.addEventListener('click',event=>{
 const control=event.target.closest('[data-view],[data-action]');if(!control||control.disabled)return;
 if(control.dataset.action==='open-run'&&workspaceTransition.pending?.key!==control.dataset.value){noteWorkspaceIntent();return;}
 if(!['open-run','reload-result','export-json'].includes(control.dataset.action))noteWorkspaceIntent();
},true);
for(const name of ['input','change'])document.addEventListener(name,event=>{if(event.target.matches('input,textarea,select'))noteWorkspaceIntent();},true);
document.addEventListener('click',event=>{
 const control=event.target.closest('[data-workspace-action]');if(!control)return;
 if(control.dataset.workspaceAction==='retry'){const retry=workspaceTransition.failure?.retry;retry?.();}
 else noteWorkspaceIntent();
});
