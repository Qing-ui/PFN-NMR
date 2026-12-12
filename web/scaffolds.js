/* UI_LOCALE_V1 */
'use strict';
function targetRuleLabel(target){if(target?.matching==='ring_safe_induced_fragment_v1')return tx('原412 · 完整环系片段');return target?.matching==='exact_scaffold'?tx('Murcko骨架（精确比较）'):tx('子结构存在性');}
function targetRuleCode(target){return target?.scaffold?.canonical_smiles||target?.canonical_smarts||'';}
function structuralTargetIsScaffold(id){return dataset()?.classes.find(c=>c.id===id)?.matching==='exact_scaffold';}
function renderHistoricalScaffoldSource(d){
 if(!d.formal584)return '';
 return ui`<section class="historical-scaffold-source"><h3>自家骨架分类规则</h3><dl class="historical-scaffold-rules"><div><dt>二萜及其他非生物碱</dt><dd>通用规则</dd></div><div><dt>生物碱</dt><dd>专用规则</dd></div></dl><p>当前使用原有584标签；新结构的自动标注尚未接入。</p><p>分支用于已知参考结构的标签生成。未知样品只需输入NMR，不需要先判断是否为生物碱。</p><p>Murcko另列于结构库，不改变这套分类。</p></section>`;
}
function renderTargetRuleFilters(){
 const current=lib.onlySelected?'':lib.kind||'all';
 return ui`<div class="target-rule-filters" role="group" aria-label="目标类型筛选">${[['frozen',tx('论文412片段')],['fragment',tx('子结构')],['scaffold',tx('Murcko骨架')],['all',tx('全部结构目标')]].map(([kind,label])=>`<button data-action="library-kind" data-value="${kind}" class="${current===kind?'active':''}" aria-pressed="${current===kind}">${label}</button>`).join('')}</div>`;
}
function scaffoldLibraryNotice(){return lib.kind==='scaffold'?tx('<div class="scaffold-library-note"><strong>整个骨架相同，侧链可以不同</strong><p>这些是明确的新定义 Murcko 骨架规则。保留元素、键和电荷，忽略立体；不替代历史584类别。可混合选择骨架和子结构，各自独立预测。</p></div>'):'';}
function renderTargetImportMatching(){return ui`<label class="target-import-rule" for="target-import-matching">导入规则<select id="target-import-matching"><option value="file" ${(lib.importMatching||'file')==='file'?'selected':''}>按文件定义；未指定按子结构</option><option value="exact_scaffold" ${lib.importMatching==='exact_scaffold'?'selected':''}>精确骨架 · SMILES / MOL / SDF</option></select></label>`;}
function targetImportPolicy(payload){
 const choice=lib.importMatching||'file';if(choice==='file')return payload;
 if(payload.format==='sdf')return {...payload,matching:'exact_scaffold'};
 if(!Array.isArray(payload.targets))return payload;
 return {...payload,targets:payload.targets.map((row,index)=>{
  if(row?.matching&&row.matching!=='exact_scaffold')throw Error(ui`源记录 ${index+1} 已指定其他匹配方式，请按文件定义导入，避免改写规则。`);
  return {...row,matching:'exact_scaffold'};
 })};
}
function targetScaffoldMode(){return $('#target-matching')?.value==='exact_scaffold';}
function refreshTargetRuleUI({changed=false}={}){
 const exact=targetScaffoldMode(),previous=lib.targetRulePrevious;
 if(changed&&exact&&previous!=='exact_scaffold'){
  lib.targetFragmentOptions={use_chirality:$('#target-stereo').checked,allow_disconnected:$('#target-cooccurrence').checked,format:$('#target-format').value};
 }
 if(exact){$('#target-stereo').checked=false;$('#target-cooccurrence').checked=false;if($('#target-format').value==='smarts')$('#target-format').value='smiles';}
 else if(changed&&previous==='exact_scaffold'&&lib.targetFragmentOptions){
  $('#target-stereo').checked=lib.targetFragmentOptions.use_chirality;$('#target-cooccurrence').checked=lib.targetFragmentOptions.allow_disconnected;$('#target-format').value=lib.targetFragmentOptions.format;
 }
 $('#target-stereo').disabled=exact;$('#target-cooccurrence').disabled=exact;$('#target-format option[value="smarts"]').disabled=exact;
 setUiText($('#target-rule-description'),exact?tx('提取整个Murcko骨架后比较，允许不同侧链；保留元素、键、电荷和同位素，忽略立体。不脱盐、不合并互变异构体。无环参考为阴性，多组分参考为未知。'):tx('判断分子中是否含有这个片段，允许片段以外还有其他环或原子。'));
 setUiText($('#target-draw-help'),exact?tx('可绘制骨架或带侧链的分子。预览同时显示原图中的骨架高亮和提取后的目标；不输入SMARTS查询。'):tx('默认按图中元素与键匹配，不固定隐含氢或外部取代；需要限定 OH／COOH 等氢数时使用 SMARTS。'));
 lib.targetRulePrevious=exact?'exact_scaffold':'substructure_presence';
 if(changed){$('#target-preview-area').hidden=true;saveTargetDraft();}
}
function applyTargetPreview(result){
 $('#target-preview-image').src=result.image_data;setUiText($('#target-canonical'),result.scaffold?.canonical_smiles||result.canonical_smarts);
 $('#target-preview-area').classList.toggle('scaffold-preview',result.matching==='exact_scaffold');
 $('#target-preview-source').hidden=!result.source_image_data;if(result.source_image_data)$('#target-source-image').src=result.source_image_data;
 setUiText($('#target-preview-semantics'),result.matching==='exact_scaffold'?tx('精确骨架规则 · 新定义Murcko协议，非历史584类别。'):tx('这是新定义的子结构规则，不替代历史 412／584 定义。'));
 setUiText($('#target-preview-result-label'),result.matching==='exact_scaffold'?tx('实际保存的骨架'):tx('后端验证的目标结构'));
 $('#target-preview-area').hidden=false;
}
function focusSavedTarget(target){
 lib.mode='structure';if(lib.kind&&lib.kind!=='all')lib.kind=target.matching==='exact_scaffold'?'scaffold':'fragment';
 if(lib.search&&![targetName(target),target.id,target.canonical_smarts,target.scaffold?.canonical_smiles].some(v=>String(v).toLowerCase().includes(lib.search.toLowerCase())))lib.search='';
 lib.page=0;
}
function renderTargetImportReport(){
 const report=lib.targetImportReport;if(!report)return '';
 return ui`<section class="target-import-report" role="status"><header><h3>最近一次目标导入</h3><button class="text-button" data-action="library-dismiss-import">关闭报告</button></header><p>${escapeHtml(report.source)} · 已保存 ${report.saved.length} 项，未导入 ${report.errors.length} 项</p>${report.errors.length?ui`<div class="table-scroll"><table><thead><tr><th>源记录</th><th>未导入原因</th></tr></thead><tbody>${report.errors.slice(0,10).map(error=>ui`<tr><td>${error.row}</td><td>${escapeHtml(uiMessage(error.message))}</td></tr>`).join('')}</tbody></table></div>${report.errors.length>10?tx('<p>仅展示前10项问题；可导出完整报告。</p>'):''}`:tx('<p>所有目标均已按明确规则保存；没有运行模型。</p>')}<button class="quiet" data-action="library-export-import-report">导出完整导入报告</button></section>`;
}
document.addEventListener('change',event=>{
 if(event.target.id==='target-matching')refreshTargetRuleUI({changed:true});
 if(event.target.id==='target-import-matching'){lib.importMatching=event.target.value;saveLibraryDraft();}
});
document.addEventListener('pfn-locale-change',()=>{if($('#target-dialog')?.open)refreshTargetRuleUI();});
