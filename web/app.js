/* UI_LOCALE_V1 */
'use strict';
const $ = (s) => document.querySelector(s);
const escapeHtml = (v) => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const labels = {get workbench(){return tx("分析工作台");},get datasets(){return tx("参考数据库");},get methods(){return tx("模型与特征");},get runs(){return tx("运行记录");}};
const statusLabels = {get queued(){return tx("排队中");},get running(){return tx("运行中");},get cancelling(){return tx("正在取消");},get succeeded(){return tx("已完成");},get failed(){return tx("失败");},get cancelled(){return tx("已取消");},get interrupted(){return tx("已中断");}};
const variants = {get full(){return tx("完整多模态");},get no_c_type_full(){return tx("不使用碳类型");},get no_hsqc(){return tx("不使用 HSQC");},get c_shift_only(){return tx("仅 ¹³C 位移");},get hsqc_only(){return tx("仅 HSQC");}};
const state = {boot:null,view:'workbench',case:'big_subset',selected:[],step:1,records:[],sample:0,focusClass:0,refNumber:0,refs:[],refNmr:false,variant:'full',estimators:1,title:tx('天然产物分类分析'),mode:'query',model_id:'official_tabpfn3',preview:null,error:'',job:null,result:null,jobs:[],history:[],querySource:'',requestKey:null};
Object.assign(state,{task_kind:null,feature_recipe:null,class_strategy:'native',code_rows:8,context_per_class:0,probability_method:'raw',decision:null,targetSearch:'',targetPage:0});
let polling = false;
let noticeTimer;
let inputCheck=null;
let selectionTimer,selectionKey='',selectionGeneration=0;
let renderedWorkspaceKey='';
function selectionBody(){return {case:state.case,targets:[...state.selected],variant:state.variant,context_per_class:state.context_per_class,...(state.feature_recipe?{feature_recipe:state.feature_recipe}:{})};}
function renderSelectionStatus(){
 const info=state.selectionInfo;
 if(!state.selected.length)return tx('<strong>尚未选择目标</strong><span>勾选结构后查看可用参考与特征状态。</span>');
 if(!info)return tx('<strong>正在检查参考与特征…</strong>');
 if(info.ready&&info.features.mode==='manual_bins'&&isMultilabel())return ui`<strong>原始参考谱已就绪</strong><span>${state.selected.length} 个独立结构目标，每个分类器最多 ${info.max_model_context_rows} 条Context。共享网格，逐目标准备有效列。</span>`;
 if(info.ready&&info.features.mode==='manual_bins')return ui`<strong>原始参考谱已就绪</strong><span>${info.context_rows} 条Context · 手动网格 ${info.features.columns[0]} 列；边界由配置给定。</span>`;
 if(info.error)return ui`<strong>检查未完成</strong><span>${escapeHtml(uiMessage(info.error))}</span>`;
 if(info.ready&&info.features.mode==='context_adaptive'&&isMultilabel())return ui`<strong>原始参考谱已就绪</strong><span>${state.selected.length} 个独立结构目标，每个分类器最多 ${info.max_model_context_rows} 条Context。各目标分别确定分箱边界。</span>`;
 if(info.ready&&info.features.mode==='context_adaptive')return ui`<strong>原始参考谱已就绪</strong><span>${info.context_rows} 条Context · 动态分箱运行时拟合，最多 ${info.features.columns[0]} 列</span>`;
 return info.ready?ui`<strong>参考与特征已就绪</strong><span>${info.context_rows} 条 Context · ${info.features.columns.join(' / ')} 维特征已准备</span>`:ui`<strong>任务未就绪</strong><span>${escapeHtml(uiMessage(info.reason))}</span>`;
}
function updateSelectionStatus(){
 if(state.step===2)updateInputCheckPresentation();else updateAnalysisReadiness();
 const count=document.querySelector('.scope-context-total,.analysis-scope-counts:not([hidden])>div:nth-child(2)>strong');
 if(count)count.textContent=selectedContextCount().toLocaleString(uiLocaleTag());
 const usage=$('#context-usage');if(usage)usage.innerHTML=renderContextUsage();
 const panel=$('#selection-readiness');if(panel)setUiHtml(panel,renderSelectionStatus);
 const next=document.querySelector('[data-action="to-input"]');if(next)next.disabled=state.selected.length<minimumTargets()||!state.selectionInfo?.ready||!probabilityMethodReady()||!decisionMethodReady()||!analysisSettingsReady();
}
async function ensureSelection(){
 const body=selectionBody(),key=JSON.stringify(body),generation=selectionGeneration;
 const info=await api('/api/tasks/selection',body);
 if(key!==JSON.stringify(selectionBody())||generation!==selectionGeneration)return null;
 state.selectionInfo=info;updateSelectionStatus();return info;
}
function scheduleSelection(){
 if(state.view!=='workbench'||state.step>2||!dataset())return;
 const key=JSON.stringify(selectionBody());
 if(key===selectionKey){updateSelectionStatus();return;}
 selectionKey=key;const generation=++selectionGeneration;state.selectionInfo=null;clearTimeout(selectionTimer);updateSelectionStatus();
 if(!state.selected.length)return;
 selectionTimer=setTimeout(()=>ensureSelection().catch(e=>{if(generation===selectionGeneration&&key===JSON.stringify(selectionBody())){state.selectionInfo={error:e.message};updateSelectionStatus();}}),120);
}

async function api(path, body, options={}) {
 let response;
 try{response=await fetch(path, {...(body === undefined ? {} : {method:'POST',headers:{'Content-Type':'application/json','X-PFN-Token':state.boot.token},body:JSON.stringify(body)}),...options});setUiText($('#connection-label'),tx('本地服务已连接'));$('#connection-dot').classList.remove('offline');}
 catch(error){if(error.name==='AbortError')throw error; setUiText($('#connection-label'),tx('本地服务未连接'));$('#connection-dot').classList.add('offline');throw new Error('无法连接本地服务，请保持启动窗口运行');} 
 let value;try{value=await response.json();}catch(error){if(error.name==='AbortError')throw error;throw new Error('本地服务返回的数据不完整，请稍后重试。');}
 if (!response.ok) throw new Error(humanError(value.error || '本地服务请求失败'));
 return value;
}
function humanError(message) {
 const rules = [['Select at least two','至少选择两个不同类别。单类别存在性任务还需要独立定义阴性来源。'],['Query requires only','输入必须包含且仅包含 sample_id、carbon_rows、proton_rows，请去掉结构或标签字段。'],['nonempty list','请先添加至少一个 NMR 样本。'],['nonempty and unique','每个样本需要非空且不重复的 sample_id。'],['requires observed carbon','该特征方案需要可观测的碳峰表。'],['missing carbon','氢峰引用了不存在的 parent 碳ID，请检查碳氢关联。'],['integers','共振ID必须是整数，请检查碳ID和氢峰的 parent ID。'],['carbon-type','碳类型只支持 -1、0、1、2、3。'],['Non-finite','峰表存在无效数值，请检查缺失值或无穷值。'],['Duplicate carbon','同一样本存在重复碳／共振ID，请先合并或更正编号。']];
 return rules.find(([key]) => String(message).includes(key))?.[1] || String(message);
}
function dataset(){return state.boot.datasets.find(d=>d.id===state.case);}
function defaultTargets(d=dataset()){return d?.fragment_preparation?[...d.fragment_preparation.default_targets]:d?.classes.map(c=>c.id)||[];}
function isAtomic(d=dataset()){return d?.entity==='carbon_resonance';}
function atomicHydrogenCount(d=dataset()){return d?.atomic_task?.hydrogen_count??(d?.id==='carbon_CH3'?3:null);}
function atomicKind(d=dataset()){return ['CH₀','CH','CH₂','CH₃'][atomicHydrogenCount(d)]||'';}
function formatProbability(p){return p>0.999&&p<1?'>99.9%':p>0&&p<0.001?'<0.1%':(p*100).toFixed(1)+'%';}
function classLabel(id){const d=dataset(),item=d.classes.find(c=>c.id===id);return item?uiRegisteredClass(item,d):d.comparison?scopeLabel(scopeSource(d),id):id;}
function selectedContextCount(){
 if(state.selectionInfo?.ready)return isMultilabel()?state.selectionInfo.max_model_context_rows:state.selectionInfo.context_rows;
 const take=n=>state.context_per_class?Math.min(state.context_per_class,n||0):n||0;
 if(isMultilabel())return state.selected.reduce((n,t)=>{const s=dataset().preflight.label_support.context[t];return Math.max(n,take(s.positive)+take(s.negative));},0);
 return state.selected.reduce((n,c)=>n+take(dataset().preflight.rows.context[c]),0);
}
function targetMatches(){return dataset().classes.map((c,i)=>({c,i})).filter(({c})=>taxonomyVisible(c)&&fragmentVisible(c)&&(classLabel(c.id)+' '+c.label+' '+c.id).toLowerCase().includes(state.targetSearch.toLowerCase()));}
function targetWindow(){const entries=targetMatches();const pages=Math.max(1,Math.ceil(entries.length/36));state.targetPage=Math.min(state.targetPage,pages-1);return {entries:entries.slice(state.targetPage*36,(state.targetPage+1)*36),total:entries.length,pages};}
function minimumTargets(){return dataset().target_kind==='multilabel'?1:2;}
function isMultilabel(){return dataset()?.target_kind==='multilabel';}
function countRole(role){if(isMultilabel())return dataset().preflight.total_rows?.[role]||0;return state.selected.reduce((n,c)=>n+(dataset().preflight.rows[role][c]||0),0);}
function depict(index,n=0){return `/api/depict?case=${encodeURIComponent(state.case)}&index=${index}&n=${n}&ui_locale=${uiState.locale}${dataset()?.asset_kind==='frozen_fragment412'&&state.step===1?'&rule=1':''}`;}
function notify(text){setUiText($('#notification'),text);$('#notification').hidden=false;clearTimeout(noticeTimer);noticeTimer=setTimeout(()=>$('#notification').hidden=true,4500);}
function parseInputJson(text){try{return JSON.parse(text);}catch{throw new Error('JSON格式无法读取，请检查引号、逗号和括号。输入样例可从“加载留出示例”查看。');}}
function requestBody(){return {...(selectedModelId()!=='official_tabpfn3'?{model_id:selectedModelId()}:{}),case:state.case,targets:[...state.selected],mode:state.mode,records:state.mode==='query'?state.records:undefined,variant:state.variant,estimators:state.estimators,class_strategy:state.class_strategy,code_rows:state.code_rows,context_per_class:state.context_per_class,...(state.probability_method==='official_temperature'?{probability_method:state.probability_method}:{}),...(state.feature_recipe?{feature_recipe:state.feature_recipe}:{}),title:state.title,...(state.decision?{decision:state.decision}:{}),...(currentPlanReference()?{plan_ref:currentPlanReference()}:{})};}
function saveDraft(){saveInputDraft();}
function invalidate(){syncContextDefault();noteWorkspaceIntent();cancelInputCheck();state.draftVersion=(state.draftVersion||0)+1;state.preview=null;state.error='';state.result=null;state.job=null;state.requestKey=null;sessionStorage.removeItem('pfn-active-job');saveDraft();}
function rememberSelection(){state.history.push([...state.selected]);if(state.history.length>20)state.history.shift();}

function plan(){return state.step===4&&state.result?renderResultContext():renderAnalysisPlan();}

function steps(){return ui`<div class="steps" aria-label="分析步骤">${[tx('选类别或结构'),tx('输入 NMR'),tx('本地运行'),tx('查看结果')].map((name,i)=>`<button class="step ${state.step===i+1?'active':state.step>i+1?'done':''}" data-action="step" data-value="${i+1}" ${i+1>state.step||state.step>=3?'disabled':''}><span class="step-number">${state.step>i+1?'✓':i+1}</span>${name}</button>`).join('')}</div>`;}
function renderTargets(){
 const d=dataset();const ref=state.refs[state.refNumber];const multi=isMultilabel();const hasReferences=d.entity!=='carbon_resonance';const windowed=targetWindow();
 return ui`${fixedTaskNavigation()}${renderAtomicTaskChoices()}${typeof renderCorpusScope==='function'?renderCorpusScope(d):''}${d.formal584?'':taxonomyNotice(d)}
  ${typeof renderFragmentTaskNotice==='function'?renderFragmentTaskNotice():''}${renderTaskScope(d)}<div class="selection-tools" ${d.corpus_task?.space==='coconut_taxonomy'?'hidden':''}><span>${d.classes.length} ${multi?tx('项目标'):tx('类')} · ${tx('已选择')} <b>${state.selected.length}</b></span><div ${d.comparison||d.corpus_task?.space==='coconut_taxonomy'?'hidden':''}>${frozenFragmentTask()&&state.selected.length>0&&state.selected.length<16?ui`<button class="text-button" data-action="builder-add-to-fragments">添加自定义结构</button>`:''}<button class="quiet" data-action="select-all" ${selectedTaskKind()==='binary'?'disabled':''}>${d.taxonomy?.space==='fine'?tx('全选全部细类'):state.case==='fine_under_terpenoids'?tx('全选当前分支'):tx('全选')}</button><button class="quiet" data-action="clear">减去全部</button><button class="quiet" data-action="undo" ${!state.history.length?'disabled':''}>撤销</button></div></div>
 ${taxonomyWrap(d,ui` ${d.classes.length>36?ui`<div class="target-search"><label for="target-search">查找类别</label><input id="target-search" type="search" value="${escapeHtml(state.targetSearch)}" placeholder="类别 ID 或名称"><span>${windowed.total} 类匹配</span>${state.targetSearch&&!d.comparison&&!frozenFragmentTask()&&windowed.total&&d.corpus_task?.space!=='coconut_taxonomy'?ui`<button data-action="select-matching">只选匹配类别</button>`:''}</div>`:''}<div class="class-grid">${windowed.entries.map(({c,i})=>ui`<article class="class-cell ${state.selected.includes(c.id)?'selected':''}"><label for="class-${i}"><div class="structure-wrap"><img loading="lazy" src="${depict(i)}" alt="${escapeHtml(classLabel(c.id))}的${d.asset_kind==='frozen_fragment412'?tx('冻结片段规则图'):hasReferences?tx('已知参考结构'):tx('局部环境示意')}"></div></label><input id="class-${i}" type="checkbox" data-target="${escapeHtml(c.id)}" ${d.corpus_task?.space==='coconut_taxonomy'?'hidden':''} ${d.comparison||d.asset_kind==='frozen_fragment412'&&!c.context_ready?'disabled':''} ${state.selected.includes(c.id)?'checked':''} aria-label="选择${escapeHtml(classLabel(c.id))}"><label class="class-label" for="class-${i}"><b title="${escapeHtml(c.id)}">${escapeHtml(classLabel(c.id))}</b>${d.fragment_preparation?ui`<small>${c.fragment_nheavy} 个重原子</small>`:''}</label><div class="class-meta">${multi?ui`<span>含有 ${d.preflight.label_support.context[c.id].positive} · 不含 ${d.preflight.label_support.context[c.id].negative}</span>`:''}<button data-action="focus-class" data-value="${i}">${!multi&&hasReferences?ui`${Number(state.selectionInfo?.support?.rows?.context?.[c.id]??d.preflight.rows.context[c.id]).toLocaleString(uiLocaleTag())} 条参考`:hasReferences?tx('查看参考'):tx('环境示意')} ↗</button></div>${taxonomyRefineControl(d,c.id)}</article>`).join('')}</div>${d.classes.length>36?ui`<div class="target-pagination"><button data-action="target-page" data-value="${state.targetPage-1}" ${!state.targetPage?'disabled':''}>上一页</button><span>${state.targetPage+1} / ${windowed.pages}</span><button data-action="target-page" data-value="${state.targetPage+1}" ${state.targetPage+1>=windowed.pages?'disabled':''}>下一页</button></div>`:''}`)}

 <details class="analysis-disclosure target-reference-disclosure" ${analysisView.targetReference?'open':''}><summary><b>参考与特征</b></summary><div id="selection-readiness" class="selection-readiness" aria-live="polite">${renderSelectionStatus()}</div>${renderReferencePanel(d,ref)}</details>`;
}
function spectrum(record){
 const width=850,height=185,left=42,right=22,base=140;
 const x=v=>left+(230-v)/230*(width-left-right);
 return ui`<svg class="spectrum" viewBox="0 0 ${width} ${height}" role="img" aria-label="碳核磁峰图，横轴化学位移ppm，由230至0"><line x1="${left}" y1="${base}" x2="${width-right}" y2="${base}" stroke="#aeb8c6"/>${[0,50,100,150,200,230].map(v=>`<line x1="${x(v)}" y1="${base}" x2="${x(v)}" y2="${base+5}" stroke="#9ba6b7"/><text x="${x(v)}" y="${base+22}" text-anchor="middle" fill="#748196" font-size="11">${v}</text>`).join('')}${record.carbon_rows.filter(r=>r[1]>=0&&r[1]<230).map(r=>ui`<line x1="${x(r[1])}" x2="${x(r[1])}" y1="${base}" y2="36" stroke="#364f74" stroke-width="1.5"><title>共振 ${r[0]} · ${Number(r[1]).toFixed(3)} ppm</title></line>`).join('')}<text x="${width-20}" y="178" text-anchor="end" fill="#65748b" font-size="11">δC / ppm</text></svg>`;
}
function renderInput(){
 const matrix=typeof matrixControls==='function'?matrixControls():'';
 const feedback=`<div id="analysis-input-feedback">${renderInputFeedback()}</div>`;
 if(state.mode==='evaluation')return feedback+(matrix?`<div class="input-tools">${matrix}</div>`:'')+renderEvaluationInput();
 return feedback+(isAtomic()?renderAtomicInput(matrix):renderMolecularInput(matrix));
}

function renderResults(){
 const result=state.result;if(!result)return tx('<p>正在读取结果…</p>');
 if(result.query_row_mapping?.length&&isAtomic())return renderAtomicResults();
 if(result.target_kind==='multilabel')return renderStructuralResults(result);
 const row=currentResultRow(result);
 const ranked=rankResultClasses(result,row);
 const downloads=ui`<a class="inline-link" href="/api/jobs/${state.job.id}/csv" download>下载完整结果 ↓</a> <button class="quiet" data-action="export-json">JSON ↓</button> ${renderReportExportButton()}`;
 return ui`${renderResultToolbar(result,downloads)}${resultInterpretation(result,row)}
 <section class="result-classes" data-count="${Math.min(ranked.length,3)}">${ranked.slice(0,3).map((r,i)=>ui`<article class="result-class"><div class="rank">类别候选 ${i+1}</div><h3>${escapeHtml(classLabel(r.id))}</h3><img src="${depict(dataset().classes.findIndex(c=>c.id===r.id))}" alt="${escapeHtml(classLabel(r.id))} · ${candidateReferenceNote(r.id)}"><div class="probability"><span>${probabilityLabel(result)}</span><strong title="${r.prob}">${formatProbability(r.prob)}</strong></div><meter min="0" max="1" value="${r.prob}" aria-label="${escapeHtml(classLabel(r.id))}模型得分"></meter><small>${candidateReferenceNote(r.id)}</small>${candidateReferenceButton(r.id)}</article>`).join('')}</section>
 ${resultBatchOverview(result)}${resultMethodDetails(result)}
 ${renderCandidateBrowser(result,row)}`;
}
function renderWorkbench(){if(!dataset())return renderGettingStarted();return `<div class="workbench ${state.step<=2?'task-editing':state.step===4?'result-workbench':''}"><main class="main-work"><div class="page-heading"><div><h1>${state.step===1?tx('选择任务'):state.step===2?tx('输入 NMR'):state.step===3?tx('本地分析运行'):tx('化学分析结果')}</h1>${state.step===3?`<p>${tx('查看本机运行阶段与状态。')}</p>`:''}</div></div>${isStructureBuilder()?renderBuilderTargets():state.step===4?'':steps()}<div id="stage-content">${state.step===1?renderTargets():state.step===2?renderInput():state.step===3?renderRun():renderResults()}</div></main>${plan()}</div>`;}
function renderBuiltinDatasets(){return ui`<main class="plain-page"><div class="page-heading"><div><h1>参考数据库</h1><p>从实际已下载的快照读取。结构、NMR、任务标签与特征矩阵分别追溯。</p></div><span class="page-tag">4 个本地参考块</span></div><div class="default-status"><strong>当前为真实来源的小样本快照</strong><br>共432行具备逐行结构组证据。F001片段包缺少逐行组ID，尚未登记为可复用参考库。完整私有数据导入仍待接入。</div>${state.boot.datasets.map(d=>ui`<section class="dataset-entry"><img src="/api/depict?case=${d.id}&index=0&ui_locale=${uiState.locale}" alt="${escapeHtml(uiDatasetTitle(d))}参考"><div><h2>${escapeHtml(uiDatasetTitle(d))}</h2><p>${d.classes.length} 个取样类别 · ${d.entity==='molecule'?tx('分子级'):tx('逐碳共振')} · ${d.raw_query?tx('支持原始 NMR Query'):tx('预计算矩阵路径')}</p><div class="data-counts">${['context','calibration','evaluation'].map((r,i)=>ui`<span><b>${Object.values(d.preflight.rows[r]).reduce((a,b)=>a+b,0)}</b>${['Context',tx('校准'),tx('评估')][i]}行</span>`).join('')}</div><span class="source-domain">Mnova 预测谱 / 2026-10-31</span></div><button data-action="use-dataset" data-value="${d.id}">用此数据建任务 →</button></section>`) .join('')}</main>`;}
function renderMethods(){return ui`<main class="plain-page"><div class="page-heading"><div><h1>模型与特征</h1><p>按实际接入状态展示。不存在隐藏的模型替换、调阈值或论文增强。</p></div></div>${renderModelAssets()}${renderRuntimeControls()}${renderMatrixMethods()}${renderCalibrationMethods()}${renderDecisionMethods()}<section class="method-section"><div><h2>特征方案</h2><p>固定任务复用归档特征。运行时只按已选Context筛除恒定列，不更新基础模型权重。</p></div><div class="method-list">${Object.entries(variants).map(([key,name])=>ui`<div class="method-item"><div><b>${name}</b><small>${key}</small></div><span class="tag">固定协议</span></div>`).join('')}<div class="method-item"><div><b>Context分位数分箱（实验）</b><small>仅用所选 Context 确定边界。支持最多 160 类的分子分类，或一次最多 16 个独立结构目标。</small></div><span class="tag neutral">实验扩展</span></div><div class="method-item"><div><b>自定义Python特征插件</b><small>插件隔离执行与任意用户转换器尚未接入。</small></div><span class="tag neutral">待接入</span></div></div></section><section class="method-section"><div><h2>校准与推理增强</h2><p>按作用阶段注册。只在独立校准或分组OOF上拟合。</p></div><div class="method-list">${[[tx('单标签阈值优化'),tx('多类别决策后处理')],['Attention-guided Retrieval',tx('Context选择')],['DiagScale',tx('参数适配')],['Greedy Aggregation',tx('预测集成')]].map(([a,b])=>ui`<div class="method-item"><div><b>${a}</b><small>${b} · 尚无本地兼容性验证，当前运行不启用</small></div><span class="tag neutral">待接入</span></div>`).join('')}</div></section></main>`;}
function renderRuns(){return renderRunHistory();}
function render(){
 if(!state.boot)return;
 if(inputCheck&&(state.view!=='workbench'||state.step!==2||state.draftVersion!==inputCheck.draftVersion))cancelInputCheck();
 const focus=document.activeElement?.id;
 const workspaceKey=state.view+':'+state.case+':'+state.step+':'+(state.analysisEpoch||0);
 const panes=state.view==='library'?['.library-workbench .main-work','.library-workbench .plan-scroll']:state.view==='workbench'&&workspaceKey===renderedWorkspaceKey?['.main-work','.plan-scroll']:[];
 const scroll=panes.map(selector=>$(selector)?.scrollTop);
 setUiText($('#breadcrumb'),labels[state.view]);
 document.querySelectorAll('.nav-item').forEach(b=>b.classList.toggle('active',b.dataset.view===state.view));
 setUiText($('#run-count'),state.jobCount??state.jobs.length);
 if(state.view==='workbench'&&dataset())syncAnalysisView();
 $('#app-content').innerHTML=state.view==='workbench'?renderWorkbench():state.view==='hierarchy'?renderHierarchy():state.view==='plans'?renderSavedPlans():state.view==='drafts'?renderInputDrafts():state.view==='datasets'?renderDatasets():state.view==='library'?renderLibrary():state.view==='methods'?renderMethods():state.view==='references'?renderReferences():renderRuns();
 panes.forEach((selector,i)=>{if(scroll[i])$(selector).scrollTop=scroll[i];});
 renderedWorkspaceKey=workspaceKey;
 if(focus&&document.getElementById(focus))document.getElementById(focus).focus({preventScroll:true});
 scheduleSelection();updateWorkspaceTransition();updateDraftChrome();restoreCandidateReturn();
}
async function loadRefs(){
 if(!dataset())return;
 const key=state.case,index=state.focusClass;
 let refs=[];state.referenceError='';
 if(dataset().comparison&&dataset().classes[index]?.id===scopeRemainder){state.refs=[];if(state.view==='workbench'&&state.step===1)render();return;}
 try{refs=isAtomic()?[]:await api(`/api/references?case=${key}&target=${encodeURIComponent(dataset().classes[index].id)}`);}
 catch(e){if(state.case===key&&state.focusClass===index)state.referenceError=e.message;}
 if(state.case===key&&state.focusClass===index){state.refs=refs;if(state.view==='workbench'&&state.step===1)render();}
}
async function setDataset(value,options={}){
 noteWorkspaceIntent();
 const intent=workspaceIntent,nextDataset=state.boot.datasets.find(d=>d.id===value);if(!nextDataset)return false;
 if(options.targets&&(!Array.isArray(options.targets)||new Set(options.targets).size!==options.targets.length||options.targets.some(id=>!nextDataset.classes.some(c=>c.id===id))))throw Error(tx('分类目标不属于所选词表。'));
 if(state.job||state.records.length&&state.case!==value){await flushInputDrafts();if(intent!==workspaceIntent)return false;newInputDraft();}
 selectionKey='';
 state.selectionInfo=null;state.activePlan=null;state.unresolvedPlanRef=null;state.planRestoreError='';persistPlanReference();
 if(options.librarySettings||state.case!==value){const settings=options.librarySettings;state.model_id=settings?.model_id||defaultModelId(nextDataset);state.variant=settings?.variant||'full';state.estimators=settings?.estimators||1;state.feature_recipe=settings?.feature_recipe||null;}
 resetNmrInputState();
 const nextAtomic=isAtomic(nextDataset),keepInput=isAtomic()===nextAtomic;const previousRecords=keepInput?(nextAtomic?state.records.map(r=>({...r,target_resonance_ids:[]})):state.records):[],previousSource=keepInput?state.querySource:'';
 state.atomicUndo=null;state.probability_method=options.librarySettings?.probability_method||'raw';state.decision=structuredClone(options.librarySettings?.decision??null);state.case=value;state.selected=options.targets?[...options.targets]:defaultTargets();state.task_kind=options.taskKind||inferredTaskKind();state.class_strategy=dataset().target_kind!=='multilabel'&&state.selected.length>160?'manyclass':'native';resetContextDefault();if(options.contextPerClass!==undefined){state.context_per_class=options.contextPerClass;state.contextDefaultMode='manual';}state.targetSearch='';state.targetPage=0;state.focusClass=options.targets?.length?dataset().classes.findIndex(c=>c.id===options.targets[0]):dataset().formal584?1:0;state.refNumber=0;state.refs=[];state.refNmr=false;state.history=[];state.records=previousRecords;state.querySource=previousSource;state.sample=0;state.mode=options.mode||'query';state.title=options.title||ui`${uiDatasetTitle(dataset())}分析`;state.taxonomyViewKey=null;if(dataset().taxonomy)rememberTaxonomyBranch(options.taxonomyParent||'');state.step=options.step===2?2:1;state.view='workbench';invalidate();render();if(state.step===1)await loadRefs();return true;
}
function cancelInputCheck(){
 const request=inputCheck;
 inputCheck=null;
 request?.controller.abort();
}
function inputCheckSignature({title,...configuration}){return JSON.stringify(configuration);}
async function checkInput(){
 if(state.view!=='workbench'||state.step!==2||state.submitBusy)return false;
 const payload=requestBody(),signature=inputCheckSignature(payload);
 cancelInputCheck();
 const request={controller:new AbortController(),draftVersion:state.draftVersion};
 const current=()=>inputCheck===request&&state.view==='workbench'&&state.step===2&&state.draftVersion===request.draftVersion&&signature===inputCheckSignature(requestBody());
 inputCheck=request;
 state.error='';state.preview=null;
 updateInputCheckPresentation();
 try{
  const report=await api('/api/preview',payload,{signal:request.controller.signal});
  if(!current())return false;
  state.preview=report;return true;
 }catch(error){
  if(current()&&error.name!=='AbortError')state.error=error.message;
  return false;
 }finally{
  if(inputCheck===request){
   inputCheck=null;
   if(state.view==='workbench'&&state.step===2)updateInputCheckPresentation();
  }
 }
}
async function requestIdentity(payload){const bytes=new TextEncoder().encode(JSON.stringify(payload)),digest=await crypto.subtle.digest('SHA-256',bytes),signature=[...new Uint8Array(digest)].map(v=>v.toString(16).padStart(2,'0')).join('');const saved=sessionStorage.getItem('pfn-submit-signature');let key=sessionStorage.getItem('pfn-submit-key');if(saved!==signature||!key)key=crypto.randomUUID();sessionStorage.setItem('pfn-submit-signature',signature);sessionStorage.setItem('pfn-submit-key',key);return key;}
async function refreshRuns(){const request=state.runsRequest=(state.runsRequest||0)+1;const data=await api('/api/run-history?limit=50');if(request!==state.runsRequest)return;state.jobs=data.items;state.jobCount=data.total_all;setUiText($('#run-count'),data.total_all);if(state.view==='runs')return loadRunHistory();}
async function handleAction(action,value){
 if(window.handleHierarchyAction&&await window.handleHierarchyAction(action,value))return;
 if(action==='fragment-use-validation-reference'){
  const source=fragmentValidationDataset();if(source&&state.selected.length<=16)return setDataset(source.id,{targets:[...state.selected],step:state.step>=2?2:1});
  return;
 }
 if(['builder-draw','builder-library','builder-import','builder-add-to-fragments','builder-edit-targets'].includes(action)){
  if(state.submitBusy)return;
  const source=dataset(),structural=source?.target_kind==='multilabel';
  const frozenIds=structural&&source.fragment_preparation?[...state.selected]:[];
  const revisions=structural&&!source.fragment_preparation?state.selected.map(id=>source.classes.find(c=>c.id===id).revision):null;
  noteWorkspaceIntent();const intent=workspaceIntent;state.view='library';
  const current=()=>state.view==='library'&&workspaceIntent===intent;
  render();await refreshLibraryData();if(!current())return;
  lib.mode='structure';lib.onlySelected=false;lib.search='';lib.page=0;lib.kind='all';
  lib.context_per_class=structural?state.context_per_class:undefined;
  lib.run_settings=structural?structuredClone({feature_recipe:state.feature_recipe,probability_method:state.probability_method,decision:state.decision}):null;
  const systemCorpus=state.boot?.system_corpus_reference?.snapshot_id;
  if(structural){lib.snapshot=(source.corpus_task?.family==='fragment'&&systemCorpus)||source.snapshot;lib.title=uiDatasetTitle(source);lib.variant=state.variant;lib.estimators=state.estimators;lib.model_id=state.model_id;}
  else lib.snapshot=systemCorpus||systemStructureDefaults().snapshot_id||lib.snapshot;
  applySystemStructureSupport();await loadStructuralLibrary();if(!current())return;
  if(frozenIds.length){
   const selected=frozenIds.map(id=>lib.targets.find(t=>originalFragment(t)&&t.id===id)?.revision);
   if(selected.some(r=>!r)){render();notify(tx('系统参考中无法读取已选片段，请重新打开原任务。'));return;}
   rememberLibrary();lib.selected=selected;
  }else if(revisions){rememberLibrary();lib.selected=revisions;}
  if(action==='builder-import')lib.manage=true;
  saveLibraryDraft();render();
  if(action==='builder-draw'||action==='builder-add-to-fragments')await showTargetDialog();
  if(action==='builder-import')await libraryActions['target-file']();
  return;
 }
 if(action==='check-and-run'){
  if(state.quickRunBusy||state.submitBusy||inputCheck)return;
  state.quickRunBusy=true;const signature=inputCheckSignature(requestBody());
  try{if(await checkInput()&&state.view==='workbench'&&state.step===2&&signature===inputCheckSignature(requestBody())&&state.preview?.ready&&analysisSettingsReady())await handleAction('start-run');}
  finally{state.quickRunBusy=false;updateInputCheckPresentation();}return;
 }

 if(!['open-run','reload-result','export-json'].includes(action))noteWorkspaceIntent();
 if(window.handleMatrixAction&&await window.handleMatrixAction(action,value))return;
 if(window.handleReportAction&&await window.handleReportAction(action,value))return;
 if(window.handleTaskPreparationAction&&await window.handleTaskPreparationAction(action,value))return;
 if(window.handlePreparationAction&&await window.handlePreparationAction(action,value))return;
 if(window.handleFragmentAction&&window.handleFragmentAction(action,value))return;
 if(action==='reload-result'&&state.job)return openJob(state.job.id);
 if(action==='target-page'){state.targetPage=Number(value);render();document.querySelector('.target-search')?.scrollIntoView({block:'start'});return;}
 if(state.submitBusy){notify(tx('正在登记本次运行，暂时保留当前配置。'));return;}
 if(window.handleManualFeaturesAction&&await window.handleManualFeaturesAction(action,value))return;
 if(window.handleBatchAction&&await window.handleBatchAction(action,value))return;
 if(window.handleTaskScopeAction&&await window.handleTaskScopeAction(action,value))return;
 if(taskKindPending&&['to-input','check-input','check-and-run','start-run'].includes(action))return;
 if(window.handleHistoryAction&&await window.handleHistoryAction(action,value))return;
 if(window.handleAssetAction&&await window.handleAssetAction(action,value))return;
 if(window.handleRuntimeAction&&await window.handleRuntimeAction(action,value))return;
 if(window.handleAnalysisAction&&await window.handleAnalysisAction(action,value))return;
 if(window.handleTaxonomyAction&&await window.handleTaxonomyAction(action,value))return;
 if(window.handleCandidateAction&&window.handleCandidateAction(action,value))return;
 if(window.handleDraftAction&&await window.handleDraftAction(action,value))return;
 if(window.handlePlanAction&&await window.handlePlanAction(action,value))return;
 if(window.handleTargetSetAction&&await window.handleTargetSetAction(action,value))return;
 if(window.handleComparisonAction&&await window.handleComparisonAction(action,value))return;
 if(window.handleReferenceAction&&await window.handleReferenceAction(action,value))return;
 if(window.handleAtomicAction&&await window.handleAtomicAction(action,value))return;
 if(window.handleNmrAction&&await window.handleNmrAction(action,value))return;
 if(action==='input-mode'){state.mode=value;invalidate();render();return;}
 if(window.handleLibraryAction&&await window.handleLibraryAction(action,value))return;
 if(action==='dataset'||action==='use-dataset')return setDataset(value);
 if(action==='select-matching'){
  if(dataset().comparison||frozenFragmentTask())return;
  rememberSelection();const matches=new Set(targetMatches().map(({c})=>c.id));
  const next=dataset().classes.filter(c=>matches.has(c.id)).map(c=>c.id);if(!selectionFitsTaskKind(next))return;state.selected=next;invalidate();render();return;
 }
 if(action==='select-all'||action==='clear'||action==='undo'||action==='remove-target'){
  if(dataset().comparison){openScopeDialog();return;}
  const next=action==='undo'?state.history.at(-1)||state.selected:action==='select-all'?dataset().classes.map(c=>c.id):action==='clear'?[]:state.selected.filter(c=>c!==value);if(!selectionFitsTaskKind(next))return;if(action==='undo')state.history.pop();else rememberSelection();state.selected=next;invalidate();render();return;
 }
 if(action==='focus-class'){state.focusClass=Number(value);state.refNumber=0;state.refNmr=false;state.refs=[];analysisView.targetReference=true;render();const panel=document.querySelector('.target-reference-disclosure');panel?.scrollIntoView({block:'nearest'});return loadRefs();}
 if(action==='reference'){state.refNumber=Number(value);render();return;}
 if(action==='reference-nmr'){state.refNmr=!state.refNmr;render();return;}
 if(action==='to-input'){if(!analysisSettingsReady())throw new Error(analysisSettingsIssues().join('；'));if(!decisionMethodReady())throw new Error('请检查结构判定设置与校准预算');if(!probabilityMethodReady())throw new Error(calibrationAvailability().reasons.join('；'));const info=await ensureSelection();if(!info?.ready)throw new Error(info?.reason||'参考与特征检查尚未完成');}
 if(action==='to-input'||action==='step'){state.step=action==='to-input'?2:Number(value);state.error='';saveDraft();render();return;}
 if(action==='upload'){$('#file-input').click();return;}
 if(action==='edit-json'){setUiText($('#json-help'),isAtomic()?tx('谱学字段为sample_id、carbon_rows、proton_rows；可选target_resonance_ids保存已选峰。也可先导入峰表，再在界面勾选。'):tx('每个样本包含sample_id、carbon_rows、proton_rows。碳行[共振ID, δC, 类型]，氢行[δH, parent碳ID]。'));$('#json-editor').value=JSON.stringify(state.records.length?state.records:[{sample_id:'query-1',carbon_rows:[],proton_rows:[],...(isAtomic()?{target_resonance_ids:[]}:{} )}],null,2);setUiText($('#json-error'),'');$('#json-dialog').showModal();return;}
 if(action==='load-example'){const signature=JSON.stringify(requestBody()),button=document.querySelector('[data-action="load-example"]');if(button){button.disabled=true;setUiText(button,tx('正在读取…'));}try{const data=await api(`/api/example?case=${state.case}&targets=${encodeURIComponent(JSON.stringify(state.selected))}`);if(signature!==JSON.stringify(requestBody()))throw new Error('输入或方案已变化，请重新加载当前任务的示例。');state.atomicUndo=null;resetNmrInputState();state.records=data.records||[];state.querySource=data.source_domain||tx('留出示例');state.sample=0;invalidate();render();if(await checkInput())notify(tx('已加载并检查真实来源示例；原始字段不含结构和标签。'));}finally{if(button?.isConnected){button.disabled=false;setUiText(button,tx('加载真实来源示例'));}}return;}
 if(action==='clear-input'){state.records=[];state.sample=0;state.querySource='';invalidate();render();return;}
 if(action==='input-sample'||action==='result-sample'){state.sample=Number(value);if(action==='input-sample')saveDraft();render();return;}
 if(action==='check-input'){if(!inputCheck)return checkInput();return;}
 if(action==='cancel-input-check'){cancelInputCheck();updateInputCheckPresentation();return;}
 if(action==='start-run'){
  if(state.submitBusy||inputCheck||!state.preview?.ready)return;
  if(!await confirmReferenceShortage())return;
  if(state.submitBusy||inputCheck||!state.preview?.ready)return;state.submitBusy=true;state.error='';const payload=JSON.parse(JSON.stringify(requestBody()));render();
  try{const key=await requestIdentity(payload),previous=await api('/api/jobs/lookup',{request_key:key});let job=previous.job;
   if(!job)job=await api('/api/jobs',{...payload,request_key:key});
   await markInputDraftSubmitted(job,payload);sessionStorage.removeItem('pfn-submit-key');sessionStorage.removeItem('pfn-submit-signature');sessionStorage.setItem('pfn-active-job',job.id);await openJob(job.id,{destinationView:state.view});await refreshRuns();
  }finally{state.submitBusy=false;render();}return;
 }
 if(action==='cancel-run')return cancelCurrentRun();
 if(action==='new-analysis'||action==='fresh-analysis'){beginInputFromJob(action==='fresh-analysis');return;}
 if(action==='refresh-runs')return loadRunHistory();
 if(action==='open-run')return openJob(value);
 if(action==='export-json'){const blob=new Blob([JSON.stringify(state.result,null,2)],{type:'application/json'}),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download='PFN-NMR-result.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
}
document.addEventListener('click',async event=>{
 const view=event.target.closest('[data-view]');if(view){sessionStorage.removeItem('pfn-reference-view-v1');clearTimeout(noticeTimer);$('#notification').hidden=true;state.view=view.dataset.view;render();if(state.view==='runs')await loadRunHistory();if(state.view==='methods')await refreshRuntime();if(state.view==='plans')await loadSavedPlans();if(state.view==='drafts'){await flushInputDrafts();await refreshInputDrafts();render();}if(['library','datasets'].includes(state.view))await refreshLibraryData();return;}
 const target=event.target.closest('[data-action]');if(!target||target.disabled)return;
 try{await handleAction(target.dataset.action,target.dataset.value);}catch(e){state.error=e.message;if(state.step===2&&state.view==='workbench')render();else notify(e.message);}
});
document.addEventListener('change',event=>{
 const el=event.target;
 if(state.submitBusy){render();return;}
 if(el.dataset.target){const single=isMultilabel()&&selectedTaskKind()==='binary',next=single&&el.checked?[el.dataset.target]:dataset().classes.filter(c=>c.id===el.dataset.target?el.checked:state.selected.includes(c.id)).map(c=>c.id);if(!selectionFitsTaskKind(next)){el.checked=!el.checked;return;}rememberSelection();state.selected=next;invalidate();render();}
 if(el.id==='custom-case'&&el.value){setDataset(el.value).catch(e=>notify(e.message));}
 if(el.id==='context-limit'){updateSelectionStatus();return;}
 if(['class-strategy','code-rows'].includes(el.id)){if(el.id==='class-strategy')state.class_strategy=el.value;if(el.id==='code-rows')state.code_rows=Number(el.value);invalidate();render();}
 if(el.id==='feature-variant'||el.id==='estimators'){if(el.id==='feature-variant')state.variant=el.value;else state.estimators=Number(el.value);invalidate();render();}
 if(el.id==='task-title'){state.title=el.value.trim()||tx('自定义预测任务');saveDraft();}
});
document.addEventListener('input',event=>{if(event.target.id==='target-search'){const cursor=event.target.selectionStart;state.targetSearch=event.target.value;state.targetPage=0;render();const field=document.getElementById('target-search');field.focus({preventScroll:true});if(cursor!==null)field.setSelectionRange(cursor,cursor);}if(event.target.id==='task-title'&&state.step<3&&!state.submitBusy){state.title=event.target.value;saveDraft();}});
async function applyRecords(value,source,options={}){
 if(!Array.isArray(value))throw new Error('JSON最外层应为样本数组。');
 if(value.length>128)throw new Error('当前批次最多128个样本，请拆分。');
 // Validate on server before rendering any user-supplied peak fields.
 const before=JSON.stringify(requestBody());
 const atomic=isAtomic();
 const report=await api(atomic?'/api/atomic-input':'/api/nmr-input',{records:value,...(atomic?{case:state.case}:{})});
 if(before!==JSON.stringify(requestBody())||(options.isCurrent&&!options.isCurrent()))throw new Error('输入或方案已变化，请重新导入当前任务的输入。');
 resetNmrInputState();state.records=report.records;state.querySource=source;state.sample=0;state.mode='query';state.atomicUndo=null;invalidate();
 options.onApplied?.();render();
}
async function checkImportedInput(){if(isAtomic()&&!atomicTotal())return false;return checkInput();}
$('#apply-json').addEventListener('click',async()=>{try{await applyRecords(parseInputJson($('#json-editor').value),tx('粘贴输入'));$('#json-dialog').close();await checkImportedInput();}catch(e){setUiText($('#json-error'),e.message);}});
async function readFile(file){if(!file)return;if(/\.(xlsx|csv|tsv|txt|xls)$/i.test(file.name))return openNmrBatch(file);if(file.size>8*1024*1024)throw new Error('文件超过8 MB，请拆分输入。');await applyRecords(parseInputJson(await file.text()),file.name);await checkImportedInput();}
$('#file-input').addEventListener('change',async event=>{try{await readFile(event.target.files[0]);}catch(e){state.error=e.message;render();}finally{event.target.value='';}});
document.addEventListener('dragover',event=>{const zone=event.target.closest('#dropzone');if(zone){event.preventDefault();zone.classList.add('drag-over');}});
document.addEventListener('dragleave',event=>event.target.closest('#dropzone')?.classList.remove('drag-over'));
document.addEventListener('drop',async event=>{const zone=event.target.closest('#dropzone');if(zone){event.preventDefault();zone.classList.remove('drag-over');try{if(event.dataTransfer.files.length!==1)throw new Error('请每次导入一个文件；同一谱表可以包含多个样品。');await readFile(event.dataTransfer.files[0]);}catch(e){state.error=e.message;render();}}});
async function poll(){if(polling||!state.boot)return;polling=true;try{
 const id=state.job?.id,intent=workspaceIntent,current=()=>state.job?.id===id&&workspaceIntent===intent&&!workspaceTransition.pending;
 if(id&&!workspaceTransition.pending&&!['succeeded','failed','cancelled','interrupted'].includes(state.job.status)){
  const job=await api(`/api/jobs/${id}`);
  if(!current())return;
  if(job.status==='succeeded'){
   try{
    const result=await api(`/api/jobs/${id}/result`);if(!current())return;
    validateJobBundle(job,state.records,result);state.job=job;state.result=result;state.resultReadError=null;state.step=4;state.sample=0;
    notify(tx('本地分析已完成，结果已保存。'));await refreshRuns();
   }catch(error){if(!current())return;state.job=job;state.result=null;state.step=3;state.resultReadError={job_id:id,message:error.message};}
  }else state.job=job;
  if(current()&&state.view==='workbench'&&state.step>=3){
   if(state.step===4||!updateRunProgress(job))render();
  }
 }
 if(state.view==='runs')await loadRunHistory({poll:true});
 if(state.view==='methods')await refreshRuntime();
 if(state.boot.assets?.models?.checking||state.view==='methods'||state.view==='workbench'&&state.step===2)await refreshAssets();
}catch(e){if(state.view==='workbench'&&state.step===3)notify(tx('本地连接暂时中断；重新连接后将读取同一运行。'));}finally{polling=false;}}
let initialBootstrapRequest=null;
function initialBootstrap(){return state.boot?Promise.resolve(state.boot):(initialBootstrapRequest||=(api('/api/bootstrap').catch(error=>{initialBootstrapRequest=null;throw error;})));}
async function boot(){
 try{state.boot=await initialBootstrap();await initInputDrafts();
   // Open the formal five-family workflow first.  `big_subset` is a test
   // fixture and must never be the user's first screen when the installed
   // 584 task is available.
   const startupCase=state.boot.default_target?.case&&state.boot.datasets.some(d=>d.id===state.boot.default_target.case)
    ?state.boot.default_target.case
    :state.boot.fixed_tasks?.find(f=>f.id==='skeleton')?.default_case
    ||state.boot.fixed_tasks?.find(f=>f.default_case)?.default_case
    ||state.boot.datasets[0]?.id||'';
   state.case=startupCase;state.selected=defaultTargets();state.task_kind=inferredTaskKind();state.model_id=defaultModelId(dataset());state.mode=dataset()?.raw_query===false?'evaluation':'query';state.class_strategy=dataset()?.formal584?'manyclass':'native';resetContextDefault();state.focusClass=dataset()?.formal584?1:0;
  try{const saved=JSON.parse(sessionStorage.getItem('pfn-draft-v08')||'null');if(saved&&(!saved.workspace_id||saved.workspace_id===inputDrafts.scope)&&state.boot.datasets.some(d=>d.id===saved.case)){for(const key of ['case','task_kind','selected','records','sample','variant','estimators','title','mode','querySource','class_strategy','code_rows','context_per_class','contextDefaultMode','contextDefaultKey','probability_method','decision','feature_recipe','model_id'])if(Object.hasOwn(saved,key))state[key]=saved[key];if(!Array.isArray(state.selected)||!Array.isArray(state.records))throw new Error('Invalid draft');if(!Number.isInteger(state.sample)||state.sample<0||state.sample>=state.records.length)state.sample=0;state.selected=state.selected.filter(id=>dataset().classes.some(c=>c.id===id));state.step=[1,2].includes(saved.step)?saved.step:1;state.contextDefaultMode=saved.contextDefaultMode==='recommended'?'recommended':'manual';state.task_kind=saved.task_kind||inferredTaskKind();syncContextDefault();await restoreInputDraftPointer(saved);}}catch{state.case=startupCase;state.selected=defaultTargets();state.task_kind=inferredTaskKind();state.records=[];state.model_id=defaultModelId(dataset());state.variant='full';state.estimators=1;state.class_strategy=dataset()?.formal584?'manyclass':'native';resetContextDefault();}
  const startupIntent=workspaceIntent;
  await restorePlanReference();if(state.records.length&&!inputDrafts.current&&inputDrafts.db)saveDraft();await refreshRuns();render();
  if(startupIntent===workspaceIntent)await restoreWorkspaceSession(startupIntent);
  document.querySelectorAll('.nav-item[disabled]').forEach(button=>{button.disabled=false;});
  setInterval(poll,1500);
 }catch(e){$('#app-content').innerHTML=ui`<main class="plain-page"><h1>本地工作台未就绪</h1><div class="error-box">${escapeHtml(uiMessage(e.message))}。请检查服务和参考数据登记。</div></main>`;}
}
document.addEventListener('DOMContentLoaded',boot,{once:true});
