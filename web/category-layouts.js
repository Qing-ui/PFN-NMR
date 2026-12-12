/* UI_LOCALE_V1 */
'use strict';
const categoryEditor={epoch:0,request:0,source:null,profile:null,paths:{},folders:[],selected:[],history:[],mode:'all',path:[],search:'',folderSearch:'',page:0,folderPage:0,busy:false,error:'',dirty:false,draftError:false,onlySelected:false,saveKey:null,drafts:new Map()};
const categoryDraftKey='pfn-category-layout-draft-v1';
function categoryVersionLabel(number){return ui`目录版本 ${number}`;}
function categoryLayoutSourceFact(d){return d.annotation_layout?ui`<p class="analysis-help">分类目录第 ${d.annotation_layout.number} 版已绑定本任务。目录只组织类别，后续整理不会改变这次选择或原标签。</p>`:'';}
function renderCategoryLayoutControls(catalog){
 if(!catalog)return '';
 return ui`<div class="category-layout-controls"><div><b>${catalog.layout_ref?ui`分类目录版本 ${catalog.layout_ref.number}`:tx('原始导入目录')}</b><span>分支只组织已有类别，不生成新的监督标签。</span></div><button data-action="category-layout-open">整理分类目录</button></div>`;
}
function categorySourceKey(){return JSON.stringify([lib.scope,lib.snapshot,lib.labelField]);}
function categoryCurrent(epoch,request){return $('#category-layout-dialog').open&&epoch===categoryEditor.epoch&&(request==null||request===categoryEditor.request)&&categoryEditor.source?.key===categorySourceKey();}
function categoryPrefix(path,prefix){return prefix.every((v,i)=>path[i]===v);}
function categoryPathKey(path){return JSON.stringify(path);}
function categoryDraftSlot(){return categoryDraftKey+':'+categoryEditor.source.key;}
function categoryCopy(){return {paths:{...categoryEditor.paths},folders:categoryEditor.folders.map(p=>[...p]),mode:categoryEditor.mode,path:[...categoryEditor.path],form:{...categoryEditor.form}};}
function categoryPathValid(p){return Array.isArray(p)&&p.length<=8&&p.every(s=>typeof s==='string'&&s.trim()&&s.length<=100);}
function categoryValidate(paths,folders){
 const classes=categoryEditor.profile.catalog.classes;
 if(!paths||typeof paths!=='object'||Array.isArray(paths)||Object.keys(paths).length!==classes.length||classes.some(c=>!Object.hasOwn(paths,c.id)||!categoryPathValid(paths[c.id]))||!Array.isArray(folders)||folders.length>20000||folders.some(p=>!p.length||!categoryPathValid(p)))throw Error(tx('目录备份与当前类别不一致，或路径超出范围。'));
}
function categoryRemember(){
 const e=categoryEditor;if(!e.profile||!e.source||!e.dirty)return;
 const value={workspace:lib.scope,source:e.source,base_catalog_hash:e.profile.document.base_catalog_hash,expected_revision:e.profile.head_revision,paths:e.paths,folders:e.folders};e.drafts.delete(e.source.key);e.drafts.set(e.source.key,JSON.stringify(value));while(e.drafts.size>8)e.drafts.delete(e.drafts.keys().next().value);
 try{const data=JSON.stringify(value);if(new Blob([data]).size>2*1024*1024)throw Error();sessionStorage.setItem(categoryDraftSlot(),data);e.draftError=false;}catch{e.draftError=true;}
}
function categoryChange(update){
 if(categoryEditor.busy)return;const old=categoryCopy();categoryEditor.request++;
 try{update();categoryValidate(categoryEditor.paths,categoryEditor.folders);categoryEditor.history.push(old);if(categoryEditor.history.length>20)categoryEditor.history.shift();categoryEditor.dirty=true;categoryEditor.error='';categoryEditor.saveKey=null;categoryRemember();}
 catch(error){Object.assign(categoryEditor,old);categoryEditor.error=error.message;}
 renderCategoryEditor();
}
function categoryFolders(){
 const found=new Map();for(const p of [...Object.values(categoryEditor.paths),...categoryEditor.folders])for(let n=1;n<=p.length;n++){const path=p.slice(0,n);found.set(categoryPathKey(path),path);}
 return [...found.values()].sort((a,b)=>{for(let i=0;i<Math.min(a.length,b.length);i++){const value=a[i].localeCompare(b[i],uiLocaleTag());if(value)return value;}return a.length-b.length;});
}
function categoryFiltered(){
 const e=categoryEditor,q=e.search.trim().toLocaleLowerCase(),selected=new Set(e.selected);
 return e.profile.catalog.classes.filter(c=>{const p=e.paths[c.id];return (e.mode==='all'||e.mode==='ungrouped'&&!p.length||e.mode==='folder'&&categoryPrefix(p,e.path))&&(!e.onlySelected||selected.has(c.id))&&(!q||[c.id,annotationName(c.id),...p].join(' ').toLocaleLowerCase().includes(q));});
}
function categoryTree(){
 const e=categoryEditor,folders=categoryFolders(),q=e.folderSearch.trim().toLocaleLowerCase();
 const children=folders.filter(p=>p.length===e.path.length+1&&categoryPrefix(p,e.path)&&(!q||p.at(-1).toLocaleLowerCase().includes(q)));
 const pages=Math.max(1,Math.ceil(children.length/30));e.folderPage=Math.min(e.folderPage,pages-1);
 const counts=new Map();let ungrouped=0;for(const p of Object.values(e.paths)){if(!p.length)ungrouped++;for(let i=1;i<=p.length;i++){const key=categoryPathKey(p.slice(0,i));counts.set(key,(counts.get(key)||0)+1);}}
 return ui`<nav class="category-folder-tree" aria-label="分类目录分支"><h3>浏览分支</h3><button data-action="category-root" data-value="all" class="${e.mode==='all'?'active':''}">全部类别 <span>${e.profile.catalog.classes.length}</span></button><button data-action="category-root" data-value="ungrouped" class="${e.mode==='ungrouped'?'active':''}">未分组 <span>${ungrouped}</span></button>${e.path.length?ui`<div class="category-ancestor"><button data-action="category-up">↑ 返回上一级</button><b>${escapeHtml(e.path.join(' / '))}</b></div>`:''}<label class="category-folder-search"><span>查找当前层分支</span><input id="category-folder-search" type="search" value="${escapeHtml(e.folderSearch)}"></label><div class="category-child-folders">${children.slice(e.folderPage*30,(e.folderPage+1)*30).map(p=>`<button data-action="category-folder" data-value="${encodeURIComponent(categoryPathKey(p))}"><span>▱ ${escapeHtml(p.at(-1))}</span><small>${counts.get(categoryPathKey(p))||0}</small></button>`).join('')||tx('<p>这一层还没有子分支。</p>')}</div>${pages>1?ui`<div class="category-pages"><button data-action="category-folder-page" data-value="${e.folderPage-1}" ${!e.folderPage?'disabled':''}>上一页</button><span>${e.folderPage+1} / ${pages}</span><button data-action="category-folder-page" data-value="${e.folderPage+1}" ${e.folderPage+1>=pages?'disabled':''}>下一页</button></div>`:''}<div class="category-folder-editor"><label for="category-new-folder">${e.path.length?tx('在当前分支下新建'):tx('新建一级分支')}</label><input id="category-new-folder" maxlength="100" placeholder="输入分支名称" value="${escapeHtml(e.form.newName)}"><button data-action="category-add-folder" ${e.path.length>=8?'disabled':''}>添加分支</button>${e.path.length?ui`<label for="category-rename-folder">当前分支名称</label><input id="category-rename-folder" maxlength="100" value="${escapeHtml(e.form.renameName)}"><button data-action="category-rename-folder">重命名分支</button><button data-action="category-delete-folder" class="text-button">删除分支并移回未分组</button>`:''}</div></nav>`;
}
function categoryCards(){
 const e=categoryEditor,visible=categoryFiltered(),pages=Math.max(1,Math.ceil(visible.length/24));e.page=Math.min(e.page,pages-1);
 return ui`<section class="category-class-browser"><header><div><h3>${e.mode==='all'?tx('全部类别'):e.mode==='ungrouped'?tx('未分组'):escapeHtml(e.path.join(' / '))}</h3><p>勾选类别，再选择目标分支并归入；浏览分支不改变选择。</p></div><button data-action="category-select-visible">勾选筛选结果</button></header><div class="category-class-search"><input id="category-class-search" type="search" placeholder="搜索类别或当前路径" value="${escapeHtml(e.search)}"><label><input id="category-only-selected" type="checkbox" ${e.onlySelected?'checked':''}>只看已勾选</label><span>${visible.length} 类</span></div><div class="category-selection-bar"><b>已勾选 ${e.selected.length} 类</b><div><button data-action="category-assign" ${!e.selected.length||e.mode!=='folder'?'disabled':''}>归入当前分支</button><button data-action="category-ungroup" ${!e.selected.length?'disabled':''}>移回未分组</button><button data-action="category-clear" ${!e.selected.length?'disabled':''}>清空勾选</button></div></div><div class="category-class-grid">${visible.slice(e.page*24,(e.page+1)*24).map(c=>`<article class="${e.selected.includes(c.id)?'selected':''}"><label><span class="category-structure"><img loading="lazy" src="/api/annotation-image?snapshot_id=${encodeURIComponent(e.source.snapshot_id)}&field=${encodeURIComponent(e.source.field)}&class_id=${encodeURIComponent(c.id)}" alt="${escapeHtml(c.id)}${tx('的Context参考结构')}"></span><span class="category-class-label"><input data-category-class="${escapeHtml(c.id)}" type="checkbox" ${e.selected.includes(c.id)?'checked':''}><b>${escapeHtml(annotationName(c.id))}</b></span></label><p title="${escapeHtml(c.id)}">${escapeHtml(c.id)}</p><p>${escapeHtml(e.paths[c.id].join(' / ')||tx('未分组'))}</p><small>Context ${c.rows.context} ${tx('条参考')}</small></article>`).join('')||tx('<p class="category-no-classes">当前条件下没有类别。其他分支中的勾选仍保留，可归入当前分支。</p>')}</div><div class="category-pages"><button data-action="category-class-page" data-value="${e.page-1}" ${!e.page?'disabled':''}>上一页</button><span>第 ${e.page+1} / ${pages} 页</span><button data-action="category-class-page" data-value="${e.page+1}" ${e.page+1>=pages?'disabled':''}>下一页</button></div></section>`;
}
function categoryDialogBody(){
 const e=categoryEditor;
 if(!e.profile)return ui`<p role="status">${e.error?escapeHtml(uiMessage(e.error)):tx('正在读取已准备的类别与目录…')}</p>`;
 const d=e.profile.document;
 return ui`<div class="category-editor-heading"><div><b>${escapeHtml(e.source.name)} · ${escapeHtml(e.source.field)}</b><p>这里只整理已有类别的浏览路径。类别ID、监督标签、NMR和特征保持不变。</p></div><label>读取目录版本<select id="category-layout-version" ${e.busy?'disabled':''}><option value="original" ${!d.revision?'selected':''}>原始导入目录</option>${e.profile.versions.map(v=>`<option value="${v.revision}" ${d.revision===v.revision?'selected':''}>${categoryVersionLabel(v.number)}</option>`).join('')}${d.revision&&!e.profile.versions.some(v=>v.revision===d.revision)?`<option selected value="${d.revision}">${categoryVersionLabel(d.number)}</option>`:''}</select></label></div><div class="category-editor-tools"><button data-action="category-undo" ${!e.history.length||e.busy?'disabled':''}>撤销目录修改</button><button data-action="category-latest" ${e.busy?'disabled':''}>读取最新目录</button><button data-action="category-export" ${e.busy?'disabled':''}>导出当前目录</button><button data-action="category-import" ${e.busy?'disabled':''}>载入目录备份</button><span>${e.dirty?tx('有未保存的目录修改'):tx('正在查看已保存的目录')}</span></div><div class="category-editor-layout">${categoryTree()}${categoryCards()}</div>${e.error?`<div class="error-box" role="alert">${escapeHtml(uiMessage(e.error))}</div>`:''}${e.draftError?tx('<p class="error-box">浏览器未能保存目录草稿，请先导出当前目录备份。</p>'):''}${e.source.key!==categorySourceKey()?tx('<p class="error-box">当前参考或标签字段已变化，请关闭后在目标字段重新打开。</p>'):''}<footer class="category-editor-footer"><div><b>${e.busy?tx('正在保存不可变目录版本…'):tx('保存后用于类别浏览；已勾选的预测类别保留。')}</b><p>日常选择复用已有标签和特征索引。旧任务保留其目录版本。</p></div><button class="primary" data-action="category-save" ${e.busy||!e.dirty||e.source.key!==categorySourceKey()?'disabled':''}>保存目录新版本</button></footer>`;
}
function renderCategoryEditor(){
 const e=categoryEditor,scrolls=['category-folder-tree','category-class-browser'].map(cls=>({cls,top:$('#category-layout-dialog .'+cls)?.scrollTop||0})),active=document.activeElement,focus=active?.id,range=typeof active?.selectionStart==='number'?[active.selectionStart,active.selectionEnd]:null,selectedClass=active?.dataset.categoryClass;
 setUiHtml($('#category-layout-content'),categoryDialogBody);
 if(e.busy)$('#category-layout-content')?.querySelectorAll('button,input,select').forEach(node=>node.disabled=true);
 if(focus?.startsWith('category-')){const node=$('#'+focus);node?.focus({preventScroll:true});if(range&&node?.setSelectionRange)node.setSelectionRange(...range);}else if(selectedClass)$('#category-layout-dialog [data-category-class="'+CSS.escape(selectedClass)+'"]')?.focus({preventScroll:true});for(const s of scrolls){const node=$('#category-layout-dialog .'+s.cls);if(node)node.scrollTop=s.top;}
}
function categoryAdopt(profile){
 const e=categoryEditor;e.profile=profile;e.paths={...profile.document.paths};e.folders=profile.document.folders.map(p=>[...p]);e.mode='all';e.path=[];e.page=0;e.folderPage=0;e.error='';e.dirty=false;e.saveKey=null;e.form={newName:'',renameName:''};
}
async function openCategoryEditor(){
 const catalog=annotationCatalog();if(!catalog)return;const e=categoryEditor;e.epoch++;e.request++;e.busy=true;e.profile=null;e.error='';e.history=[];e.selected=[];e.search='';e.folderSearch='';e.onlySelected=false;
 e.source={key:categorySourceKey(),snapshot_id:lib.snapshot,field:lib.labelField,name:activeSnapshot()?.name||''};
 $('#category-layout-dialog').showModal();renderCategoryEditor();const epoch=e.epoch,request=e.request;
 try{const profile=await api('/api/category-layout?snapshot_id='+encodeURIComponent(e.source.snapshot_id)+'&field='+encodeURIComponent(e.source.field)+'&revision='+(catalog.layout_ref?.revision||'original'));
  if(!categoryCurrent(epoch,request))return;categoryAdopt(profile);
  try{const draft=JSON.parse(e.drafts.get(e.source.key)||sessionStorage.getItem(categoryDraftSlot())||'null');if(draft?.workspace===lib.scope&&draft.source?.key===e.source.key&&draft.base_catalog_hash===profile.document.base_catalog_hash){categoryValidate(draft.paths,draft.folders);e.paths=draft.paths;e.folders=draft.folders;e.profile.head_revision=draft.expected_revision;e.dirty=true;}}catch{}
 }catch(error){if(categoryCurrent(epoch,request))e.error=error.message;}
 finally{if(categoryCurrent(epoch,request)){e.busy=false;renderCategoryEditor();}}
}
async function loadCategoryVersion(revision){
 const e=categoryEditor,epoch=e.epoch,request=++e.request,old=categoryCopy();e.busy=true;renderCategoryEditor();
 try{const profile=await api('/api/category-layout?snapshot_id='+encodeURIComponent(e.source.snapshot_id)+'&field='+encodeURIComponent(e.source.field)+(revision?'&revision='+encodeURIComponent(revision):''));if(!categoryCurrent(epoch,request))return;
  categoryAdopt(profile);e.history.push(old);e.dirty=profile.document.revision!==profile.head_revision;if(!e.dirty){e.drafts.delete(e.source.key);try{sessionStorage.removeItem(categoryDraftSlot());}catch{}}categoryRemember();
 }catch(error){if(categoryCurrent(epoch,request))e.error=error.message;}finally{if(categoryCurrent(epoch,request)){e.busy=false;renderCategoryEditor();}}
}
async function saveCategoryEditor(){
 const e=categoryEditor;if(e.busy||!e.dirty||!categoryCurrent(e.epoch))return;
 const epoch=e.epoch,request=++e.request;e.busy=true;e.error='';e.saveKey??=crypto.randomUUID();renderCategoryEditor();
 const body={snapshot_id:e.source.snapshot_id,field:e.source.field,base_catalog_hash:e.profile.document.base_catalog_hash,expected_revision:e.profile.head_revision,request_key:e.saveKey,paths:e.paths,folders:e.folders};
 const sourceKey=e.source.key;
 try{if(new Blob([JSON.stringify(body)]).size>8*1024*1024)throw Error(tx('目录内容超过8 MB，请缩短名称或减少空分支。'));const saved=await api('/api/category-layouts/save',body);if(!categoryCurrent(epoch,request)){
   const same=value=>value?.expected_revision===body.expected_revision&&JSON.stringify(value.paths)===JSON.stringify(body.paths)&&JSON.stringify(value.folders)===JSON.stringify(body.folders);
   try{if(same(JSON.parse(e.drafts.get(sourceKey)||'null')))e.drafts.delete(sourceKey);const slot=categoryDraftKey+':'+sourceKey;if(same(JSON.parse(sessionStorage.getItem(slot)||'null')))sessionStorage.removeItem(slot);}catch{}
   notify(ui`分类目录第 ${saved.document.number} 版已保存；可重新打开查看。`);return;
  }
  categoryAdopt(saved);e.drafts.delete(e.source.key);try{sessionStorage.removeItem(categoryDraftSlot());}catch{}annotation.epoch++;annotation.key=annotationKey();annotation.catalog=saved.catalog;annotation.loading=false;annotation.error='';
  const draft=annotationState();if(draft.branch.length&&!saved.catalog.classes.some(c=>withinAnnotationBranch(c,draft.branch)))draft.branch=[];
  lib.report=null;saveLibraryDraft();$('#category-layout-dialog').close();render();notify(ui`已保存分类目录第 ${saved.document.number} 版；预测类别选择保持。`);
 }catch(error){if(categoryCurrent(epoch,request))e.error=error.message;}finally{if(categoryCurrent(epoch,request)){e.busy=false;renderCategoryEditor();}}
}
Object.assign(libraryActions,{
 'category-layout-open':openCategoryEditor,
 'category-root':mode=>{Object.assign(categoryEditor,{mode,path:[],page:0,folderPage:0,folderSearch:''});categoryEditor.form.renameName='';renderCategoryEditor();},
 'category-folder':value=>{Object.assign(categoryEditor,{mode:'folder',path:JSON.parse(decodeURIComponent(value)),page:0,folderPage:0,folderSearch:''});categoryEditor.form.renameName=categoryEditor.path.at(-1)||'';renderCategoryEditor();},
 'category-up':()=>{categoryEditor.path=categoryEditor.path.slice(0,-1);categoryEditor.mode=categoryEditor.path.length?'folder':'all';categoryEditor.form.renameName=categoryEditor.path.at(-1)||'';categoryEditor.page=0;categoryEditor.folderPage=0;renderCategoryEditor();},
 'category-class-page':value=>{categoryEditor.page=Math.max(0,Number(value));renderCategoryEditor();},
 'category-folder-page':value=>{categoryEditor.folderPage=Math.max(0,Number(value));renderCategoryEditor();},
 'category-clear':()=>{categoryEditor.selected=[];renderCategoryEditor();},
 'category-select-visible':()=>{categoryEditor.selected=[...new Set([...categoryEditor.selected,...categoryFiltered().map(c=>c.id)])];renderCategoryEditor();},
 'category-add-folder':()=>{const name=$('#category-new-folder').value.trim();categoryChange(()=>{if(!name||name.length>100)throw Error(tx('请输入1至100字的分支名称。'));const path=[...categoryEditor.path,name];if(path.length>8||categoryFolders().some(p=>categoryPathKey(p)===categoryPathKey(path)))throw Error(tx('该分支已存在或超过8级，请使用其他名称。'));categoryEditor.folders=[...categoryEditor.folders,path];categoryEditor.path=path;categoryEditor.mode='folder';categoryEditor.form={newName:'',renameName:path.at(-1)};});},
 'category-rename-folder':()=>{const name=$('#category-rename-folder').value.trim(),old=[...categoryEditor.path],next=[...old.slice(0,-1),name];categoryChange(()=>{if(!name||name.length>100||categoryFolders().some(p=>categoryPathKey(p)===categoryPathKey(next)&&categoryPathKey(p)!==categoryPathKey(old)))throw Error(tx('分支名称为空、过长或与现有分支重复。'));const move=p=>categoryPrefix(p,old)?[...next,...p.slice(old.length)]:p;categoryEditor.paths=Object.fromEntries(Object.entries(categoryEditor.paths).map(([id,p])=>[id,move(p)]));categoryEditor.folders=categoryEditor.folders.map(move);categoryEditor.path=next;categoryEditor.form.renameName=next.at(-1);});},
 'category-delete-folder':()=>{const old=[...categoryEditor.path];categoryChange(()=>{categoryEditor.paths=Object.fromEntries(Object.entries(categoryEditor.paths).map(([id,p])=>[id,categoryPrefix(p,old)?[]:p]));categoryEditor.folders=categoryEditor.folders.filter(p=>!categoryPrefix(p,old));categoryEditor.path=old.slice(0,-1);categoryEditor.mode=categoryEditor.path.length?'folder':'all';categoryEditor.form.renameName=categoryEditor.path.at(-1)||'';});},
 'category-assign':()=>categoryChange(()=>{if(categoryEditor.mode!=='folder')return;for(const id of categoryEditor.selected)categoryEditor.paths[id]=[...categoryEditor.path];}),
 'category-ungroup':()=>categoryChange(()=>{for(const id of categoryEditor.selected)categoryEditor.paths[id]=[];}),
 'category-undo':()=>{const previous=categoryEditor.history.pop();if(previous){categoryEditor.request++;Object.assign(categoryEditor,previous);categoryEditor.dirty=true;categoryEditor.error='';categoryEditor.saveKey=null;categoryRemember();renderCategoryEditor();}},
 'category-save':saveCategoryEditor,
 'category-latest':()=>loadCategoryVersion(null),
 'category-export':()=>downloadJson('PFN-NMR-category-layout.json',{format:'PFN-NMR-category-layout',version:1,snapshot_id:categoryEditor.source.snapshot_id,field:categoryEditor.source.field,base_catalog_hash:categoryEditor.profile.document.base_catalog_hash,paths:categoryEditor.paths,folders:categoryEditor.folders}),
 'category-import':()=>$('#category-layout-file').click()
});
document.addEventListener('input',event=>{if(event.target.id==='category-class-search'){categoryEditor.search=event.target.value;categoryEditor.page=0;renderCategoryEditor();}if(event.target.id==='category-folder-search'){categoryEditor.folderSearch=event.target.value;categoryEditor.folderPage=0;renderCategoryEditor();}if(event.target.id==='category-new-folder')categoryEditor.form.newName=event.target.value;if(event.target.id==='category-rename-folder')categoryEditor.form.renameName=event.target.value;});
document.addEventListener('change',async event=>{
 const el=event.target,e=categoryEditor;
 if(el.dataset.categoryClass){const id=el.dataset.categoryClass;if(el.checked){if(!e.selected.includes(id))e.selected.push(id);}else e.selected=e.selected.filter(v=>v!==id);renderCategoryEditor();}
 if(el.id==='category-only-selected'){e.onlySelected=el.checked;e.page=0;renderCategoryEditor();}
 if(el.id==='category-layout-version')await loadCategoryVersion(el.value);
 if(el.id==='category-layout-file'){
  const file=el.files[0],epoch=e.epoch,request=e.request;el.value='';if(!file)return;
  try{if(file.size>8*1024*1024)throw Error(tx('目录备份最多8 MB。'));const value=JSON.parse(await file.text());if(!categoryCurrent(epoch,request))return;
   if(value.format!=='PFN-NMR-category-layout'||value.version!==1||value.snapshot_id!==e.source.snapshot_id||value.field!==e.source.field||value.base_catalog_hash!==e.profile.document.base_catalog_hash)throw Error(tx('目录备份不属于当前参考和标签字段。'));
   categoryValidate(value.paths,value.folders);categoryChange(()=>{e.paths=value.paths;e.folders=value.folders;});
  }catch(error){if(categoryCurrent(epoch,request)){e.error=error.message;renderCategoryEditor();}}
 }
});
document.addEventListener('pfn-locale-change',()=>{if($('#category-layout-dialog').open)renderCategoryEditor();});
$('#category-layout-dialog').addEventListener('close',()=>{if($('#category-layout-dialog').open)return;categoryRemember();categoryEditor.epoch++;categoryEditor.request++;categoryEditor.busy=false;});
