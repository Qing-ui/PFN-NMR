/* UI_LOCALE_V1 */
'use strict';
const targetSetsView={items:[],detail:null,page:0,query:'',error:'',epoch:0,request:0,loading:false,importing:false,controller:null};
const targetSetSave={epoch:0,busy:false,base:null,targets:[],signature:'',key:''};
const targetSetPending=new Map();
function targetSetRequestKey(storageKey,signature){
 let pending=targetSetPending.get(storageKey);
 if(pending?.signature!==signature)try{pending=JSON.parse(sessionStorage.getItem(storageKey)||'null');}catch{}
 if(pending?.signature!==signature)pending={signature,key:crypto.randomUUID()};
 targetSetPending.set(storageKey,pending);try{sessionStorage.setItem(storageKey,JSON.stringify(pending));}catch{}return pending.key;
}
function clearTargetSetPending(storageKey,key){if(targetSetPending.get(storageKey)?.key===key)targetSetPending.delete(storageKey);try{const current=JSON.parse(sessionStorage.getItem(storageKey)||'null');if(current?.key===key)sessionStorage.removeItem(storageKey);}catch{}}
function targetSetMetadata(source){return source?Object.fromEntries(['id','revision','number','name','targets'].map(k=>[k,source[k]])):null;}
function ingestTargetSet(source){for(const target of source.definitions)if(!targetById(target.revision))lib.targets.push({...target,visible:false});}
async function restoreTargetSetDraft(saved){
 if(!saved.targetSetRef)return;
 const ref=saved.targetSetRef,source=await api('/api/target-sets/'+encodeURIComponent(ref.id)+'?revision='+encodeURIComponent(ref.revision));
 ingestTargetSet(source);lib.targetSet=targetSetMetadata(source);
}
function renderTargetSetControls(){
 const source=lib.targetSet,dirty=source&&JSON.stringify(source.targets)!==JSON.stringify(lib.selected);
 return ui`<section class="target-set-controls"><h3>常用结构</h3>${source?ui`<b>${escapeHtml(source.name)} <span>v${source.number}</span></b><p>${dirty?tx('所选目标已修改；保存后生成新版本。'):tx('使用此版本的规则集合。')}</p>`:tx('<p>保存常用结构目标组合，换参考库时直接载入。</p>')}<div><button class="quiet" data-action="target-set-save">保存结构选择</button><button class="text-button" data-action="target-sets-open">打开常用结构</button></div><small>仅保存结构规则；NMR、参考库和模型设置由已保存任务管理。</small></section>`;
}
function renderTargetSetBrowser(){
 const s=targetSetsView,source=s.detail,filtered=s.items.filter(x=>x.name.toLowerCase().includes(s.query.toLowerCase())),pages=Math.max(1,Math.ceil((source?.definitions.length||0)/24));s.page=Math.min(s.page,pages-1);
 return ui`<div class="target-set-browser"><aside class="target-set-list"><header><b>已保存结构选择</b><span>${s.items.length}</span></header>${filtered.map(item=>ui`<button data-action="target-set-select" data-value="${item.id}" class="${source?.id===item.id?'current':''}"><b>${escapeHtml(item.name)}</b><small>${item.target_count} 个结构目标 · v${item.number}</small></button>`).join('')||tx('<p>还没有匹配的集合。选好目标后可保存。</p>')}</aside><section class="target-set-detail">${s.error?`<div class="error-box" role="alert">${escapeHtml(uiMessage(s.error))}</div>`:''}${s.loading?tx('<p class="target-set-state" role="status">正在读取常用结构…</p>'):source?ui`<header><div><h3>${escapeHtml(source.name)}</h3><p>${source.targets.length} 个结构目标 · 不含NMR数据</p></div><label>版本<select id="target-set-version">${source.versions.map(v=>ui`<option value="${v.revision}" ${v.revision===source.revision?'selected':''}>v${v.number}${v.revision===source.latest_revision?tx(' · 最新'):''}</option>`).join('')}</select></label></header><div class="target-set-preview">${source.definitions.slice(s.page*24,(s.page+1)*24).map(t=>ui`<figure><img src="/api/target-image?revision=${t.revision}&ui_locale=${uiState.locale}" alt="${escapeHtml(targetName(t))}查询结构"><figcaption><b>${escapeHtml(targetName(t))}</b><small>${targetRuleLabel(t)} · ${t.use_chirality?tx('匹配立体约束'):tx('不限定立体')}</small>${t.allow_disconnected?tx('<small class="rule-qualifier">不连通片段需同时出现</small>'):''}<code title="${escapeHtml(t.canonical_smarts)}">${escapeHtml(t.canonical_smarts)}</code></figcaption></figure>`).join('')||tx('<p>此版本的集合为空；可以载入后继续添加目标。</p>')}</div>${pages>1?ui`<div class="target-set-pagination"><button data-action="target-set-page" data-value="${s.page-1}" ${s.page?'':'disabled'}>上一页</button><span>${s.page+1} / ${pages}</span><button data-action="target-set-page" data-value="${s.page+1}" ${s.page+1<pages?'':'disabled'}>下一页</button></div>`:''}<details class="target-set-provenance"><summary>规则版本与来源</summary><ul>${source.definitions.slice(s.page*24,(s.page+1)*24).map(t=>`<li><b>${escapeHtml(targetName(t))}</b><code>${escapeHtml(t.id)} · ${t.revision.slice(0,16)}</code><span>${escapeHtml(t.source)} · RDKit ${escapeHtml(t.rdkit)}</span></li>`).join('')}</ul></details>`:tx('<div class="target-set-state"><h3>选择已保存的常用结构</h3><p>从左侧选择一个集合，查看结构后载入；也可以导入别人导出的集合文件。</p><p>集合只包含结构规则，不需要先选NMR参考库。</p></div>')}</section></div>`;
}
function updateTargetSetBrowser(){
 setUiHtml($('#target-sets-content'),()=>renderTargetSetBrowser());
 const ready=!!targetSetsView.detail&&!targetSetsView.loading&&!targetSetsView.importing&&!targetSetsView.error;
 $('#target-set-apply').disabled=!ready;$('#target-set-export').disabled=!ready;
 $('#target-set-import').disabled=targetSetsView.importing;
 setUiText($('#target-set-import'),targetSetsView.importing?tx('正在导入集合…'):tx('导入为新集合'));
}
async function selectTargetSet(id,revision){
 const s=targetSetsView,ticket=++s.request,epoch=s.epoch;s.controller?.abort();s.controller=new AbortController();s.loading=true;s.error='';updateTargetSetBrowser();
 try{const source=await api('/api/target-sets/'+encodeURIComponent(id)+(revision?'?revision='+encodeURIComponent(revision):''),undefined,{signal:s.controller.signal});
  if(ticket!==s.request||epoch!==s.epoch||!$('#target-sets-dialog').open)return;
  s.detail=source;s.page=0;
 }catch(error){if(ticket===s.request&&epoch===s.epoch&&error.name!=='AbortError')s.error=error.message;}
 finally{if(ticket===s.request&&epoch===s.epoch){s.loading=false;updateTargetSetBrowser();}}
}
async function openTargetSets(){
 const s=targetSetsView,epoch=++s.epoch;s.error='';s.query='';$('#target-set-search').value='';s.detail=null;s.loading=true;
 $('#target-sets-dialog').showModal();updateTargetSetBrowser();
 try{const items=await api('/api/target-sets');if(epoch!==s.epoch||!$('#target-sets-dialog').open)return;s.items=items;s.loading=false;updateTargetSetBrowser();const current=items.find(x=>x.id===lib.targetSet?.id)||items[0];if(current)await selectTargetSet(current.id,lib.targetSet?.id===current.id?lib.targetSet.revision:undefined);}
 catch(error){if(epoch===s.epoch){s.loading=false;s.error=error.message;updateTargetSetBrowser();}}
}
function openTargetSetSave(){
 targetSetSave.epoch++;targetSetSave.base=lib.targetSet;targetSetSave.targets=[...lib.selected];targetSetSave.busy=false;targetSetSave.signature='';targetSetSave.key='';
 $('#target-set-name').value=lib.targetSet?.name||tx('我的常用结构');$('#target-set-save-mode').value=lib.targetSet?'revision':'new';$('#target-set-save-mode option[value="revision"]').disabled=!lib.targetSet;
 for(const id of ['target-set-name','target-set-save-mode','target-set-submit'])$('#'+id).disabled=false;
 setUiText($('#target-set-submit'),tx('保存结构选择 →'));
 setUiText($('#target-set-save-summary'),ui`将保存 ${lib.selected.length} 个结构目标，保持当前顺序；不包含参考谱或模型设置。`);setUiText($('#target-set-save-error'),'');$('#target-set-save-dialog').showModal();
}
async function saveTargetSet(){
 const s=targetSetSave;if(s.busy)return;const epoch=s.epoch,body={name:$('#target-set-name').value,targets:s.targets};
 if($('#target-set-save-mode').value==='revision'&&s.base)Object.assign(body,{id:s.base.id,expected_revision:s.base.revision});
 const signature=JSON.stringify(body),storageKey='pfn-target-set-save-v1:'+state.boot.workspace_id;
 s.signature=signature;s.key=targetSetRequestKey(storageKey,signature);body.request_key=s.key;
 s.busy=true;for(const id of ['target-set-name','target-set-save-mode','target-set-submit'])$('#'+id).disabled=true;setUiText($('#target-set-submit'),tx('正在保存结构选择…'));setUiText($('#target-set-save-error'),'');
 try{const source=await api('/api/target-sets',body);clearTargetSetPending(storageKey,body.request_key);
  if(epoch!==s.epoch||!$('#target-set-save-dialog').open){notify(tx('点击保存时的常用结构已保存。'));return;}
  if(JSON.stringify(lib.selected)===JSON.stringify(s.targets)){lib.targetSet=targetSetMetadata(source);saveLibraryDraft();}
  $('#target-set-save-dialog').close();if(state.view==='library')render();notify(tx('常用结构已保存，可在其他参考库中复用。'));
 }catch(error){if(epoch===s.epoch)setUiText($('#target-set-save-error'),error.message);}
 finally{if(epoch===s.epoch){s.busy=false;for(const id of ['target-set-name','target-set-save-mode','target-set-submit'])$('#'+id).disabled=false;setUiText($('#target-set-submit'),tx('保存结构选择 →'));}}
}
async function importTargetSet(file){
 const s=targetSetsView;if(s.importing)return;const epoch=s.epoch,ticket=++s.request;s.controller?.abort();s.loading=false;s.importing=true;s.error='';updateTargetSetBrowser();
 try{if(file.size>8*1024*1024)throw Error(tx('常用结构文件超过8MB上限。'));const bundle=parseInputJson((await file.text()).replace(/^\uFEFF/,'')),signature=JSON.stringify(bundle),storageKey='pfn-target-set-import-v1:'+state.boot.workspace_id;
  const key=targetSetRequestKey(storageKey,signature);
  const source=await api('/api/target-sets/import',{bundle,request_key:key});clearTargetSetPending(storageKey,key);
  // Import persists a new set. Current task selection changes only on Load.
  const items=await api('/api/target-sets');
  if(epoch!==s.epoch||ticket!==s.request||!$('#target-sets-dialog').open){notify(tx('常用结构已导入，可从集合列表打开。'));return;}
  ingestTargetSet(source);s.items=items;s.detail=source;s.page=0;notify(tx('常用结构已导入。确认结构后，点击载入集合。'));
 }catch(error){if(epoch===s.epoch&&ticket===s.request)s.error=error.message;}
 finally{s.importing=false;updateTargetSetBrowser();}
}
window.handleTargetSetAction=async function(action,value){
 if(!action.startsWith('target-set'))return false;
 try{
  if(action==='target-sets-open')await openTargetSets();
  if(action==='target-set-select')await selectTargetSet(value);
  if(action==='target-set-page'){targetSetsView.page=Math.max(0,Number(value));updateTargetSetBrowser();}
  if(action==='target-set-save')openTargetSetSave();
  if(action==='target-set-apply'){
   if(targetSetsView.loading||targetSetsView.importing||targetSetsView.error||!targetSetsView.detail)return true;
   const source=targetSetsView.detail;rememberLibrary();ingestTargetSet(source);lib.selected=[...source.targets];lib.targetSet=targetSetMetadata(source);lib.mode='structure';lib.page=0;lib.onlySelected=false;state.view='library';saveLibraryDraft();$('#target-sets-dialog').close();render();notify(tx('已载入常用结构，请选择参考库并检查支持。'));
  }
  if(action==='target-set-export'&&targetSetsView.detail){const source=targetSetsView.detail,bundle=await api('/api/target-sets/'+source.id+'/export?revision='+source.revision);downloadJson('PFN-NMR-target-set-'+source.id.slice(0,8)+'-v'+source.number+'.json',bundle);}
  if(action==='target-set-import')$('#target-set-file').click();
 }catch(error){targetSetsView.error=error.message;if($('#target-sets-dialog').open)updateTargetSetBrowser();else{lib.error=error.message;render();}}
 return true;
};
document.addEventListener('input',event=>{if(event.target.id==='target-set-search'){targetSetsView.query=event.target.value;updateTargetSetBrowser();}});
document.addEventListener('change',event=>{if(event.target.id==='target-set-version')selectTargetSet(targetSetsView.detail.id,event.target.value);if(event.target.id==='target-set-file'){const file=event.target.files[0];if(file)importTargetSet(file);event.target.value='';}});
$('#target-set-submit').addEventListener('click',saveTargetSet);
$('#target-sets-dialog').addEventListener('close',()=>{targetSetsView.epoch++;targetSetsView.request++;targetSetsView.controller?.abort();});
$('#target-set-save-dialog').addEventListener('close',()=>{targetSetSave.epoch++;});
