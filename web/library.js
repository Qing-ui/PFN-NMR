/* UI_LOCALE_V1 */
'use strict';
Object.defineProperty(labels,"library",{get:()=>tx("结构库"),configurable:true,enumerable:true});
const lib={kind:'all',targetSet:null,page:0,onlySelected:false,snapshots:[],targets:[],selected:[],snapshot:'',search:'',showHidden:false,mode:'structure',labelField:'',title:tx('自定义化学任务'),model_id:null,variant:'full',estimators:1,history:[],error:'',report:null,importPreview:null,targetMode:'draw',editor:null,loaded:false};
const targetById=id=>lib.targets.find(t=>t.revision===id);
const activeSnapshot=()=>lib.snapshots.find(s=>s.snapshot_id===lib.snapshot);
function syncLibraryLabel(){
 const fields=activeSnapshot()?.report.label_fields||[];
 if(!fields.includes(lib.labelField))lib.labelField=fields[0]||'';
}
const targetName=t=>t?uiBuiltinAlias(t):tx('目标');
function visibleLibraryTargets(){
 if(lib.onlySelected)return selectedTargetRows();
 const query=lib.search.trim().toLowerCase();
 const matches=lib.targets.filter(t=>(lib.showHidden||t.visible||lib.selected.includes(t.revision))&&
  ((lib.kind||'all')==='all'||lib.kind==='frozen'&&originalFragment(t)||lib.kind==='scaffold'&&t.matching==='exact_scaffold'||lib.kind==='fragment'&&!originalFragment(t)&&t.matching!=='exact_scaffold')&&
  [targetName(t),t.alias,t.id,t.canonical_smarts,t.scaffold?.canonical_smiles].some(v=>String(v||'').toLowerCase().includes(query)));
 if(activeSnapshot()?.corpus)matches.sort((a,b)=>librarySupportOrder(a)-librarySupportOrder(b));
 return matches;
}

async function refreshLibraryData(){
 lib.refreshing=(lib.refreshing||0)+1;
 try{
  if(state.view==='library')render();
  const [snapshots,targets,bootstrap]=await Promise.all([api('/api/snapshots'),api('/api/targets?include_hidden=1'),initialBootstrap()]);
  lib.scope=bootstrap.workspace_id;
  const previousTargets=lib.targets;lib.snapshots=bootstrap.system_corpus_reference?[bootstrap.system_corpus_reference,...snapshots]:snapshots;lib.targets=targets;for(const previous of previousTargets)if(lib.selected.includes(previous.revision)&&!targetById(previous.revision))lib.targets.push({...previous,visible:false});
  if(!lib.restored){
   let saved;try{saved=JSON.parse(sessionStorage.getItem('pfn-library-draft-v09')||'null');}catch{}
   if(saved&&(!saved.workspace_id||saved.workspace_id===lib.scope)){
    restoreAnnotationDraft(saved);lib.snapshot=String(saved.snapshot||'');lib.selected=Array.isArray(saved.selected)?saved.selected.filter(r=>typeof r==='string'):[];lib.mode=saved.mode==='annotation'?'annotation':'structure';lib.kind=['all','fragment','scaffold','frozen'].includes(saved.kind)?saved.kind:'all';lib.importMatching=saved.importMatching==='exact_scaffold'?'exact_scaffold':'file';lib.labelField=String(saved.labelField||'');lib.title=String(saved.title||tx('自定义化学任务')).slice(0,100);
    if(bootstrap.assets?.models?.models?.some(m=>m.model_id===saved.model_id))lib.model_id=saved.model_id;
    if(Object.hasOwn(variants,saved.variant))lib.variant=saved.variant;if([1,2,4,8,10].includes(saved.estimators))lib.estimators=saved.estimators;
    if(Number.isInteger(saved.context_per_class)&&saved.context_per_class>=0&&saved.context_per_class<=1000000)lib.context_per_class=saved.context_per_class;
    lib.run_settings=saved.run_settings||null;
    await restoreTargetSetDraft(saved);
   }
   lib.restored=true;
  }
  if(!lib.snapshots.some(s=>s.snapshot_id===lib.snapshot))lib.snapshot=(lib.mode==='structure'?bootstrap.system_corpus_reference?.snapshot_id:null)||snapshots.find(s=>s.snapshot_id===bootstrap.system_structure_defaults?.snapshot_id)?.snapshot_id||'';
  if(lib.mode==='annotation'&&activeSnapshot()?.corpus)lib.snapshot=snapshots[0]?.snapshot_id||'';
  applySystemStructureSupport();lib.loaded=true;saveLibraryDraft();
  syncLibraryLabel();
  await loadStructuralLibrary(true);saveLibraryDraft();
 }finally{
  lib.refreshing--;
  if(state.view==='library'||state.view==='datasets')render();
 }
}
function selectedTargetRows(){return lib.selected.map(targetById).filter(Boolean);}
function libraryBasket(){
 const preview=lib.selected.filter((revision,i)=>i<16||!targetById(revision));
 return ui`<section class="plan-section library-basket"><div class="library-basket-heading"><h3>本次选择</h3><strong aria-live="polite">${lib.selected.length}</strong></div>
 ${preview.length?`<ul class="target-list">${preview.map(renderSelectedLibraryTarget).join('')}</ul>`:tx('<p>从中间勾选结构。选中的目标会显示在这里。</p>')}
 ${preview.length<lib.selected.length?ui`<button class="text-button" data-action="library-open-basket">查看全部 ${lib.selected.length} 个已选目标 →</button>`:''}</section>`;
}
function renderLibraryToolbar(){
 return ui`<div class="library-toolbar">${lib.onlySelected?ui`<div class="library-selected-heading"><b>所有已选目标</b><span>按加入顺序查看，可逐项移除。</span></div>`:ui`<input id="library-search" type="search" placeholder="搜索别名、稳定ID或SMARTS" value="${escapeHtml(lib.search)}" aria-label="搜索化学目标">`}
 <button class="quiet" data-action="library-selected-only" aria-pressed="${lib.onlySelected}">${lib.onlySelected?tx('返回浏览'):tx('只看已选目标')}</button>
 <button class="quiet" data-action="library-manage" aria-expanded="${!!lib.manage}" aria-controls="library-management">导入与管理</button></div>
 <div id="library-management" class="library-management" ${lib.manage?'':'hidden'}>${renderTargetImportMatching()}<button data-action="target-file">导入目标库</button>
 <button class="quiet" data-action="show-hidden" aria-pressed="${lib.showHidden}" ${lib.onlySelected?'disabled':''}>${lib.showHidden?tx('只看可见目标'):tx('查看已隐藏')}</button></div>`;
}
function renderLibraryStructure(t){
 const support=libraryTargetSupport(t),selected=lib.selected.includes(t.revision),blocked=support.prepared&&!support.context_ready&&!selected;
 const illustration=t.owner==='builtin'&&['builtin.benzene','builtin.ester','builtin.ether'].includes(t.id);
 return ui`<article class="class-cell ${selected?'selected':''}">
 <label for="target-${t.revision}"><div class="structure-wrap"><img loading="lazy" src="/api/target-image?revision=${t.revision}&ui_locale=${uiState.locale}" alt="${escapeHtml(targetName(t))}查询结构"></div></label>
 <input id="target-${t.revision}" type="checkbox" data-library-target="${t.revision}" ${selected?'checked':''} ${blocked?'disabled':''} aria-label="选择${escapeHtml(targetName(t))}">
 <label class="class-label" for="target-${t.revision}"><b>${escapeHtml(targetName(t))}</b><span class="library-rule-badge" title="${escapeHtml(targetRuleCode(t))}">${targetRuleLabel(t)}</span>
 ${illustration?ui`<span class="library-rule-badge" title="${escapeHtml(t.expression)}">结构示意</span>`:''}
 ${renderStructuralSupport(t)}</label>
 <div class="class-meta"><span>${originalFragment(t)?tx('原412词表'):t.owner==='builtin'?tx('内置新定义库'):tx('我的结构')}${!t.visible?tx(' · 已隐藏'):''}</span>
 ${lib.manage?ui`<button data-action="target-visibility" data-value="${t.revision}">${t.visible?tx('从库隐藏'):tx('恢复到库')}</button>`:''}</div></article>`;
}
function renderLibraryStructures(filtered,pageTargets,pages){
 if(!lib.loaded||!pageTargets.length&&structuralLibrary.loading)return ui`<section class="library-empty" role="status"><h2>正在读取结构库…</h2></section>`;
 return ui`${renderTargetRuleFilters()}${renderStructuralLibraryStatus()}${!lib.onlySelected?scaffoldLibraryNotice():''}${renderLibraryToolbar()}
 <div class="selection-tools"><span>${lib.onlySelected?ui`本次已选 ${lib.selected.length} 项`:ui`匹配 ${filtered.length} 项 · 已选 ${lib.selected.length} 项`}</span>
 <div>${!lib.onlySelected?ui`<button class="quiet" data-action="library-select-visible" ${filtered.length?'':'disabled'}>全选匹配项</button>`:''}
 <button class="quiet" data-action="library-clear" ${lib.selected.length?'':'disabled'}>清空选择</button>
 <button class="quiet" data-action="library-undo" ${lib.history.length?'':'disabled'}>撤销</button></div></div>
 ${lib.selected.length>16?tx('<div class="default-status">当前结构分析每次最多16个目标。完整集合可以保存；请减少本次分析所选目标。</div>'):''}
 ${pageTargets.length?`<div class="class-grid library-grid">${pageTargets.map(renderLibraryStructure).join('')}</div>`:ui`<section class="library-empty"><h2>${lib.onlySelected?tx('还没有可显示的已选结构'):tx('没有匹配的结构目标')}</h2>
 <p>${lib.onlySelected?tx('返回浏览勾选目标，或从右栏核对暂时无法读取的规则。'):tx('可以调整搜索词、切换目标类型或导入自己的规则。')}</p>
 ${!lib.onlySelected&&lib.search?ui`<button data-action="library-clear-search">清空搜索</button>`:''}</section>`}
 ${pages>1?ui`<div class="target-pagination"><button data-action="library-target-page" data-value="${lib.page-1}" ${lib.page?'':'disabled'}>上一页</button><span>${lib.page+1} / ${pages}</span><button data-action="library-target-page" data-value="${lib.page+1}" ${lib.page+1<pages?'':'disabled'}>下一页</button></div>`:''}
`;
}
function librarySidebar(){
 const snapshot=activeSnapshot(),structure=lib.mode==='structure';
 return ui`<aside class="aside-plan library-plan"><div class="plan-scroll">
 <h2>本次任务</h2>
 ${structure?libraryBasket():`<section class="plan-section"><ul class="target-list">${annotationSummary()}</ul></section>`}
 <section class="plan-section"><h3>参考库</h3><div class="plan-name">${escapeHtml(snapshot?.name||tx(!lib.loaded?'正在连接系统参考库…':'尚未选择参考库'))}</div>
 ${snapshot?ui`<div class="plan-row"><span>${snapshot.corpus?tx('来源记录'):tx('合格记录 / 结构组')}</span><strong>${snapshot.report.valid_rows}${snapshot.corpus?'':' / '+snapshot.report.structure_groups}</strong></div><div class="plan-row"><span>Context / 校准 / 评估</span><strong>${ROLES_UI.map(r=>snapshot.report.counts[r]).join(' / ')}</strong></div><span class="source-domain">${snapshot.source_kind==='experimental'?tx('实验谱（导入者声明）'):tx('预测谱')}</span>`:''}</section>
 <section class="plan-section library-task-name"><label class="page-form-label" for="library-title">任务名称</label><input id="library-title" class="task-title" maxlength="100" value="${escapeHtml(uiDatasetTitle(lib))}"><div class="plan-row"><span>目标语义</span><strong>${structure?tx('结构事件 · 可同时存在'):tx('已有标签 · 互斥类别')}</strong></div></section>
 ${structure?renderTargetSetControls():''}
 <details class="analysis-disclosure"><summary><b>执行方式</b></summary><label>集成视图<select id="library-estimators" ${lib.compiling?'disabled':''}>${[1,2,4,8,10].map(n=>ui`<option value="${n}" ${n===lib.estimators?'selected':''}>${n} 个模型视图</option>`).join('')}</select></label><div class="plan-row"><span>概率后处理</span><strong>原始概率 · 不自动调阈值</strong></div></details>
 </div><div class="plan-footer">${renderLibraryRunSettings()}${structure&&snapshot?ui`<button class="quiet task-preparation-entry" data-action="task-preparations-open">查看后台准备记录</button>`:''}
 ${libraryPrimaryAction(snapshot)}${structure&&structuralLibraryBlocker()?`<p class="structural-library-blocker">${escapeHtml(uiMessage(structuralLibraryBlocker()))}</p>`:''}</div></aside>`;
}
const ROLES_UI=['context','calibration','evaluation'];
function renderLibrary(){
 loadStructuralLibrary().catch(e=>notify(e.message));saveLibraryDraft();
 const snapshot=activeSnapshot();
 const filtered=visibleLibraryTargets(),pages=Math.max(1,Math.ceil(filtered.length/36));lib.page=Math.max(0,Math.min(lib.page,pages-1));const pageTargets=filtered.slice(lib.page*36,(lib.page+1)*36);
 return ui`<div class="workbench library-workbench"><main class="main-work"><div class="page-heading"><div><h1>${lib.mode==='structure'?tx('新建结构任务'):tx('用已有标签建任务')}</h1></div></div>${lib.mode==='structure'?ui`${renderBuilderProgress(1)}<div class="builder-secondary-actions"><button class="primary" data-action="new-target">绘制结构作为任务</button><button data-action="target-file">导入结构定义</button><button class="quiet" data-action="target-sets-open">载入已保存结构选择</button></div>`:''}${renderLibraryReference()}<div class="source-select"><button data-action="library-mode" data-value="structure" class="${lib.mode==='structure'?'active':''}">结构目标 / 独立事件</button><button data-action="library-mode" data-value="annotation" class="${lib.mode==='annotation'?'active':''}">已有类别标签</button></div>
 ${lib.mode==='structure'?renderLibraryStructures(filtered,pageTargets,pages):renderAnnotationBrowser()}
 ${renderTargetImportReport()}${lib.error?`<div class="error-box" role="alert">${escapeHtml(uiMessage(lib.error))}</div>`:''}${lib.report?renderCompileReport(lib.report):''}</main>${librarySidebar()}</div>`;
}
function renderCompileReport(entry){
 if(entry.target_kind!=='multilabel')return '';
 return ui`<section class="spectrum-panel"><header><h3>目标支持报告</h3><small>阳性 / 阴性 / 未知</small></header><div class="table-scroll"><table><thead><tr><th>目标</th><th>Context</th><th>校准</th><th>评估</th></tr></thead><tbody>${entry.classes.map(r=>`<tr><td>${escapeHtml(targetName(targetById(r)))}</td>${ROLES_UI.map(role=>{const support=entry.preflight.label_support[role][r];return `<td>${support.positive} / ${support.negative} / ${support.unknown||0}</td>`}).join('')}</tr>`).join('')}</tbody></table></div><p class="input-hint">缺少Context正例或负例的目标不能预测。请取消对应目标，或补充参考数据后重新构建。</p></section>`;
}
function renderDatasets(){
 return ui`<main class="plain-page"><div class="page-heading"><div><h1>参考数据库</h1><p>原始结构和NMR保留在不可变快照中。任务共享特征块，不重复复制整库。</p></div><button class="primary" data-action="open-reference-import">＋ 导入参考库</button></div><h2 class="dataset-section-title">我的参考快照 <span class="muted">${lib.snapshots.filter(s=>!s.corpus).length}</span></h2>${lib.snapshots.some(s=>!s.corpus)?lib.snapshots.filter(s=>!s.corpus).map(s=>ui`<section class="snapshot-entry"><div><span class="tag neutral">${s.source_kind==='experimental'?tx('实验谱 · 导入者声明'):tx('预测谱')}</span><span class="tag neutral quality-version-tag">${s.report.quality_contract==='strict-reference-rows-v2'?tx('逐条检查记录'):tx('历史检查记录')}</span><h2>${escapeHtml(s.name)}</h2><p>${s.report.valid_rows} 条合格记录 · ${s.report.structure_groups} 个结构组 · ${escapeHtml(s.split_policy)} 划分</p><div class="data-counts">${ROLES_UI.map((r,i)=>`<span><b>${s.report.counts[r]}</b>${['Context',tx('校准'),tx('评估')][i]}</span>`).join('')}<span><b>${s.report.invalid_rows}</b>排除记录</span></div><p class="code">${s.snapshot_id.slice(0,24)}…</p></div><div class="snapshot-actions"><button data-action="prepare-fragments" data-value="${s.snapshot_id}">准备 / 查看原412</button><button class="quiet" data-action="snapshot-sources" data-value="${s.snapshot_id}">原文件与导入记录</button><button class="quiet" data-action="snapshot-quality" data-value="${s.snapshot_id}">查看质量报告</button><button data-action="snapshot-task" data-value="${s.snapshot_id}">定义预测任务 →</button><button data-action="private-carbon" data-value="${s.snapshot_id}">逐碳任务</button></div></section>`).join(''):ui`<section class="empty-state"><h2>导入你自己的参考数据</h2><p>支持结构＋NMR JSON、可选类别标签和明确的数据角色。导入前先看质量与分组检查。</p><button data-action="open-reference-import">导入或加载练习参考库</button></section>`}<h2 class="dataset-section-title">已有参考任务</h2>${state.boot.datasets.map(d=>ui`<section class="dataset-entry"><img src="/api/depict?case=${d.id}&index=0&ui_locale=${uiState.locale}" alt="${escapeHtml(uiDatasetTitle(d))}参考"><div><h2>${escapeHtml(uiDatasetTitle(d))}</h2><p>${d.classes.length} ${d.target_kind==='multilabel'?tx('个结构目标'):tx('个类别')} · ${d.entity==='molecule'?tx('分子级'):tx('逐碳共振')} · ${escapeHtml(uiMessage(d.source_domain))}</p><div class="data-counts">${ROLES_UI.map((r,i)=>ui`<span><b>${d.preflight.total_rows?.[r]??Object.values(d.preflight.rows[r]).reduce((a,b)=>a+b,0)}</b>${['Context',tx('校准'),tx('评估')][i]}行</span>`).join('')}</div></div><button data-action="use-dataset" data-value="${d.id}">打开任务 →</button></section>`).join('')}</main>`;
}
function importPayload(){
 const payload=parseInputJson($('#reference-json').value);
 if(!payload||Array.isArray(payload)||typeof payload!=='object')throw new Error('参考库JSON应为带records的对象。');
 return {...payload,name:$('#import-name').value.trim(),source_kind:$('#import-kind').value,split_policy:$('#import-split').value,seed:Number($('#import-seed').value)};
}
function populateImport(payload){
 if(typeof resetImportSource==='function')resetImportSource();
 $('#reference-json').value=JSON.stringify(payload,null,2);$('#import-name').value=payload.name||'';$('#import-kind').value=payload.source_kind||'';$('#import-split').value=payload.split_policy||'provided';$('#import-seed').value=payload.seed??20261101;setUiText($('#import-file-summary'),ui`已读取 ${payload.records?.length||0} 条记录。检查后可预览结构、谱学关联与划分。`);invalidateImport();
}
function invalidateImport(){invalidateReferenceImport();}
function downloadJson(name,value){const url=URL.createObjectURL(new Blob([JSON.stringify(value,null,2)],{type:'application/json'}));const a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
function reportImport(preview){renderReferenceQuality(preview);}

async function targetSpec(){
 const spec={matching:$('#target-matching').value,alias:$('#target-alias').value.trim(),use_chirality:$('#target-stereo').checked,allow_disconnected:$('#target-cooccurrence').checked,source:'user-defined target library'};
 if(lib.targetMode==='draw'){
  if(!lib.editor)throw new Error('结构编辑器尚未就绪。');
  return {...spec,format:'mol',expression:lib.editor.getMolecule().toMolfile()};
 }
 return {...spec,format:$('#target-format').value,expression:$('#target-expression').value};
}
function targetSignature(spec){
 return JSON.stringify({...spec,expression:lib.targetMode==='draw'?lib.editor?.getMolecule().getIDCode():spec.expression,mode:lib.targetMode,epoch:lib.targetEpoch});
}
async function showTargetDialog(){
 lib.targetEpoch=(lib.targetEpoch||0)+1;
 const saved=readTargetDraft();$('#target-alias').value=saved.alias||'';$('#target-expression').value=saved.expression||'';$('#target-stereo').checked=!!saved.use_chirality;$('#target-cooccurrence').checked=!!saved.allow_disconnected;$('#target-format').value=saved.format||'smarts';setUiText($('#target-error'),'');$('#target-preview-area').hidden=true;
 $('#target-matching').value=saved.matching||(lib.kind==='scaffold'?'exact_scaffold':'substructure_presence');lib.targetFragmentOptions=saved.fragment_options||null;lib.targetRulePrevious=null;refreshTargetRuleUI();
 $('#target-dialog').showModal();await setTargetMode(saved.mode||'draw');
}
async function setTargetMode(mode){
 lib.targetMode=mode;$('#draw-area').hidden=mode!=='draw';$('#target-text-area').hidden=mode!=='text';document.querySelectorAll('[data-action="target-mode"]').forEach(b=>b.classList.toggle('active',b.dataset.value===mode));
 if(mode==='draw'&&!lib.editor){const saved=readTargetDraft(),epoch=lib.targetEpoch,module=await import('/editor.js');if(!$('#target-dialog').open||lib.targetMode!==mode||epoch!==lib.targetEpoch)return;lib.editor=module.createEditor($('#structure-canvas'));lib.editor.setOnChangeListener(()=>{saveTargetDraft();$('#target-preview-area').hidden=true;});if(saved.mol)await setEditorMolecule(module.parseMolfile(saved.mol));}
 saveTargetDraft();
}
async function setEditorMolecule(molecule){
 const editor=lib.editor,expected=molecule.getIDCode();if(!editor)throw new Error('结构编辑器尚未就绪。');
 lib.editorLoading=true;for(const action of ['editor-load','target-preview','target-save'])$(`[data-action="${action}"]`).disabled=true;
 try{editor.setMolecule(molecule);const deadline=performance.now()+2000;
  do{await new Promise(resolve=>requestAnimationFrame(resolve));if(lib.editor!==editor||!$('#target-dialog').open)return;if(editor.getMolecule().getIDCode()===expected){saveTargetDraft();return;}}while(performance.now()<deadline);
  throw new Error('绘图结构尚未同步完成，请重新载入。');
 }finally{lib.editorLoading=false;for(const action of ['editor-load','target-preview','target-save'])$(`[data-action="${action}"]`).disabled=action==='target-save'&&!!lib.savingTarget;}
}
const libraryActions={
 'open-reference-import':async()=>openReferenceImport(),
 'reference-file':async()=>$('#reference-file').click(),
 'reference-example':async()=>loadReferenceExample(),
 'reference-template':async()=>downloadJson('PFN-NMR-reference-template.json',{name:tx('我的参考库'),source_kind:'experimental',split_policy:'group_hash',seed:20261101,records:[{sample_id:'reference-1',smiles:'CCO',carbon_rows:[[1,18.5,3],[2,58.2,2]],proton_rows:[[1.2,1],[3.6,2]],labels:{category:'user-class-A'}}],note:tx('示意格式；需替换为真实参考数据，至少2条。provided模式逐行补role，group_hash模式不能带role。')}),
 'reference-preview':async()=>previewReferenceImport(),
 'download-import-report':async()=>{if(lib.importPreview)downloadJson('PFN-NMR-quality-report.json',lib.importPreview.report);},
 'reference-commit':async()=>commitReferenceImport(),
 'snapshot-task':async value=>{lib.snapshot=value;syncLibraryLabel();lib.mode=lib.labelField?'annotation':'structure';lib.error='';lib.report=null;state.view='library';render();},
 'new-target':showTargetDialog,
 'target-mode':setTargetMode,
 'editor-load':async()=>{if(!lib.editor)throw new Error('编辑器尚未就绪');const module=await import('/editor.js');await setEditorMolecule(module.parseSmiles($('#editor-smiles').value));setUiText($('#target-error'),'');},
 'target-preview':async()=>{const spec=await targetSpec(),signature=targetSignature(spec);const result=await api('/api/target-preview',spec);if(!$('#target-dialog').open||signature!==targetSignature(await targetSpec()))throw new Error('目标已变化，请重新预览当前规则。');applyTargetPreview(result);setUiText($('#target-error'),'');},
 'target-save':async()=>{if(lib.savingTarget)return;const spec=await targetSpec(),signature=targetSignature(spec),button=$('[data-action="target-save"]');lib.savingTarget=true;button.disabled=true;try{const target=await api('/api/targets',spec);await refreshLibraryData();lib.selected=lib.selected.filter(r=>targetById(r)?.id!==target.id);lib.selected.push(target.revision);saveLibraryDraft();if(!$('#target-dialog').open||signature!==targetSignature(await targetSpec())){notify(tx('点击保存时的目标已入库；后续编辑的草稿仍保留。'));return;}lib.editor?.removeOnChangeListener();sessionStorage.removeItem('pfn-target-draft-v09');focusSavedTarget(target);$('#target-dialog').close();state.view='library';render();notify(tx('目标已保存，已加入当前任务的选择。'));}finally{lib.savingTarget=false;button.disabled=false;}},
 'target-file':async()=>$('#target-file').click(),
 'target-visibility':async revision=>{const target=targetById(revision);await api(`/api/targets/${revision}/visibility`,{visible:!target.visible});await refreshLibraryData();notify(tx('目标库已更新；已保存的任务仍使用原始规则版本。'));},
 'show-hidden':async()=>{lib.showHidden=!lib.showHidden;lib.page=0;render();},
 'library-mode':async mode=>{lib.mode=mode;if(mode==='annotation'&&activeSnapshot()?.corpus)lib.snapshot=lib.snapshots.find(s=>!s.corpus&&s.report.label_fields?.length)?.snapshot_id||'';syncLibraryLabel();lib.error='';lib.report=null;render();},
 'library-dismiss-import':async()=>{lib.targetImportReport=null;render();},
 'library-export-import-report':async()=>{if(lib.targetImportReport)downloadJson('PFN-NMR-target-import-report.json',lib.targetImportReport);},
 'structural-library-retry':async()=>loadStructuralLibrary(true),
 'library-kind':async kind=>{if(!['all','fragment','scaffold','frozen'].includes(kind))return;lib.kind=kind;lib.onlySelected=false;lib.page=0;render();},
 'library-selected-only':async value=>{
  lib.onlySelected=value==='selected'||!lib.onlySelected;lib.page=0;render();
  $('.library-workbench .main-work').scrollTop=0;
  $('.library-toolbar [data-action="library-selected-only"]')?.focus({preventScroll:true});
 },
 'library-open-basket':async()=>libraryActions['library-selected-only']('selected'),
 'library-manage':async()=>{lib.manage=!lib.manage;render();$('[data-action="library-manage"]')?.focus({preventScroll:true});},
 'library-clear-search':async()=>{lib.search='';lib.page=0;render();$('#library-search')?.focus({preventScroll:true});},
 'library-target-page':async page=>{lib.page=Number(page);render();document.querySelector('.library-toolbar')?.scrollIntoView({block:'start'});},
 'library-select-visible':async()=>{rememberLibrary();const shown=visibleLibraryTargets().filter(t=>!t.prepared||t.context_ready).map(t=>t.revision);lib.selected=[...new Set([...lib.selected,...shown])];render();},
 'library-clear':async()=>{rememberLibrary();lib.selected=[];render();},
 'library-undo':async()=>{if(lib.history.length){const previous=lib.history.pop();lib.selected=Array.isArray(previous)?previous:previous.selected;lib.targetSet=Array.isArray(previous)?lib.targetSet:previous.targetSet;}render();},
 'library-remove':async revision=>{rememberLibrary();lib.selected=lib.selected.filter(r=>r!==revision);render();},
 'compile-library':async()=>{
  if(lib.compiling||lib.refreshing)return;
  const intent=workspaceIntent;
  lib.compiling=true;lib.error='';render();
  try{
   const payload=libraryCompilePayload(),signature=JSON.stringify(payload);
   const built=await api('/api/tasks/compile',payload);
   const boot=await api('/api/bootstrap');
   if(boot.workspace_id!==state.boot.workspace_id)return;
   state.boot=boot;
   if(state.view!=='library')return;
   let currentSignature;
   try{currentSignature=JSON.stringify(libraryCompilePayload());}catch{}
   if(signature!==currentSignature){lib.report=null;lib.error=tx('点击时的任务已保存；当前草稿已经变化，请重新构建以继续。');return;}
   if(workspaceIntent!==intent)return;
   lib.report=built.entry;
   const modalItems=built.entry.fragment_variants?.[lib.variant];
   const ready=modalItems?Object.values(modalItems).every(t=>t.preflight.context_ready):built.entry.preflight.context_ready;
   if(!ready){lib.error=tx('任务已保存，但部分目标缺少Context支持。请调整目标或补充参考库。');return;}
   const predictionOnly=modalItems?Object.values(modalItems).some(t=>!!t.reference_policy):built.prediction_only;
   if(await openLibraryTask(built.case))notify(tx(predictionOnly?predictionOnlyMessage:'任务已构建'));
  }finally{lib.compiling=false;if(state.view==='library')render();}
 }
};
function saveLibraryDraft(){if(!lib.restored)return;try{sessionStorage.setItem('pfn-library-draft-v09',JSON.stringify({workspace_id:lib.scope,targetSetRef:lib.targetSet?{id:lib.targetSet.id,revision:lib.targetSet.revision}:null,snapshot:lib.snapshot,selected:lib.selected,mode:lib.mode,kind:lib.kind||'all',importMatching:lib.importMatching||'file',labelField:lib.labelField,title:lib.title,model_id:lib.model_id,variant:lib.variant,estimators:lib.estimators,context_per_class:lib.context_per_class,run_settings:lib.run_settings,annotationDrafts:savedAnnotationDrafts()}));}catch{}}
function rememberLibrary(){lib.history.push({selected:[...lib.selected],targetSet:lib.targetSet});if(lib.history.length>20)lib.history.shift();lib.report=null;lib.error='';}
window.handleLibraryAction=async function(action,value){
 if(!libraryActions[action])return false;
 try{await libraryActions[action](value);}catch(error){if($('#import-dialog').open)setUiText($('#import-error'),error.message);else if($('#target-dialog').open)setUiText($('#target-error'),error.message);else{lib.error=error.message;render();}}
 return true;
};
document.addEventListener('input',event=>{
 if(['reference-json','import-name','import-kind','import-split','import-seed'].includes(event.target.id))invalidateImport();
 if(event.target.id==='library-search'){const input=event.target,position=input.selectionStart;lib.search=input.value;lib.page=0;render();const next=$('#library-search');next?.focus();if(next&&position!==null)next.setSelectionRange(position,position);}
 if(event.target.id==='library-title'){lib.title=event.target.value;saveLibraryDraft();}
});
document.addEventListener('change',event=>{
 const el=event.target;
 if(el.dataset.libraryTarget){
  const revision=el.dataset.libraryTarget,focused=document.activeElement===el;
  rememberLibrary();lib.selected=el.checked?[...new Set([...lib.selected,revision])]:lib.selected.filter(r=>r!==revision);render();
  if(focused)(document.getElementById('target-'+revision)||$('.library-toolbar [data-action="library-selected-only"]'))?.focus({preventScroll:true});
 }
 if(el.id==='library-snapshot'){lib.snapshot=el.value;lib.labelField=activeSnapshot()?.report.label_fields[0]||'';lib.report=null;lib.error='';render();}
 if(el.id==='annotation-field'){lib.labelField=el.value;lib.report=null;render();}
 if(el.id==='accept-valid-only')updateReferenceCommitState();
});
$('#reference-file').addEventListener('change',event=>loadReferenceFile(event));
$('#target-file').addEventListener('change',async event=>{try{
 const file=event.target.files[0];if(!file)return;const importRule=lib.importMatching||'file';if(file.size>8*1024*1024)throw new Error('目标库文件超过8 MB，请拆分。');const text=await file.text(),ext=file.name.split('.').pop().toLowerCase();let payload;
 if(ext==='sdf')payload={format:'sdf',content:text};
 else if(ext==='mol')payload={targets:[{format:'mol',expression:text,use_chirality:false,source:file.name}]};
 else if(ext==='json'){const parsed=parseInputJson(text);payload={targets:Array.isArray(parsed)?parsed:parsed.targets};}
 else payload={targets:text.split(/\r?\n/).filter(line=>line.trim()).map(line=>{const [expression,alias]=line.split('\t');return {format:ext==='smarts'?'smarts':'smiles',expression,alias:alias||'',use_chirality:false,source:file.name};})};
 if(importRule!==(lib.importMatching||'file'))throw new Error('导入规则已变化，请按当前规则重新选择文件。');const result=await api('/api/targets/import',targetImportPolicy(payload));await refreshLibraryData();lib.targetImportReport={...result,source:file.name,matching:importRule};lib.error='';render();notify(ui`目标库已导入${result.saved.length}条规则。`);
}catch(error){lib.error=error.message;render();}finally{event.target.value='';}});
$('#target-dialog').addEventListener('close',()=>{lib.targetEpoch=(lib.targetEpoch||0)+1;lib.editor?.removeOnChangeListener();lib.editor?.destroy();lib.editor=null;$('#structure-canvas').replaceChildren();});

function readTargetDraft(){try{return JSON.parse(sessionStorage.getItem('pfn-target-draft-v09')||'{}');}catch{return {};}}
function saveTargetDraft(){try{const previous=readTargetDraft();sessionStorage.setItem('pfn-target-draft-v09',JSON.stringify({mode:lib.targetMode,matching:$('#target-matching').value,fragment_options:lib.targetFragmentOptions,alias:$('#target-alias').value,expression:$('#target-expression').value,format:$('#target-format').value,use_chirality:$('#target-stereo').checked,allow_disconnected:$('#target-cooccurrence').checked,mol:lib.editor&&!lib.editor.isDestroyed?lib.editor.getMolecule().toMolfile():previous.mol}));}catch{}}
document.addEventListener('input',event=>{if(['target-alias','target-expression','target-format','target-stereo','target-cooccurrence'].includes(event.target.id)){saveTargetDraft();$('#target-preview-area').hidden=true;}});

function libraryCompilePayload(){return {snapshot_id:lib.snapshot,title:lib.title,label_field:lib.mode==='annotation'?lib.labelField:undefined,target_revisions:lib.mode==='structure'?selectedTargetRows().filter(t=>!originalFragment(t)).map(t=>t.revision):undefined,...(lib.mode==='structure'?preparedFragmentPayload():{}),annotation_targets:lib.mode==='annotation'?annotationTargets():undefined,...(lib.mode==='annotation'&&annotationDraft().comparisonDomain?{comparison_domain:[...annotationDraft().comparisonDomain]}:{}),...(lib.mode==='annotation'&&annotationCatalog()?.layout_ref?{annotation_layout:{revision:annotationCatalog().layout_ref.revision}}:{})};}
