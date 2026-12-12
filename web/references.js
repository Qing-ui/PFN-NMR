/* UI_LOCALE_V1 */
'use strict';
Object.defineProperty(labels,"references",{get:()=>tx("化合物与参考 NMR"),configurable:true,enumerable:true});
const referenceView={case:'',target:'',items:[],detail:null,scope:'recommended',offset:0,total:0,search:'',searchInput:'',tab:'structure',loading:false,error:'',request:0,detailRequest:0,peakPage:0,openRequest:0,
 carbonPool:null,rank:null,rankDraft:'2',rankTolerance:2,rankError:'',rankMethod:'coverage',rankMethodDraft:'coverage',rankScope:null,
 assignedOptions:null,assignedDraft:null,assignedOpen:false,assignedAtom:null,filtersOpen:false,coverageSelection:null,coverageRequest:0};
const rankedTarget=sample=>referenceView.rankScope&&referenceView.rank?.records.find(row=>row.sample_id===sample)?.target||referenceView.target;
function refUrl(endpoint,sample='',match=0){
 const params=new URLSearchParams({case:referenceView.case,target:rankedTarget(sample)});
 if(sample){
  params.set('sample_id',sample);
  params.set('match',String(match));
  if(referenceView.scope==='carbon'){
   params.set('indexed','1');
   const assigned=referenceView.rank?.records.find(row=>row.sample_id===sample);
   if(assigned?.assignment_source?.catalog_revision)params.set('projection',assigned.projection_sha256);
  }
 }
 return `${endpoint}?${params}`;
}
const formulaHtml=value=>escapeHtml(value||'—').replace(/([A-Z][a-z]?)(\d+)/g,'$1<sub>$2</sub>');
const rankedReferenceLimit=12;
const rankingCellLimit=4000000;
const recqcReferenceMethod='recqc26_global_carbon_v1';
const isStructureSearch=kind=>kind==='fragment'||kind==='structure';

function rankReferenceCarbon(query,pool,tolerance){
 const costs=pool.records.map(record=>(query.length+1)*(record.shifts_ppm.length+1));
 if(costs.some(cost=>cost>carbonPairingCellLimit)||costs.reduce((sum,cost)=>sum+cost,0)>rankingCellLimit)
  throw new Error('当前样品与参考的碳峰数量超过排序预算。');
 const matches=[];
 for(const record of pool.records){
  const shifts=record.shifts_ppm;
  const pairs=pairCarbonPeaks(query,shifts.map((ppm,index)=>[index,ppm]),tolerance);
  if(!pairs.length)continue;
  const total=query.length+shifts.length;
  matches.push({sample_id:record.sample_id,reference_peaks:shifts.length,paired_peaks:pairs.length,
   overlap:2*pairs.length/total,mean_abs_delta_ppm:pairs.reduce((sum,pair)=>sum+Math.abs(pair.delta_ppm),0)/pairs.length});
 }
 matches.sort((a,b)=>b.overlap-a.overlap||a.mean_abs_delta_ppm-b.mean_abs_delta_ppm||
  (a.sample_id<b.sample_id?-1:a.sample_id>b.sample_id?1:0));
 return {records:matches.slice(0,rankedReferenceLimit),total:matches.length,tolerance,query_peaks:query.length};
}

async function rankServerReferences(caseId,target,source,tolerance,method,binding=null){
 const {job_id,sample_id}=source.binding;
 const query=new URLSearchParams({target,sample_id,tolerance:String(tolerance),method});
 const rank=await api(`/api/jobs/${encodeURIComponent(job_id)}/reference-carbon?${query}`);
 const shifts=source.record.carbon_rows.map(row=>row[1]);
 const expectedMethod=method==='recqc'?recqcReferenceMethod:'carbon_dice_pairing_v1';
 if(rank.case!==caseId||rank.binding?.target!==target||rank.method!==expectedMethod||rank.job_id!==job_id||rank.sample_id!==sample_id||rank.tolerance!==tolerance||
    binding&&JSON.stringify(rank.binding)!==JSON.stringify(binding)||rank.query_shifts_ppm.length!==shifts.length||
    rank.query_shifts_ppm.some((ppm,i)=>ppm!==shifts[i]))
  throw new Error('参考列表与当前目标不一致，请重新打开参考。');
 return rank;
}

function referenceScopeDraft(policy,saved={}){
 const cap=Math.min(policy.max_top,state.result.classes.length);
 const other=rankResultClasses(state.result,currentResultRow())[0]?.id==='OTHER';
 const validTop=Number.isInteger(saved.top)&&saved.top>=1&&saved.top<=cap;
 const top=policy.top===null?null:Math.min(validTop?saved.top:policy.top,cap);
 const validCoverage=Number.isFinite(saved.minimum)&&saved.minimum>=0&&saved.minimum<=100;
 const adjustable=policy.min_coverage!==null;
 const minimum=adjustable&&saved.coverage_policy===2?(validCoverage?saved.minimum:saved.minimum===null?null:undefined):undefined;
 return {kind:policy.kind,cap,top,minimum,other,adjustable,topDraft:String(top??''),
  minimumDraft:String(minimum??policy.min_coverage??''),coverageEnabledDraft:Number.isFinite(minimum)};
}

async function rankResultReferenceScope(view){
 const source=nmrComparison.source;
 const {job_id,sample_id,prediction_row_id}=source.binding;
 const row_id=prediction_row_id||sample_id;
 const {kind,top,minimum,other,adjustable}=view.rankScope;
 const query=new URLSearchParams({row_id,tolerance:String(view.rankTolerance),method:view.rankMethod});
 if(top!==null&&!other)query.set('top',String(top));
 if(Number.isFinite(minimum))query.set('min_coverage',String(minimum));
 if(adjustable&&minimum===null)query.set('coverage_filter','off');
 const assigned=view.rankMethod==='recqc20';
 if(assigned)query.set('recqc20',JSON.stringify(view.assignedOptions));
 const rank=await api(`/api/jobs/${encodeURIComponent(job_id)}/reference-search?${query}`);
 const expectedMethod=assigned?assignedReferenceMethod:view.rankMethod==='recqc'?recqcReferenceMethod:'carbon_dice_pairing_v1';
 const shifts=source.record.carbon_rows.map(row=>row[1]);
 if(rank.case!==view.case||rank.job_id!==job_id||rank.sample_id!==sample_id||rank.row_id!==row_id||rank.method!==expectedMethod||
    rank.tolerance!==view.rankTolerance||rank.selection?.kind!==kind||rank.selection.other_limited!==other||
    minimum!==undefined&&rank.selection.min_coverage!==minimum||!other&&rank.selection.top!==top||
    rank.query_shifts_ppm.length!==shifts.length||rank.query_shifts_ppm.some((ppm,i)=>ppm!==shifts[i])||
    assigned&&(JSON.stringify(rank.recqc20?.query_proton_rows)!==JSON.stringify(source.record.proton_rows)||
     Object.entries(view.assignedOptions).some(([key,value])=>rank.recqc20?.options?.[key]!==value)))
  throw new Error('参考列表与当前目标不一致，请重新打开参考。');
 return rank;
}

function renderReferencePanel(d,ref){
 if(d.comparison&&d.classes[state.focusClass]?.id===scopeRemainder)return renderScopeReference();
 const selection=ref?.representative?.selection;const hasReferences=d.entity!=='carbon_resonance';
 return ui`<div class="ref-panel"><div class="ref-image"><img src="${depict(state.focusClass,state.refNumber)}" alt="${escapeHtml(classLabel(d.classes[state.focusClass]?.id))}参考"></div><div class="ref-info"><div class="eyebrow">${hasReferences?tx('CONTEXT / 推荐代表'):tx('LOCAL ENVIRONMENT / 局部环境')}</div><h3>${escapeHtml(classLabel(d.classes[state.focusClass]?.id))}</h3><div class="ref-id">${escapeHtml(ref?.sample_id||d.classes[state.focusClass]?.id)}</div><p>${ref?ui`${formulaHtml(ref.molecular_properties?.formula)} · ¹³C ${ref.carbon_rows.length} 个共振 · ${ref.proton_rows.length} 条关联氢<br>${escapeHtml(uiMessage(ref.representative?.reason||tx('已知Context参考')))}`:escapeHtml(uiMessage(state.referenceError||tx('按源词表保留class ID、中心杂化和邻接原子定义。')))}</p>${selection?ui`<small>${selection.eligible_context_rows} 条合格Context · ${selection.usable_structure_groups} 个不同结构组 · ${escapeHtml(uiMessage(d.source_domain))}</small>`:''}${hasReferences?ui`<div class="ref-pager">${state.refs.map((r,i)=>ui`<button data-action="reference" data-value="${i}" class="${i===state.refNumber?'active':''}" aria-label="查看参考${i+1}" aria-pressed="${i===state.refNumber}">${i+1}</button>`).join('')}${ref?tx('<button data-action="reference-open">结构详情与来源 →</button>'):''}<button data-action="reference-nmr">${state.refNmr?tx('收起'):tx('查看')}参考 NMR</button></div>${ref?tx('<button class="text-button" data-action="reference-browse-all">浏览全部合格参考 →</button>'):''}`:''}</div></div>${state.refNmr&&ref?ui`<section class="spectrum-panel"><header><h3>${escapeHtml(ref.sample_id)} · 参考 ¹³C 峰图</h3><small>已知参考 · 不替换当前输入</small></header>${spectrum(ref)}</section>`:''}`;
}

async function openReferences(target,sample,scope='recommended',scoped=false){
 if(!scoped&&dataset().comparison&&target===scopeRemainder){openScopeDialog('inspect');return;}
 const seq=++referenceView.openRequest,origin={case:state.case,job:state.job?.id,sample:state.sample,view:state.view,intent:workspaceIntent};
 const comparison=await captureNmrComparison();
 if(seq!==referenceView.openRequest||origin.intent!==workspaceIntent||origin.case!==state.case||origin.job!==state.job?.id||origin.sample!==state.sample||origin.view!==state.view)return;
 setNmrComparison(comparison);
 if(scoped&&!comparison)return;
 const defaults=assignedDefaults(comparison?.record);
 Object.assign(referenceView,{case:state.case,target,items:[],detail:null,scope,offset:0,total:0,search:'',searchInput:'',tab:comparison?'compare':'structure',peakPage:0,error:'',
  carbonPool:null,rank:null,rankDraft:'2',rankTolerance:2,rankError:'',rankMethod:'coverage',rankMethodDraft:'coverage',
  rankScope:scoped?referenceScopeDraft(dataset().reference_search):null,
  assignedOptions:defaults,assignedDraft:{...defaults},assignedOpen:false,assignedAtom:null,filtersOpen:false,coverageSelection:null});
 rememberCandidateReturn();clearTimeout(noticeTimer);$('#notification').hidden=true;state.view='references';render();await loadReferencePage(sample);
}
async function loadReferencePage(preferred,collapseOnMatch=false){
 const view=referenceView,scope=view.scope,seq=++view.request;
 view.detailRequest++;
 Object.assign(view,{loading:true,detailLoading:false,detail:null,items:[],total:0,error:'',rank:null,rankError:''});
 render();
 const current=()=>seq===view.request&&state.view==='references'&&view.scope===scope;
 try{let response;
  if(scope==='recommended'){
   const rows=await api(refUrl('/api/references'));
   response={records:rows,total:rows.length};
  }else if(scope==='carbon'){
   if(!comparisonAvailable())throw new Error('从分子样品结果打开参考后才能按碳谱筛选。');
   if(view.rankScope){
    response=await rankResultReferenceScope(view);
    if(!current())return;
    if(view.rankScope.adjustable&&view.rankScope.minimum===undefined){
     view.rankScope.minimum=response.selection.min_coverage;
     view.rankScope.coverageEnabledDraft=Number.isFinite(view.rankScope.minimum);
     if(view.rankScope.coverageEnabledDraft)view.rankScope.minimumDraft=String(view.rankScope.minimum);
    }
   }else if(view.rankMethod==='recqc'){
    response=await rankServerReferences(view.case,view.target,nmrComparison.source,view.rankTolerance,'recqc');
    if(!current())return;
    view.carbonPool={case:view.case,target:view.target,provider:'weighted',binding:response.binding};
   }else{
    const pool=view.carbonPool?.provider==='weighted'?await api(refUrl('/api/reference-carbon')):
     view.carbonPool||await api(refUrl('/api/reference-carbon'));
    if(!current())return;
    if(pool.case!==view.case||pool.target!==view.target)throw new Error('参考列表与当前目标不一致，请重新打开参考。');
    view.carbonPool=pool;
    response=pool.provider==='prepared'?await rankServerReferences(view.case,view.target,nmrComparison.source,view.rankTolerance,'coverage',pool.binding):
     rankReferenceCarbon(nmrComparison.source.record.carbon_rows,pool,view.rankTolerance);
   }
   if(!current())return;
   view.rank=response;
  }else response=await api(refUrl('/api/reference-records')+`&offset=${view.offset}&limit=24&search=${encodeURIComponent(view.search)}`);
  if(!current())return;
  view.items=response.records;view.total=response.total;
  if(collapseOnMatch&&view.rankScope&&view.items.length)view.filtersOpen=false;
  const sample=response.records.find(r=>r.sample_id===preferred)?.sample_id||response.records[0]?.sample_id;
  view.loading=false;render();if(sample)await loadReferenceDetail(sample);
 }catch(error){if(current()){view.rank=null;view.error=error.message;view.loading=false;render();}}
}
function renderReferenceDetail(){
 const scroll=document.querySelector('.reference-record-list')?.scrollTop||0;
 render();
 const list=document.querySelector('.reference-record-list');
 if(list)list.scrollTop=scroll;
}

async function loadReferenceDetail(sample,match=0){
 if(referenceView.detail?.sample_id!==sample)referenceView.assignedAtom=null;
 const seq=++referenceView.detailRequest;referenceView.detailLoading=true;referenceView.error='';renderReferenceDetail();
 try{const detail=await api(refUrl('/api/reference-detail',sample,match));
  if(seq!==referenceView.detailRequest||state.view!=='references')return;
  if(referenceView.scope==='carbon'&&referenceView.rankScope){
   const rank=referenceView.rank,record=rank.records.find(r=>r.sample_id===sample);
   const binding=rank.selection.targets.find(row=>row.target===record?.target)?.binding;
   const shifts=detail.carbon_rows.map(row=>row[1]).sort((a,b)=>a-b);
   if(!binding||detail.sample_id!==sample||detail.case!==referenceView.case||detail.target!==record.target||
      detail.snapshot_id!==binding.snapshot_id||detail.label_block_id!==binding.label_block_id||
      shifts.length!==record.shifts_ppm.length||shifts.some((ppm,i)=>ppm!==record.shifts_ppm[i])){
    referenceView.detail=null;
    throw new Error('参考谱与排序来源不一致，请重新打开参考。');
   }
  }else if(referenceView.scope==='carbon'){
   const pool=referenceView.carbonPool,prepared=!!pool.binding;
   const source=prepared?pool.binding:pool;
   const record=(prepared?referenceView.rank.records:pool.records).find(r=>r.sample_id===sample);
   const shifts=detail.carbon_rows.map(row=>row[1]);
   if(prepared)shifts.sort((a,b)=>a-b);
   if(!record||detail.sample_id!==sample||detail.case!==pool.case||detail.target!==pool.target||detail.snapshot_id!==source.snapshot_id||
      detail.label_block_id!==source.label_block_id||
      shifts.length!==record.shifts_ppm.length||shifts.some((ppm,i)=>ppm!==record.shifts_ppm[i])){
    referenceView.detail=null;
    throw new Error('参考谱与排序来源不一致，请重新打开参考。');
   }
  }
  referenceView.detail=detail;referenceView.peakPage=0;
 }catch(error){if(seq===referenceView.detailRequest)referenceView.error=error.message;}
 finally{if(seq===referenceView.detailRequest){referenceView.detailLoading=false;if(state.view==='references')renderReferenceDetail();}}
}

function referenceScopeFields(view,other){
 const scope=view.rankScope,selection=view.rank?.selection;
 if(!scope||other&&!scope.adjustable)return '';
 const atomic=scope.kind==='atomic';
 const input=selection?.atomic_input;
 const peakNote=input?ui`<p class="reference-atomic-scope">本样品已分析 ${input.predicted_peaks} / ${input.observed_peaks} 个碳峰 · ${atomicTypes[input.carbon_type]}</p>`:'';
 const poolNote=input?.predicted_peaks>1?ui`<p>${selection.targets.reduce((total,target)=>total+target.peak_support.length,0)} 个逐峰候选 · 去重后 ${selection.targets.length} 种不同环境</p>`:'';
 const count=scope.top!==null&&!other?ui`<label for="reference-top-count">${atomic?tx('每峰前'):tx('前')} <input id="reference-top-count" type="number" min="1" max="${scope.cap}" step="1" value="${escapeHtml(scope.topDraft)}" ${view.loading?'disabled':''}> ${atomic?tx('个候选环境'):tx('类参考库')}</label>`:'';
 const enabled=scope.coverageEnabledDraft;
 const reason=selection?.coverage_default?.reason;
 const note=enabled?'':reason==='few_labels'?tx('少量标签判断 · 覆盖率仅供查看'):reason==='few_peaks'?tx('少量碳峰判断 · 覆盖率仅供查看'):'';
 const filter=scope.adjustable?ui`<label class="reference-coverage-switch"><input id="reference-coverage-enabled" type="checkbox" ${enabled?'checked':''} ${view.loading?'disabled':''}>启用最低覆盖筛选</label><label class="reference-coverage-limit" for="reference-heavy-coverage" ${enabled?'':'hidden'}>${atomic?tx('最低碳中心覆盖'):tx('最低重原子覆盖')} <input id="reference-heavy-coverage" type="number" min="0" max="100" step="any" value="${escapeHtml(scope.minimumDraft)}" ${view.loading||!enabled?'disabled':''}> %</label>${note?`<p>${note}</p>`:''}`:'';
 return `<div class="reference-scope-fields">${count}${peakNote}${poolNote}${filter}</div>`;
}

function referenceRankDraftChanged(view, includeCoverage=true){
 const scope=view.rankScope;
 if(view.rankMethodDraft!==view.rankMethod||Number(view.rankDraft)!==view.rankTolerance||
    scope?.top!=null&&Number(scope.topDraft)!==scope.top)return true;
 if(view.rankMethod==='recqc20'){
  const draft=assignedConfig(view.assignedDraft);
  if(!draft||Object.entries(view.assignedOptions).some(([key,value])=>draft[key]!==value))return true;
 }
 return includeCoverage&&scope?.adjustable&&scope.minimum!==undefined&&
  (scope.coverageEnabledDraft?Number(scope.minimumDraft):null)!==scope.minimum;
}

function referenceExclusion(row){
 const reason={validation_missing:tx('缺少验证记录'),validation_insufficient:tx('校准结构组不足'),
  f1_below:tx('验证 F1 低于 0.5'),not_positive:tx('本次未判为阳性'),decision_missing:tx('本次没有判定')};
 return reason[row.reason]+(row.f1===undefined?'':` · F1 ${row.f1.toFixed(3)}`);
}
function renderReferenceLibraries(selection){
 if(!selection)return '';
 const structural=isStructureSearch(selection.kind);
 if(!selection.targets.length&&!structural)return '';
 const included=selection.targets.map(row=>ui`<li><b>${escapeHtml(classLabel(row.target))}</b><span>${row.unavailable?tx('暂不可检索'):row.assigned!==undefined?ui`归属 ${row.assigned} · 已评分 ${row.searchable}`:ui`${row.searchable} 条可检索`}${row.f1===undefined?'':` · F1 ${row.f1.toFixed(3)}`}</span>${row.unavailable?`<small>${escapeHtml(uiMessage(row.unavailable))}</small>`:''}</li>`).join('');
 const excluded=structural?selection.excluded.map(row=>`<li class="reference-library-excluded"><b>${escapeHtml(classLabel(row.target))}</b><small>${escapeHtml(referenceExclusion(row))}</small></li>`).join(''):'';
 const label=structural?tx('查看目标的入库依据'):tx('查看已选参考库');
 const note=structural?ui`<p>使用验证集固定 0.5 阈值的 F1，以及原运行的阳性判定。</p>`:'';
 return `<details class="reference-library-scope"><summary>${label}</summary>${note}<ul>${included}${excluded}</ul></details>`;
}
function renderReferenceRanking(){
 const view=referenceView,rank=view.rank;
 const checked=rank?.records_with_carbon??view.carbonPool?.records?.length;
 const weighted=view.rankMethodDraft==='recqc';
 const assigned=view.rankMethodDraft==='recqc20';
 const scope=view.rankScope,selection=rank?.selection;
 const other=scope?.other||!scope&&view.target==='OTHER';
 const lock=other?tx('<div class="reference-scope-warning">仅检索 OTHER。该类覆盖有限，未匹配到参考也不能排除其他结构。</div>'):'';
 const fields=referenceScopeFields(view,other);
 const assignedCounts=rank?.assignment_counts;
 const compared=checked===1?tx('已对照 1 条参考碳谱。'):checked==null?'':ui`已对照 ${checked.toLocaleString(uiLocaleTag())} 条参考碳谱。`;
 const scopeCount=selection?(isStructureSearch(selection.kind)?
  ui`${selection.targets.length} / ${selection.targets.length+selection.excluded.length} 个目标进入检索`:
  ui`已选参考库 ${selection.targets.length}`):'';
 const counts=assignedCounts?ui`<dl class="assigned-counts"><div><dt>库内参考</dt><dd>${assignedCounts.context.toLocaleString(uiLocaleTag())}</dd></div><div><dt>已核验归属</dt><dd>${assignedCounts.assigned}</dd></div><div><dt>已评分</dt><dd>${assignedCounts.scored}</dd></div></dl>`:rank?`<p>${scopeCount?`${scopeCount} · `:''}${compared}</p>`:'';
 const locationCount=selection?.before_coverage!=null?ui`<p>有结构位置 ${selection.before_coverage}${Number.isFinite(selection.min_coverage)?ui` · 达到覆盖线 ${checked}`:''}</p>`:'';
 const summary=renderReferenceLibraries(selection);
 const missing=selection?.excluded.filter(row=>row.reason==='validation_missing').length||0;
 const notes=isStructureSearch(scope?.kind)?ui`<p>验证集固定 0.5 阈值下 F1 ≥ 0.5，且本次判为含有。${missing?ui` ${missing} 个目标缺少验证证据。`:''}</p>`:'';
 const pending=rank?ui`<p id="reference-rank-pending" ${referenceRankDraftChanged(view)?'':'hidden'}>筛选条件已编辑。当前结果按上次应用的条件显示。</p>`:'';
 const method=ui`<label class="reference-ranking-method" for="reference-rank-method">排序方式<select id="reference-rank-method" ${view.loading?'disabled':''}><option value="coverage" ${weighted||assigned?'':'selected'}>双谱覆盖</option><option value="recqc" ${weighted?'selected':''}>ReCQC 2.6 · 碳谱匹配</option>${scope?.kind==='category'?ui`<option value="recqc20" ${assigned?'selected':''}>ReCQC 2.0 · 归属谱评分</option>`:''}</select></label>`;
 const tolerance=assigned&&view.assignedDraft.mode==='hsqc'?'':ui`<label for="reference-rank-tolerance">${assigned?tx('碳谱评分截止'):weighted?tx('截止容差'):tx('碳位移容差')} <span>±</span><input id="reference-rank-tolerance" type="number" min="0.01" max="10" step="any" required value="${escapeHtml(view.rankDraft)}"><span>ppm</span></label>`;
 const controls=ui`<form id="reference-ranking-form" novalidate>${fields}${method}${assigned?renderAssignedControls(view):''}${tolerance}<button type="submit" ${view.loading?'disabled':''}>筛选</button></form>${notes}${weighted?tx('<p>0.5 ppm 内满分，至截止容差线性降分。</p>'):''}${view.rankError?`<p role="alert">${escapeHtml(uiMessage(view.rankError))}</p>`:''}`;
 if(!scope)return `<div class="reference-ranking">${lock}${controls}${pending}${counts}${summary}</div>`;
 const basis=rank?.method===assignedReferenceMethod?`ReCQC 2.0 · ${assignedModes[rank.recqc20.mode]}`:
  rank?.method===recqcReferenceMethod?tx('ReCQC 2.6 · 碳谱匹配'):rank?tx('双谱覆盖'):'';
 const appliedTolerance=rank&&(rank.method!==assignedReferenceMethod||rank.recqc20.mode!=='hsqc')?` · ±${rank.tolerance} ppm`:'';
 const minimumLabel=scope.kind==='atomic'?tx('最低碳中心覆盖'):tx('最低重原子覆盖');
 const coverage=scope.adjustable&&selection?` · ${Number.isFinite(selection.min_coverage)?
  `${minimumLabel} ${selection.min_coverage}%`:tx('仅展示结构覆盖')}`:'';
 return ui`<div class="reference-ranking reference-ranking-scoped"><div class="reference-ranking-header"><h2>候选参考</h2><button id="reference-filter-toggle" data-action="reference-filters" aria-expanded="${view.filtersOpen}" aria-controls="reference-filter-settings">${view.filtersOpen?tx('收起条件'):tx('调整检索')}</button></div>${lock}${basis?ui`<p class="reference-applied">${basis}${appliedTolerance}${coverage}</p>`:''}${counts}${summary}${pending}<div id="reference-filter-settings" ${view.filtersOpen?'':'hidden'}>${controls}${locationCount}</div></div>`;
}

function referenceOutcome(title,body,action=''){
 return `<section class="reference-search-outcome" aria-labelledby="reference-outcome-title"><h2 id="reference-outcome-title" tabindex="-1">${title}</h2>${body}${action}</section>`;
}

function renderReferenceEmpty(){
 const view=referenceView,rank=view.rank,selection=rank?.selection;
 if(view.loading||view.detailLoading)return tx('<div class="empty-state"><h2>正在读取结构与谱学记录…</h2></div>');
 if(view.rankScope&&selection&&!view.items.length&&!view.error){
  const {targets,kind,excluded,before_coverage,coverage_diagnostics,min_coverage}=selection;
  const libraries=tx('<button class="secondary" data-action="reference-show-libraries">查看已选参考库</button>');
  if(rank.assignment_counts){
   if(!rank.assignment_counts.assigned)return referenceOutcome(tx('所选库暂无已核验的归属谱'),
    tx('<p>此方法需要参考原子的明确归属。可查看各库的准备状态。</p>'),libraries);
   return referenceOutcome(tx('已有归属谱未进入本次评分'),tx('<p>请核对碳原子数、分子量范围及所选谱学分项。</p>'),
    tx('<button class="secondary" data-action="assigned-review-settings">检查候选范围与匹配设置</button>'));
  }
  if(isStructureSearch(kind)&&!targets.length){
   const list=excluded.map(item=>`<li><b>${escapeHtml(classLabel(item.target))}</b><span>${escapeHtml(referenceExclusion(item))}</span></li>`).join('');
   const needsValidation=excluded.every(row=>row.reason==='validation_missing')&&state.result?.decisions?.configuration?.method!=='official';
   const setup=needsValidation?tx('<p>可在分析设置中选择官方逐目标阈值，重新运行以生成验证记录。</p>'):'';
   const button=needsValidation?tx('<button class="primary" data-action="reference-configure-validation">打开判定设置 →</button>'):
    tx('<button class="secondary" data-action="reference-decision-basis">查看本次判定依据 →</button>');
   return referenceOutcome(tx('没有目标进入参考检索'),ui`<p>目标须有固定 0.5 阈值下的验证 F1 ≥ 0.5，并在本次判为阳性。</p><ul class="reference-excluded-list">${list}</ul>${setup}`,button);
  }
  const alternative=coverage_diagnostics?.alternative;
  if(alternative){
   const best=coverage_diagnostics.highest;
   const atoms=kind==='atomic'?tx('碳中心'):tx('重原子');
   const pct=(100*best.covered/best.total_atoms).toFixed(1);
   return referenceOutcome(ui`没有参考达到 ${min_coverage}% 覆盖线`,
    ui`<p>本次可核对 ${coverage_diagnostics.evaluable} 条参考，最高覆盖为 <strong>${pct}%</strong> (${best.covered} / ${best.total_atoms} ${atoms})${uiState.locale==='en'?'.':'。'}</p><p>调到 ${alternative.minimum}% 时，可对照 ${alternative.passing} 条参考。</p>${coverage_diagnostics.incomplete_references?tx('<p>部分位置达到索引记录上限，覆盖按已保存的位置计算。</p>'):''}`,
    ui`<button class="primary" data-action="reference-use-coverage">采用 ${alternative.minimum}%</button>`);
  }
  if(!rank.records_with_carbon){
   if(before_coverage===0&&kind==='atomic')return referenceOutcome(tx('这些环境暂无可核对的母分子谱'),
    tx('<p>当前候选环境需要已关联的母分子碳谱和已核对的碳中心位置。</p>'),libraries);
   if(before_coverage>0)return referenceOutcome(tx('暂无可用于配对的参考谱'),
    ui`<p>有 ${before_coverage} 个分子具备位置记录，但当前没有可用于配对的碳谱。</p>`,libraries);
   return referenceOutcome(tx('所选库暂无可检索的参考谱'),tx('<p>在库明细中查看可用记录与准备状态。</p>'),targets.length?libraries:'');
  }
  return referenceOutcome(tx('当前容差内没有配对'),ui`<p>已对照 ${rank.records_with_carbon} 条参考谱，当前容差为 ±${rank.tolerance} ppm。</p>`,
   tx('<button class="secondary" data-action="reference-edit-tolerance">调整碳位移容差</button>'));
 }
 if(view.error)return '';
 return tx('<div class="empty-state"><h2>选择一条参考记录</h2><p>浏览参考不会替换当前未知NMR输入。</p></div>');
}

function renderReferenceCaption(){
 const view=referenceView;
 if(view.loading)return view.scope==='carbon'?tx('正在按碳谱筛选…'):tx('正在读取参考…');
 if(view.scope==='carbon'){
  if(view.rankScope&&view.rank){
   const total=view.rank.total,shown=view.items.length;
   if(total===1)return tx('1 条匹配参考');
   return total>shown?ui`${total.toLocaleString(uiLocaleTag())} 条匹配 · 显示前 ${shown} 条`:ui`${total} 条匹配参考`;
  }
  const basis=view.rank?.method===assignedReferenceMethod?tx('按 ReCQC 2.0 得分排序 · 前'):
   view.rank?.method===recqcReferenceMethod?tx('按碳谱匹配分排序 · 前'):tx('按双谱覆盖排序 · 前');
  return view.items.length?ui`${basis} ${view.items.length} 条参考`:view.rankScope&&view.rank?ui`0 条匹配参考`:tx('碳谱筛选');
 }
 return view.scope==='recommended'?ui`${view.total} 条推荐参考`:ui`${view.total} 条匹配参考`;
}

function renderReferenceRecord(item){
 const view=referenceView,selected=view.detail?.sample_id===item.sample_id;
 if(item.assignment_source)return ui`<button class="reference-record ${selected?'selected':''}" data-action="reference-select" data-value="${escapeHtml(item.sample_id)}" aria-pressed="${selected}"><img src="${escapeHtml(assignedImage(item))}" alt="带原子归属的参考结构" loading="lazy"><span><b>${escapeHtml(item.sample_id)}</b><small>${assignedModes[view.rank.recqc20.mode]} <strong>${item.score.toFixed(4)}</strong></small><em>${escapeHtml(classLabel(item.target))}</em><em>${item.carbon_count} 个碳 · ${item.formula_weight.toFixed(2)} Da</em></span></button>`;
 const a=item.availability||item.representative?.availability;
 const peaks=a?.carbon_resonances??item.carbon_rows?.length??'—';
 const structural=item.structure_coverage;
 const scopeEvidence=item.target?ui`<em>${escapeHtml(classLabel(item.target))}${item.matched_targets.length>1?ui` 等 ${item.matched_targets.length} 个库`:''}</em>${structural?ui`<em>${structural.basis==='carbon_centers'?tx('碳中心覆盖'):tx('重原子覆盖')} ${structural.covered}/${structural.total_atoms} · ${(100*structural.covered/structural.total_atoms).toFixed(1)}%</em>`:''}`:'';
 return ui`<button class="reference-record ${selected?'selected':''}" data-action="reference-select" data-value="${escapeHtml(item.sample_id)}" aria-pressed="${selected}"><img src="${refUrl('/api/reference-image',item.sample_id)}" alt="${escapeHtml(item.sample_id)}参考结构" ${view.scope==='carbon'?'loading="lazy"':''}><span><b>${escapeHtml(item.sample_id)}</b>${view.scope==='carbon'?ui`<small class="ranked-coverage"><strong>${item.paired_peaks} 组配对</strong>${item.score===undefined?'':ui`<span class="ranked-reference-score">参考峰均分 ${item.score.toFixed(3)}</span>`}</small><em>样品覆盖 ${item.paired_peaks}/${view.rank.query_peaks} · 参考 ${item.paired_peaks}/${item.reference_peaks}</em>${scopeEvidence}`:ui`<small>${formulaHtml(item.molecular_properties?.formula)} · ¹³C ${peaks}</small>${item.representative?ui`<em>代表 ${item.representative.rank}</em>`:tx('<em>已知参考</em>')}`}</span></button>`;
}

function referenceStructure(detail){
 return ui`<div class="compound-structure"><img src="${refUrl('/api/reference-image',detail.sample_id,detail.match_index)}" alt="${escapeHtml(detail.sample_id)}的已知参考结构及实际规则命中"></div>${detail.match_count?ui`<div class="match-controls"><span>目标规则命中 <b>${detail.match_index+1} / ${detail.match_truncated?tx('至少 '):''}${detail.match_count}</b></span><div><button data-action="reference-match" data-value="${detail.match_index-1}" ${detail.match_index===0?'disabled':''}>上一处</button><button data-action="reference-match" data-value="${detail.match_index+1}" ${detail.match_index+1>=detail.match_count?'disabled':''}>下一处</button></div></div><p class="input-hint">琥珀色按本次选中的原子与键映射高亮，谱峰归属另行记录。</p>`:''}<div class="compound-properties"><div><span>分子式</span><b>${formulaHtml(detail.molecular_properties.formula)}</b></div><div><span>单同位素质量 / Da</span><b>${detail.molecular_properties.exact_mass_da.toFixed(4)}</b></div><div><span>重原子</span><b>${detail.molecular_properties.heavy_atoms}</b></div></div><p class="input-hint">属性由已知参考结构计算；质量不是实测质谱值。</p>${referenceView.scope==='carbon'?(referenceView.rank?.method===assignedReferenceMethod?tx('<p class="input-hint">此参考有已核验原子归属，可在 2.0 评分页逐峰核查。</p>'):tx('<p class="input-hint">这条记录来自当前目标的合格参考，按碳峰配对覆盖排序。</p>')):detail.representative?ui`<section class="reference-rationale"><h3>推荐为代表 ${detail.representative.rank}</h3><p>${escapeHtml(uiMessage(detail.representative.reason))}。</p><small>先按已观测模态覆盖选择，再考虑结构典型性和多样性。只使用该目标的Context参考。</small></section>`:tx('<p class="input-hint">该记录属于当前目标的合格Context参考池，本次没有列入前六个代表。</p>')}`;
}
function coverageEvidence(detail){
 return referenceView.rank?.records.find(item=>item.sample_id===detail.sample_id)?.structure_coverage;
}
function coverageImage(detail,targets){
 const url=new URL(refUrl('/api/reference-image',detail.sample_id),location.origin);
 for(const target of targets)url.searchParams.append('coverage_target',target);
 return url.pathname+url.search;
}
function selectedCoverageTarget(detail,evidence){
 const selection=referenceView.coverageSelection;
 return selection?.sample===detail.sample_id&&evidence.targets.includes(selection.target)?selection.target:'';
}
const coverageUnit=evidence=>evidence.basis==='carbon_centers'?tx('个碳原子'):tx('个重原子');
function coverageCaption(evidence,selected){
 const covered=selected?evidence.covered_by_target[selected]:evidence.covered;
 const percent=(100*covered/evidence.total_atoms).toFixed(1);
 const title=selected?escapeHtml(classLabel(selected)):tx('全部命中位置');
 const incomplete=selected?evidence.incomplete_targets?.includes(selected):evidence.incomplete_targets?.length;
 return ui`<h3>${title}</h3><p><strong>${percent}%</strong> · ${covered} / ${evidence.total_atoms} ${coverageUnit(evidence)}</p>${incomplete?tx('<p>部分位置达到索引记录上限，覆盖按已保存的位置计算。</p>'):''}`;
}
function referenceCoverage(detail){
 const evidence=coverageEvidence(detail);
 if(!evidence)return referenceStructure(detail);
 const selected=selectedCoverageTarget(detail,evidence);
 const atomic=evidence.basis==='carbon_centers',unit=coverageUnit(evidence);
 const note=atomic?tx('琥珀色标出命中候选环境的碳中心。覆盖率以参考分子的全部碳原子为分母。'):
  tx('琥珀色标出命中的重原子与键。相同重原子只计算一次。');
 const options=evidence.targets.map(target=>{
  const label=escapeHtml(classLabel(target)),index=dataset().classes.findIndex(item=>item.id===target);
  const image=index<0?'':`<img src="/api/depict?${escapeHtml(new URLSearchParams({case:referenceView.case,index,rule:'1'}).toString())}" alt="" loading="lazy">`;
  const rule=referenceView.rankScope?.kind==='structure'?targetRuleLabel(dataset().classes[index]):'';
  return ui`<button class="coverage-target-option" data-action="reference-coverage-target" data-value="${escapeHtml(target)}" aria-pressed="${target===selected}">${image}<span><b>${label}</b><small>${evidence.covered_by_target[target]} ${unit}${rule?` · ${rule}`:''}</small></span></button>`;
 }).join('');
 return ui`<section class="reference-coverage-panel"><div class="reference-coverage-layout"><div class="coverage-target-list" role="group" aria-label="选择要高亮的目标"><h3>命中目标</h3><button class="coverage-target-option coverage-all" data-action="reference-coverage-target" data-value="" aria-pressed="${!selected}"><span><b>全部命中位置</b><small>${ui`${evidence.targets.length} 个目标`} · ${evidence.covered} ${unit}</small></span></button>${options}</div><figure class="reference-coverage-figure"><figcaption aria-live="polite">${coverageCaption(evidence,selected)}</figcaption><div class="compound-structure"><img src="${escapeHtml(coverageImage(detail,selected?[selected]:evidence.targets))}" alt="${atomic?tx('已计入覆盖的碳中心'):tx('已计入覆盖的重原子')}"></div><p class="input-hint">${note}</p><p class="coverage-image-error" role="alert" hidden></p></figure></div></section>`;
}
async function selectReferenceCoverage(target){
 const view=referenceView,detail=view.detail,evidence=detail&&coverageEvidence(detail);
 const figure=$('.reference-coverage-figure');
 if(!figure||!evidence||target&&!evidence.targets.includes(target))return;
 const request=++view.coverageRequest,previous=figure.querySelector('img'),error=figure.querySelector('.coverage-image-error');
 error.hidden=true;
 if(target===selectedCoverageTarget(detail,evidence)&&previous.complete&&previous.naturalWidth){
  figure.removeAttribute('aria-busy');
  return;
 }
 figure.setAttribute('aria-busy','true');
 const image=new Image();
 image.alt=previous.alt;
 image.src=coverageImage(detail,target?[target]:evidence.targets);
 try{await image.decode();}
 catch{
  if(figure.isConnected&&request===view.coverageRequest){
   figure.removeAttribute('aria-busy');
   error.textContent=tx('暂时无法读取该目标的高亮图，请重试。');error.hidden=false;
  }
  return;
 }
 if(!figure.isConnected||request!==view.coverageRequest)return;
 view.coverageSelection=target?{sample:detail.sample_id,target}:null;
 previous.replaceWith(image);
 figure.querySelector('figcaption').innerHTML=coverageCaption(evidence,target);
 figure.removeAttribute('aria-busy');
 document.querySelectorAll('.coverage-target-option').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.value===target)));
 try{
  const key='pfn-reference-view-v1',saved=JSON.parse(sessionStorage.getItem(key)||'null');
  if(saved?.case===view.case&&saved.sample===detail.sample_id){saved.coverage_target=target;sessionStorage.setItem(key,JSON.stringify(saved));}
 }catch{}
}
function referenceNmr(detail){
 const carbon=detail.carbon_rows,proton=new Map();for(const row of detail.proton_rows){if(!proton.has(row[1]))proton.set(row[1],[]);proton.get(row[1]).push(row[0]);}
 const page=referenceView.peakPage;
 return ui`<section class="spectrum-panel"><header><h3>参考 ¹³C 峰图</h3><small>${carbon.length} 个共振 · 固定显示0–230 ppm</small></header>${spectrum(detail)}</section><p class="input-hint">${detail.availability.outside_fixed_grid?ui`有 ${detail.availability.outside_fixed_grid} 条位移在固定网格范围外，原值保留在峰表。`:tx('峰高仅作示意；氢位移来自已有的碳氢关联。')}</p><div class="table-scroll reference-peaks"><table><thead><tr><th>共振ID</th><th>δC / ppm</th><th>碳类型</th><th>关联 δH / ppm</th></tr></thead><tbody>${carbon.slice(page*100,(page+1)*100).map(row=>`<tr><td>${escapeHtml(row[0])}</td><td>${Number(row[1]).toFixed(3)}</td><td>${({'-1':tx('未知'),0:'C',1:'CH',2:'CH₂',3:'CH₃'})[row[2]]||escapeHtml(row[2])}</td><td>${(proton.get(row[0])||[]).map(h=>Number(h).toFixed(3)).join('，')||'—'}</td></tr>`).join('')}</tbody></table></div>${carbon.length>100?ui`<div class="reference-pagination"><button data-action="reference-peak-page" data-value="${page-1}" ${page===0?'disabled':''}>上一页</button><span>${page*100+1}–${Math.min(carbon.length,(page+1)*100)} / ${carbon.length}</span><button data-action="reference-peak-page" data-value="${page+1}" ${(page+1)*100>=carbon.length?'disabled':''}>下一页</button></div>`:''}`;
}
function referenceProvenance(detail){
 const selection=detail.selection;
 return ui`<dl class="reference-provenance"><dt>来源</dt><dd>${escapeHtml(detail.source)}</dd><dt>谱数据类型</dt><dd>${detail.source_kind==='experimental'?tx('实验谱（导入者声明）'):tx('预测谱')}</dd><dt>数据角色</dt><dd>${detail.role==='search'?tx('检索候选'):'Context'}</dd><dt>参考快照</dt><dd class="code">${escapeHtml(detail.snapshot_id)}</dd><dt>目标ID / 规则版本</dt><dd class="code">${escapeHtml(detail.target)}</dd><dt>结构图指纹</dt><dd class="code">${escapeHtml(detail.graph_hash)}</dd>${detail.source_row!==undefined?ui`<dt>源记录索引</dt><dd>${detail.source_row}</dd>`:''}<dt>${referenceView.scope==='carbon'?tx('排序依据'):tx('代表选择')}</dt><dd>${referenceView.scope==='carbon'?(referenceView.rank?.method===assignedReferenceMethod?tx('使用已核验的源原子归属和 ReCQC 2.0 评分。'):referenceView.rank?.method===recqcReferenceMethod?tx('用 ReCQC 的全局碳谱阈值完成一对一配对，再按参考峰平均得分排序。'):tx('用两倍配对数除以两份谱的总峰数。覆盖相同时，平均绝对位移差较小的参考靠前。')):selection?ui`${selection.eligible_context_rows} 条合格Context，${selection.usable_structure_groups} 个不同结构组。${selection.centrality_mode==='exact'?tx('使用完整优先组计算典型性。'):ui`使用 ${selection.centrality_anchor_count} 个固定锚点估计典型性。`}`:tx('暂无可用代表索引。')}</dd></dl>${selection?ui`<details class="reference-policy"><summary>查看代表策略与复现信息</summary><pre>${escapeHtml(JSON.stringify(selection,null,2))}</pre></details>`:''}${detail.occurrence?ui`<details class="reference-policy"><summary>当前高亮的原子与键索引</summary><pre>${escapeHtml(JSON.stringify({graph_hash:detail.graph_hash,match_index:detail.match_index,...detail.occurrence},null,2))}</pre></details>`:''}`;
}
function renderReferences(){
 const view=referenceView,detail=view.detail;
 const evidence=detail&&coverageEvidence(detail),canCover=!!evidence;
 const assigned=view.rank?.method===assignedReferenceMethod;
 try{sessionStorage.setItem('pfn-reference-view-v1',JSON.stringify({case:view.case,target:view.target,scope:view.scope,offset:view.offset,search:view.search,tab:view.tab,sample:detail?.sample_id,coverage_target:evidence?selectedCoverageTarget(detail,evidence):null,match:detail?.match_index||0,originStep:state.step,comparison:comparisonAvailable()?nmrComparison.source.binding:null,rank_tolerance_ppm:view.scope==='carbon'?view.rankTolerance:null,rank_method:view.scope==='carbon'?view.rankMethod:null,recqc20_options:view.rankMethod==='recqc20'?view.assignedOptions:null,rank_scope:view.rankScope?{top:view.rankScope.top,minimum:view.rankScope.minimum,coverage_policy:2}:null}));}catch{}
 return ui`<main class="reference-workspace ${view.tab==='compare'&&comparisonAvailable()?'reference-comparing':''}"><header class="reference-heading"><div><h1>化合物与参考 NMR</h1><p>已知参考谱 · ${view.rankScope?tx('候选参考库'):escapeHtml(classLabel(view.target))}</p></div><button data-action="reference-back">${state.step===4?tx('返回样品结果'):tx('返回任务')} →</button></header><div class="reference-columns"><aside class="reference-list-pane">${view.rankScope?'':ui`<div class="source-select reference-scope ${comparisonAvailable()?'with-carbon':''}">${comparisonAvailable()?ui`<button data-action="reference-scope" data-value="carbon" class="${view.scope==='carbon'?'active':''}" aria-pressed="${view.scope==='carbon'}">按碳谱</button>`:''}<button data-action="reference-scope" data-value="recommended" class="${view.scope==='recommended'?'active':''}">推荐代表</button><button data-action="reference-scope" data-value="all" class="${view.scope==='all'?'active':''}">全部参考</button></div>`}${view.scope==='carbon'?renderReferenceRanking():''}${view.scope==='all'?ui`<form id="reference-search-form" class="reference-search"><input id="reference-search" value="${escapeHtml(view.searchInput)}" placeholder="搜索记录 ID" aria-label="搜索参考记录ID"><button type="submit">搜索</button></form>`:''}<div class="reference-list-caption" aria-live="polite">${renderReferenceCaption()}</div><div class="reference-record-list">${view.items.map(renderReferenceRecord).join('')}${!view.items.length&&!view.loading&&!view.error&&!view.rankScope?(view.scope==='carbon'?tx('<p class="input-hint">当前容差内没有可配对的参考。可调整容差后筛选。</p>'):tx('<p class="input-hint">当前没有匹配记录。</p>')):''}</div>${view.scope==='carbon'&&view.rank?tx('<div class="reference-ranking-footer"><button class="text-button" data-action="reference-rank-export">下载排序依据 ↓</button></div>'):''}${view.scope==='all'?ui`<div class="reference-pagination"><button data-action="reference-page" data-value="${view.offset-24}" ${view.offset===0?'disabled':''}>上一页</button><span>${view.total?view.offset+1:0}–${Math.min(view.total,view.offset+24)}</span><button data-action="reference-page" data-value="${view.offset+24}" ${view.offset+24>=view.total?'disabled':''}>下一页</button></div>`:''}</aside><section class="reference-detail-pane" aria-busy="${!!view.detailLoading}">${view.error?`<div class="error-box" role="alert">${escapeHtml(uiMessage(view.error))}</div>`:''}${detail?ui`<header class="compound-heading"><div><span class="tag neutral">${detail.source_kind==='experimental'?tx('实验谱 · 导入者声明'):tx('预测谱')} · 已知参考</span><h2>${escapeHtml(detail.sample_id)}</h2></div><button data-action="reference-export">导出此参考 JSON ↓</button></header><div class="editor-tabs reference-tabs">${[...(assigned?[['assigned',tx('2.0 评分与配对')]]:[]),...(comparisonAvailable()?[['compare',tx('与你的谱对照')]]:[]),['structure',tx('结构与属性')],...(canCover?[['coverage',tx('结构覆盖')]]:[]),['nmr',tx('NMR 峰表')],['source',tx('来源与选择依据')]].map(([key,label])=>`<button data-action="reference-tab" data-value="${key}" class="${view.tab===key?'active':''}" aria-pressed="${view.tab===key}">${label}</button>`).join('')}</div><div class="compound-body">${view.tab==='assigned'&&assigned?renderAssignedScore(detail):view.tab==='compare'&&comparisonAvailable()?renderNmrComparison(detail):view.tab==='structure'?referenceStructure(detail):view.tab==='coverage'?referenceCoverage(detail):view.tab==='nmr'?referenceNmr(detail):referenceProvenance(detail)}</div>`:renderReferenceEmpty()}</section></div></main>`;
}

window.handleReferenceAction=async function(action,value){
 if(action==='reference-open'||action==='reference-browse-all'){
  await openReferences(dataset().classes[state.focusClass].id,state.refs[state.refNumber]?.sample_id,action==='reference-browse-all'?'all':'recommended');return true;
 }
 if(action==='result-reference'){await openReferences(value);return true;}
 if(action==='result-carbon-reference'){await openReferences(value,undefined,'carbon');return true;}
 if(action==='result-scope-search'){
  const target=rankResultClasses(state.result,currentResultRow())[0]?.id;
  if(target&&dataset().reference_search)await openReferences(target,undefined,'carbon',true);
  return true;
 }
 if(action==='reference-back'||action==='reference-decision-basis'||action==='reference-configure-validation'){
  referenceView.request++;referenceView.detailRequest++;sessionStorage.removeItem('pfn-reference-view-v1');
  state.view='workbench';
  if(action==='reference-configure-validation'){
   beginInputFromJob();
   await handleAnalysisAction('analysis-open-methods');
   $('#decision-method')?.focus();
   return true;
  }
  if(action==='reference-decision-basis')state.resultDetailsOpen=true;
  render();
  if(action==='reference-decision-basis')$('.result-method-details > summary')?.focus();
  return true;
 }
 if(action==='reference-show-libraries'){
  const libraries=$('.reference-library-scope');
  if(libraries){libraries.open=true;libraries.querySelector('summary').focus();}
  return true;
 }
 if(action==='reference-filters'){
  const open=referenceView.filtersOpen=!referenceView.filtersOpen;
  const toggle=$('#reference-filter-toggle');
  toggle.textContent=open?tx('收起条件'):tx('调整检索');
  toggle.setAttribute('aria-expanded',String(open));
  $('#reference-filter-settings').hidden=!open;
  return true;
 }
 if(action==='reference-edit-tolerance'){
  referenceView.filtersOpen=true;renderReferenceDetail();$('#reference-rank-tolerance')?.focus();return true;
 }
 if(action==='assigned-review-settings'){
  referenceView.filtersOpen=true;referenceView.rankMethodDraft='recqc20';referenceView.assignedOpen=true;render();
  $('#assigned-settings summary')?.focus();return true;
 }
 if(action==='assigned-atom'){selectAssignedAtom(Number(value));return true;}
 if(action==='reference-use-coverage'){
  const view=referenceView,scope=view.rankScope;
  const alternative=view.rank?.selection?.coverage_diagnostics?.alternative;
  if(view.loading||!scope?.adjustable||!alternative)return true;
  scope.coverageEnabledDraft=true;
  scope.minimumDraft=String(alternative.minimum);
  if(referenceRankDraftChanged(view,false)){view.filtersOpen=true;render();$('#reference-heavy-coverage')?.focus();return true;}
  scope.minimum=alternative.minimum;
  await rerankReferencePage(undefined,'.reference-record.selected, #reference-outcome-title');
  return true;
 }
 if(action==='reference-select'){
  await loadReferenceDetail(value);
  if(state.view==='references'&&referenceView.detail?.sample_id===value)
   document.querySelector('.reference-record.selected')?.focus({preventScroll:true});
  return true;
 }
 if(action==='reference-tab'){
  referenceView.tab=value;renderReferenceDetail();
  $(`.reference-tabs [data-value="${CSS.escape(value)}"]`)?.focus({preventScroll:true});
  return true;
 }
 if(action==='reference-coverage-target'){
  await selectReferenceCoverage(value);return true;
 }
 if(action==='reference-scope'){
  if(!['recommended','all','carbon'].includes(value)||value==='carbon'&&!comparisonAvailable())return true;
  referenceView.scope=value;referenceView.offset=0;
  if(value==='carbon')referenceView.tab='compare';
  await loadReferencePage();
  if(state.view==='references'&&referenceView.scope===value)
   document.querySelector(`[data-action="reference-scope"][data-value="${value}"]`)?.focus({preventScroll:true});
  return true;
 }
 if(action==='reference-rank-export'){
  const {rank,carbonPool:pool}=referenceView;
  if(referenceView.scope!=='carbon'||!rank||!comparisonAvailable())return true;
  if(referenceView.rankScope){
   downloadJson('PFN-NMR-reference-search.json',{schema_version:1,query_binding:nmrComparison.source.binding,...rank});
   return true;
  }
  const prepared=!!pool.binding;
  const weighted=rank.method===recqcReferenceMethod;
  const {records,...source}=prepared?{...pool.binding,case:pool.case,pool_sha256:rank.pool_sha256,
   eligible_context_rows:rank.eligible_context_rows,records_with_carbon:rank.records_with_carbon}:pool;
  downloadJson('PFN-NMR-carbon-reference-ranking.json',{schema_version:1,method:rank.method||'carbon_dice_pairing_v1',
   pairing_method:weighted?recqcReferenceMethod:'ordered_max_cardinality_min_abs_delta_v1',query_binding:nmrComparison.source.binding,
   source:{...source,records_with_carbon:prepared?rank.records_with_carbon:records.length},
   tolerance:rank.tolerance,query_peaks:rank.query_peaks,total:rank.total,
   ...(weighted?{green_ppm:rank.green_ppm}:{}),
   records:rank.records.map(({shifts_ppm,pair_assignments,...record})=>record)});
  return true;
 }
 if(action==='reference-page'){referenceView.offset=Number(value);await loadReferencePage();return true;}
 if(action==='reference-match'){await loadReferenceDetail(referenceView.detail.sample_id,Number(value));return true;}
 if(action==='reference-peak-page'){referenceView.peakPage=Number(value);render();return true;}
 if(action==='reference-export'){downloadJson(`PFN-NMR-reference-${referenceView.detail.sample_id}.json`,referenceView.detail);return true;}
 return false;
};
async function rerankReferencePage(preferred,focus){
 const pending=loadReferencePage(preferred,true),request=referenceView.request;
 await pending;
 if(state.view==='references'&&request===referenceView.request){
  const control=$(focus);
  (control?.closest('[hidden]')?$('#reference-filter-toggle'):control)?.focus({preventScroll:true});
 }
}
document.addEventListener('submit',event=>{
 if(event.target.id==='reference-search-form'){
  event.preventDefault();referenceView.search=$('#reference-search').value.trim();referenceView.offset=0;
  loadReferencePage().catch(e=>notify(e.message));
 }
 if(event.target.id==='reference-ranking-form'){
  event.preventDefault();
  const view=referenceView,tolerance=Number(view.rankDraft);
  const weighted=view.rankMethodDraft==='recqc';
  const assigned=view.rankMethodDraft==='recqc20';
  const cutoff=weighted||assigned&&view.assignedDraft.mode!=='hsqc';
  const lower=assigned?Number(view.assignedDraft.green):0.5;
  if(!validPairingTolerance(tolerance)||cutoff&&tolerance<=lower){
   view.rankError=cutoff?'二级碳谱容差须大于一级容差，且不超过 10 ppm。':'请输入 0.01 到 10 ppm 之间的配对容差。';
   render();
   $('#reference-rank-tolerance')?.focus();return;
  }
  if(assigned){
   const settings=assignedConfig(view.assignedDraft);
   if(!settings){view.rankError='ReCQC 2.0 参数格式无效。';view.assignedOpen=true;render();$('#assigned-settings summary')?.focus();return;}
   view.assignedOptions=settings;
  }
  const scope=view.rankScope;
  if(scope){
   const top=Number(scope.topDraft),minimum=Number(scope.minimumDraft);
   if(scope.top!==null&&!scope.other&&(!Number.isInteger(top)||top<1||top>scope.cap)){
    view.rankError='请输入可选范围内的候选库数量。';render();$('#reference-top-count')?.focus();return;
   }
   if(scope.adjustable&&scope.coverageEnabledDraft&&(!scope.minimumDraft||!Number.isFinite(minimum)||minimum<0||minimum>100)){
    view.rankError='最低覆盖须为 0% 到 100%。';render();$('#reference-heavy-coverage')?.focus();return;
   }
   if(scope.top!==null)scope.top=top;
   if(scope.adjustable)scope.minimum=scope.coverageEnabledDraft?minimum:null;
  }
  const previous=view.rankMethod===view.rankMethodDraft?view.detail?.sample_id:undefined;
  if(assigned&&view.rankMethod!=='recqc20')view.tab='assigned';
  if(!assigned&&view.tab==='assigned')view.tab='compare';
  view.rankTolerance=tolerance;view.rankDraft=String(tolerance);view.rankMethod=view.rankMethodDraft;
  if(assigned)view.assignedOpen=false;
  const focus=document.activeElement?.matches('#reference-ranking-form input')?`#${document.activeElement.id}`:'#reference-ranking-form [type=submit]';
  rerankReferencePage(previous,focus);
 }
});
document.addEventListener('input',event=>{
 if(event.target.id==='reference-search')referenceView.searchInput=event.target.value;
 if(event.target.id==='reference-rank-tolerance')referenceView.rankDraft=event.target.value;
 if(event.target.id==='reference-top-count'&&referenceView.rankScope)referenceView.rankScope.topDraft=event.target.value;
 if(event.target.id==='reference-heavy-coverage'&&referenceView.rankScope)referenceView.rankScope.minimumDraft=event.target.value;
 const key=event.target.dataset?.assigned;
 if(key&&referenceView.assignedDraft){
  referenceView.assignedDraft[key]=event.target.type==='checkbox'?event.target.checked:key==='hsqc_mode'?Number(event.target.value):event.target.value;
 }
 if(event.target.form?.id==='reference-ranking-form'){
  const pending=$('#reference-rank-pending');
  if(pending)pending.hidden=!referenceRankDraftChanged(referenceView);
 }
});
document.addEventListener('change',event=>{
 if(event.target.id==='assigned-mode'){
  referenceView.rankError='';render();$('#assigned-mode')?.focus({preventScroll:true});return;
 }
 if(event.target.id==='reference-coverage-enabled'&&referenceView.rankScope){
  referenceView.rankScope.coverageEnabledDraft=event.target.checked;
  referenceView.rankError='';render();$('#reference-coverage-enabled')?.focus({preventScroll:true});return;
 }
 if(event.target.id!=='reference-rank-method')return;
 referenceView.rankMethodDraft=['recqc','recqc20'].includes(event.target.value)?event.target.value:'coverage';
 referenceView.rankError='';
 render();
 $('#reference-rank-method')?.focus({preventScroll:true});
});
document.addEventListener('toggle',event=>{
 if(event.target.id==='assigned-settings'&&event.target.isConnected)referenceView.assignedOpen=event.target.open;
},true);

window.restoreReferenceView=async function(){
 let saved;try{saved=JSON.parse(sessionStorage.getItem('pfn-reference-view-v1')||'null');}catch{}
 if(!saved||saved.case!==state.case||!dataset().classes.some(c=>c.id===saved.target))return;
 const origin={case:state.case,job:state.job?.id,view:state.view,intent:workspaceIntent};
 const comparison=saved.comparison?await captureNmrComparison(saved.comparison):null;
 if(origin.case!==state.case||origin.job!==state.job?.id||origin.view!==state.view||origin.intent!==workspaceIntent)return;
 setNmrComparison(comparison,saved.comparison_view);
 if(comparison){const index=state.result.predictions.findIndex(row=>row.sample_id===(comparison.binding.prediction_row_id||comparison.record.sample_id));if(index>=0)state.sample=index;}
 const scope=saved.scope==='carbon'&&comparison?'carbon':saved.scope==='all'?'all':'recommended';
 const rankScope=scope==='carbon'&&saved.rank_scope&&dataset().reference_search?referenceScopeDraft(dataset().reference_search,saved.rank_scope):null;
 const rankMethod=saved.rank_method==='recqc20'&&rankScope?.kind==='category'?'recqc20':saved.rank_method==='recqc'?'recqc':'coverage';
 const tab=saved.tab==='assigned'&&rankMethod==='recqc20'?'assigned':saved.tab==='compare'&&comparison?'compare':['structure','nmr','source','coverage'].includes(saved.tab)?saved.tab:'structure';
 const defaults=assignedDefaults(comparison?.record);
 const assigned=assignedConfig(saved.recqc20_options)||defaults;
 const rankTolerance=validPairingTolerance(saved.rank_tolerance_ppm)&&(rankMethod==='coverage'||saved.rank_tolerance_ppm>0.5)?saved.rank_tolerance_ppm:2;
 Object.assign(referenceView,{case:saved.case,target:saved.target,scope,offset:Math.max(0,Number(saved.offset)||0),search:String(saved.search||'').slice(0,100),searchInput:String(saved.search||'').slice(0,100),tab,detail:null,items:[],total:0,error:'',
  carbonPool:null,rank:null,rankDraft:String(rankTolerance),rankTolerance,rankError:'',rankMethod,rankMethodDraft:rankMethod,rankScope,
  assignedOptions:assigned,assignedDraft:{...assigned},assignedOpen:false,assignedAtom:null,filtersOpen:false,
  coverageSelection:saved.coverage_target?{sample:saved.sample,target:saved.coverage_target}:null});
 if(!state.job)state.step=saved.originStep===2?2:1;
 state.view='references';render();await loadReferencePage(saved.sample);
 if(referenceView.detail?.sample_id===saved.sample&&saved.match>0&&saved.match<referenceView.detail.match_count)await loadReferenceDetail(saved.sample,saved.match);
};
