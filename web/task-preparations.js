/* UI_LOCALE_V1 */
'use strict';
const taskPreparation={generation:0,readSeq:0,open:false,job:null,items:[],source:null,configuration:null,expected:null,key:null,error:'',loading:false,sending:false,finishing:false,autoContinue:false,timer:null,activity:null};
const taskTerminal=j=>j&&['succeeded','failed','cancelled','interrupted'].includes(j.status);
function cleanTaskConfiguration(payload){return {snapshot_id:payload.snapshot_id,title:payload.title||activeSnapshot()?.name||tx('自定义化学任务'),target_revisions:payload.target_revisions||[],...(payload.prepared_fragments?{prepared_fragments:payload.prepared_fragments}:{})};}
function taskLibrarySignature(){try{if(state.view!=='library'||lib.mode!=='structure')return null;return JSON.stringify(cleanTaskConfiguration(libraryCompilePayload()));}catch{return null;}}
function taskCurrent(generation){return taskPreparation.open&&taskPreparation.generation===generation;}
function taskRequestKey(configuration){
 const signature=JSON.stringify(configuration),scope=state.boot.workspace_id,key='pfn-task-prepare-request-v1';let pending;
 try{pending=JSON.parse(sessionStorage.getItem(key)||'null');}catch{}
 if(pending?.signature!==signature||pending?.scope!==scope)pending={signature,scope,key:crypto.randomUUID()};
 try{sessionStorage.setItem(key,JSON.stringify(pending));}catch{}return pending.key;
}
function forgetTaskRequest(){try{const key='pfn-task-prepare-request-v1',pending=JSON.parse(sessionStorage.getItem(key)||'null');if(pending?.key===taskPreparation.key)sessionStorage.removeItem(key);}catch{}}
function taskStateLabel(status){return ({queued:tx('等待准备'),running:tx('正在准备结构任务'),cancelling:tx('正在停止准备'),succeeded:tx('结构任务已准备'),failed:tx('准备未完成'),cancelled:tx('已取消准备'),interrupted:tx('准备已中断')})[status]||status;}
function taskTargetName(target){return target.owner==='builtin'?uiBuiltinAlias(target):target.alias||target.id;}
function preparationForMode(job){const support=job?.modalities?.[lib.variant];return support?{...job,...support}:job;}
function renderTaskPreparation(){
 const v=taskPreparation;if(!v.open)return;const j=preparationForMode(v.job),p=j?.progress,source=j?{name:j.snapshot_name,rows:j.rows,counts:j.roles}:v.source;
 const targets=j?.target_summaries||v.targets||[],focus=document.activeElement?.closest('#task-preparation-dialog [data-action]')?.dataset.action;
 const phases={checking:tx('核对规则与已有索引'),scaffold_keys:tx('提取参考骨架键'),matching:tx('匹配已知参考结构'),indexing:tx('保存标签与真实位置'),complete:tx('索引检查完成')};
 const progressTarget=targets.find(t=>t.id===p?.target_id||t.revision===p?.target_revision);
 $('#task-preparation-content').innerHTML=ui`<aside class="task-preparation-source"><span>本次参考</span><h3>${escapeHtml(source?.name||'')}</h3>${source?ui`<p>${source.rows} 条已知分子参考</p><dl>${ROLES_UI.map((r,i)=>ui`<div><dt>${['Context',tx('校准'),tx('评估')][i]}</dt><dd>${source.counts[r]}</dd></div>`).join('')}</dl>`:''}<h4>本次结构目标</h4><div class="task-preparation-targets">${targets.map(t=>ui`<figure><img src="/api/target-image?revision=${t.revision}" alt="${escapeHtml(taskTargetName(t))}目标规则图"><figcaption><b>${escapeHtml(taskTargetName(t))}</b><small>${targetRuleLabel(t)}</small></figcaption></figure>`).join('')}</div></aside><section class="task-preparation-work"><h3>${escapeHtml(j?.configuration.title||v.configuration?.title||tx('后台准备记录'))}</h3>${v.items.length?ui`<label class="page-form-label" for="task-preparation-history">已保存的准备记录</label><select id="task-preparation-history">${v.items.map(item=>`<option value="${item.id}" ${j?.id===item.id?'selected':''}>${escapeHtml(item.configuration.title)} · ${new Date(item.created_at*1000).toLocaleString(uiLocaleTag(),{dateStyle:'short',timeStyle:'medium'})} · ${taskStateLabel(item.status)}</option>`).join('')}</select>`:''}${v.loading?ui`<p role="status">正在读取准备记录…</p>`:j?ui`<div class="task-preparation-progress" role="status" aria-live="polite"><strong>${taskStateLabel(j.status)}</strong>${p?ui`<p>${phases[p.stage]||escapeHtml(p.stage)}${progressTarget?' · '+escapeHtml(taskTargetName(progressTarget)):''}</p><p>${p.completed} / ${p.total} ${['scaffold_keys','matching','indexing'].includes(p.stage)?tx('条参考'):tx('个目标')}</p><progress max="${p.total||1}" value="${p.completed}"></progress>`:''}${j.status==='succeeded'&&p?.reused?ui`<p>已复用现有目标索引，没有重新匹配结构。</p>`:''}${j.status==='succeeded'&&!j.context_ready?ui`<p class="error-box">标签已保存，但部分目标缺少含有／不含两类Context参考。调整目标或参考后再运行。</p>`:''}${j.error?`<p class="error-box">${escapeHtml(uiMessage(j.error))}</p>`:''}${j.notice?`<p>${escapeHtml(uiMessage(j.notice))}</p>`:''}</div>`:v.configuration?ui`<p>只准备当前参考中尚未就绪的规则，原NMR、特征与数据角色保留。不调用模型。</p>`:ui`<p>当前参考没有后台准备记录。首次构建新规则时会显示在这里。</p>`}${j?.support?ui`<details class="task-preparation-support"><summary>Context参考支持</summary><table><thead><tr><th>目标</th><th>含有</th><th>不含</th><th>未知</th></tr></thead><tbody>${j.support.map(item=>{const t=targets.find(t=>t.class_id===item.id);return `<tr><td>${escapeHtml(t?taskTargetName(t):item.id)}</td><td>${item.positive}</td><td>${item.negative}</td><td>${item.unknown}</td></tr>`;}).join('')}</tbody></table></details>`:''}${v.expected&&v.expected!==taskLibrarySignature()?ui`<p class="task-preparation-changed">当前选择已经变化。准备结果会保留，不会替换新的选择。</p>`:''}${v.activity?ui`<div class="task-preparation-activity"><p>${v.activity.kind==='model'?tx('模型正在运行，请结束后再准备参考。'):tx('另一项准备正在进行。')}</p>${v.activity.job?ui`<button class="quiet" data-action="task-preparation-other">查看正在进行的准备</button>`:''}</div>`:''}${v.error?`<p class="error-box" role="alert">${escapeHtml(uiMessage(v.error))}</p>`:''}<p class="muted">${taskTerminal(j)?tx('本次准备已结束，可从目标库重新打开记录。'):j?tx('关闭窗口后仍在本机准备。可以继续编辑，从目标库重新查看；取消不删除原参考。'):''}</p></section>`;
 $('#task-preparation-actions').innerHTML=ui`<span>${j&&!taskTerminal(j)?tx('确认进程停止后才会显示已取消。'):tx('准备记录与原始参考分别保留。')}</span><button class="quiet" data-action="task-preparation-refresh" ${v.sending||v.loading?'disabled':''}>刷新状态</button>${j&&!taskTerminal(j)?ui`<button data-action="task-preparation-cancel" ${v.sending||j.status==='cancelling'?'disabled':''}>${j.status==='cancelling'?tx('正在停止…'):tx('取消准备')}</button>`:j?.status==='succeeded'?ui`<button class="primary" data-action="task-preparation-use">${j.context_ready?tx('打开已准备任务 →'):tx('调整目标')}</button>`:v.configuration||j?ui`<button class="primary" data-action="task-preparation-start" ${v.sending||v.loading||v.activity?'disabled':''}>${v.sending?tx('正在登记准备…'):j?tx('重新准备任务'):v.error?tx('重读登记结果'):tx('开始准备任务')}</button>`:''}`;
 if(focus)document.querySelector('#task-preparation-dialog [data-action="'+focus+'"]')?.focus({preventScroll:true});
}
function scheduleTaskPreparation(generation){clearTimeout(taskPreparation.timer);if(!taskCurrent(generation))return;const {job,activity,configuration}=taskPreparation;if(job&&!taskTerminal(job)||activity&&configuration)taskPreparation.timer=setTimeout(()=>readTaskPreparation(generation),job?700:1500);}
async function openPreparedTask(generation,automatic=false){
 const v=taskPreparation,j=preparationForMode(v.job);if(!taskCurrent(generation)||j?.status!=='succeeded'||v.finishing)return;
 if(!j.context_ready){$('#task-preparation-dialog').close();return;}
 if(automatic&&(!v.autoContinue||v.expected!==taskLibrarySignature()))return;
 v.finishing=true;
 try{const boot=await api('/api/bootstrap');if(!taskCurrent(generation)||automatic&&(!v.autoContinue||v.expected!==taskLibrarySignature()))return;
  if(!boot.datasets.some(d=>d.id===j.case&&d.snapshot===j.snapshot_id))throw Error(tx('准备结果与当前参考不一致，请刷新状态。'));
  state.boot=boot;$('#task-preparation-dialog').close();
  if(await openLibraryTask(j.case))notify(tx(j.prediction_only?predictionOnlyMessage:'任务已构建'));
 }catch(e){if(taskCurrent(generation)){v.error=e.message;renderTaskPreparation();}}
 finally{v.finishing=false;}
}
async function readTaskPreparation(generation=taskPreparation.generation){
 const v=taskPreparation;if(!taskCurrent(generation)||v.sending)return;const sequence=++v.readSeq,current=()=>taskCurrent(generation)&&sequence===v.readSeq,job=v.job;
 v.loading=!job;renderTaskPreparation();
 try{const [list,detail]=await Promise.all([api('/api/task-preparations?snapshot_id='+encodeURIComponent(v.scope)),job?api('/api/task-preparations/'+job.id):Promise.resolve(null)]);if(!current())return;
  v.items=list.items;v.activity=list.other_preparation||(list.model_busy?{kind:'model'}:list.active_job&&list.active_job.id!==job?.id?{kind:'task',job:list.active_job}:null);
  if(detail)v.job=detail;else if(!v.configuration)v.job=list.items[0]||null;v.error='';
  if(v.job&&!v.items.some(item=>item.id===v.job.id))v.items.unshift(v.job);
  if(taskTerminal(v.job))forgetTaskRequest();
 }catch(e){if(current())v.error=e.message;}
 finally{if(current()){v.loading=false;renderTaskPreparation();if(!v.error){scheduleTaskPreparation(generation);await openPreparedTask(generation,true);}}}
}
function initializeTaskPreparation(configuration=null,expected=null){
 const v=taskPreparation;clearTimeout(v.timer);v.generation++;v.readSeq++;Object.assign(v,{open:true,job:null,items:[],configuration,expected,key:null,error:'',loading:false,sending:false,autoContinue:!!expected,activity:null,finishing:false,
  scope:configuration?.snapshot_id||lib.snapshot,targets:selectedTargetRows().map(t=>({...t})),source:activeSnapshot()?{name:activeSnapshot().name,rows:activeSnapshot().report.valid_rows,counts:activeSnapshot().report.counts}:null});
 renderTaskPreparation();if(!$('#task-preparation-dialog').open)$('#task-preparation-dialog').showModal();return v.generation;
}
async function submitTaskPreparation(){
 const v=taskPreparation,generation=v.generation;if(!taskCurrent(generation)||v.sending)return;const config=v.configuration||v.job?.configuration;if(!config)return;
 clearTimeout(v.timer);v.readSeq++;v.sending=true;v.error='';v.configuration=config;v.key ||=taskRequestKey(config);renderTaskPreparation();
 try{const job=await api('/api/task-preparations',{...config,request_key:v.key});if(!taskCurrent(generation))return;v.job=job;v.items=[job];v.activity=null;if(taskTerminal(job))forgetTaskRequest();}
 catch(e){if(taskCurrent(generation))v.error=e.message;}
 finally{if(taskCurrent(generation)){v.sending=false;renderTaskPreparation();if(!v.error){scheduleTaskPreparation(generation);await openPreparedTask(generation,true);}}}
}
const compileLibraryImmediately=libraryActions['compile-library'];
libraryActions['compile-library']=async function(){
 if(!$('#library-context-limit').reportValidity())return;
 if(lib.mode!=='structure')return compileLibraryImmediately();if(lib.compiling||lib.refreshing)return;const intent=workspaceIntent;lib.compiling=true;lib.error='';render();
 try{const configuration=cleanTaskConfiguration(libraryCompilePayload()),signature=JSON.stringify(configuration),preview=await api('/api/task-preparations/preview',configuration);
  if(state.view!=='library')return;
  if(signature!==taskLibrarySignature()){lib.report=null;lib.error=tx('当前选择已经变化，请按新的选择构建任务。');return;}
  if(workspaceIntent!==intent)return;
  if(preview.can_compose_cached||preview.can_reuse_all&&!activeSnapshot()?.corpus){lib.compiling=false;return await compileLibraryImmediately();}
  initializeTaskPreparation(configuration,signature);taskPreparation.key=taskRequestKey(configuration);taskPreparation.activity=preview.activity;
  if(preview.activity?.kind==='task'&&JSON.stringify(preview.activity.job.configuration)===signature){taskPreparation.job=preview.activity.job;await readTaskPreparation();}
  else if(preview.activity){renderTaskPreparation();scheduleTaskPreparation(taskPreparation.generation);}else await submitTaskPreparation();
 }finally{lib.compiling=false;if(state.view==='library')render();}
};
window.handleTaskPreparationAction=async function(action){
 if(action==='task-preparations-open'){const generation=initializeTaskPreparation();await readTaskPreparation(generation);return true;}
 if(!action.startsWith('task-preparation-'))return false;const v=taskPreparation,generation=v.generation;if(!v.open)return true;
 if(action==='task-preparation-refresh'){await readTaskPreparation(generation);return true;}
 if(action==='task-preparation-use'){await openPreparedTask(generation);return true;}
 if(action==='task-preparation-other'){
  const activity=v.activity;if(!activity?.job)return true;
  if(activity.kind==='fragment'){$('#task-preparation-dialog').close();await openPreparation(activity.job.snapshot_id);}
  else{v.readSeq++;v.job=activity.job;v.scope=activity.job.snapshot_id;v.configuration=null;v.expected=null;v.autoContinue=false;v.activity=null;await readTaskPreparation(generation);}return true;
 }
 if(action==='task-preparation-start'){
  if(v.job&&taskTerminal(v.job)){v.configuration=v.job.configuration;v.key=crypto.randomUUID();v.autoContinue=false;}
  await submitTaskPreparation();return true;
 }
 if(action==='task-preparation-cancel'&&v.job&&!taskTerminal(v.job)&&!v.sending){
  clearTimeout(v.timer);v.readSeq++;v.autoContinue=false;v.sending=true;v.error='';renderTaskPreparation();
  try{const job=await api('/api/task-preparations/'+v.job.id+'/cancel',{});if(taskCurrent(generation))v.job=job;}
  catch(e){if(taskCurrent(generation))v.error=e.message;}
  finally{if(taskCurrent(generation)){v.sending=false;renderTaskPreparation();if(!v.error)scheduleTaskPreparation(generation);}}return true;
 }
 return true;
};
document.addEventListener('change',event=>{if(event.target.id==='task-preparation-history'){const v=taskPreparation;v.readSeq++;v.job=v.items.find(j=>j.id===event.target.value);v.configuration=null;v.expected=null;v.autoContinue=false;v.activity=null;readTaskPreparation();}});
$('#task-preparation-dialog').addEventListener('close',()=>{const v=taskPreparation;v.open=false;v.autoContinue=false;v.generation++;v.readSeq++;clearTimeout(v.timer);});
document.addEventListener('pfn-locale-change',()=>renderTaskPreparation());
