'use strict';
const uiState={locale:'zh',missing:new Set(),messages:new Map(),nodes:new Map(),html:new Map(),staticNodes:[],staticAttributes:[]};
try{if(localStorage.getItem('pfn-ui-locale-v1')==='en')uiState.locale='en';}catch{}
document.documentElement.lang=uiState.locale==='en'?'en':'zh-CN';
const uiHan=/[\u3400-\u9fff]/;
const uiReverse=new Map(Object.entries(UI_EN).filter(([,v])=>v.trim()).map(([k,v])=>[v,k]));
function uiLocaleTag(){return uiState.locale==='en'?'en-GB':'zh-CN';}
function uiCanonical(text){return uiReverse.get(text)??text;}
function uiPart(piece){
 if(uiState.locale!=='en')return piece;
 if(!uiHan.test(piece))return piece;
 const key=piece.trim();if(Object.hasOwn(UI_EN,key))return piece.slice(0,piece.indexOf(key))+UI_EN[key]+piece.slice(piece.indexOf(key)+key.length);
 uiState.missing.add(key);return piece;
}
function tx(value){
 const text=String(value??''),source=uiCanonical(text);
 if(uiState.locale!=='en')return source;
 return source.split(/([<>"'\n])/).map(uiPart).join('');
}
function ui(strings,...values){
 let result='';
 for(let i=0;i<strings.length;i++){
  let part=tx(strings[i]);
  // Pluralize only static UI units next to numeric values, never user strings.
  if(uiState.locale==='en'&&i&&values[i-1]===1)part=part.replace(/^(\s*(?:(?:target|carbon|reference|input|output|eligible|structure|local|environment)\s+)*)(samples|rows|targets|classes|groups|peaks|records|views|drafts|references|observations|classifiers|grids)\b/,(_,s,w)=>s+({classes:'class'}[w]||w.slice(0,-1))).replace(/^(\s*)have\b/,'$1has');
  if(uiState.locale==='en'&&uiHan.test(strings[i])&&result&&/[A-Za-z0-9]$/.test(result)&&/^[A-Za-z]/.test(part))part=' '+part;
  result+=part;
  if(i<values.length){const value=String(values[i]??'');if(uiState.locale==='en'&&uiHan.test(strings[i])&&/[A-Za-z0-9]$/.test(result)&&/^[A-Za-z]/.test(value))result+=' ';result+=value;}
 }
 if(uiState.messages.size>1500)uiState.messages.delete(uiState.messages.keys().next().value);
 uiState.messages.set(result,{strings,values});return result;
}
function uiMessage(value){
 const text=String(value??''),binding=uiState.messages.get(text);
 if(binding)return ui(binding.strings,...binding.values);
 if(Object.hasOwn(UI_EN,text)||uiReverse.has(text))return tx(text);
 for(const template of UI_MESSAGE_TEMPLATES){
  for(const source of ['zh','en']){
   const pattern=template[source].map(part=>part.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')).join('([\\s\\S]*?)');
   const match=new RegExp('^'+pattern+'$').exec(text);if(!match)continue;
   const parts=template[uiState.locale==='en'?'en':'zh'];let translated='';
   for(let i=0;i<parts.length;i++)for(const piece of [parts[i],i<parts.length-1?(template.translate_values?.includes(i)?uiMessage(match[i+1]):match[i+1]):'']){
    if(uiState.locale==='en'&&/[A-Za-z0-9]$/.test(translated)&&/^[A-Za-z]/.test(piece))translated+=' ';
    translated+=piece;
   }
   return translated;
  }
 }
 const pieces=text.split('；');if(pieces.length>1)return pieces.map(tx).join(uiState.locale==='en'?'; ':'；');
 return tx(text);
}
function setUiText(node,value){if(!node)return;uiState.nodes.set(node,value);node.textContent=uiMessage(value);}
function uiFormSnapshot(node){return [...node.querySelectorAll('input,select,textarea')].map((el,i)=>({id:el.id,i,value:el.value,checked:el.checked,start:el.selectionStart,end:el.selectionEnd}));}
function uiFormRestore(node,snapshot){const elements=[...node.querySelectorAll('input,select,textarea')];for(const saved of snapshot){const el=saved.id?node.querySelector('#'+CSS.escape(saved.id)):elements[saved.i];if(!el||el.type==='file')continue;el.value=saved.value;if('checked'in el)el.checked=saved.checked;if(el.setSelectionRange&&saved.start!==null)try{el.setSelectionRange(saved.start,saved.end);}catch{}}}
function setUiHtml(node,renderContent){if(!node)return;uiState.html.set(node,renderContent);node.innerHTML=renderContent();}
function uiDatasetTitle(value){
 if(value?.corpus_task?.space==='coconut_taxonomy'&&!value.comparison)return tx(value.title);
 if(value?.corpus_task&&!value.comparison&&!['carbon','custom'].includes(value.corpus_task.family)){
  const name=tx({skeleton584:'骨架',broad8:'天然产物大类',fine63:'天然产物细类',fragment412_generated:'联合片段'}[value.corpus_task.space]);
  const parent=state.boot?.datasets.find(d=>d.corpus_task?.space==='broad8'&&!d.corpus_task.scope)?.classes.find(c=>c.id===value.corpus_task.scope);
  return parent?uiRegisteredClass(parent,{custom:false})+' · '+name:name;
 }
 if(value?.asset_kind==='frozen_taxonomy8_63'&&!value.custom)return tx(value.title);
 if(value?.reference_profile?.profile_kind==='specialist_expanded_local_v1')return tx(value.title);
 if(value?.asset_kind==='frozen_fragment412'&&value.custom)return tx('联合片段 · 冻结412词表')+' · '+(value.reference_name||value.snapshot.slice(0,12));
 const names={fragment412:'Joint fragments - frozen 412 dictionary',carbon_CH0:'Carbon environments · CH₀',carbon_CH1:'Carbon environments · CH',carbon_CH2:'Carbon environments · CH₂',broad8:'Natural product classes · 8',fine63:'Natural product subclasses · 63',big_subset:'Natural product major classes',fine_under_terpenoids:'Terpenoid subclasses',skeleton_subset:'Scaffold subset',carbon_CH3:'Carbon environments · CH₃',skeleton584:'Scaffolds · 584 classes'};
 const key=value?.reference_profile?.base_case||value?.id;
 return uiState.locale==='en'&&names[key]&&!value.custom?names[key]:value?.title||'';
}
function uiSourceLabel(value){return tx(value);}
function uiBuiltinAlias(value){return value?.owner==='builtin'?tx(value.alias||value.id):value?.alias||value?.id||'';}
function uiRegisteredClass(item,source){return uiState.locale==='en'?(item?.label_en||(item?.label_is_builtin||!source?.custom?tx(item?.label||item?.id):item?.label||item?.id||'')):item?.label||item?.id||'';}
function uiRegisterStatic(){
 document.querySelectorAll('dialog>form>header').forEach(header=>{
  const controls=document.createElement('div');controls.className='language-switch dialog-language';controls.setAttribute('role','group');controls.setAttribute('aria-label','Language');
  controls.innerHTML='<button type="button" data-ui-locale="zh" lang="zh-CN">中文</button><button type="button" data-ui-locale="en" lang="en">EN</button>';
  header.insertBefore(controls,header.querySelector('.icon-button'));
 });
 const walker=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);let node;
 while(node=walker.nextNode())if(!node.parentElement.closest('script,style,#app-content,.language-switch')&&uiHan.test(node.nodeValue))uiState.staticNodes.push({node,source:node.nodeValue,last:node.nodeValue});
 document.querySelectorAll('[title],[placeholder],[aria-label]').forEach(node=>{for(const name of ['title','placeholder','aria-label']){const source=node.getAttribute(name);if(source&&uiHan.test(source))uiState.staticAttributes.push({node,name,source});}});
 uiState.staticTitle=document.title;
}
function uiApplyStatic(){
 for(const entry of uiState.staticNodes){if(entry.node.isConnected&&(entry.node.nodeValue===entry.last||entry.node.nodeValue===entry.source)){entry.last=tx(entry.source);entry.node.nodeValue=entry.last;}}
 for(const entry of uiState.staticAttributes)if(entry.node.isConnected)entry.node.setAttribute(entry.name,tx(entry.source));
 for(const [node,source] of uiState.nodes){if(node.isConnected)node.textContent=uiMessage(source);else uiState.nodes.delete(node);}
 for(const [node,renderContent] of uiState.html){if(node.isConnected){const form=uiFormSnapshot(node);node.innerHTML=renderContent();uiFormRestore(node,form);}else uiState.html.delete(node);}
 document.title=tx(uiState.staticTitle||document.title);document.documentElement.lang=uiState.locale==='en'?'en':'zh-CN';
 for(const button of document.querySelectorAll('[data-ui-locale]')){const active=button.dataset.uiLocale===uiState.locale;button.classList.toggle('active',active);button.setAttribute('aria-pressed',String(active));}
}
async function setUiLocale(locale){
 if(!['zh','en'].includes(locale)||uiState.locale===locale)return;
 const scrolls=[...document.querySelectorAll('.main-work,.plan-scroll,.plain-page,.draft-list,.draft-detail')].map(e=>({selector:e.className,top:e.scrollTop,left:e.scrollLeft}));
 uiState.locale=locale;try{localStorage.setItem('pfn-ui-locale-v1',locale);}catch{}
 uiApplyStatic();if(typeof state!=='undefined'&&state.boot){render();for(const s of scrolls){const el=document.getElementsByClassName(s.selector)[0];if(el){el.scrollTop=s.top;el.scrollLeft=s.left;}}}
 if(typeof refreshLocaleDialogs==='function')refreshLocaleDialogs();
 document.dispatchEvent(new CustomEvent('pfn-locale-change',{detail:{locale}}));
}
function refreshLocaleDialogs(){
 if(typeof qualityViews!=='undefined')for(const host of ['import','saved'])if(qualityViews[host].report)renderQualityResults(host);
 if(typeof importFlow!=='undefined'&&document.getElementById('import-dialog')?.open)updateReferenceCommitState();
 if(typeof savePlanDialog!=='undefined'&&document.getElementById('save-plan-dialog')?.open&&savePlanDialog.configuration){
  updateSavedPlanSaveInfo();
 }
}
document.addEventListener('click',event=>{const locale=event.target.closest('[data-ui-locale]')?.dataset.uiLocale;if(locale)setUiLocale(locale);});
document.addEventListener('DOMContentLoaded',()=>{uiRegisterStatic();uiApplyStatic();},{once:true});
