/* UI_LOCALE_V1 */
'use strict';

const hText=(zh,en)=>document.documentElement.lang.toLowerCase().startsWith('zh')?zh:en;
const hStageList=[
 {id:'broad',zh:'大类',en:'Broad class',top:1,count:200,depth:1},
 {id:'fine',zh:'细类',en:'Subclass',top:1,count:50,depth:2},
 {id:'family',zh:'结构家族',en:'Structural family',top:3,count:50,depth:3},
 {id:'scaffold',zh:'命名骨架',en:'Named scaffold',top:3,count:24,depth:4},
];
const hModes=[
 ['full','完整模态','All modalities'],['c_shift_only','仅 ¹³C 位移','¹³C shifts only'],
 ['no_hsqc','不含 HSQC','Without HSQC'],['no_c_type_full','不含碳型','Without carbon type'],['hsqc_only','仅 HSQC','HSQC only'],
];
const hView={flow:null,saved:[],nodes:[],stage:'broad',options:null,optionsKey:'',search:'',error:'',busy:false,
 dirty:false,loading:false,loaded:false,catalogUnavailable:false,timer:null,generation:0};
const hLabel=item=>hText(item.zh,item.en);
const hEscape=value=>escapeHtml(String(value??''));
const hFirst=(kind)=>hStageList.find(stage=>stage.id===kind);
const hName=(node)=>hView.nodes.find(n=>n.id===node);
const hNodeName=(node)=>node?(hName(node)?hLabel(hName(node)):node):hText('系统全范围','Entire library');
const hModeLabel=(key)=>{const v=hModes.find(item=>item[0]===key);return v?hText(v[1],v[2]):key;};
const hDefault=(entry)=>({kind:entry.id,scope:'',targets:[],top:entry.top,variant:'full',model_id:'',context_per_class:entry.count});
const hFlow=()=>({name:hText('逐级结构判别','Hierarchical structure analysis'),records:state.records?.length===1?structuredClone(state.records):[],
 stages:hStageList.map(hDefault),match:{enabled:true,keep_unlabelled:true,merge_carbon:true,green:1,yellow:3,
  hsqc_c:2,hsqc_h:.2,c_min:5,c_max:30,fw_min:100,fw_max:800,mode:'auto',typed:null,hsqc_mode:0,
  merge_hsqc:false,carbon_weight:.7,query_by_row:false},
 results:[],status:'ready'});
const hStage=()=>hView.flow?.stages.find(stage=>stage.kind===hView.stage);
const hRunning=()=>hView.flow?.status==='running';
const hLocked=()=>hRunning()||hView.busy;
UI_EN['逐级判别']='Hierarchical analysis';
UI_EN['NMR 峰表']='NMR peak list';
Object.defineProperty(labels,'hierarchy',{get:()=>hText('逐级判别','Hierarchical analysis')});

function hRender(){if(state.view==='hierarchy')render();}
function hNotice(error){hView.error=uiMessage(error.message);hRender();}
function hClearOptions(){hView.options=null;hView.optionsKey='';hView.search='';hView.generation++;}
function hEdit(kind){
 hView.dirty=true;hView.error='';
 if(kind==='input')hView.flow.results=[];
 else if(hFirst(kind))hView.flow.results=hView.flow.results.filter(result=>hFirst(result.kind).depth<hFirst(kind).depth);
 if(kind)hView.flow.matching=null;
}
function hEscapeAttr(value){return hEscape(value);}

async function hLoad(){
 if(hView.loaded||hView.loading)return;
 hView.loading=true;
 try{
  const status=await api('/api/corpus/status');
  hView.catalogUnavailable=status.status!=='ready';
  if(hView.catalogUnavailable)return;
  const [saved,taxonomy]=await Promise.all([api('/api/hierarchy'),api('/api/corpus/taxonomy')]);
  hView.saved=saved;hView.nodes=taxonomy?.nodes||[];hView.flow??=hFlow();hView.error='';hView.loaded=true;
 }catch(error){hView.error=uiMessage(error.message);}
 finally{hView.loading=false;hRender();}
}

function hConfig(){
 const {id,revision,name,records,stages,match}=hView.flow;
 return {id,revision,name,records,stages,match};
}

async function hSave(){
 if(hView.flow.id&&!hView.dirty)return hView.flow;
 hView.flow=await api('/api/hierarchy/save',hConfig());
 hView.dirty=false;
 hView.saved=await api('/api/hierarchy');
 return hView.flow;
}

async function hPoll(){
 clearTimeout(hView.timer);
 if(!hRunning())return;
 const id=hView.flow.id;
 try{
  const current=await api('/api/hierarchy/'+id);
  if(hView.flow.id!==id)return;
  const completed=current.results.length!==hView.flow.results.length;
  hView.flow=current;
  if(completed)hClearOptions();
  if(!hRunning()){
   hView.saved=await api('/api/hierarchy');
   if(current.matching)hView.stage='match';
  }
  hRender();
 }catch(error){hNotice(error);}
 if(hRunning())hView.timer=setTimeout(hPoll,900);
}

function hPrevious(){
 const index=hView.flow.stages.findIndex(stage=>stage.kind===hView.stage);
 return index>0?hView.flow.results[index-1]?.scopes||[]:[];
}

async function hOptions(){
 const stage=hStage();if(!stage||hView.busy)return;
 const previous=hPrevious(),key=JSON.stringify([stage.kind,stage.scope,stage.variant,previous]);
 if(key===hView.optionsKey)return;
 const generation=++hView.generation;
 hView.optionsKey=key;hView.options=null;
 try{
  const options=await api('/api/hierarchy/options',{stage,previous});
  if(generation!==hView.generation)return;
  hView.options=options;hRender();
 }catch(error){if(generation===hView.generation){hView.error=uiMessage(error.message);hView.options={};hRender();}}
}

function hOption(value,label,current){
 return `<option value="${hEscapeAttr(value)}" ${value===current?'selected':''}>${hEscape(label)}</option>`;
}
function hLimit(name,label,min,max,value,step=1){
 return `<label>${hEscape(label)}<input id="hierarchy-${name}" type="number" min="${min}" max="${max}" step="${step}" value="${hEscape(value)}" ${hLocked()?'disabled':''}></label>`;
}

function hPeakDialog(){
 const dialog=$('#hierarchy-peak-dialog');
 const record=hView.flow.records[0];
 $('#hierarchy-sample').value=record?.sample_id||'query-1';
 $('#hierarchy-peak-text').value=record?nmrTableText(record):'';
 $('#hierarchy-peak-error').textContent='';
 dialog.showModal();
}

function hTargetOptions(){
 const labelsById=new Map();
 for(const values of Object.values(hView.options)){
  for(const target of values){
   const original=labelsById.get(target.id);
   if(original)original.count+=target.count;
   else labelsById.set(target.id,{...target});
  }
 }
 return [...labelsById.values()].sort((a,b)=>b.count-a.count);
}

function hTargetItems(stage,options){
 const needle=hView.search.trim().toLowerCase(),
  visible=options.filter(item=>[item.zh,item.en,item.id].some(x=>x.toLowerCase().includes(needle))),
  chooseLabel=hText('仅选这一类','Only this label');
 if(!visible.length)return `<p class="muted">${hText('没有匹配的标签','No matching labels')}</p>`;
 return `<ul>${visible.slice(0,120).map(item=>`<li><label><input type="checkbox" data-hierarchy-target="${hEscapeAttr(item.id)}" ${(stage.targets.length?stage.targets.includes(item.id):!item.curated)?'checked':''} ${hLocked()?'disabled':''}><span>${hEscape(hLabel(item))}</span><small>${item.count.toLocaleString()}</small></label><button class="text-button" data-action="hierarchy-target-only" data-value="${hEscapeAttr(item.id)}" ${hLocked()?'disabled':''}>${chooseLabel}</button></li>`).join('')}</ul>
 ${visible.length>120?`<small>${hText('搜索可查看其余标签','Search to find more labels')}</small>`:''}`;
}

function hTargets(stage){
 if(!hView.options)return `<p class="muted">${hText('正在读取标签与参考数…','Loading labels and reference counts…')}</p>`;
 const options=hTargetOptions();
 if(!options.length)return `<p class="muted">${hText('此范围没有可用标签。运行时将保留上一级范围。','This scope has no usable labels. The preceding scope will be retained.')}</p>`;
 return `<div class="hierarchy-targets"><header><strong>${hText('目标标签','Target labels')}</strong><span>${stage.targets.length?hText('已选 '+stage.targets.length,stage.targets.length+' selected'):hText('使用推荐','Recommended')}</span><button class="quiet" data-action="hierarchy-targets-reset" ${hLocked()?'disabled':''}>${hText('恢复推荐','Reset')}</button></header>
 <input id="hierarchy-target-search" type="search" value="${hEscape(hView.search)}" placeholder="${hText('搜索目标标签','Find labels')}">
 <div id="hierarchy-target-results">${hTargetItems(stage,options)}</div></div>`;
}

function hStagePanel(stage,result){
 if(!stage)return '';
 const scopeOptions=hView.nodes.filter(node=>node.depth<hFirst(stage.kind).depth);
 const models=(state.boot.assets?.models?.models||[]).filter(item=>item.ready&&
   (item.model_id==='official_tabpfn3'||['taxonomy','general'].includes(item.deployment?.role)));
 const disabled=hLocked()?'disabled':'';
 const chosen=Object.values(hView.options||{}).flat().filter(item=>stage.targets.length?stage.targets.includes(item.id):!item.curated);
 const request=stage.context_per_class;
 const total=chosen.reduce((sum,item)=>sum+(request?Math.min(request,item.count):item.count),0);
 const shortages=chosen.filter(item=>request&&item.count<request).length;
 return `<section class="hierarchy-detail"><h2>${hLabel(hFirst(stage.kind))}</h2>
 <div class="hierarchy-fields"><label class="hierarchy-scope">${hText('从哪里选候选','Candidate scope')}<select id="hierarchy-scope" ${disabled}>
 ${hOption('',stage.kind==='broad'?hText('系统全范围','Entire library'):hText('沿用上一级结果','Use preceding result'),stage.scope)}
 ${stage.kind==='broad'?'':hOption('*',hText('系统全范围','Entire library'),stage.scope)}
 ${scopeOptions.map(node=>hOption(node.id,node.path.slice(0,-1).concat(hLabel(node)).join(' / '),stage.scope)).join('')}</select></label>
 <label>${hText('模态','Modality')}<select id="hierarchy-variant" ${disabled}>${hModes.map(mode=>hOption(mode[0],hText(mode[1],mode[2]),stage.variant)).join('')}</select></label>
 <label>${hText('模型','Model')}<select id="hierarchy-model" ${disabled}>${hOption('',hText('推荐分类模型','Recommended taxonomy model'),stage.model_id)}${models.map(m=>hOption(m.model_id,registeredModelLabel(m),stage.model_id)).join('')}</select></label>
 ${hLimit('count',hText('每类参考数','References per class'),0,1000000,stage.context_per_class)}
 ${hLimit('top',hText('保留前几项','Retain top'),1,10,stage.top)}</div>
 ${shortages||total>10000?`<p class="muted">${shortages?hText(shortages+' 个标签不足设定参考数，按可用数量取样。',shortages+' labels use all available references.')+' ':''}${total>10000?hText('预计参考总量 '+total.toLocaleString()+' 条，可能增加运行时间。','About '+total.toLocaleString()+' references may increase runtime.'):''}</p>`:''}
 ${hTargets(stage)}
 ${result?hStageResult(result):''}</section>`;
}

function hStageResult(result){
 return `<div class="hierarchy-stage-results">${result.branches.map((branch,branchIndex)=>`<section><h3>${hEscape(hNodeName(branch.parent))}</h3>
 ${branch.status==='fallback'?`<p>${hText('沿用此分类范围检索','Retained this scope for matching')}</p>`:
 `<ol>${branch.ranking.slice(0,10).map(row=>`<li><label><input type="checkbox" data-hierarchy-retain="${hEscapeAttr(row.id)}" data-hierarchy-branch="${branchIndex}" ${branch.retained.includes(row.id)?'checked':''} ${hLocked()||hView.dirty?'disabled':''}>
 <span>${hEscape(hLabel(row))}</span><span>${row.score===null?hText('已指定','Selected'):(100*row.score).toFixed(2)+'%'}</span></label></li>`).join('')}</ol>`}
 ${branch.job_id?`<button class="text-button" data-action="hierarchy-job" data-value="${branch.job_id}">${hText('查看本级运行','View stage run')} →</button>`:''}</section>`).join('')}</div>`;
}

function hMatches(result){
 const match=hView.flow.match,disabled=hLocked()?'disabled':'';
 const applied=result?.settings;
 const appliedText=applied?hText(
  `¹³C 容差 ${applied.carbon_thresholds.join(' / ')} ppm · 等效碳${applied.merge_carbon?'开启':'关闭'}`,
  `¹³C tolerances ${applied.carbon_thresholds.join(' / ')} ppm · equivalent carbons ${applied.merge_carbon?'on':'off'}`):'';
 const appliedHsqc=applied?.hsqc_tolerances&&result.mode!=='carbon'?
  ` · HSQC δC / δH ${applied.hsqc_tolerances.join(' / ')} ppm`:'';
 const appliedWeights=applied?.joint_weights&&result.mode==='joint'?
  hText(' · 碳谱 / HSQC 权重 ',' · ¹³C / HSQC weights ')+applied.joint_weights.join(' / '):'';
 const mode=match.mode??'auto';
 const carbonWeight=match.carbon_weight??.7;
 const typed=match.typed==null?'auto':String(match.typed);
 const hsqcMode=String(match.hsqc_mode??0);
 return `<section class="hierarchy-detail"><h2>${hText('ReCQC 谱库匹配','ReCQC spectral matching')}</h2>
 <label class="hierarchy-toggle"><input id="hierarchy-match-enabled" type="checkbox" ${match.enabled?'checked':''} ${disabled}>${hText('判别后匹配完整峰表','Match the complete peak list after classification')}</label>
 <label class="hierarchy-toggle"><input id="hierarchy-keep-unlabelled" type="checkbox" ${match.keep_unlabelled?'checked':''} ${disabled}>${hText('保留上一级没有命名骨架的候选','Keep unlabelled scaffolds from the parent scope')}</label>
 <label class="hierarchy-toggle"><input id="hierarchy-merge-carbon" type="checkbox" ${match.merge_carbon?'checked':''} ${disabled}>${hText('合并参考等位移碳峰','Merge equal reference carbon shifts')}</label>
 <label class="hierarchy-toggle"><input id="hierarchy-query-by-row" type="checkbox" ${match.query_by_row?'checked':''} ${disabled}>${hText('同位移的独立碳位分别匹配','Match separate carbon sites with the same shift independently')}</label>
 <label class="hierarchy-toggle"><input id="hierarchy-merge-hsqc" type="checkbox" ${match.merge_hsqc?'checked':''} ${disabled}>${hText('合并参考 HSQC 等坐标点','Merge equal reference HSQC coordinates')}</label>
 <div class="hierarchy-fields">
 <label>${hText('评分方式','Scoring mode')}<select id="hierarchy-match-mode" ${disabled}>
 ${hOption('auto',hText('自动','Auto'),mode)}${hOption('carbon',hText('碳谱','¹³C only'),mode)}
 ${hOption('hsqc','HSQC',mode)}${hOption('joint',hText('碳谱与 HSQC 联合','Joint ¹³C and HSQC'),mode)}</select></label>
 <label>${hText('碳谱分型','Carbon typing')}<select id="hierarchy-typed" ${disabled}>
 ${hOption('auto',hText('自动','Auto'),typed)}${hOption('true',hText('按碳型','By carbon type'),typed)}
 ${hOption('false',hText('无分型','No typing'),typed)}</select></label>
 <label>${hText('HSQC 分组','HSQC grouping')}<select id="hierarchy-hsqc-mode" ${disabled}>
 ${hOption('0',hText('自动','Auto'),hsqcMode)}${hOption('1',hText('无分型','No typing'),hsqcMode)}
 ${hOption('2','CH/CH₃, CH₂',hsqcMode)}${hOption('3','CH, CH₂, CH₃',hsqcMode)}</select></label>
 ${hLimit('carbon_weight',hText('联合评分碳谱权重','Joint ¹³C weight'),0,1,carbonWeight,.01)}
 ${hLimit('green',hText('一级碳谱容差 / ppm','First ¹³C tolerance / ppm'),0,10,match.green,.1)}
 ${hLimit('yellow',hText('二级碳谱容差','Second ¹³C tolerance'),.1,10,match.yellow,.1)}
 ${hLimit('hsqc_c',hText('HSQC 碳维容差','HSQC carbon tolerance'),.01,10,match.hsqc_c??1,.01)}
 ${hLimit('hsqc_h',hText('HSQC 氢维容差','HSQC proton tolerance'),.01,10,match.hsqc_h??.2,.01)}
 ${hLimit('c_min',hText('最少碳数','Minimum carbons'),1,512,match.c_min)}
 ${hLimit('c_max',hText('最多碳数','Maximum carbons'),1,512,match.c_max)}
 ${hLimit('fw_min',hText('最小分子量','Minimum molecular weight'),0,10000,match.fw_min)}
 ${hLimit('fw_max',hText('最大分子量','Maximum molecular weight'),0,10000,match.fw_max)}</div>
 <p class="muted">${hText('联合评分的 HSQC 权重为 1 减碳谱权重。','The joint HSQC weight is one minus the ¹³C weight.')}</p>
 ${result?`<header class="hierarchy-match-heading"><strong>${result.scored.toLocaleString()} ${hText('条已评分参考谱','scored reference spectra')}</strong><span>${result.elapsed_seconds.toFixed(2)} s</span>
 <button class="quiet" data-action="hierarchy-export">${hText('导出匹配与峰对','Export matches and peak pairs')}</button></header>
 ${result.scope_records==null?'':`<p>${hText('检索范围','Search scope')} ${result.scope_records.toLocaleString()} ${hText('条结构记录','compound records')} · ${hText('符合碳数和分子量','Within carbon and mass limits')} ${result.formula_eligible.toLocaleString()} ${hText('条归属谱','assigned spectra')}</p>`}
 ${appliedText?`<p>${hEscape(appliedText+appliedHsqc+appliedWeights)}</p>`:''}
 <div class="hierarchy-compounds">${result.candidates.map(row=>`<article><img loading="lazy" src="/api/corpus/image?row_id=${row.row_id}" alt=""><div><small>#${row.rank} · ${hEscape(row.sample_id)}</small><strong>${hEscape(row.name&&row.name!=='nan'?row.name:row.sample_id)}</strong><span>${row.score.toFixed(4)}</span></div></article>`).join('')||`<p>${hText('当前条件内没有可评分参考谱。','No reference spectra satisfy the chosen settings.')}</p>`}</div>`:''}</section>`;
}

function renderHierarchy(){
 if(!hView.loaded&&!hView.loading&&!hView.error&&!hView.catalogUnavailable)queueMicrotask(hLoad);
 if(hView.catalogUnavailable)return `<main class="hierarchy"><h1>${labels.hierarchy}</h1>
 <p>${hText('逐级判别需要预建的 COCONUT 谱库。双击程序目录中的 Install-PFN-NMR.cmd 连接已有谱库，再重启工作台。','Hierarchical analysis needs a prepared COCONUT catalog. Run Install-PFN-NMR.cmd to connect the catalog, then restart the workbench.')}</p>
 <button data-view="workbench">${hText('返回分析工作台','Back to the workbench')}</button></main>`;
 const flow=hView.flow;
 if(!flow)return `<main class="hierarchy"><h1>${labels.hierarchy}</h1><p role="status">${hEscape(hView.error||hText('正在读取任务…','Loading tasks…'))}</p>${hView.error?`<button data-action="hierarchy-reload">${hText('重试','Retry')}</button>`:''}</main>`;
 const stage=hStage(),index=flow.stages.findIndex(s=>s.kind===hView.stage),r=flow.records[0],disabled=hLocked()?'disabled':'';
 if(stage&&!hView.optionsKey)queueMicrotask(hOptions);
 const models=state.boot.assets?.models;
 const hasModel=models?.models.some(model=>model.ready&&
    (model.model_id==='official_tabpfn3'||['taxonomy','general'].includes(model.deployment?.role)));
 return `<main class="hierarchy"><div class="page-heading"><div><h1>${labels.hierarchy}</h1></div>
 <div class="hierarchy-actions"><select id="hierarchy-open" aria-label="${hText('打开已保存任务','Open saved task')}" ${disabled}>
 ${hOption('',hText('打开已保存任务','Open saved task'),flow.id)}${hView.saved.map(row=>hOption(row.id,row.name,flow.id)).join('')}</select>
 <button data-action="hierarchy-new" ${disabled}>${hText('新建','New')}</button></div></div>
 ${models&&!models.checking&&!hasModel?`<p class="muted">${hText('多类别判别需要可用模型。双击 Install-PFN-NMR.cmd 连接已有权重。','Classification across multiple labels needs a model. Run Install-PFN-NMR.cmd to connect existing model weights.')}</p>`:''}
 <div class="hierarchy-runbar"><label>${hText('任务名称','Task name')}<input id="hierarchy-name" maxlength="100" value="${hEscape(flow.name)}" ${disabled}></label>
 <div class="hierarchy-sample"><button data-action="hierarchy-peaks" ${disabled}>${r?hText('编辑峰表','Edit peak list'):hText('录入或导入峰表','Add peak list')}</button>
 ${r?`<span>${hEscape(r.sample_id)} · ${r.carbon_rows.length} ¹³C · ${r.proton_rows.length} HSQC</span>`:''}</div>
 <div class="hierarchy-actions">${hRunning()?`<button data-action="hierarchy-stop">${hText('停止','Stop')}</button>`:
 `<button data-action="hierarchy-save" ${!r||hView.busy?'disabled':''}>${hText('保存任务','Save task')}</button>
 <button data-action="hierarchy-step" ${!r||hView.busy?'disabled':''}>${hText('运行下一步','Run next step')}</button>
 <button class="primary" data-action="hierarchy-run" ${!r||hView.busy?'disabled':''}>${hText('连续运行','Run continuously')}</button>`}</div></div>
 ${hRunning()?`<div class="hierarchy-progress" role="status">${flow.progress?.stage==='match'?hText('ReCQC 正在匹配 · ','ReCQC matching · ')+(flow.progress.scored||0).toLocaleString():hText('正在执行逐级任务','Running the analysis')}</div>`:''}
 ${flow.status==='failed'||hView.error?`<p class="error" role="alert">${hEscape(hView.error||uiMessage(flow.error))}</p>`:''}
 <div class="hierarchy-grid"><nav aria-label="${labels.hierarchy}">
 ${hStageList.map(item=>{const s=flow.stages.find(v=>v.kind===item.id),done=flow.results.some(v=>v.kind===item.id);
  return `<div class="hierarchy-row ${hView.stage===item.id?'current':''}"><button data-action="hierarchy-stage" data-value="${item.id}" ${!s?'disabled':''}>
  <b>${hEscape(hLabel(item))}</b><small>${s?(done?hText('已完成','Complete'):hText('保留前 '+s.top,'Top '+s.top)):hText('已跳过','Skipped')}</small></button>
  <button class="hierarchy-toggle-stage" data-action="hierarchy-toggle" data-value="${item.id}" ${disabled} aria-label="${s?hText('跳过','Skip'):hText('添加','Add')} ${hEscape(hLabel(item))}">${s?'−':'+'}</button></div>`;}).join('')}
 <div class="hierarchy-row ${hView.stage==='match'?'current':''}"><button data-action="hierarchy-stage" data-value="match"><b>ReCQC</b><small>${hText('谱库匹配','Spectral matching')}</small></button></div></nav>
 ${hView.stage==='match'?hMatches(flow.matching):hStagePanel(stage,flow.results[index])}</div></main>`;
}

window.handleHierarchyAction=async function(action,value){
 if(!action.startsWith('hierarchy-'))return false;
 try{
  if(action==='hierarchy-reload'){await hLoad();return true;}
  if(action==='hierarchy-stage'){hView.stage=value;hClearOptions();hRender();return true;}
  if(action==='hierarchy-peaks'){hPeakDialog();return true;}
  if(action==='hierarchy-stop'){await api('/api/hierarchy/stop',{id:hView.flow.id});return true;}
  if(action==='hierarchy-job'){state.boot=await api('/api/bootstrap');await openJob(value);return true;}
  if(action==='hierarchy-export'){const href=URL.createObjectURL(new Blob([JSON.stringify(hView.flow.matching,null,2)],{type:'application/json'}));const a=document.createElement('a');a.href=href;a.download='PFN-NMR-ReCQC.json';a.click();setTimeout(()=>URL.revokeObjectURL(href),1000);return true;}
  if(hLocked())return true;
  if(action==='hierarchy-new'){hView.flow=hFlow();hView.stage='broad';hView.dirty=false;hClearOptions();}
  if(action==='hierarchy-toggle'){
   const stages=hView.flow.stages,at=stages.findIndex(stage=>stage.kind===value);
   if(at>=0){if(stages.length===1)throw Error(hText('至少保留一级判别','Keep at least one classification stage'));stages.splice(at,1);}
   else stages.push(hDefault(hFirst(value)));
   stages.sort((a,b)=>hFirst(a.kind).depth-hFirst(b.kind).depth);
   if(!hStage())hView.stage=stages[0].kind;
   if(at<0)hView.stage=value;
   hEdit(value);hClearOptions();
  }
  if(action==='hierarchy-targets-reset'||action==='hierarchy-target-only'){
   hStage().targets=action==='hierarchy-target-only'?[value]:[];hEdit(hStage().kind);
  }
  if(['hierarchy-save','hierarchy-run','hierarchy-step'].includes(action)){
   hView.busy=true;hRender();
   try{
    const flow=await hSave();
    if(action!=='hierarchy-save'){
     hView.flow=await api('/api/hierarchy/start',{id:flow.id,revision:flow.revision,continuous:action==='hierarchy-run'});
     hPoll();
    }
   }finally{hView.busy=false;}
  }
  hRender();return true;
 }catch(error){hNotice(error);return true;}
};

document.addEventListener('input',event=>{
 const field=event.target;
 if(field.id==='hierarchy-name'){hView.flow.name=field.value;hEdit();}
 if(field.id==='hierarchy-target-search'){
  hView.search=field.value;
  $('#hierarchy-target-results').innerHTML=hTargetItems(hStage(),hTargetOptions());
 }
 if(field.type==='number'&&field.id.startsWith('hierarchy-')&&field.value&&field.validity.valid&&!hLocked()){
  const key=field.id.slice('hierarchy-'.length),stage=hStage();
  if(stage&&['count','top'].includes(key)){
   stage[key==='count'?'context_per_class':'top']=field.valueAsNumber;hEdit(stage.kind);
  }else if(Object.hasOwn(hView.flow.match,key)||['hsqc_c','hsqc_h','carbon_weight'].includes(key)){
   hView.flow.match[key]=field.valueAsNumber;hEdit('match');
  }
 }
});
document.addEventListener('change',async event=>{
 const field=event.target;
 if(!field.id.startsWith('hierarchy-')&&!field.dataset.hierarchyTarget&&!field.dataset.hierarchyRetain)return;
 if(field.id==='hierarchy-file'){
  try{
   const file=field.files[0];if(!file)return;
   const value=await file.text();
   if(file.name.toLowerCase().endsWith('.json')){
    const data=await api('/api/nmr-input',{records:JSON.parse(value)});
    if(data.records.length!==1)throw Error(hText('请选择一份样品峰表','Choose a single sample peak list'));
    $('#hierarchy-sample').value=data.records[0].sample_id;$('#hierarchy-peak-text').value=nmrTableText(data.records[0]);
   }else $('#hierarchy-peak-text').value=value;
  }catch(error){$('#hierarchy-peak-error').textContent=uiMessage(error.message);}
  field.value='';return;
 }
 if(hLocked()||!hView.flow)return;
 if(field.id==='hierarchy-open'&&field.value){
  try{if(hView.dirty&&!window.confirm(hText('打开其他任务？当前未保存的修改将丢失。','Open another task and discard unsaved changes?'))){hRender();return;}
   hView.flow=await api('/api/hierarchy/'+field.value);hView.dirty=false;hView.error='';hClearOptions();
   hView.stage=hView.flow.matching?'match':hView.flow.stages[0].kind;
   if(hRunning())hPoll();hRender();
  }catch(error){hNotice(error);}
  return;
 }
 const stage=hStage();
 if(field.dataset.hierarchyRetain&&stage&&!hView.dirty){
  const index=hView.flow.results.findIndex(result=>result.kind===stage.kind),branch=Number(field.dataset.hierarchyBranch);
  const retained=new Set(hView.flow.results[index].branches[branch].retained);
  if(field.checked)retained.add(field.dataset.hierarchyRetain);else retained.delete(field.dataset.hierarchyRetain);
  try{
   hView.flow=await api('/api/hierarchy/retain',{id:hView.flow.id,revision:hView.flow.revision,index,branch,targets:[...retained]});
   hClearOptions();hRender();
  }catch(error){hNotice(error);}
  return;
 }
 if(field.dataset.hierarchyTarget&&stage){
  const suggested=[...new Set(Object.values(hView.options||{}).flat().filter(item=>!item.curated).map(item=>item.id))];
  const selected=new Set(stage.targets.length?stage.targets:suggested);
  if(field.checked)selected.add(field.dataset.hierarchyTarget);else selected.delete(field.dataset.hierarchyTarget);
  if(!selected.size){field.checked=true;hNotice(Error(hText('请至少保留一个标签','Retain at least one label')));return;}
  stage.targets=[...selected];hEdit(stage.kind);hRender();return;
 }
 const key=field.id.slice('hierarchy-'.length);
 if(stage&&['scope','variant','model','count','top'].includes(key)){
  const target={model:'model_id',count:'context_per_class'}[key]||key;
  if(field.type==='number'&&(!field.value||!field.validity.valid)){hRender();return;}
  stage[target]=field.type==='number'?field.valueAsNumber:field.value;
  if(['scope','variant'].includes(key)){stage.targets=[];hClearOptions();}
  hEdit(stage.kind);hRender();
 }else if(['match-enabled','keep-unlabelled','merge-carbon','query-by-row','merge-hsqc'].includes(key)){
  const target={'match-enabled':'enabled','keep-unlabelled':'keep_unlabelled','merge-carbon':'merge_carbon',
   'query-by-row':'query_by_row','merge-hsqc':'merge_hsqc'}[key];
  hView.flow.match[target]=field.checked;hEdit('match');hRender();
 }else if(['match-mode','typed','hsqc-mode'].includes(key)){
  const match=hView.flow.match;
  if(key==='match-mode')match.mode=field.value;
  if(key==='typed')match.typed=field.value==='auto'?null:field.value==='true';
  if(key==='hsqc-mode')match.hsqc_mode=Number(field.value);
  hEdit('match');hRender();
 }else if((Object.hasOwn(hView.flow.match,key)||['hsqc_c','hsqc_h','carbon_weight'].includes(key))&&field.type==='number'&&field.value&&field.validity.valid){
  hView.flow.match[key]=field.valueAsNumber;hEdit('match');hRender();
 }
});

document.addEventListener('submit',async event=>{
 if(event.target.id!=='hierarchy-peak-form')return;
 event.preventDefault();
 const button=$('#hierarchy-peak-apply');button.disabled=true;
 try{
  const data=await api('/api/nmr-table',{sample_id:$('#hierarchy-sample').value,table:$('#hierarchy-peak-text').value});
  hView.flow.records=data.records;
  if(!data.records[0].proton_rows.length)for(const stage of hView.flow.stages){if(stage.variant==='full')stage.variant='c_shift_only';}
  hEdit('input');hClearOptions();$('#hierarchy-peak-dialog').close();hRender();
 }catch(error){$('#hierarchy-peak-error').textContent=uiMessage(error.message);}
 finally{button.disabled=false;}
});
