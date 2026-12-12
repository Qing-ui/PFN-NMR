/* UI_LOCALE_V1 */
'use strict';
/* Unknown observations stay local. A draft never contains a prediction or fit. */
Object.defineProperty(labels,"drafts",{get:()=>tx("输入草稿"),configurable:true,enumerable:true});
const inputDrafts={db:null,scope:null,current:null,versions:new Map(),pending:new Map(),failed:new Map(),heads:[],detail:null,
 writing:null,error:'',writeError:false,viewError:'',ready:false,query:'',includeSubmitted:false,selection:0,undo:null,status:'',lastSaved:null,previewSample:0};
const draftClone=value=>JSON.parse(JSON.stringify(value));
const draftFields=['case','task_kind','selected','records','sample','step','variant','estimators','title','mode','querySource','probability_method','decision','class_strategy','code_rows','context_per_class','contextDefaultMode','contextDefaultKey','feature_recipe','model_id'];
function draftData(){
 const data=Object.fromEntries(draftFields.map(key=>[key,draftClone(state[key]??null)]));data.step=Math.min(state.step,2);
 data.source_plan_ref=state.activePlan?{id:state.activePlan.id,revision:state.activePlan.revision}:state.unresolvedPlanRef||null;
 data.input_protocol_sha256=dataset()?.input_protocol_sha256;return data;
}
function draftPayload(data){return JSON.stringify([data.case,data.selected,data.records,data.variant,data.estimators,data.title,data.mode,data.probability_method||'raw',data.decision||null,data.class_strategy,data.code_rows,data.context_per_class,...(data.feature_recipe?[data.feature_recipe]:[]),...(data.model_id&&data.model_id!=='official_tabpfn3'?[data.model_id]:[])]);}
function draftContent(data){return JSON.stringify([...draftFields.map(key=>key==='model_id'?(data[key]&&data[key]!=='official_tabpfn3'?data[key]:null):data[key]??null),data.source_plan_ref||null,data.input_protocol_sha256||null]);}
function draftHead(row){const d=row.data;return {key:row.key,id:row.id,scope:row.scope,version:row.version,updatedAt:row.updatedAt,submittedJob:row.submittedJob||null,
 title:d.title,case:d.case,mode:d.mode,samples:d.records.length,targets:d.selected.length,first_sample:d.records[0]?.sample_id||'',source_plan_ref:d.source_plan_ref};}
function draftRequest(request){return new Promise((resolve,reject)=>{request.onsuccess=()=>resolve(request.result);request.onerror=()=>reject(request.error);});}
function draftTransaction(stores,mode,action){
 return new Promise((resolve,reject)=>{const transaction=inputDrafts.db.transaction(stores,mode);let result;
  transaction.oncomplete=()=>resolve(result);transaction.onerror=()=>reject(transaction.error||Error(tx('草稿写入失败')));transaction.onabort=()=>reject(transaction.error||Error(tx('草稿保存中断')));
  try{action(transaction,value=>result=value);}catch(e){transaction.abort();reject(e);}
 });
}
async function draftWrite(id,data,{submittedJob=null,insertOnly=false,expectedVersion}={}){
 const key=inputDrafts.scope+':'+id,expected=expectedVersion===undefined?inputDrafts.versions.get(id)||0:expectedVersion;
 let conflict=false;
 const row=await draftTransaction(['drafts','heads'],'readwrite',(tx,done)=>{
  const store=tx.objectStore('drafts'),request=store.get(key);
  request.onsuccess=()=>{
   const previous=request.result;
   if(insertOnly&&previous||(previous?.version||0)!==expected){conflict=true;tx.abort();return;}
   // Versions must not repeat after delete/undo (avoid an old writer's ABA match).
   const row={key,id,scope:inputDrafts.scope,version:crypto.randomUUID().replaceAll('-',''),updatedAt:Date.now(),data,submittedJob};
   store.put(row);tx.objectStore('heads').put(draftHead(row));done(row);
  };
 }).catch(error=>{if(conflict)throw Error(tx('这份草稿已在另一页面修改。当前内容仍保留，请另存为草稿副本。'));throw error;});
 inputDrafts.versions.set(id,row.version);return row;
}
async function refreshInputDrafts(){
 if(!inputDrafts.db)return;
 inputDrafts.heads=await draftTransaction(['heads'],'readonly',(tx,done)=>{const request=tx.objectStore('heads').index('scope').getAll(inputDrafts.scope);request.onsuccess=()=>done(request.result.sort((a,b)=>b.updatedAt-a.updatedAt));});
 updateDraftChrome();
}
function draftSignal(){inputDrafts.channel?.postMessage({scope:inputDrafts.scope});}
function updateDraftChrome(){
 const count=document.getElementById('draft-count');if(count){const n=inputDrafts.heads.filter(h=>!h.submittedJob).length;setUiText(count,n);count.hidden=n===0;}
 const status=document.getElementById('draft-save-status');if(status)setUiText(status,inputDrafts.status);
 let notice=document.getElementById('draft-storage-notice');
 if(!notice){notice=document.createElement('section');notice.id='draft-storage-notice';notice.setAttribute('role','alert');document.querySelector('.topbar')?.insertAdjacentElement('afterend',notice);}
 notice.hidden=!inputDrafts.error;
 const signature=JSON.stringify([inputDrafts.error,!!inputDrafts.failed.size,uiState.locale]);
 if(inputDrafts.error&&notice.dataset.signature!==signature){
  notice.dataset.signature=signature;
  setUiHtml(notice,()=>(`<span>${escapeHtml(uiMessage(inputDrafts.error))}</span><button data-action="draft-export-current">${inputDrafts.failed.size?tx('导出未保存输入'):tx('导出当前输入')}</button>${inputDrafts.failed.size?tx('<button data-action="draft-copy-local">另存为草稿副本</button>'):''}`));
 }
}
function newInputDraft(){inputDrafts.current={id:crypto.randomUUID().replaceAll('-',''),version:0};inputDrafts.lastSaved=null;}
function saveInputDraft(){
 if(!state.boot||state.job||state.step>=3)return;
 if(!inputDrafts.current)newInputDraft();
 const data=draftData(),current=inputDrafts.current;
 try{sessionStorage.setItem('pfn-draft-v08',JSON.stringify({...data,workspace_id:inputDrafts.scope,draft_id:current.id,draft_version:current.version}));}
 catch{inputDrafts.error=tx('浏览器会话草稿无法保存，请导出当前输入。');}
 if(!inputDrafts.db){inputDrafts.error=inputDrafts.error||tx('浏览器草稿存储不可用，当前内容暂留本页，请导出输入。');updateDraftChrome();return;}
 if(!inputDrafts.writing&&!inputDrafts.pending.has(current.id)&&!inputDrafts.failed.has(current.id)&&inputDrafts.lastSaved?.id===current.id&&!inputDrafts.lastSaved.submittedJob&&draftContent(inputDrafts.lastSaved.data)===draftContent(data)){inputDrafts.status=tx('输入草稿已保存到当前浏览器');updateDraftChrome();return;}
 inputDrafts.pending.set(current.id,{data,submittedJob:null});inputDrafts.status=tx('正在保存输入草稿…');updateDraftChrome();
 clearTimeout(inputDrafts.timer);inputDrafts.timer=setTimeout(()=>flushInputDrafts(),250);
}
async function flushInputDrafts(){
 clearTimeout(inputDrafts.timer);
 if(inputDrafts.writing)return inputDrafts.writing;
 inputDrafts.writing=(async()=>{
  while(inputDrafts.pending.size){
   const [id,entry]=inputDrafts.pending.entries().next().value;inputDrafts.pending.delete(id);
   try{
    const row=await draftWrite(id,entry.data,{submittedJob:entry.submittedJob});
    if(inputDrafts.current?.id===id){
     inputDrafts.current.version=row.version;inputDrafts.lastSaved=row;inputDrafts.status=tx('输入草稿已保存到当前浏览器');
     try{const saved=JSON.parse(sessionStorage.getItem('pfn-draft-v08')||'null');if(saved?.draft_id===id&&draftContent(saved)===draftContent(entry.data))sessionStorage.setItem('pfn-draft-v08',JSON.stringify({...saved,draft_version:row.version}));}catch{}
    }
    inputDrafts.failed.delete(id);if(!inputDrafts.failed.size&&inputDrafts.writeError){inputDrafts.error='';inputDrafts.writeError=false;}await refreshInputDrafts();draftSignal();
   }catch(error){
    const newest=inputDrafts.pending.get(id)||entry;inputDrafts.pending.delete(id);inputDrafts.failed.set(id,newest);
    inputDrafts.error=error.message||tx('草稿未能保存，当前内容仍在本页，请导出输入。');inputDrafts.writeError=true;inputDrafts.status=tx('草稿尚未保存');
   }
  }
 })().finally(()=>{inputDrafts.writing=null;updateDraftChrome();});return inputDrafts.writing;
}
async function markInputDraftSubmitted(job,payload){
 const id=inputDrafts.current?.id;if(!id||!inputDrafts.db)return;
 const data=draftData();
 // Never mark a newly edited draft as submitted by a late acknowledgement.
 const submitted={...data,case:payload.case,selected:payload.targets,records:payload.records||[],variant:payload.variant,estimators:payload.estimators,title:payload.title,mode:payload.mode,
  model_id:payload.model_id||'official_tabpfn3',feature_recipe:payload.feature_recipe||null,probability_method:payload.probability_method||'raw',decision:payload.decision||null,class_strategy:payload.class_strategy,code_rows:payload.code_rows,context_per_class:payload.context_per_class};
 if(draftPayload(data)!==draftPayload(submitted))return;
 inputDrafts.pending.set(id,{data,submittedJob:job.id});await flushInputDrafts();
}
async function initInputDrafts(){
 inputDrafts.scope=state.boot.workspace_id;
 if(!inputDrafts.scope){inputDrafts.error=tx('服务未提供工作区标识，暂不跨页面保存草稿。');return;}
 try{
  inputDrafts.db=await new Promise((resolve,reject)=>{
   const request=indexedDB.open('PFN-NMR-input-drafts',1);request.onerror=()=>reject(request.error);request.onblocked=()=>reject(Error(tx('草稿存储升级被另一页面占用，请关闭旧页面后刷新。')));
   request.onupgradeneeded=()=>{const db=request.result;db.createObjectStore('drafts',{keyPath:'key'});db.createObjectStore('heads',{keyPath:'key'}).createIndex('scope','scope');};
   request.onsuccess=()=>resolve(request.result);
  });
  inputDrafts.db.onversionchange=()=>{inputDrafts.db.close();inputDrafts.db=null;inputDrafts.error=tx('草稿存储版本已变化，请导出当前输入后刷新。');updateDraftChrome();};
  await refreshInputDrafts();inputDrafts.ready=true;
  if(typeof BroadcastChannel!=='undefined'){inputDrafts.channel=new BroadcastChannel('pfn-nmr-input-drafts');inputDrafts.channel.onmessage=async({data})=>{if(data.scope===inputDrafts.scope){await refreshInputDrafts();if(state.view==='drafts')render();}};}
 }catch(error){inputDrafts.error=error.message||tx('当前浏览器不支持本地草稿保存，请导出输入。');}
}
async function restoreInputDraftPointer(saved){
 if(saved.workspace_id&&saved.workspace_id!==inputDrafts.scope)return false;
 if(saved.draft_id&&/^[0-9a-f]{32}$/.test(saved.draft_id)){
  let version=Number.isInteger(saved.draft_version)||typeof saved.draft_version==='string'&&/^[0-9a-f]{32}$/.test(saved.draft_version)?saved.draft_version:0;
  if(inputDrafts.db){
   const row=await draftTransaction(['drafts'],'readonly',(tx,done)=>{const r=tx.objectStore('drafts').get(inputDrafts.scope+':'+saved.draft_id);r.onsuccess=()=>done(r.result);});
   // Recover an own acknowledged write only when the full draft content agrees.
   if(row&&draftContent(saved)===draftContent(row.data))version=row.version;
  }
  inputDrafts.current={id:saved.draft_id,version};inputDrafts.versions.set(saved.draft_id,version);
 }
 if(Object.hasOwn(saved,'source_plan_ref')){
  if(saved.source_plan_ref)sessionStorage.setItem('pfn-active-plan-v1',JSON.stringify(saved.source_plan_ref));else sessionStorage.removeItem('pfn-active-plan-v1');
 }
 return true;
}
async function readInputDraft(id){
 await flushInputDrafts();
 const row=await draftTransaction(['drafts'],'readonly',(tx,done)=>{const request=tx.objectStore('drafts').get(inputDrafts.scope+':'+id);request.onsuccess=()=>done(request.result);});
 if(!row||row.scope!==inputDrafts.scope||row.id!==id)throw Error(tx('这份输入草稿已不存在，请刷新列表。'));return row;
}
async function chooseInputDraft(id){
 const request=++inputDrafts.selection;
 try{const row=await readInputDraft(id);if(request!==inputDrafts.selection)return;inputDrafts.detail=row;inputDrafts.previewSample=0;inputDrafts.viewError='';if(state.view==='drafts')render();}
 catch(error){inputDrafts.viewError=error.message;if(state.view==='drafts')render();}
}
function checkDraftData(data){
 if(!data||typeof data!=='object'||!Array.isArray(data.selected)||!Array.isArray(data.records)||typeof data.title!=='string'||!['query','evaluation'].includes(data.mode)||![1,2].includes(data.step))throw Error(tx('输入草稿的字段不完整，未替换当前内容。'));
 const source=state.boot.datasets.find(d=>d.id===data.case);
 if(!source||data.selected.some(id=>!source.classes.some(c=>c.id===id))||new Set(data.selected).size!==data.selected.length)throw Error(tx('对应参考任务或目标当前不可用。可先导出草稿，恢复资产后再继续。'));
 if(data.input_protocol_sha256&&source.input_protocol_sha256!==data.input_protocol_sha256)throw Error(tx('输入协议已经变化，请先导出草稿后按当前格式重新检查。'));
 if(data.task_kind!=null&&!['binary','multilabel','multiclass'].includes(data.task_kind))throw Error(tx('任务类型无效'));
 if(data.model_id!=null&&(typeof data.model_id!=='string'||!/^[A-Za-z0-9_.-]{1,100}$/.test(data.model_id)))throw Error(tx('模型ID无效'));
 if(!validFeatureRecipe(data.feature_recipe))throw Error(tx('动态分箱参数无效，请调整配置。'));
 if(!Object.hasOwn(variants,data.variant)||![1,2,4,8,10].includes(data.estimators)||!['native','manyclass'].includes(data.class_strategy)||![4,8,16].includes(data.code_rows)||!Number.isInteger(data.context_per_class)||data.context_per_class<0||data.context_per_class>1000000||!Number.isInteger(data.sample)||data.sample<0||data.title.length>100||!['raw','official_temperature'].includes(data.probability_method||'raw'))throw Error(tx('草稿中的分析设置无效，未替换当前内容。'));
 return source;
}
async function importInputDraftFile(file){
 if(!file)return;
 if(file.size>8*1024*1024)throw Error(tx('草稿文件超过8 MB，请拆分文件。'));
 const content=JSON.parse(await file.text());
 if(content.version!==1||!['PFN-NMR-input-draft','PFN-NMR-recovery-drafts'].includes(content.format))throw Error(tx('请选择由PFN-NMR导出的输入草稿JSON。'));
 const items=content.format==='PFN-NMR-input-draft'?[content.data]:content.drafts;
 if(!Array.isArray(items)||!items.length||items.length>32)throw Error(tx('单次导入需要1至32份草稿。'));
 const rows=[];
 for(const original of items){
  const source=checkDraftData(original),data=Object.fromEntries(draftFields.map(k=>[k,draftClone(original[k]??null)]));
  data.source_plan_ref=original.source_plan_ref||null;data.input_protocol_sha256=source.input_protocol_sha256;
  if(data.source_plan_ref&&(!/^[0-9a-f]{32}$/.test(data.source_plan_ref.id)||!/^[0-9a-f]{64}$/.test(data.source_plan_ref.revision)))throw Error(tx('草稿的来源方案引用无效。'));
  if(data.records.length)data.records=(await api(source.entity==='carbon_resonance'?'/api/atomic-input':'/api/nmr-input',{records:data.records,...(source.entity==='carbon_resonance'?{case:source.id}:{})})).records;
  const id=crypto.randomUUID().replaceAll('-','');rows.push({id,key:inputDrafts.scope+':'+id,scope:inputDrafts.scope,version:crypto.randomUUID().replaceAll('-',''),updatedAt:Date.now(),data,submittedJob:null});
 }
 await draftTransaction(['drafts','heads'],'readwrite',tx=>{for(const row of rows){tx.objectStore('drafts').add(row);tx.objectStore('heads').add(draftHead(row));}});
 for(const row of rows)inputDrafts.versions.set(row.id,row.version);
 await refreshInputDrafts();draftSignal();return rows;
}
async function resumeInputDraft(id){
 const previewVersion=inputDrafts.detail?.id===id?inputDrafts.detail.version:null;
 const ticket=beginWorkspaceTransition('draft',id,tx('正在恢复输入草稿…'),()=>resumeInputDraft(id));
 try{
  await flushInputDrafts();const row=await readInputDraft(id),data=draftClone(row.data),source=checkDraftData(data);
  if(previewVersion!==null&&row.version!==previewVersion)throw Error(tx('这份草稿已更新，请刷新预览后继续。'));
  if(!workspaceCurrent(ticket))return false;
  const options={signal:ticket.controller.signal};let plan=null,planError='';
  if(data.records.length){const report=await api(source.entity==='carbon_resonance'?'/api/atomic-input':'/api/nmr-input',{records:data.records,...(source.entity==='carbon_resonance'?{case:source.id}:{})},options);data.records=report.records;}
  if(data.source_plan_ref){try{plan=await api('/api/plans/'+encodeURIComponent(data.source_plan_ref.id)+'?revision='+encodeURIComponent(data.source_plan_ref.revision),undefined,options);if(plan.id!==data.source_plan_ref.id||plan.revision!==data.source_plan_ref.revision)throw Error(tx('来源方案版本不符'));}catch(error){plan=null;planError=error.message;}}
  if(!workspaceCurrent(ticket))return false;
  const head=await draftTransaction(['heads'],'readonly',(tx,done)=>{const request=tx.objectStore('heads').get(row.key);request.onsuccess=()=>done(request.result);});
  if(!workspaceCurrent(ticket))return false;
  if(head?.version!==row.version)throw Error(tx('草稿在读取期间被修改或移除，请重新打开。'));
  const patch={...Object.fromEntries(draftFields.map(key=>[key,data[key]])),sample:Math.max(0,Math.min(data.sample||0,data.records.length-1)),view:'workbench',job:null,result:null,preview:null,error:'',requestKey:null,resultReadError:null,
   analysisEpoch:(state.analysisEpoch||0)+1,activePlan:plan,unresolvedPlanRef:plan?null:data.source_plan_ref||null,planRestoreError:planError,draftVersion:(state.draftVersion||0)+1,history:[],focusClass:0,refs:[],refNumber:0,refNmr:false};
  const committed=commitWorkspaceTransition(ticket,patch,()=>{
   if(row.submittedJob)newInputDraft();else{inputDrafts.current={id:row.id,version:row.version};inputDrafts.versions.set(row.id,row.version);inputDrafts.lastSaved=row;}
   sessionStorage.removeItem('pfn-active-job');sessionStorage.removeItem('pfn-reference-view-v1');resetNmrInputState();state.atomicUndo=null;persistPlanReference();saveDraft();
  });
  if(committed)notify(tx('输入草稿已恢复，请检查后运行。'));return committed;
 }catch(error){return failWorkspaceTransition(ticket,error);}
}
function beginInputFromJob(fresh=false){
 if(!state.job)return;
 newInputDraft();state.analysisEpoch=(state.analysisEpoch||0)+1;resetNmrInputState();state.atomicUndo=null;state.sample=0;state.step=2;state.resultReadError=null;
 if(fresh){state.records=[];state.mode='query';state.querySource='';}
 invalidate();persistPlanReference();render();
}
function downloadDraft(data,name='PFN-NMR-input-draft.json'){
 const envelope=Array.isArray(data)?{format:'PFN-NMR-recovery-drafts',version:1,drafts:data}:{format:'PFN-NMR-input-draft',version:1,data};
 const url=URL.createObjectURL(new Blob([JSON.stringify(envelope,null,2)],{type:'application/json'})),a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}
function draftSpectrum(records){
 if(!records.length)return '';
 const index=Math.max(0,Math.min(inputDrafts.previewSample,records.length-1)),record=records[index],values=record.carbon_rows.map(r=>r[1]);
 const lo=Math.min(-10,...values)-2,hi=Math.max(220,...values)+2,x=v=>52+(hi-v)/(hi-lo)*734;
 const step=Math.ceil((hi-lo)/60)*10,ticks=[];for(let v=Math.ceil(lo/step)*step;v<=hi;v+=step)ticks.push(v);
 const selected=new Set(record.target_resonance_ids||[]);
 return ui`<div class="draft-spectrum"><label>预览样品<select id="draft-preview-sample">${records.map((r,i)=>`<option value="${i}" ${i===index?'selected':''}>${escapeHtml(r.sample_id)}</option>`).join('')}</select></label><svg viewBox="0 0 840 190" role="img" aria-label="${escapeHtml(record.sample_id)}的碳位移预览，位移从左向右递减"><line x1="52" y1="134" x2="786" y2="134" class="draft-spectrum-axis"/>${ticks.map(v=>`<g><line x1="${x(v)}" x2="${x(v)}" y1="134" y2="142" class="draft-spectrum-axis"/><text x="${x(v)}" y="161" text-anchor="middle">${v}</text></g>`).join('')}${record.carbon_rows.map(r=>`<line class="draft-spectrum-peak ${selected.has(r[0])?'chosen':''}" x1="${x(r[1])}" x2="${x(r[1])}" y1="${selected.has(r[0])?32:48}" y2="134"><title>δC ${escapeHtml(r[1])} ppm${selected.has(r[0])?tx(' · 已选目标峰'):''}</title></line>`).join('')}<text x="786" y="184" text-anchor="end">δC / ppm</text></svg><p>碳位移预览，峰高不表示强度；重复观测保留在原谱表。${selected.size?tx('琥珀色为已选目标峰。'):''}</p></div>`;
}
function renderInputDrafts(){
 const heads=inputDrafts.heads.filter(h=>(inputDrafts.includeSubmitted||!h.submittedJob)&&[h.title,h.first_sample,state.boot.datasets.find(d=>d.id===h.case)?.title].join(' ').toLowerCase().includes(inputDrafts.query.toLowerCase()));
 const row=inputDrafts.detail,d=row?.data,source=d&&state.boot.datasets.find(s=>s.id===d.case),stale=row&&inputDrafts.heads.find(h=>h.id===row.id)?.version!==row.version,current=inputDrafts.current?.id===row?.id&&!state.job;
 return ui`<main class="plain-page input-drafts-page"><div class="page-heading"><div><h1>输入草稿</h1><p>保留未完成的谱表与分析设置，查看历史结果后可在这里继续。草稿不会自动运行模型。</p></div><div class="draft-header-actions"><button data-action="draft-import">导入草稿</button><button data-action="draft-refresh">刷新列表</button></div></div><div class="draft-toolbar"><input id="draft-search" type="search" placeholder="搜索名称、样品或任务" aria-label="搜索输入草稿" value="${escapeHtml(inputDrafts.query)}"><label><input id="draft-submitted" type="checkbox" ${inputDrafts.includeSubmitted?'checked':''}>包括已提交的输入</label><span>${heads.length} 份草稿</span>${inputDrafts.undo?tx('<button data-action="draft-undo-delete">撤销移除</button>'):''}</div>${inputDrafts.viewError?`<div class="error-box">${escapeHtml(inputDrafts.viewError)}</div>`:''}<div class="draft-workspace"><aside class="draft-list">${heads.length?heads.map(h=>ui`<button data-action="draft-select" data-value="${h.id}" class="${row?.id===h.id?'selected':''}"><b>${escapeHtml(h.title||tx('未命名分析'))}</b><span>${escapeHtml(state.boot.datasets.find(s=>s.id===h.case)?.title||tx('参考任务暂不可用'))}</span><small>${h.samples} 个样品 · ${h.targets} 个目标${h.submittedJob?tx(' · 已提交'):''}</small><time>${new Date(h.updatedAt).toLocaleString(uiLocaleTag(),{hour12:false})}</time></button>`).join(''):tx('<div class="draft-empty"><b>暂无未完成输入</b><p>在工作台编辑谱表和设置后，这里会自动保存。已提交的输入仍可按需查看。</p><button data-view="workbench">进入分析工作台 →</button></div>')}</aside><section class="draft-detail">${!row?tx('<div class="draft-empty"><h2>选择一份草稿继续</h2><p>草稿保存可观测谱表、所选目标和方法设置，不包含未知分子的结构或预测结果。</p></div>'):ui`<header><div><span class="draft-eyebrow">${current?tx('当前输入'):tx('输入草稿')}${row.submittedJob?tx(' · 已提交运行'):''}</span><h2>${escapeHtml(d.title||tx('未命名分析'))}</h2><p>${escapeHtml(source?.title||tx('对应参考任务当前不可用'))}</p></div><button class="primary" data-action="draft-resume" data-value="${row.id}" ${source&&!stale?'':'disabled'}>继续编辑输入 →</button></header>${stale?ui`<div class="draft-preview-stale" role="status">这份草稿已更新或移除。<button data-action="draft-preview-update" data-value="${row.id}">刷新预览</button></div>`:''}${draftSpectrum(d.records)}<div class="draft-observations"><h3>已保存的可观测 NMR</h3>${d.records.length?ui`<p>${d.records.length} 个样品 · ${d.records.reduce((n,r)=>n+r.carbon_rows.length,0)} 个碳观测</p><div class="draft-sample-list">${d.records.slice(0,12).map(r=>ui`<span><b>${escapeHtml(r.sample_id)}</b><small>${r.carbon_rows.length} 个碳峰${r.target_resonance_ids?' · '+r.target_resonance_ids.length+tx(' 个所选峰'):''}</small></span>`).join('')}</div>${d.records.length>12?ui`<p>另有 ${d.records.length-12} 个样品，恢复后查看完整输入。</p>`:''}`:tx('<p>尚未加入谱表；已保存目标和方法设置。</p>')}</div><section class="draft-settings-summary"><h3>分析设置</h3><p>${d.selected.length} 个${source?.target_kind==='multilabel'?tx('结构目标'):tx('候选类别')} · ${escapeHtml(variants[d.variant]||d.variant)} · ${d.estimators} 个模型视图</p><p>${d.mode==='evaluation'?tx('已知留出谱的独立评估'):tx('未知谱预测')} · ${d.source_plan_ref?tx('恢复时核对原方案版本'):tx('临时配置，运行前重新检查')}</p>${row.submittedJob?ui`<p>该输入已提交保存；继续编辑会创建新的工作副本。</p><button class="text-button" data-action="open-run" data-value="${row.submittedJob}">查看已提交运行 →</button>`:''}</section><footer><button data-action="draft-export" data-value="${row.id}">导出草稿 JSON ↓</button><button class="text-button" data-action="draft-delete" data-value="${row.id}">移除这份草稿</button><p>保存在当前浏览器的本地存储；不会随源码备份。重要输入请另存文件。</p></footer>`}</section></div></main>`;
}
window.handleDraftAction=async function(action,value){
 if(!action.startsWith('draft-'))return false;
 if(action==='draft-refresh'){await flushInputDrafts();await refreshInputDrafts();render();}
 if(action==='draft-select')await chooseInputDraft(value);
 if(action==='draft-resume')await resumeInputDraft(value);
 if(action==='draft-copy-local'){
  await flushInputDrafts();
  for(const [oldId,entry] of [...inputDrafts.failed]){
   const id=crypto.randomUUID().replaceAll('-','');const row=await draftWrite(id,entry.data,{submittedJob:entry.submittedJob,insertOnly:true});
   inputDrafts.failed.delete(oldId);
   if(inputDrafts.current?.id===oldId&&!state.job){inputDrafts.current={id,version:row.version};saveDraft();}
  }
  if(!inputDrafts.failed.size)inputDrafts.error='';await flushInputDrafts();await refreshInputDrafts();draftSignal();if(state.view==='drafts')render();
 }
 if(action==='draft-export-current')downloadDraft(inputDrafts.failed.size?[...inputDrafts.failed.values()].map(e=>e.data):draftData());
 if(action==='draft-import')document.getElementById('draft-file').click();
 if(action==='draft-export')downloadDraft((await readInputDraft(value)).data);
 if(action==='draft-delete'){
  const row=await readInputDraft(value);
  if(inputDrafts.detail?.id===value&&inputDrafts.detail.version!==row.version)throw Error(tx('这份草稿已更新，请刷新预览后再移除。'));
  await draftTransaction(['drafts','heads'],'readwrite',(tx)=>{
   const store=tx.objectStore('drafts'),request=store.get(row.key);request.onsuccess=()=>{if(request.result?.version!==row.version){tx.abort();return;}store.delete(row.key);tx.objectStore('heads').delete(row.key);};
  });
  inputDrafts.undo=row;if(inputDrafts.detail?.id===value)inputDrafts.detail=null;
  if(inputDrafts.current?.id===value){inputDrafts.current=null;sessionStorage.removeItem('pfn-draft-v08');}
  await refreshInputDrafts();draftSignal();render();notify(tx('草稿已移除，可撤销；已提交运行保留。'));
 }
 if(action==='draft-undo-delete'&&inputDrafts.undo){const row=inputDrafts.undo;await draftWrite(row.id,row.data,{submittedJob:row.submittedJob,insertOnly:true,expectedVersion:0});inputDrafts.undo=null;await refreshInputDrafts();draftSignal();await chooseInputDraft(row.id);}
 if(action==='draft-preview-update')await chooseInputDraft(value);
 return true;
};
document.addEventListener('input',event=>{if(event.target.id==='draft-search'){inputDrafts.query=event.target.value;render();const field=document.getElementById('draft-search');field.focus();}});
document.addEventListener('change',event=>{if(event.target.id==='draft-submitted'){inputDrafts.includeSubmitted=event.target.checked;render();}if(event.target.id==='draft-preview-sample'){inputDrafts.previewSample=Number(event.target.value);render();}});
document.addEventListener('visibilitychange',()=>{if(document.visibilityState==='hidden')flushInputDrafts();});
document.getElementById('draft-file').addEventListener('change',async event=>{
 const intent=workspaceIntent;
 try{const rows=await importInputDraftFile(event.target.files[0]);if(rows){notify(ui`已导入 ${rows.length} 份输入草稿，未启动计算。`);if(state.view==='drafts'&&intent===workspaceIntent)await chooseInputDraft(rows[0].id);}}
 catch(error){inputDrafts.viewError=error.message;if(state.view==='drafts')render();else notify(error.message);}
 finally{event.target.value='';}
});
