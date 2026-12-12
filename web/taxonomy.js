/* UI_LOCALE_V1 */
'use strict';
const taxonomyOther='__unscoped_other__';
function taxonomyChildren(d,parent){
 if(d?.taxonomy?.space!=='fine')return [];
 return d.classes.filter(c=>!parent||(parent===taxonomyOther?c.id==='OTHER':d.taxonomy.parent_by_fine[c.id]===parent));
}
function fixedTaskNavigation(){
 const families=state.boot.fixed_tasks||[],known=new Set(families.flatMap(f=>[f.default_case,...f.variants.map(v=>v.case)])),samples=state.boot.datasets.filter(d=>!d.custom&&!d.corpus_task&&!known.has(d.id)&&d.reference_profile?.profile_kind!=='specialist_expanded_local_v1');
 if(!families.length)return `<div class="source-select">${samples.map(d=>`<button data-action="dataset" data-value="${d.id}" class="${d.id===state.case?'active':''}">${escapeHtml(uiDatasetTitle(d))}</button>`).join('')}</div>`;
 return ui`<nav class="fixed-task-nav" aria-label="五类固定任务">${families.map(f=>{const current=dataset().corpus_task?.family===f.id||f.default_case===state.case||f.variants.some(v=>v.case===state.case)||dataset().reference_profile?.profile_kind==='specialist_expanded_local_v1'&&dataset().taxonomy?.space===f.id,source=f.default_case;return `<button data-action="${source?'dataset':'fixed-task-info'}" data-value="${source||f.id}" class="${current?'active':''}"><b>${escapeHtml(tx(f.label))}</b></button>`;}).join('')}</nav><div class="fixed-task-secondary">${renderCustomTaskEntry()}<details class="task-reference-options" ${samples.some(d=>d.id===state.case)?'open':''}><summary>参考选项</summary>${dataset().corpus_task?ui`<button class="text-button" data-corpus-action="browse">浏览系统库</button>`: ''}<button class="text-button" data-action="fixed-task-info" data-value="all">任务范围与就绪情况</button><div class="source-select">${samples.map(d=>`<button data-action="dataset" data-value="${d.id}" class="${d.id===state.case?'active':''}">${escapeHtml(uiDatasetTitle(d))}</button>`).join('')}</div></details></div>`;
}
function showFixedTaskInfo(id){
 const families=(state.boot.fixed_tasks||[]).filter(f=>id==='all'||f.id===id);
 setUiHtml($('#fixed-task-content'),()=>ui`<p>定义已经确认；只有参考索引、特征与模型均通过检查，才能运行。下列参考状态不等于模型已训练。</p>
 ${families.map(f=>ui`<section class="fixed-task-definition" data-family="${escapeHtml(f.id)}"><h3>${escapeHtml(tx(f.label))}</h3>${f.variants.map(v=>{
  const limit=state.boot.datasets.find(d=>d.id===v.case)?.fragment_preparation?.max_targets_per_run;
  const status=f.id==='fragment'&&v.registered?ui`${v.selectable_targets} / ${v.expected_classes} 个片段有参考支持`:
   v.reference_scope==='validation_sample'?tx('内置小样本参考'):v.context_ready?tx('参考索引已就绪'):v.registered?tx('参考需要检查'):tx('参考未接入');
  const scope=limit?ui`每次选择 1–${limit} 个片段分别判断`:ui`${v.expected_classes} 个输出目标`;
  return `<div><b>${escapeHtml(tx(v.label))}</b><span>${escapeHtml(status)}</span><small>${escapeHtml(scope)}</small></div>`;
 }).join('')}</section>`).join('')}
`);
 $('#fixed-task-dialog').showModal();
}
function taxonomyBranch(){
 const d=dataset();if(d?.taxonomy?.space!=='fine')return '';
 const key=state.boot.workspace_id+':'+state.case;
 if(state.taxonomyViewKey!==key){state.taxonomyViewKey=key;try{state.taxonomyParent=sessionStorage.getItem('pfn-taxonomy-view-v1:'+key)||'';}catch{state.taxonomyParent='';}}
 const allowed=['',taxonomyOther,...d.taxonomy.broad_classes.map(c=>c.id)];if(!allowed.includes(state.taxonomyParent))state.taxonomyParent='';return state.taxonomyParent||'';
}
function rememberTaxonomyBranch(parent){state.taxonomyViewKey=state.boot.workspace_id+':'+state.case;state.taxonomyParent=parent;try{sessionStorage.setItem('pfn-taxonomy-view-v1:'+state.taxonomyViewKey,parent);}catch{}}
function taxonomyVisible(c){const d=dataset();if(d.corpus_task?.scope)return true;const parent=taxonomyBranch();return !parent||taxonomyChildren(d,parent).some(item=>item.id===c.id);}
function taxonomyLabel(id){const item=dataset()?.taxonomy?.broad_classes.find(c=>c.id===id);return item?uiRegisteredClass(item,{custom:false}):id;}
function taxonomyNotice(d){
 if(d.corpus_task)return '';
 if(!d.taxonomy)return '';
 const expanded=d.reference_profile?.profile_kind==='specialist_expanded_local_v1';
 const alternative=state.boot.datasets.find(x=>x.taxonomy?.space===d.taxonomy.space&&!x.comparison
  &&(x.reference_profile?.profile_kind==='specialist_expanded_local_v1')!==expanded);
 return alternative?ui`<div class="taxonomy-reference-switch"><button class="text-button" data-action="taxonomy-reference" data-value="${alternative.id}">${expanded?tx('使用小样本参考'):tx('使用扩充参考')}</button></div>`:'';
}
function matchingFineTaxonomy(source){
 if(source.corpus_task)return state.boot.datasets.find(d=>d.corpus_task?.space==='fine63'&&!d.corpus_task.scope);
 const expanded=source.reference_profile?.profile_kind==='specialist_expanded_local_v1';
 const choices=state.boot.datasets.filter(d=>d.taxonomy?.space==='fine');
 return choices.find(d=>(d.reference_profile?.profile_kind==='specialist_expanded_local_v1')===expanded)||choices[0];
}
function taxonomyRefineControl(d,id){
 if(d.taxonomy?.space!=='broad')return '';
 const fine=matchingFineTaxonomy(d),children=taxonomyChildren(fine,id);
 return children.length?ui`<button class="taxonomy-refine" data-action="taxonomy-refine" data-value="${escapeHtml(id)}">用其 ${children.length} 个细类建任务 →</button>`:tx('<span class="taxonomy-no-children">未登记该大类的细类</span>');
}
function taxonomyWrap(d,content){
 if(d.taxonomy?.space!=='fine'||d.corpus_task?.scope)return content;
 const parent=taxonomyBranch(),branches=[{id:'',label:tx('全部细类')},...d.taxonomy.broad_classes,{id:taxonomyOther,label:tx('其余细类 · 未指定父类')}];
 const visible=taxonomyChildren(d,parent),selected=visible.filter(c=>state.selected.includes(c.id)).length;
 return ui`<div class="taxonomy-workspace"><nav class="taxonomy-branches" aria-label="按大类浏览细类"><header><b>大类分支</b><small>浏览不改变选择</small></header>${branches.map(b=>{const children=taxonomyChildren(d,b.id),count=children.filter(c=>state.selected.includes(c.id)).length;return ui`<button data-action="taxonomy-branch" data-value="${escapeHtml(b.id)}" class="${parent===b.id?'current':''}" aria-pressed="${parent===b.id}"><b>${escapeHtml(b.id&&b.id!==taxonomyOther?taxonomyLabel(b.id):b.label)}</b><small>已选 ${count} · 共 ${children.length} 类</small></button>`;}).join('')}</nav><section class="taxonomy-classes"><header><div><h3>${escapeHtml(!parent?tx('全部细类'):parent===taxonomyOther?tx('其余细类 · 未指定父类'):taxonomyLabel(parent))}</h3><p>此分支 ${visible.length} 类，已选 ${selected} 类；其他分支的选择保留。</p></div><div class="taxonomy-branch-actions"><button data-action="taxonomy-only" ${!visible.length?'disabled':''}>只保留本分支细类</button><button class="quiet" data-action="taxonomy-add" ${!visible.length?'disabled':''}>加入本分支全部</button><button class="text-button" data-action="taxonomy-remove" ${!selected?'disabled':''}>减去本分支</button></div></header>${visible.length?content:tx('<div class="default-status">当前词表未登记此大类的细类。可以选择其他分支；已有选择仍保留。</div>')}<p class="taxonomy-scope-note">父类用于浏览，输出仍为勾选的细类。OTHER不因选择父类自动加入，也不自动解释为该父类的剩余部分。</p></section></div>`;
}
function taxonomySelection(next){
 if(!selectionFitsTaskKind(next))return;
 if(JSON.stringify(next)===JSON.stringify(state.selected))return;
 rememberSelection();state.selected=next;invalidate();render();
}
window.handleTaxonomyAction=async function(action,value){
 if(action==='fixed-task-info'){showFixedTaskInfo(value);return true;}
 if(!action.startsWith('taxonomy-'))return false;
 if(action==='taxonomy-reference'){
  await setDataset(value,{targets:[...state.selected],taxonomyParent:taxonomyBranch()});return true;
 }
 if(action==='taxonomy-refine'){
  const fine=matchingFineTaxonomy(dataset()),targets=taxonomyChildren(fine,value).map(c=>c.id),name=taxonomyLabel(value);
  if(!fine||!targets.length)return true;
  await setDataset(fine.id,{targets,taxonomyParent:value,title:ui`${name}内细分类分析`});return true;
 }
 if(dataset()?.taxonomy?.space!=='fine')return true;
 if(action==='taxonomy-branch'){
  rememberTaxonomyBranch(value);state.targetPage=0;state.targetSearch='';
  const first=taxonomyChildren(dataset(),taxonomyBranch())[0];if(first){state.focusClass=first.index;state.refNumber=0;state.refs=[];}
  render();if(first)await loadRefs();return true;
 }
 const ids=taxonomyChildren(dataset(),taxonomyBranch()).map(c=>c.id);
 if(action==='taxonomy-only')taxonomySelection(ids);
 if(action==='taxonomy-add')taxonomySelection([...new Set([...state.selected,...ids])]);
 if(action==='taxonomy-remove')taxonomySelection(state.selected.filter(id=>!ids.includes(id)));
 return true;
};
