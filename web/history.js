/* UI_LOCALE_V1 */
'use strict';
const runHistory={scope:null,query:'',status:'',case:'',model:'',limit:25,offset:0,items:[],total:0,totalAll:0,filters:{cases:[],models:[],has_unregistered_model:false},counts:{},loading:false,error:'',loaded:false,request:0,timer:null,lastPoll:0};
function ensureHistoryScope(){
 const scope=state.boot.workspace_id;if(runHistory.scope===scope)return;
 Object.assign(runHistory,{scope,query:'',status:'',case:'',model:'',limit:25,offset:0,items:[],total:0,totalAll:0,counts:{},filters:{cases:[],models:[],has_unregistered_model:false},loaded:false,loading:false,error:'',queryEditing:false,request:runHistory.request+1});
 try{const saved=JSON.parse(sessionStorage.getItem('pfn-run-history-v1:'+scope)||'null');if(saved&&typeof saved.query==='string'&&saved.query.length<=120&&['','queued','running','cancelling','succeeded','failed','cancelled','interrupted'].includes(saved.status)&&typeof saved.case==='string'&&saved.case.length<=128&&typeof saved.model==='string'&&saved.model.length<=104&&[10,25,50].includes(saved.limit)&&Number.isInteger(saved.offset)&&saved.offset>=0&&saved.offset<=1000000)Object.assign(runHistory,{query:saved.query,status:saved.status,case:saved.case,model:saved.model,limit:saved.limit,offset:saved.offset});}catch{}
}
function historySignature(){return JSON.stringify([runHistory.scope,runHistory.query,runHistory.status,runHistory.case,runHistory.model,runHistory.limit,runHistory.offset]);}
function persistHistory(){try{sessionStorage.setItem('pfn-run-history-v1:'+runHistory.scope,JSON.stringify(Object.fromEntries(['query','status','case','model','limit','offset'].map(k=>[k,runHistory[k]]))));}catch{}}
function historyViewMarker(open){try{const key='pfn-run-history-open:'+state.boot.workspace_id;if(open)sessionStorage.setItem(key,'1');else sessionStorage.removeItem(key);}catch{}}
window.restoreRunHistoryView=async function(){let open=false;try{open=sessionStorage.getItem('pfn-run-history-open:'+state.boot.workspace_id)==='1';}catch{}if(!open)return false;state.view='runs';render();await loadRunHistory();return true;};
document.addEventListener('click',event=>{const view=event.target.closest('[data-view]');if(view)historyViewMarker(view.dataset.view==='runs');},true);
function historyParams(){const h=runHistory;return new URLSearchParams({q:h.query,status:h.status,case:h.case,model:h.model.startsWith('id:')?h.model.slice(3):'',missing_model:h.model==='missing:'?'1':'0',limit:String(h.limit),offset:String(h.offset)});}
function renderHistoryPreservingInput(){
 const field=document.activeElement?.id==='history-query'?document.activeElement:null,saved=field?{start:field.selectionStart,end:field.selectionEnd}:null;
 render();const next=document.getElementById('history-query');if(next&&saved){next.focus({preventScroll:true});next.setSelectionRange(saved.start,saved.end);}
}
async function loadRunHistory({poll=false}={}){
 ensureHistoryScope();if(poll&&(runHistory.loading||runHistory.queryEditing||Date.now()-runHistory.lastPoll<12000))return;
 const seq=++runHistory.request,signature=historySignature();runHistory.loading=true;runHistory.error='';runHistory.lastPoll=Date.now();
 if(state.view==='runs'&&!poll)renderHistoryPreservingInput();
 try{const data=await api('/api/run-history?'+historyParams());if(seq!==runHistory.request||signature!==historySignature()||state.view!=='runs')return;
  if(data.workspace_id!==state.boot.workspace_id||!Array.isArray(data.items)||data.items.length>runHistory.limit||!Number.isInteger(data.total)||!Number.isInteger(data.total_all)||data.total<data.items.length||data.total_all<data.total||!Number.isInteger(data.offset)||data.offset<0||data.items.some(j=>!j||typeof j.id!=='string'||!/^[0-9a-f]{32}$/.test(j.id)))throw Error(tx('运行记录来源或分页数据不一致，请刷新重试。'));
  Object.assign(runHistory,{items:data.items,total:data.total,totalAll:data.total_all,offset:data.offset,filters:data.filters,counts:data.status_counts,loading:false,loaded:true,error:''});
  state.jobCount=data.total_all;persistHistory();renderHistoryPreservingInput();
 }catch(error){if(seq===runHistory.request&&signature===historySignature()){runHistory.loading=false;runHistory.error=error.message;if(state.view==='runs')renderHistoryPreservingInput();}}
 finally{if(seq===runHistory.request){runHistory.loading=false;if(state.view!=='runs')runHistory.loaded=false;}}
}
function historyInputDescription(job){
 if(job.input_count==null)return tx('输入数量未记录');
 if(job.input_kind==='precomputed')return ui`${job.input_count} 行预计算特征`;
 if(job.mode==='evaluation')return ui`${job.input_count} 条已知测试输入`;
 return job.entity==='carbon_resonance'?ui`${job.input_count} 个目标碳峰`:ui`${job.input_count} 个未知样品`;
}
function historyMethod(job){return job.probability_method==='official_temperature'?tx('官方温度校准'):job.decision_method==='official'?tx('原始概率 · 校准集判定线'):job.decision_method==='fixed'?tx('原始概率 · 自定判定线'):tx('原始模型概率');}
function historyModel(job){
 if(!job.model_id)return tx('早期记录 · 未登记模型ID');
 const model=job.weight_kind==='original_placeholder'
  ? (state.boot.assets?.models?.models.find(m=>m.model_id===job.model_id)?.specialist_slot||job.model_id)+' · '+tx('原始权重占位')
  : modelLabelForId(job.model_id);
 const device=runtimeDeviceLabel(job.compute);
 return [model,device].filter(Boolean).join(' · ');
}
function historyDuration(job){if(job.duration_seconds==null)return '';const n=job.duration_seconds;return n<60?ui`${n.toFixed(1)} 秒`:n<3600?ui`${Math.floor(n/60)} 分 ${Math.round(n%60)} 秒`:ui`${Math.floor(n/3600)} 小时 ${Math.floor(n%3600/60)} 分`;}
function renderRunHistory(){
 ensureHistoryScope();const h=runHistory,filtered=!!(h.query||h.status||h.case||h.model),pages=Math.max(1,Math.ceil(h.total/h.limit)),page=Math.floor(h.offset/h.limit);
 if(!h.loaded&&!h.loading&&!h.error)queueMicrotask(()=>{if(state.view==='runs'&&!runHistory.loading&&!runHistory.loaded)loadRunHistory();});
 const count=h.loaded?ui`找到 ${h.total} 条记录 · 全部 ${h.totalAll} 条`:tx('正在读取运行记录…');
 return ui`<main class="plain-page run-history-page"><div class="page-heading"><div><h1>运行记录</h1><p>按任务、模型和状态找回运行，再打开原输入与结果。</p></div><button data-action="history-refresh" ${h.loading?'disabled':''}>${h.loading?tx('正在读取…'):tx('刷新记录')}</button></div><section class="history-controls" aria-label="运行记录筛选"><label class="history-query">查找运行<input id="history-query" type="search" maxlength="120" value="${escapeHtml(h.query)}" placeholder="运行名称、任务、模型或运行ID"></label><label>任务<select id="history-case"><option value="">全部任务</option>${h.filters.cases.map(d=>`<option value="${escapeHtml(d.id)}" ${h.case===d.id?'selected':''}>${escapeHtml(uiDatasetTitle(d))}</option>`).join('')}</select></label><label>模型<select id="history-model"><option value="">全部模型</option>${h.filters.models.map(m=>`<option value="${escapeHtml('id:'+m.id)}" ${h.model==='id:'+m.id?'selected':''}>${escapeHtml(historyModel({model_id:m.id,weight_kind:m.weight_kind}))}</option>`).join('')}${h.filters.has_unregistered_model?ui`<option value="missing:" ${h.model==='missing:'?'selected':''}>早期未登记模型</option>`:''}</select></label><label>状态<select id="history-status"><option value="">全部状态</option>${['queued','running','cancelling','succeeded','failed','cancelled','interrupted'].map(s=>`<option value="${s}" ${h.status===s?'selected':''}>${statusLabels[s]||s}</option>`).join('')}</select></label>${filtered?tx('<button class="text-button" data-action="history-reset">清除筛选</button>'):''}</section><div class="history-status"><span role="status">${count}</span><small>浏览和筛选只读取运行元信息，不重新预测。</small></div>${h.error?ui`<div class="error-box" role="alert"><p>${escapeHtml(uiMessage(h.error))}</p><button data-action="history-refresh">重新读取记录</button></div>`:''}${h.loading||h.error&&h.items.length?tx('<p class="history-loading" role="status">正在读取当前筛选；下方是上次完成的列表。</p>'):''}${h.items.length?ui`<div class="table-scroll history-table-scroll"><table class="runs-list"><thead><tr><th>运行与化学任务</th><th>输入与输出范围</th><th>实际模型与方法</th><th>提交时间与耗时</th><th>状态</th><th>打开</th></tr></thead><tbody>${h.items.map(j=>{const d=state.boot.datasets.find(d=>d.id===j.case)||h.filters.cases.find(d=>d.id===j.case);return ui`<tr data-history-job="${escapeHtml(j.id)}"><td><b class="history-title" title="${escapeHtml(j.id)}">${escapeHtml(j.title||tx('未命名运行'))}</b><small>${escapeHtml(d?uiDatasetTitle(d):j.case||tx('源任务未登记'))}</small></td><td><span>${historyInputDescription(j)}</span><small>${j.target_count==null?tx('输出范围未记录'):j.target_kind==='multilabel'?ui`${j.target_count} 个独立结构目标`:j.entity==='carbon_resonance'?ui`${j.target_count} 类局部环境`:ui`${j.target_count} 个候选类别`}</small></td><td><span>${escapeHtml(historyModel(j))}</span><small>${historyMethod(j)}</small></td><td><time>${j.created_at==null?tx('未记录时间'):new Date(j.created_at*1000).toLocaleString(uiLocaleTag(),{hour12:false})}</time>${historyDuration(j)?ui`<small>运行耗时 ${historyDuration(j)}</small>`:''}</td><td><span class="tag ${j.status==='succeeded'?'':j.status==='failed'?'error':'neutral'}">${statusLabels[j.status]||escapeHtml(j.status)}</span></td><td><button data-action="open-run" data-value="${escapeHtml(j.id)}">${j.status==='succeeded'?tx('查看结果'):tx('查看运行')}</button></td></tr>`;}).join('')}</tbody></table></div>`:h.loaded&&!h.loading?ui`<section class="empty-state"><h2>${filtered?tx('没有符合筛选的记录'):tx('还没有本地运行')}</h2><p>${filtered?tx('可缩短搜索内容，或清除任务、模型和状态筛选。'):tx('从工作台创建任务并提交NMR，完成后可以在这里找回。')}</p><button ${filtered?'data-action="history-reset"':'data-view="workbench"'}>${filtered?tx('清除筛选'):tx('进入分析工作台')}</button></section>`:''}<footer class="history-pagination"><label>每页<select id="history-limit">${[10,25,50].map(n=>`<option value="${n}" ${h.limit===n?'selected':''}>${n}</option>`).join('')}</select></label><span>第 ${page+1} / ${pages} 页</span><button data-action="history-page" data-value="${page-1}" ${!page||h.loading?'disabled':''}>上一页</button><button data-action="history-page" data-value="${page+1}" ${page+1>=pages||h.loading?'disabled':''}>下一页</button></footer></main>`;
}
window.handleHistoryAction=async function(action,value){
 if(!action.startsWith('history-'))return false;
 clearTimeout(runHistory.timer);runHistory.queryEditing=false;
 if(action==='history-reset')Object.assign(runHistory,{query:'',status:'',case:'',model:'',offset:0});
 if(action==='history-refresh')runHistory.loaded=false;
 if(action==='history-page')runHistory.offset=Math.max(0,Number(value))*runHistory.limit;
 runHistory.request++;persistHistory();await loadRunHistory();return true;
};
document.addEventListener('input',event=>{if(event.target.id!=='history-query')return;runHistory.query=event.target.value;runHistory.offset=0;runHistory.request++;runHistory.queryEditing=true;clearTimeout(runHistory.timer);persistHistory();runHistory.timer=setTimeout(()=>{runHistory.queryEditing=false;if(state.view==='runs')loadRunHistory();},250);});
document.addEventListener('change',event=>{const fields={'history-case':'case','history-model':'model','history-status':'status','history-limit':'limit'},key=fields[event.target.id];if(!key)return;runHistory[key]=key==='limit'?Number(event.target.value):event.target.value;runHistory.offset=0;runHistory.request++;clearTimeout(runHistory.timer);runHistory.queryEditing=false;persistHistory();loadRunHistory();});
