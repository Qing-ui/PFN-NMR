/* Published corpus browser and indexed task scopes. */
'use strict';

function renderCorpusScope(d){
 const c=d?.corpus_task;if(!c)return '';
 const parents=state.boot.datasets.find(x=>x.corpus_task?.space==='broad8'&&!x.corpus_task.scope)?.classes||[];
 const taxonomy=c.space==='coconut_taxonomy';
 const scoped=['skeleton584','fine63'].includes(c.space);
 if(!taxonomy&&!scoped)return '';
 return ui`<section class="corpus-scope task-category-header">
  <h2>${escapeHtml(uiDatasetTitle(d))}</h2>
  ${taxonomy?ui`<button class="category-choose" data-taxonomy-picker="open">选择分类</button>`:''}
  ${scoped?ui`<label>大类范围<select id="corpus-broad-scope"><option value="">全部大类</option>${parents.map(p=>`<option value="${escapeHtml(p.id)}" ${p.id===c.scope?'selected':''}>${escapeHtml(uiRegisteredClass(p,{custom:false}))}</option>`).join('')}</select></label>`:''}
 </section>`;
}

const corpusBrowse={system:'',label:'',variant:'',source:'',rows:[],next:-1,loading:false,error:'',epoch:0,labels:[],detail:null,applied:{}};
const corpusTaxonomyDepth={taxonomy_pathway:1,taxonomy_superclass:2,taxonomy_class:3};
let corpusScopeSequence=0;
function corpusLabel(id){const item=state.boot.datasets.flatMap(d=>d.classes).find(c=>c.id===id);return item?uiRegisteredClass(item,{custom:false}):id;}
function corpusFilterLabel(label,byId){
 if(typeof label==='string')return {id:label,name:corpusLabel(label)};
 const path=[];
 for(let node=label;node;node=byId.get(node.parent))path.unshift(nativeCategoryName(node));
 return {id:label.id,name:path.join(' › ')};
}
function corpusImage(row){
 const q=new URLSearchParams({row_id:String(row)}),b=corpusBrowse.applied;
 if(b.system?.endsWith('_generated')&&b.label){q.set('label_system',b.system);q.set('label_id',b.label);}
 return '/api/corpus/image?'+q;
}
function renderCorpusDetail(){
 const d=corpusBrowse.detail;if(!d)return '';
 if(d.loading)return ui`<p>读取结构与谱表…</p>`;
 const c=d.compound,o=d.observed;
 return ui`<section class="corpus-detail"><div><img src="${corpusImage(c.row_id)}" alt="${escapeHtml(c.source_id)}"><h3>${escapeHtml(c.source_id)}</h3><p>${escapeHtml(c.formula||'')}</p>
 <div class="corpus-detail-labels">${(c.labels||[]).map(l=>`<span>${escapeHtml(corpusLabel(l.label_id))}</span>`).join('')}</div></div>
 <div><h3>来源谱表 <span>Mnova default</span></h3>${o?.carbon_rows?.length?`${spectrum(o)}<table><thead><tr><th>δC / ppm</th><th>${tx('碳类型')}</th><th>δH / ppm</th></tr></thead><tbody>${o.carbon_rows.map(r=>`<tr><td>${r[1]}</td><td>${r[2]===-1?'—':['C','CH','CH₂','CH₃'][r[2]]}</td><td>${o.proton_rows.filter(h=>h[1]===r[0]).map(h=>h[0]).join(', ')||'—'}</td></tr>`).join('')}</tbody></table>`:ui`<p>此记录没有可用的 default 谱表</p>`}</div></section>`;
}
const corpusDialog=document.createElement('dialog');corpusDialog.id='corpus-browser';corpusDialog.className='corpus-browser';document.body.append(corpusDialog);
function renderCorpusBrowser(){
 const b=corpusBrowse;
 const taxonomyById=new Map((corpusTaxonomyTree?.nodes||[]).map(n=>[n.id,n]));
 setUiHtml(corpusDialog,()=>ui`<header><h2>系统化合物库</h2><button class="icon-button" data-corpus-action="close" aria-label="关闭系统化合物库">×</button></header>
 ${!b.detail?ui`<div class="corpus-filters"><label>筛选化合物<select id="corpus-system">${[['','全部结构'],['taxonomy_pathway','大类'],['taxonomy_superclass','细类'],['taxonomy_class','末级分类'],['skeleton583_generated','命名骨架'],['fragment412_generated','固定片段'],['carbon148_generated','碳环境']].map(([v,t])=>`<option value="${v}" ${v===b.system?'selected':''}>${escapeHtml(tx(t))}</option>`).join('')}</select></label>
 <label>选择类别<select id="corpus-label"><option value="">全部标签</option>${b.labels.map(t=>corpusFilterLabel(t,taxonomyById)).map(({id,name})=>`<option value="${escapeHtml(id)}" ${id===b.label?'selected':''}>${escapeHtml(name)}</option>`).join('')}</select></label>
 <label>输入模态<select id="corpus-variant"><option value="">全部模态</option>${Object.entries(variants).map(([v,t])=>`<option value="${v}" ${v===b.variant?'selected':''}>${escapeHtml(t)}</option>`).join('')}</select></label>
 <label>查询来源ID<input id="corpus-source" type="search" value="${escapeHtml(b.source)}" placeholder="CNP…"></label><button data-corpus-action="filter">筛选</button></div>`:''}
 <div class="corpus-scroll">${b.error?`<p role="alert">${escapeHtml(uiMessage(b.error))}</p>`:''}${b.detail?renderCorpusDetail():`<div class="corpus-grid">${b.rows.map(r=>`<article><img loading="lazy" src="${corpusImage(r.row_id)}" alt="${escapeHtml(r.source_id)}"><b>${escapeHtml(r.source_id)}</b><span>${escapeHtml(r.formula||'')}</span><button data-corpus-action="observed" data-row="${r.row_id}">${tx('NMR 峰表')}</button></article>`).join('')}</div>${!b.rows.length?`<p>${tx(b.loading?'正在读取系统库…':'当前范围没有化合物')}</p>`:''}`}</div>
 <footer><span>COCONUT · ${Number(state.boot.corpus.records).toLocaleString(uiLocaleTag())}</span>${b.detail?ui`<div><button data-corpus-action="list">返回化合物列表</button><button data-corpus-action="download" ${b.detail.loading?'disabled':''}>下载 default 谱表</button></div>`:`<button data-corpus-action="more" ${b.loading||b.next===null?'disabled':''}>${b.loading?tx('正在读取系统库…'):tx('载入更多')}</button>`}</footer>`);
}
async function readCorpusPage(reset=false){
 const b=corpusBrowse,epoch=++b.epoch;
 if(reset){b.rows=[];b.next=-1;b.applied={system:b.system,label:b.label,variant:b.variant,source:b.source};}b.loading=true;b.error='';renderCorpusBrowser();
 const q=new URLSearchParams({after:String(b.next??-1),limit:'48'});
 const filter=b.applied;
 if(filter.system&&filter.label){
  if(corpusTaxonomyDepth[filter.system])q.set('taxonomy_node',filter.label);
  else{q.set('label_system',filter.system);q.set('label_id',filter.label);}
 }
 if(filter.variant)q.set('variant',filter.variant);if(filter.source)q.set('source_id',filter.source);
 try{const value=await api('/api/corpus/compounds?'+q);if(epoch!==b.epoch)return;b.rows.push(...value.records);b.next=value.next_after;}
 catch(e){if(epoch===b.epoch)b.error=e.message;}
 finally{if(epoch===b.epoch){b.loading=false;renderCorpusBrowser();}}
}
async function openCorpus(){
 corpusBrowse.detail=null;
 if(!corpusDialog.open)corpusDialog.showModal();await readCorpusPage(true);
}
async function applyCorpusScope(value){
 const d=dataset(),space=d.corpus_task.space,token=workspaceIntent,sequence=++corpusScopeSequence;
 const settings={variant:state.variant,estimators:state.estimators,model_id:selectedModelId(),probability_method:state.probability_method,feature_recipe:state.feature_recipe,decision:state.decision};
 const limit=manualContextCount();
 const response=await api('/api/corpus/task-scope',{space,scope:value});if(token!==workspaceIntent||sequence!==corpusScopeSequence)return;
 const boot=await api('/api/bootstrap');if(token!==workspaceIntent||sequence!==corpusScopeSequence)return;state.boot=boot;
 await setDataset(response.case,{librarySettings:settings,contextPerClass:limit});
}
document.addEventListener('change',async event=>{
 try{
  if(event.target.id==='corpus-broad-scope')return await applyCorpusScope(event.target.value);
  if(event.target.id==='corpus-system'){
   const system=event.target.value;corpusBrowse.system=system;corpusBrowse.label='';corpusBrowse.labels=[];
   if(corpusTaxonomyDepth[system]){
    const taxonomy=corpusTaxonomyTree||await api('/api/corpus/taxonomy');
    if(corpusBrowse.system!==system)return;corpusTaxonomyTree=taxonomy;
    corpusBrowse.labels=taxonomy.nodes.filter(n=>n.depth===corpusTaxonomyDepth[system]).sort((a,b)=>b.records-a.records);
   }else if(system){const items=await api('/api/corpus/labels?label_system='+encodeURIComponent(system));
    if(corpusBrowse.system!==system)return;const rows=Array.isArray(items)?items:items.labels||items.support||[];
    corpusBrowse.labels=[...new Set(rows.map(r=>r.label_id||r.target).filter(Boolean))];}
   renderCorpusBrowser();
  }
  if(event.target.id==='corpus-label')corpusBrowse.label=event.target.value;
  if(event.target.id==='corpus-variant')corpusBrowse.variant=event.target.value;
 }catch(e){if(event.target.id==='corpus-broad-scope')render();notify(e.message);}
});
document.addEventListener('input',event=>{if(event.target.id==='corpus-source')corpusBrowse.source=event.target.value;});
document.addEventListener('click',async event=>{
 const button=event.target.closest('[data-corpus-action]');if(!button)return;
 try{
  const action=button.dataset.corpusAction;
  if(action==='browse')return await openCorpus();
  if(action==='close'){corpusBrowse.epoch++;corpusDialog.close();return;}
  if(action==='filter'){corpusBrowse.source=$('#corpus-source').value.trim();return await readCorpusPage(true);}
  if(action==='more')return await readCorpusPage();
  if(action==='observed'){
   const row=button.dataset.row,epoch=++corpusBrowse.epoch;corpusBrowse.detail={loading:true};renderCorpusBrowser();
   const [compound,observed]=await Promise.all([api('/api/corpus/compound?row_id='+row),api('/api/corpus/observations?row_id='+row+'&source_variant=default')]);
   if(epoch!==corpusBrowse.epoch)return;corpusBrowse.detail={compound,observed};renderCorpusBrowser();
  }
  if(action==='list'){corpusBrowse.epoch++;corpusBrowse.detail=null;corpusBrowse.error='';renderCorpusBrowser();}
  if(action==='download'){const d=corpusBrowse.detail;downloadJson(d.compound.source_id+'-default-nmr.json',d.observed);}
 }catch(e){notify(e.message);}
});
const renderDatasetsWithoutCorpus=renderDatasets;
renderDatasets=function(){
 const html=renderDatasetsWithoutCorpus();if(state.boot.corpus?.status!=='ready')return html;
 const card=ui`<section class="corpus-home"><div><h2>系统化合物库</h2><b>COCONUT · ${Number(state.boot.corpus.records).toLocaleString(uiLocaleTag())}</b></div><button class="primary" data-corpus-action="browse">浏览系统库 →</button></section>`;
 return html.replace('<h2 class="dataset-section-title">',card+'<h2 class="dataset-section-title">');
};


const categoryPicker=document.createElement('dialog');
categoryPicker.className='category-picker';
document.body.append(categoryPicker);
const categoryShortage=document.createElement('dialog');
categoryShortage.className='category-shortage';
document.body.append(categoryShortage);
let corpusTaxonomyTree=null;
let categorySelection=null;
const categoryMinimumByParent=new Map();

function nativeCategoryName(node){
 return uiState.locale==='en'?node.en:node.zh;
}
function nativeCount(n){
 return Number(n||0).toLocaleString(uiLocaleTag());
}
function categoryNodes(){
 const byId=new Map(corpusTaxonomyTree.nodes.map(n=>[n.id,n]));
 const children=new Map();
 for(const node of corpusTaxonomyTree.nodes){
  if(!children.has(node.parent))children.set(node.parent,[]);
  children.get(node.parent).push(node);
 }
 for(const list of children.values())list.sort((a,b)=>(b.eligible[state.variant]||0)-(a.eligible[state.variant]||0)||nativeCategoryName(a).localeCompare(nativeCategoryName(b),uiLocaleTag()));
 return {byId,children};
}
function categoryRows(root=""){
 const draft=categorySelection,{byId,children}=categoryNodes(),term=draft.search.trim().toLocaleLowerCase(),visible=new Set();
 if(term){
  for(const node of byId.values()){
   const name=[node.en,node.zh,...node.path].join(' ').toLocaleLowerCase();
   if(!name.includes(term))continue;
   for(let item=node;item;item=byId.get(item.parent))visible.add(item.id);
  }
 }
 function branch(parent){
  const minimum=draft.minimum.get(parent)||0;
  const entries=(children.get(parent)||[]).filter(n=>(!term||visible.has(n.id))&&n.eligible[state.variant]>=minimum);
  if(!entries.length)return '';
  return '<ul>'+entries.map(n=>{
   const expand=children.has(n.id),open=expand&&(draft.expanded.has(n.id)||term),selected=draft.nodes.has(n.id),count=n.eligible[state.variant];
   return ui`<li><div class="category-tree-row"><button type="button" data-taxonomy-picker="expand" data-node="${n.id}" aria-label="展开或收起" aria-expanded="${!!open}" ${expand?'':'disabled'}>${expand?(open?'▾':'▸'):''}</button><label title="${escapeHtml(n.path.join(' › '))}"><input type="checkbox" data-category-node="${n.id}" ${selected?'checked':''} ${draft.busy||!count&&!selected?'disabled':''}><span>${escapeHtml(nativeCategoryName(n))}</span></label><span class="category-node-count" title="${nativeCount(n.records)} ${tx('条库记录')}">${nativeCount(count)}</span></div>${open?ui`<label class="category-minimum">子类最低可用数<input type="number" min="0" max="1000000" data-category-minimum="${n.id}" value="${draft.minimum.get(n.id)||0}"></label><div class="category-children">${branch(n.id)}</div>`:''}</li>`;
  }).join('')+'</ul>';
 }
 return branch(root)||ui`<p>没有匹配的分类</p>`;
}
function renderCategoryPicker(){
 const draft=categorySelection,{byId}=categoryNodes(),previous=categoryPicker.querySelector('.category-scroll')?.scrollTop||0;
 const roots=corpusTaxonomyTree.nodes.filter(n=>n.depth===1);
 const selected=[...draft.nodes].map(id=>byId.get(id)).filter(Boolean);
 setUiHtml(categoryPicker,()=>ui`<header><h2>选择分类</h2><button type="button" class="icon-button" data-taxonomy-picker="close" aria-label="关闭">×</button></header>
 <div class="category-presets">
  <label>常用选择<select id="category-preset"><option value="">选择预设</option><option value="broad">论文大类</option><option value="fine">论文细类</option><option value="families">八个常用家族</option></select></label>
  <button class="quiet" data-taxonomy-picker="clear">清空</button>
 </div>
 <div class="category-filter"><label>查找类别<input type="search" id="category-search" placeholder="类别或烷型" value="${escapeHtml(draft.search)}"></label><div><b>${escapeHtml(tx(variants[state.variant]))}</b><span>可抽取参考数</span></div></div>
 <div class="category-scroll">${categoryRows()}</div>
 <div class="category-summary"><span>已选 ${selected.length} 类</span><div>${selected.map(n=>ui`<button type="button" class="category-chip" data-taxonomy-picker="remove" data-node="${n.id}" title="${escapeHtml(n.path.join(' › '))}">${escapeHtml(nativeCategoryName(n))} ×</button>`).join('')}</div></div>
 <div class="category-remainder"><label><input id="category-other" type="checkbox" ${draft.other?'checked':''}>加入其余已知类别</label>${draft.other?ui`<label>比较范围<select id="category-domain"><option value="">全部分类</option>${roots.map(n=>`<option value="${n.id}" ${draft.domain===n.id?'selected':''}>${escapeHtml(nativeCategoryName(n))}</option>`).join('')}</select></label>`:''}</div>
 ${draft.error?`<p class="category-error" role="alert">${escapeHtml(uiMessage(draft.error))}</p>`:''}
 <footer><small>${selected.some(n=>selected.some(p=>p.id===n.parent||p.path.every((v,k)=>n.path[k]===v)&&p.depth<n.depth))?tx('同一分子命中父类与子类时归入所选子类。'):''}</small><div><button data-taxonomy-picker="close">取消</button><button class="primary" data-taxonomy-picker="apply" ${draft.busy||selected.length<(draft.other?1:2)?'disabled':''}>${draft.busy?tx('正在应用…'):tx('应用分类')}</button></div></footer>`);
 categoryPicker.querySelector('.category-scroll').scrollTop=previous;
}
async function openCategoryPicker(){
 const d=dataset(),source=scopeSource(d),info=source?.corpus_task,token=workspaceIntent;
 if(!info?.taxonomy_nodes)return;
 const response=corpusTaxonomyTree||await api('/api/corpus/taxonomy');
 if(token!==workspaceIntent||dataset()!==d)return;
 corpusTaxonomyTree=response;
 const choices=d.comparison?d.comparison.focus:state.selected;
 const selected=choices.map(id=>info.taxonomy_nodes[id]).filter(Boolean);
 categorySelection={nodes:new Set(selected),expanded:new Set(),minimum:categoryMinimumByParent,search:'',other:!!(d.comparison||info.taxonomy_other),
                    domain:info.taxonomy_definition.domain||'',busy:false,error:''};
 renderCategoryPicker();
 if(!categoryPicker.open)categoryPicker.showModal();
}
async function applyCategoryPicker(){
 const draft=categorySelection;
 if(draft.busy)return;
 const intent=workspaceIntent,step=state.step,mode=state.mode;
 const settings={variant:state.variant,estimators:state.estimators,model_id:selectedModelId(),feature_recipe:state.feature_recipe,
                 probability_method:state.probability_method,decision:state.decision};
 const limit=manualContextCount();
 draft.busy=true;draft.error='';renderCategoryPicker();
 try{
  const response=await api('/api/corpus/taxonomy-task',{nodes:[...draft.nodes],domain:draft.other?draft.domain:'',other:draft.other});
  if(categorySelection!==draft||!categoryPicker.open||workspaceIntent!==intent)return;
  const bootstrap=await api('/api/bootstrap');
  if(categorySelection!==draft||!categoryPicker.open||workspaceIntent!==intent)return;
  state.boot=bootstrap;
  categoryPicker.close();
  await setDataset(response.case,{librarySettings:settings,contextPerClass:limit,step,mode});
 }catch(error){
  draft.error=error.message;
 }finally{
  draft.busy=false;
  if(categoryPicker.open&&categorySelection===draft)renderCategoryPicker();
 }
}
document.addEventListener('click',async event=>{
 const button=event.target.closest('[data-taxonomy-picker]');
 if(!button||button.disabled)return;
 const action=button.dataset.taxonomyPicker,node=button.dataset.node,draft=categorySelection;
 try{
  if(action==='open')return await openCategoryPicker();
  if(action==='close'){categoryPicker.close();return;}
  if(!draft||draft.busy)return;
  if(action==='apply')return await applyCategoryPicker();
  if(action==='expand')draft.expanded[draft.expanded.has(node)?'delete':'add'](node);
  if(action==='remove')draft.nodes.delete(node);
  if(action==='clear')draft.nodes.clear();
  draft.error='';
  renderCategoryPicker();
 }catch(error){notify(error.message);}
});
categoryPicker.addEventListener('change',event=>{
 const draft=categorySelection,el=event.target;
 if(draft.busy)return;
 if(el.dataset.categoryNode){
  if(el.checked&&draft.nodes.size>=584){el.checked=false;notify(tx('单次最多 584 类'));return;}
  draft.nodes[el.checked?'add':'delete'](el.dataset.categoryNode);
 }else if(el.id==='category-preset'){
  if(!el.value)return;
  draft.nodes=new Set(corpusTaxonomyTree.presets[el.value]);
  draft.other=el.value==='fine';
  draft.domain='';
 }else if(el.id==='category-other'){
  draft.other=el.checked;
 }else if(el.id==='category-domain'){
  draft.domain=el.value;
 }else return;
 draft.error='';
 renderCategoryPicker();
});
categoryPicker.addEventListener('input',event=>{
 const field=event.target;
 if(categorySelection.busy)return;
 if(field.dataset.categoryMinimum){
  const id=field.dataset.categoryMinimum;
  categorySelection.minimum.set(id,Math.min(1000000,Math.max(0,Math.trunc(Number(field.value)||0))));
  field.closest('.category-minimum').nextElementSibling.innerHTML=categoryRows(id);
  return;
 }
 if(field.id!=='category-search')return;
 categorySelection.search=field.value;
 const tree=categoryPicker.querySelector('.category-scroll');
 tree.innerHTML=categoryRows();tree.scrollTop=0;
});

function confirmReferenceShortage(){
 const shortages=state.preview?.execution_budget?.shortages||{};
 const multi=isMultilabel();
 const rows=Object.entries(shortages).flatMap(([target,items])=>Object.entries(items).map(([id,row])=>({
  ...row,label:multi?`${classLabel(target)} · ${tx(id==='positive'?'含有':'不含')}`:classLabel(id)
 })));
 if(!rows.length)return Promise.resolve(true);
 if(categoryShortage.open)return Promise.resolve(false);
 setUiHtml(categoryShortage,()=>ui`<form method="dialog"><header><h2>部分参考数不足</h2></header>
 <div class="category-shortage-list"><table><thead><tr><th>${multi?tx('结构'):tx('类别')}</th><th>设定</th><th>可用</th></tr></thead><tbody>
 ${rows.map(row=>`<tr><th>${escapeHtml(row.label)}</th><td>${nativeCount(row.requested)}</td><td>${nativeCount(row.available)}</td></tr>`).join('')}
 </tbody></table></div><footer><button value="edit" autofocus>返回调整</button><button class="primary" value="continue">取全部可用并继续</button></footer></form>`);
 categoryShortage.returnValue='';
 const confirmed=new Promise(resolve=>categoryShortage.addEventListener('close',()=>resolve(categoryShortage.returnValue==='continue'),{once:true}));
 categoryShortage.showModal();
 return confirmed;
}

document.addEventListener('pfn-locale-change',()=>{if(categoryPicker.open)renderCategoryPicker();});
