/* UI_LOCALE_V1 */
'use strict';
const fragmentView={key:null,onlyReady:false,heavy:''};
function fragmentValidationDataset(){
 const ids=state.selected;
 return state.boot.datasets.find(d=>d.id!==state.case&&d.fragment_preparation&&!d.fragment_preparation.context_per_sign&&d.preflight.total_rows.calibration>0&&ids.every(id=>d.classes.some(t=>t.id===id&&t.context_ready))&&thresholdReferenceAvailable(d,ids));
}
function frozenFragmentTask(){return dataset()?.asset_kind==='frozen_fragment412';}
function fullFragmentSelected(){return frozenFragmentTask()&&state.selected.length===412;}
function renderStructuralResultRule(id){
 const index=dataset()?.classes.findIndex(c=>c.id===id);if(index===undefined||index<0||dataset().target_kind!=='multilabel')return '';
 const target=dataset().classes[index],frozen=target.matching==='ring_safe_induced_fragment_v1',scaffold=target.matching==='exact_scaffold';
 return ui`<div class="structural-result-rule ${frozen?'frozen-result-rule':''}"><img loading="lazy" src="/api/depict?case=${encodeURIComponent(state.case)}&index=${index}&rule=1" alt="${escapeHtml(classLabel(id))}目标规则图"><span>${scaffold?tx('目标骨架'):tx('目标片段')}</span></div>`;
}
function fragmentBrowse(){
 const key=(state.boot?.workspace_id||'')+':'+state.case;
 if(fragmentView.key!==key){Object.assign(fragmentView,{key,onlyReady:false,heavy:''});try{const saved=JSON.parse(sessionStorage.getItem('pfn-fragment-browser:'+key));if(saved&&typeof saved.onlyReady==='boolean'&&['','2','3','4','5','6','7','8','9','10'].includes(saved.heavy))Object.assign(fragmentView,saved,{key});}catch{}}
 return fragmentView;
}
function fragmentVisible(c){if(!frozenFragmentTask())return true;const v=fragmentBrowse();return (!v.onlyReady||c.context_ready)&&(!v.heavy||c.fragment_nheavy===Number(v.heavy));}
function saveFragmentBrowse(){try{sessionStorage.setItem('pfn-fragment-browser:'+fragmentView.key,JSON.stringify({onlyReady:fragmentView.onlyReady,heavy:fragmentView.heavy}));}catch{}}
function renderFragmentTaskNotice(){
 if(!frozenFragmentTask())return '';const d=dataset(),v=fragmentBrowse();
 const fullSource=state.boot.datasets.find(x=>x.fragment_preparation?.full_run_available);
 const sources=state.boot.datasets;
 const corpus=sources.find(x=>x.corpus_task?.family==='fragment');
 const specialist=sources.filter(x=>x.fragment_preparation?.context_per_sign);
 const preferred=specialist.find(x=>x.fragment_preparation.independent_holdout)||specialist[0];
 const original=sources.find(x=>x.id==='fragment412');
 const alternatives=[corpus,preferred,original].filter(x=>x&&x.id!==d.id);
 const switchReference=alternatives.map(x=>ui`<button class="text-button" data-action="fragment-reference" data-value="${x.id}">${x.corpus_task?tx('系统化合物库'):x.fragment_preparation.context_per_sign?tx('打开专业均衡参考'):tx('打开原片段参考')}</button>`).join('');
 const fullAction=d.fragment_preparation.full_run_available
  ?`<button class="text-button" data-action="fragment-full">${fullFragmentSelected()?tx('退出全量选择'):tx('选择全部 412 个目标')}</button>`
  :fullSource?`<button class="text-button" data-action="dataset" data-value="${escapeHtml(fullSource.id)}">${tx('打开支持全部 412 个目标的参考')}</button>`:'';
 return ui`<section class="fragment-task-notice">${switchReference}${fullAction}<div class="fragment-filters"><label for="fragment-heavy">重原子数<select id="fragment-heavy"><option value="">全部大小</option>${[2,3,4,5,6,7,8,9,10].map(n=>`<option value="${n}" ${v.heavy===String(n)?'selected':''}>${n}</option>`).join('')}</select></label><label><input id="fragment-only-ready" type="checkbox" ${v.onlyReady?'checked':''}>只看参考支持齐全的片段</label></div></section>`;
}
window.handleFragmentAction=function(action,value){
 if(!frozenFragmentTask())return false;
 if(action==='fragment-reference'){
  const next=state.boot.datasets.find(item=>item.id===value);
  if(!next?.fragment_preparation)return true;
  const targets=state.selected.filter(id=>next.classes.some(item=>item.id===id&&item.context_ready));
  const preserve=targets.length===state.selected.length&&(targets.length<=16||next.fragment_preparation.full_run_available);
  const settings={model_id:state.model_id,variant:state.variant,estimators:state.estimators,
    feature_recipe:next.fragment_preparation.context_per_sign?null:state.feature_recipe,
    decision:state.decision,probability_method:state.probability_method};
  setDataset(value,{...(preserve?{targets,taskKind:state.task_kind}:{}),librarySettings:settings,
    contextPerClass:state.context_per_class}).catch(error=>notify(uiMessage(error.message)));
  return true;
 }
 if(action==='fragment-full'&&dataset().fragment_preparation.full_run_available){
  if(fullFragmentSelected()){
   const previous=state.history[state.history.length-1];
   state.selected=previous?.length<=16?state.history.pop():dataset().fragment_preparation.default_targets.slice();
  }else{
   if(state.feature_recipe){notify(tx('请先切回固定特征，再选择完整 412 个目标。'));return true;}
   rememberSelection();state.task_kind='multilabel';state.selected=dataset().classes.map(c=>c.id);
  }
  invalidate();render();return true;
 }
 if(action!=='select-all')return false;
 const ids=dataset().classes.filter(c=>fragmentVisible(c)&&c.context_ready&&(classLabel(c.id)+' '+c.id).toLowerCase().includes(state.targetSearch.toLowerCase())).map(c=>c.id);
 if(ids.length>16){notify(ui`当前筛选有 ${ids.length} 个可用目标，每次最多16个；请缩小筛选或按图勾选。`);return true;}
 if(!selectionFitsTaskKind(ids))return true;rememberSelection();state.selected=ids;invalidate();render();return true;
};
document.addEventListener('change',event=>{
 if(!frozenFragmentTask())return;
 if(event.target.matches('[data-target]')&&fullFragmentSelected()){
  event.target.checked=true;event.stopImmediatePropagation();notify(tx('退出全量选择后可逐个调整目标。'));return;
 }
 if(event.target.matches('[data-target]')&&event.target.checked&&state.selected.length>=16&&!state.selected.includes(event.target.dataset.target)){
  event.target.checked=false;event.stopImmediatePropagation();notify(tx('当前每次最多16个片段。取消一个目标后可以继续添加。'));return;
 }
 if(!['fragment-heavy','fragment-only-ready'].includes(event.target.id))return;
 const v=fragmentBrowse();v.heavy=$('#fragment-heavy').value;v.onlyReady=$('#fragment-only-ready').checked;saveFragmentBrowse();state.targetPage=0;render();
},true);
