/* UI_LOCALE_V1 */
/* Performance controls live in the model workspace, outside prediction settings. */
const runtimeView={report:null,draft:null,busy:false,error:'',open:false,reading:null};
function runtimeChoices(values,selected){return Number.isInteger(selected)&&!values.includes(selected)?[...values,selected].sort((a,b)=>a-b):values;}
function renderRuntimeStatus(){
 const r=runtimeView.report;
 if(!r)return tx('正在读取本机运行状态…');
 const memory=r.last_report?.idle_memory_bytes;
 return `${r.active_job?tx('有任务排队或运行中'):r.state==='ready'?tx('模型进程空闲，可继续使用'):tx('模型内存已释放')}${memory?ui` · 最近任务结束时 ${(memory/1048576).toFixed(0)} MiB`:''}`;
}
function renderRuntimeControls(){
 const v=runtimeView,d=v.draft||v.report?.settings,disabled=v.busy||!d||v.report?.controls_ready===false;
 return ui`<details id="runtime-panel" class="runtime-panel" ${v.open?'open':''}><summary><span>连续分析与内存</span><small>本机运行设置</small></summary><div class="runtime-body"><p>连续分析可保留模型进程，并复用相同任务和参考集的准备状态。不同参考集分别保存；584 类扩展暂不复用已拟合状态。</p><p id="runtime-status" role="status">${escapeHtml(renderRuntimeStatus())}</p><p id="runtime-warning" class="runtime-warning">${escapeHtml(uiMessage(v.error||v.report?.warning||''))}</p><fieldset ${disabled?'disabled':''}><label class="runtime-option"><input id="runtime-keep" type="checkbox" ${d?.keep_alive?'checked':''}>分析结束后短暂保留模型</label><div class="runtime-fields"><label>空闲后释放<select id="runtime-idle">${runtimeChoices([15,30,60,90,180,300,600],d?.idle_seconds).map(n=>ui`<option value="${n}" ${d?.idle_seconds===n?'selected':''}>${n} 秒</option>`).join('')}</select></label><label>保留内存预算<select id="runtime-memory">${runtimeChoices([1024,1536,2048,3072,4096],d?.memory_mib).map(n=>`<option value="${n}" ${d?.memory_mib===n?'selected':''}>${n} MiB</option>`).join('')}</select></label><label>最多保留参考集<select id="runtime-capacity">${[0,1,2,3,4].map(n=>`<option value="${n}" ${d?.context_capacity===n?'selected':''}>${n===0?tx('不保留'):n+tx(' 组')}</option>`).join('')}</select></label></div><p class="runtime-note">预算在任务结束时检查，超过后释放进程。运行中的实际内存可能高于此值。更改设置会释放当前空闲进程，预测方法和已保存结果不变。</p><div class="runtime-actions"><button data-action="runtime-save">${v.busy?tx('正在处理…'):tx('保存运行设置')}</button><button data-action="runtime-release" ${v.report?.state!=='ready'?'disabled':''}>立即释放空闲模型</button></div></fieldset></div></details>`;
}
function updateRuntimePanel(){
 const p=document.getElementById('runtime-panel');if(!p)return;
 if(!p.querySelector('fieldset'))return;
 const status=p.querySelector('#runtime-status');setUiHtml(status,()=>escapeHtml(renderRuntimeStatus()));
 setUiText(p.querySelector('#runtime-warning'),runtimeView.error||runtimeView.report?.warning||'');
 p.querySelector('fieldset').disabled=runtimeView.busy||!runtimeView.draft||runtimeView.report?.controls_ready===false;
 const release=p.querySelector('[data-action="runtime-release"]');release.disabled=runtimeView.report?.state!=='ready';
}
async function refreshRuntime(){
 if(runtimeView.reading)return runtimeView.reading;
 runtimeView.reading=(async()=>{
  try{runtimeView.report=await api('/api/runtime');if(!runtimeView.draft){runtimeView.draft={...runtimeView.report.settings};if(state.view==='methods')render();}updateRuntimePanel();}
  catch(e){runtimeView.error=e.message;updateRuntimePanel();}
  finally{runtimeView.reading=null;}
 })();return runtimeView.reading;
}
window.handleRuntimeAction=async function(action){
 if(!['runtime-save','runtime-release'].includes(action))return false;
 if(runtimeView.busy)return true;
 runtimeView.busy=true;runtimeView.error='';updateRuntimePanel();
 try{
  if(runtimeView.reading)await runtimeView.reading;
  runtimeView.report=await api(action==='runtime-save'?'/api/runtime/settings':'/api/runtime/release',action==='runtime-save'?runtimeView.draft:{});
  runtimeView.draft={...runtimeView.report.settings};notify(action==='runtime-save'?tx('已保存本机运行设置。'):tx('空闲模型已释放。'));
 }catch(e){runtimeView.error=e.message;}
 finally{runtimeView.busy=false;if(state.view==='methods')render();}
 return true;
};
document.addEventListener('change',event=>{
 const d=runtimeView.draft;if(!d)return;
 const fields={'runtime-idle':'idle_seconds','runtime-memory':'memory_mib','runtime-capacity':'context_capacity'};
 if(event.target.id==='runtime-keep')d.keep_alive=event.target.checked;
 if(fields[event.target.id])d[fields[event.target.id]]=Number(event.target.value);
});
document.addEventListener('toggle',event=>{if(event.target===document.getElementById('runtime-panel'))runtimeView.open=event.target.open;},true);
function runtimeDeviceLabel(compute){
 if(compute?.device==='cpu')return compute.fallback_from?tx('已切换到 CPU'):'CPU';
 if(compute?.device?.startsWith('cuda:'))return compute.name||'NVIDIA CUDA';
 return '';
}
function renderRuntimeResult(runtime){
 if(!runtime?.context_cache)return '';
 const events=runtime.context_cache.events||[],hits=events.filter(e=>e.status==='reused_context').length;
 const explanation=events.some(e=>e.status==='not_cached_manyclass')?tx('584 类扩展本次重新准备编码行。'):hits?ui`复用了 ${hits} 个任务参考集的准备状态；当前输入仍重新预测。`:tx('本次重新准备参考集。');
 const device=runtimeDeviceLabel(runtime.compute);
 return `${device?`<p>${tx('计算设备')} · ${escapeHtml(device)}</p>`:''}${ui`<p>本机运行：${runtime.worker_reused?tx('复用已有进程'):tx('新进程')}。${explanation}${runtime.retired_after_job?tx('任务后已释放进程。'):''}</p>`}`;
}
