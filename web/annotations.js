/* UI_LOCALE_V1 */
'use strict';
// Category paths organize explicit labels; selecting a branch never adds a parent output.
const annotation={key:'',catalog:null,error:'',loading:false,epoch:0,drafts:{}};
function annotationKey(){return JSON.stringify([lib.snapshot,lib.labelField]);}
function annotationDraft(){return annotation.drafts[annotationKey()]||{selected:[],branch:[],search:'',page:0};}
function annotationState(){return annotation.drafts[annotationKey()]??=( {selected:[],branch:[],search:'',page:0,history:[]} );}
function restoreAnnotationDraft(saved){
 const drafts=saved.annotationDrafts;
 if(!drafts||typeof drafts!=='object'||Array.isArray(drafts))return;
 for(const [key,value] of Object.entries(drafts).slice(0,64)){
  try{const parts=JSON.parse(key);if(!Array.isArray(parts)||parts.length!==2||parts.some(x=>typeof x!=='string'))continue;}catch{continue;}
  if(!value||!Array.isArray(value.selected)||value.selected.some(x=>typeof x!=='string')||value.selected.length>584)continue;
  annotation.drafts[key]={selected:[...new Set(value.selected)],branch:Array.isArray(value.branch)&&value.branch.every(x=>typeof x==='string')?value.branch.slice(0,8):[],search:String(value.search||'').slice(0,200),comparisonDomain:Array.isArray(value.comparisonDomain)&&value.comparisonDomain.every(c=>typeof c==='string')?value.comparisonDomain.slice(0,584):null,page:0,history:[]};
 }
}
function savedAnnotationDrafts(){return Object.fromEntries(Object.entries(annotation.drafts).map(([key,d])=>[key,{selected:d.selected,branch:d.branch,search:d.search,comparisonDomain:d.comparisonDomain||null}]));}
function annotationCatalog(){return annotation.key===annotationKey()?annotation.catalog:null;}
function annotationTargets(){return [...annotationDraft().selected];}
function annotationCanCompile(){
 const catalog=annotationCatalog(),selected=annotationTargets();
 const domain=annotationDraft().comparisonDomain;
 return !!catalog?.ready&&selected.length>=(domain?1:2)&&selected.length<=584&&selected.every(id=>catalog.classes.some(c=>c.id===id&&c.rows.context>0))&&(!domain||(domain.length>selected.length&&selected.every(id=>domain.includes(id))&&domain.every(id=>catalog.classes.some(c=>c.id===id))));
}

function annotationComparisonControls(){
 const d=annotationDraft(),catalog=annotationCatalog();if(!catalog)return '';
 const all=catalog.classes.map(c=>c.id),branch=catalog.classes.filter(c=>withinAnnotationBranch(c,d.branch)).map(c=>c.id),domain=d.comparisonDomain;
 const mode=!domain?'exclude':JSON.stringify(domain)===JSON.stringify(all)?'all':JSON.stringify(domain)===JSON.stringify(branch)?'branch':'saved';
 return ui`<section class="annotation-comparison"><label>比较方式<select id="annotation-comparison"><option value="exclude" ${mode==='exclude'?'selected':''}>只在所选类别之间判断</option><option value="all" ${mode==='all'?'selected':''}>目标与全部已知类别中的其余类比较</option>${d.branch.length?ui`<option value="branch" ${mode==='branch'?'selected':''}>目标与当前分支内的其余类比较</option>`:''}${mode==='saved'?tx('<option value="saved" selected>已保存的明确范围</option>'):''}</select></label>${domain?ui`<p>范围已固定为 ${domain.length} 个源类别，浏览其他分支不会改变比较范围。</p><details><summary>查看其余类的组成 · ${domain.filter(c=>!d.selected.includes(c)).length} 类</summary><div class="scope-class-list">${domain.filter(c=>!d.selected.includes(c)).map(c=>`<div>${escapeHtml(annotationName(c))}</div>`).join('')}</div></details>${!d.selected.every(c=>domain.includes(c))?tx('<p class="error">所选目标超出比较范围，请重新选择范围。</p>'):domain.length<=d.selected.length?tx('<p class="error">范围内没有其余类别，请扩大比较范围或返回普通类别任务。</p>'):''}`:tx('<p>未选类别排除；缺失标签始终排除。</p>')}</section>`;
}
function annotationName(id){
 const aliases={'Alkaloids':tx('生物碱'),'Amino acids and Peptides':tx('氨基酸与肽'),'Carbohydrates':tx('碳水化合物'),'Fatty acids':tx('脂肪酸'),'OTHER':tx('其他'),'Polyketides':tx('聚酮类'),'Shikimates and Phenylpropanoids':tx('莽草酸与苯丙烷类'),'Terpenoids':tx('萜类'),
  'Terpenoids__Steroids__Androstane_steroids':tx('雄甾烷甾体'),'Terpenoids__Steroids__Cardenolides':tx('强心甾烯内酯'),'Terpenoids__Steroids__Cholestane_steroids':tx('胆甾烷甾体')};
 if(Object.hasOwn(aliases,id))return aliases[id];
 const leaf=id.includes('__')?id.split('__').at(-1).replaceAll('_',' '):id;return leaf||id;
}
function annotationSummary(){
 const selected=annotationTargets();
 return ui`<li class="annotation-summary-label">${escapeHtml(lib.labelField||tx('尚未选择标签字段'))} · ${selected.length} 类</li>${selected.map((id,index)=>ui`<li><span title="${escapeHtml(id)}">${escapeHtml(annotationName(id))}</span><button data-action="annotation-remove" data-value="${index}" aria-label="移除${escapeHtml(annotationName(id))}">×</button></li>`).join('')}`;
}
async function loadAnnotationCatalog(force=false){
 if(lib.mode!=='annotation'||!lib.snapshot||!lib.labelField)return;
 const key=annotationKey();if(!force&&annotation.key===key)return;
 const epoch=++annotation.epoch;annotation.key=key;annotation.catalog=null;annotation.error='';annotation.loading=true;
 try{
  const catalog=await api(`/api/annotation-catalog?snapshot_id=${encodeURIComponent(lib.snapshot)}&field=${encodeURIComponent(lib.labelField)}`);
  if(epoch!==annotation.epoch||key!==annotationKey())return;
  annotation.catalog=catalog;
  const d=annotationState(),ids=new Set(catalog.classes.map(c=>c.id));
  d.selected=d.selected.filter(id=>ids.has(id));
  if(d.branch.length&&!catalog.classes.some(c=>withinAnnotationBranch(c,d.branch)))d.branch=[];
 }catch(error){if(epoch===annotation.epoch&&key===annotationKey())annotation.error=error.message;}
 finally{if(epoch===annotation.epoch){annotation.loading=false;if(state.view==='library'&&lib.mode==='annotation')render();}}
}
function annotationChange(update){
 const d=annotationState(),next=update(d.selected);
 if(next.length>584){lib.error=tx('当前一次分类任务最多选择584类，请缩小范围。原选择已保留。');render();return;}
 d.history??=[];d.history.push([...d.selected]);if(d.history.length>20)d.history.shift();
 d.selected=next;d.page=0;lib.report=null;lib.error='';render();
}
function withinAnnotationBranch(c,path){return path.every((part,i)=>c.path[i]===part);}
function annotationVisible(){
 const catalog=annotationCatalog(),d=annotationState(),query=d.search.trim().toLowerCase();
 return (catalog?.classes||[]).filter(c=>withinAnnotationBranch(c,d.branch)&&[c.id,annotationName(c.id),...c.path].join(' ').toLowerCase().includes(query));
}
function renderAnnotationBrowser(){
 if(!lib.snapshot||!lib.labelField)return tx('<section class="annotation-form"><h2>选择监督标签字段</h2><p>先选择带明确类别标签的参考快照。</p></section>');
 void loadAnnotationCatalog();
 const catalog=annotationCatalog(),d=annotationState(),fields=activeSnapshot()?.report.label_fields||[];
 const heading=ui`<section class="annotation-field"><label for="annotation-field">监督标签字段</label><select id="annotation-field">${fields.map(f=>`<option value="${escapeHtml(f)}" ${f===lib.labelField?'selected':''}>${escapeHtml(f)}</option>`).join('')}</select><span>所选类别之间分类 · 范围外记录排除</span></section>${renderCategoryLayoutControls(catalog)}`;
 if(!catalog)return `${heading}<div class="default-status" role="status">${annotation.loading?tx('正在读取已准备的类别目录…'):ui`${escapeHtml(uiMessage(annotation.error||tx('类别目录尚未就绪')))}<br><button class="text-button" data-action="annotation-retry">重新检查</button>`}</div>`;
 const branches=new Map();for(const c of catalog.classes)for(let n=1;n<=c.path.length;n++){const path=c.path.slice(0,n);branches.set(JSON.stringify(path),path);}
 const nodes=[[],...[...branches.values()].sort((a,b)=>{
  for(let i=0;i<Math.min(a.length,b.length);i++){const order=a[i].localeCompare(b[i]);if(order)return order;}
  return a.length-b.length;
 })];
 const visible=annotationVisible(),pages=Math.max(1,Math.ceil(visible.length/24));d.page=Math.min(d.page,pages-1);
 const page=visible.slice(d.page*24,(d.page+1)*24);
 const rows=d.selected.reduce((sum,id)=>sum+(catalog.classes.find(c=>c.id===id)?.rows.context||0),0);
 return ui`${heading}${annotationComparisonControls()}<div class="annotation-workspace"><nav class="annotation-branches" aria-label="类别分支"><header><strong>分类目录</strong><span>${catalog.classes.length} 类</span></header>${nodes.map(path=>{const children=catalog.classes.filter(c=>withinAnnotationBranch(c,path)),count=children.filter(c=>d.selected.includes(c.id)).length;return `<button data-action="annotation-branch" data-value="${encodeURIComponent(JSON.stringify(path))}" class="annotation-depth-${Math.max(0,path.length-1)} ${JSON.stringify(path)===JSON.stringify(d.branch)?'current':''}" aria-pressed="${JSON.stringify(path)===JSON.stringify(d.branch)}"><span>${escapeHtml(path.at(-1)||tx('全部类别'))}</span><small>${count?count+' / ':''}${children.length}</small></button>`}).join('')}<p>${branches.size?tx('路径来自参考库声明；查看分支不会改变已选类别。'):tx('当前字段未提供分类路径，可直接选择类别；导入文件可声明父类分支。')}</p></nav><section class="annotation-results"><header><div><h2>${escapeHtml(d.branch.at(-1)||tx('选择预测类别'))}</h2><p>查看Context结构示例，勾选要区分的类别</p></div><button data-action="annotation-add-branch">${d.branch.length?tx('加入该分支全部'):tx('加入全部类别')}</button></header><div class="annotation-search"><input id="annotation-search" type="search" placeholder="搜索名称、ID或分类路径" value="${escapeHtml(d.search)}" aria-label="搜索已有类别"><span>${visible.length} 项</span></div><div class="annotation-selection-tools"><strong>已选 ${d.selected.length} 类 <span>· ${rows} 条Context参考</span></strong><div><button class="text-button" data-action="annotation-add-visible">加入当前结果</button><button class="text-button" data-action="annotation-remove-visible">移除当前结果</button><button class="text-button" data-action="annotation-clear">清空</button><button class="text-button" data-action="annotation-undo" ${d.history?.length?'':'disabled'}>撤销</button></div></div><div class="annotation-class-grid">${page.map(c=>ui`<article class="annotation-class ${d.selected.includes(c.id)?'selected':''}"><label for="annotation-class-${catalog.classes.indexOf(c)}"><span class="annotation-image"><img loading="lazy" src="/api/annotation-image?snapshot_id=${encodeURIComponent(lib.snapshot)}&field=${encodeURIComponent(lib.labelField)}&class_id=${encodeURIComponent(c.id)}&ui_locale=${uiState.locale}" alt="${escapeHtml(c.id)}的Context参考结构"></span><span class="annotation-class-name"><input id="annotation-class-${catalog.classes.indexOf(c)}" type="checkbox" data-annotation-class="${escapeHtml(c.id)}" ${d.selected.includes(c.id)?'checked':''}><b>${escapeHtml(annotationName(c.id))}</b></span></label><div class="annotation-class-info"><span class="annotation-class-path">${escapeHtml(c.path.join(' / ')||tx('未分组'))}</span><span>Context ${c.rows.context} 条 / ${c.groups.context} 组</span><small title="${escapeHtml(c.id)}">${escapeHtml(c.id)}</small>${!c.rows.context?tx('<em>缺少Context，不能预测此类</em>'):''}</div></article>`).join('')||tx('<p class="annotation-empty">当前分支没有匹配结果。其他分支中的选择仍保留。</p>')}</div>${pages>1?ui`<div class="target-pagination"><button data-action="annotation-page" data-value="${d.page-1}" ${d.page?'':'disabled'}>上一页</button><span>${d.page+1} / ${pages}</span><button data-action="annotation-page" data-value="${d.page+1}" ${d.page+1<pages?'':'disabled'}>下一页</button></div>`:''}<p class="annotation-footnote">结构是该类的已知Context实例，不是类别唯一结构。缺少标签的 ${catalog.unknown_rows} 条记录不参与此字段的分类。</p></section></div>${d.selected.length===1&&!d.comparisonDomain?tx('<div class="default-status">再选择至少一个类别，定义这些类别之间的分类任务。</div>'):''}`;
}
Object.assign(libraryActions,{
 'annotation-retry':()=>loadAnnotationCatalog(true),
 'annotation-branch':value=>{const d=annotationState();d.branch=JSON.parse(decodeURIComponent(value));d.page=0;render();},
 'annotation-add-branch':()=>annotationChange(selected=>[...new Set([...selected,...(annotationCatalog()?.classes||[]).filter(c=>withinAnnotationBranch(c,annotationState().branch)).map(c=>c.id)])]),
 'annotation-add-visible':()=>annotationChange(selected=>[...new Set([...selected,...annotationVisible().map(c=>c.id)])]),
 'annotation-remove-visible':()=>annotationChange(selected=>selected.filter(id=>!annotationVisible().some(c=>c.id===id))),
 'annotation-clear':()=>annotationChange(()=>[]),
 'annotation-undo':()=>{const d=annotationState();if(d.history?.length)d.selected=d.history.pop();lib.error='';lib.report=null;render();},
 'annotation-remove':value=>annotationChange(selected=>selected.filter((_,i)=>i!==Number(value))),
 'annotation-page':value=>{annotationState().page=Math.max(0,Number(value));render();}
});
document.addEventListener('input',event=>{if(event.target.id==='annotation-search'){annotationState().search=event.target.value;annotationState().page=0;render();}});
document.addEventListener('change',event=>{if(event.target.id==='annotation-comparison'){const d=annotationState();d.comparisonDomain=event.target.value==='exclude'?null:annotationCatalog().classes.filter(c=>event.target.value==='all'||withinAnnotationBranch(c,d.branch)).map(c=>c.id);lib.report=null;lib.error='';render();}});
document.addEventListener('change',event=>{if(event.target.dataset.annotationClass!==undefined){const id=event.target.dataset.annotationClass;annotationChange(selected=>event.target.checked?[...new Set([...selected,id])]:selected.filter(c=>c!==id));}});
