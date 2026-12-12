/* UI_LOCALE_V1 */
'use strict';
const prepView={generation:0,readSeq:0,open:false,snapshot:null,job:null,error:'',loading:false,sending:false,other:null,otherTask:null,modelBusy:false,timer:null,key:null};
const prepTerminal=job=>job&&['succeeded','failed','cancelled','interrupted'].includes(job.status);
function prepCurrent(generation){return prepView.open&&prepView.generation===generation;}
function renderPreparation(){
 if(!prepView.open)return;const v=prepView,s=v.snapshot,j=v.job,p=j?.progress;
 const focused=document.activeElement?.closest('#preparation-dialog [data-action]')?.dataset.action;
 const status={queued:tx('等待准备'),running:tx('正在准备参考索引'),cancelling:tx('正在停止准备'),succeeded:tx('片段索引已就绪'),failed:tx('准备未完成'),cancelled:tx('已取消准备'),interrupted:tx('准备已中断')};
 const stages={checking:tx('核对参考与规则版本'),labeling:tx('匹配已知参考结构'),indexing:tx('保存片段标签与位置索引'),complete:tx('索引检查完成')};
 $('#preparation-content').innerHTML=ui`<section class="preparation-source"><span>本次参考</span><h3>${escapeHtml(s.name)}</h3><p>${s.report.valid_rows} 条已知分子参考</p><dl>${ROLES_UI.map((r,i)=>ui`<div><dt>${['Context',tx('校准'),tx('评估')][i]}</dt><dd>${s.report.counts[r]}</dd></div>`).join('')}</dl><details><summary>参考版本</summary><code>${s.snapshot_id}</code></details></section><section class="preparation-work"><h3>原412片段词表</h3><p>一次准备全部412个片段的标签、参考支持和真实高亮位置。之后按图选1至16个目标，直接复用索引。</p><p>使用所选快照的已知结构；原NMR、特征和数据角色保留。不调用模型。</p>${v.loading?ui`<p role="status">正在读取准备记录…</p>`:j?ui`<div class="preparation-progress" role="status" aria-live="polite"><strong>${status[j.status]||escapeHtml(j.status)}</strong>${p?ui`<p>${stages[p.stage]||escapeHtml(p.stage)} · ${p.completed} / ${p.total} ${['indexing','complete'].includes(p.stage)?tx('个片段'):tx('条参考')}</p><progress max="${p.total||1}" value="${p.completed}"></progress>`:''}${j.status==='succeeded'?ui`<p>${j.supported} 个片段有“含有”和“不含”两类Context参考； ${412-j.supported} 个缺支持。选择时将明确标出。</p>${p?.reused?ui`<p>已复用同一参考版本的现有索引。</p>`:''}`:''}${j.error?`<p class="error-box">${escapeHtml(uiMessage(j.error))}</p>`:''}${j.notice?`<p>${escapeHtml(uiMessage(j.notice))}</p>`:''}</div>`:ui`<p class="preparation-idle">点击后开始准备。准备期间可以继续编辑输入，模型运行需等待准备结束。</p>`}${v.other?ui`<p class="error-box">另一份参考正在准备：${escapeHtml(v.other.snapshot_name)}<br><button data-action="prep-other">查看正在准备的参考</button></p>`:v.modelBusy?ui`<p class="error-box">模型正在运行，请结束后再准备参考。</p>`:''}${v.otherTask?ui`<p class="error-box">另一项结构任务正在准备。<br><button data-action="prep-task-status">查看后台准备记录</button></p>`:''}${v.error?`<div class="error-box" role="alert">${escapeHtml(uiMessage(v.error))}</div>`:''}<p class="muted">${prepTerminal(j)?tx('准备记录已保留，可从同一参考库重新查看。'):tx('关闭窗口后仍在本机准备；从同一参考库可重新查看。取消不会删除原参考。')}</p></section>`;
 $('#preparation-actions').innerHTML=ui`<span>${j&&!prepTerminal(j)?tx('准备完成后可继续选择片段。'):tx('保留原参考与已有分析结果。')}</span><button class="quiet" data-action="prep-refresh" ${v.loading||v.sending?'disabled':''}>刷新状态</button>${j&&!prepTerminal(j)?ui`<button data-action="prep-cancel" ${j.status==='cancelling'||v.sending?'disabled':''}>${j.status==='cancelling'?tx('正在停止…'):tx('取消准备')}</button>`:j?.status==='succeeded'?ui`<button class="primary" data-action="prep-use">查看片段并继续 →</button>`:ui`<button class="primary" data-action="prep-start" ${v.loading||v.sending||v.other||v.otherTask||v.modelBusy?'disabled':''}>${v.sending?tx('正在登记准备…'):j?tx('重新准备原412'):tx('开始准备原412')}</button>`}`;
 if(focused)document.querySelector('#preparation-dialog [data-action="'+focused+'"]')?.focus({preventScroll:true});
}
function schedulePreparation(generation){
 clearTimeout(prepView.timer);if(!prepCurrent(generation)||!prepView.job||prepTerminal(prepView.job))return;
 prepView.timer=setTimeout(()=>readPreparation(generation),700);
}
async function readPreparation(generation){
 if(!prepCurrent(generation))return;const source=prepView.snapshot.snapshot_id;
 const sequence=++prepView.readSeq,current=()=>prepCurrent(generation)&&sequence===prepView.readSeq;
 prepView.loading=!prepView.job;if(prepView.loading)renderPreparation();
 try{const found=await api('/api/fragment-preparations?snapshot_id='+encodeURIComponent(source));if(!current())return;prepView.job=found.items[0]||null;prepView.other=found.active_job&&found.active_job.snapshot_id!==source?found.active_job:null;prepView.modelBusy=found.model_busy;prepView.otherTask=found.other_preparation?.kind==='task'?found.other_preparation.job:null;prepView.error='';}
 catch(e){if(current())prepView.error=e.message;}
 finally{if(current()){prepView.loading=false;renderPreparation();if(!prepView.error)schedulePreparation(generation);}}
}
async function openPreparation(snapshotId){
 const snapshot=lib.snapshots.find(s=>s.snapshot_id===snapshotId);if(!snapshot)throw Error(tx('请先选择已导入的参考快照。'));
 clearTimeout(prepView.timer);const generation=++prepView.generation;
 Object.assign(prepView,{open:true,snapshot,origin:state.view,job:null,error:'',loading:true,sending:false,other:null,otherTask:null,modelBusy:false,key:crypto.randomUUID()});
 renderPreparation();if(!$('#preparation-dialog').open)$('#preparation-dialog').showModal();await readPreparation(generation);
}
window.handlePreparationAction=async function(action,value){
 if(action==='prepare-fragments'){await openPreparation(value||lib.snapshot);return true;}
 if(!action.startsWith('prep-'))return false;
 const v=prepView,generation=v.generation;if(!v.open)return true;
 if(v.sending&&['prep-refresh','prep-start','prep-cancel'].includes(action))return true;
 if(action==='prep-task-status'){const job=v.otherTask;$('#preparation-dialog').close();initializeTaskPreparation();taskPreparation.job=job;taskPreparation.scope=job.snapshot_id;await readTaskPreparation();return true;}
 if(action==='prep-other'){await openPreparation(v.other.snapshot_id);return true;}
 if(action==='prep-refresh'){await readPreparation(generation);return true;}
 if(action==='prep-use'){
  if(v.job?.status!=='succeeded')return true;const job=v.job;
  try{const boot=await api('/api/bootstrap');if(!prepCurrent(generation))return true;if(!boot.datasets.some(d=>d.id===job.case&&d.snapshot===job.snapshot_id))throw Error(tx('准备结果与当前参考不一致，请刷新状态。'));
   state.boot=boot;
   if(v.origin==='library'&&lib.snapshot===job.snapshot_id){await loadStructuralLibrary(true);if(!prepCurrent(generation))return true;$('#preparation-dialog').close();state.view='library';render();notify(tx('原412索引已就绪，当前目标选择保持不变。'));}
   else{$('#preparation-dialog').close();await setDataset(job.case);}}
  catch(e){if(prepCurrent(generation)){v.error=e.message;renderPreparation();}}return true;
 }
 if(!['prep-start','prep-cancel'].includes(action)||v.sending)return true;
 if(action==='prep-start'&&v.job&&!prepTerminal(v.job))return true;
 v.readSeq++;clearTimeout(v.timer);v.sending=true;v.loading=false;v.error='';renderPreparation();
 if(action==='prep-start'&&!v.key)v.key=crypto.randomUUID();
 const body={snapshot_id:v.snapshot.snapshot_id,request_key:v.key};
 try{
  const job=action==='prep-start'?await api('/api/fragment-preparations',body):await api('/api/fragment-preparations/'+v.job.id+'/cancel',{});
  if(!prepCurrent(generation))return true;
  v.job=job;if(action==='prep-start')v.key=null;
 }catch(e){if(prepCurrent(generation))v.error=e.message;}
 finally{if(prepCurrent(generation)){v.sending=false;renderPreparation();if(!v.error)schedulePreparation(generation);}}
 return true;
};
$('#preparation-dialog').addEventListener('close',()=>{prepView.open=false;prepView.generation++;clearTimeout(prepView.timer);});
document.addEventListener('pfn-locale-change',()=>renderPreparation());
