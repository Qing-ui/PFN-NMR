/* UI_LOCALE_V1 */
'use strict';
const structuralLibrary={source:null,sequence:0,loading:false,error:'',profile:null};
const originalFragment=t=>t?.matching==='ring_safe_induced_fragment_v1';
function structuralLibraryBlocker(){
 if(lib.selected.some(revision=>!targetById(revision)))return tx('部分已选规则暂时无法读取。请重新读取，或移除这些目标后继续。');
 if(!selectedTargetRows().some(originalFragment))return '';
 if(!lib.snapshot)return tx('先保存目标组合，导入参考库后再检查片段支持。');
 if(structuralLibrary.loading||structuralLibrary.source!==lib.snapshot)return tx('正在读取当前参考的片段支持…');
 if(structuralLibrary.error)return structuralLibrary.error;
 if(!structuralLibrary.profile?.ready)return tx('请先在当前参考中准备原412索引，再构建任务。');
 if(selectedTargetRows().some(t=>originalFragment(t)&&!libraryTargetSupport(t).context_ready))return tx('已选片段缺少含有／不含两类参考，请移除这些片段或更换参考。');
 return '';
}
function libraryPrimaryAction(snapshot){
 if(!snapshot&&!lib.loaded)return ui`<button class="primary" disabled>正在连接系统参考库…</button>`;
 if(!snapshot)return ui`<button class="primary" data-action="open-reference-import">导入参考库并保留选择 →</button>`;
 const blocked=lib.compiling||lib.refreshing||(lib.mode==='structure'?(!lib.selected.length||lib.selected.length>16||structuralLibraryBlocker()):!annotationCanCompile());
 const needsPreparation=snapshot.corpus&&structuralLibrary.profile?.ready&&selectedTargetRows().some(t=>!libraryTargetSupport(t).prepared);
 const label=lib.mode==='annotation'?'使用所选类别继续 →':needsPreparation?'准备参考并继续 →':'构建任务并添加 NMR →';
 return ui`<button class="primary" data-action="compile-library" ${blocked?'disabled':''}>${tx(lib.compiling?'正在创建任务…':lib.refreshing?'正在读取目标库…':label)}</button>`;
}
function renderSelectedLibraryTarget(revision){
 const target=targetById(revision);
 return ui`<li>${target?`<img loading="lazy" src="/api/target-image?revision=${revision}&ui_locale=${uiState.locale}" alt="">`:'<span class="basket-image-missing" aria-hidden="true">⌬</span>'}
 <span class="basket-name">${escapeHtml(target?targetName(target):revision.slice(0,12)+'…')}<small class="library-rule-badge">${target?targetRuleLabel(target):tx('规则暂时无法读取')}</small></span>
 <button data-action="library-remove" data-value="${revision}" aria-label="移除${escapeHtml(target?targetName(target):revision)}">×</button></li>`;
}
async function loadStructuralLibrary(force=false){
 const source=lib.snapshot,s=structuralLibrary;if(!force&&s.source===source)return;
 const sequence=++s.sequence;s.source=source;s.loading=true;s.profile=null;s.error='';
 lib.targets=lib.targets.map(t=>originalFragment(t)?{...t,prepared:false,context_ready:false,context_support:null,support_by_variant:null}:t);
 try{const profile=await api('/api/structural-targets'+(source?'?snapshot_id='+encodeURIComponent(source):''));
  if(sequence!==s.sequence||source!==lib.snapshot)return;
  s.profile=profile;lib.targets=[...lib.targets.filter(t=>!originalFragment(t)),...profile.items];
 }catch(e){if(sequence===s.sequence&&source===lib.snapshot)s.error=e.message;}
 finally{if(sequence===s.sequence&&source===lib.snapshot){s.loading=false;if(['library','datasets'].includes(state.view))render();}}
}
function renderStructuralLibraryStatus(){
 const s=structuralLibrary;
 if(s.profile?.ready&&!s.loading&&!s.error)return '';
 if(!s.error&&s.profile?.status!=='missing_dictionary'&&(lib.onlySelected||lib.kind!=='frozen')&&!selectedTargetRows().some(originalFragment))return '';
 if(!lib.snapshot){
  const message=s.loading?tx('正在读取已安装的片段词表…'):s.error?s.error:s.profile?.status==='missing_dictionary'?tx('当前项目未安装原412词表。可继续使用子结构和Murcko目标，或导入自己的目标定义。'):tx('原412词表可浏览和保存。连接参考库后，再准备标签索引并检查支持。');
  return ui`<div class="structural-library-status" role="status"><span>${escapeHtml(uiMessage(message))}</span>${s.error?ui`<button class="quiet" data-action="structural-library-retry">重新读取片段支持</button>`:''}</div>`;
 }
 const message=s.loading?tx('正在读取当前参考的片段支持…'):s.error?s.error:tx('可先选择片段。构建前，在上方为当前参考准备原412索引。');
 return ui`<div class="structural-library-status library-fragment-preparation" role="status"><span>${escapeHtml(uiMessage(message))}</span>${s.error?ui`<button class="quiet" data-action="structural-library-retry">重新读取片段支持</button>`:''}</div>`;
}
function renderStructuralSupport(t){
 const state=libraryTargetSupport(t);
 if(!lib.snapshot)return ui`<span class="structural-support">规则已安装 · 尚未连接参考</span>`;
 if(!state.prepared){
  if(activeSnapshot()?.corpus&&structuralLibrary.profile?.ready)return ui`<span class="structural-support needs-support">首次运行需准备参考</span>`;
  return originalFragment(t)?ui`<span class="structural-support">当前参考尚未准备</span>`:'';
 }
 const {present=0,absent=0}=state.context_support||{};
 if(!state.context_ready)return ui`<span class="structural-support needs-support">当前模态参考不足</span>`;
 return ui`<span class="structural-support">${activeSnapshot()?.corpus?ui`<b class="structure-ready">可直接运行</b>`:''}参考含有 ${present.toLocaleString(uiLocaleTag())} · 不含 ${absent.toLocaleString(uiLocaleTag())}</span>`;
}
function libraryTargetSupport(target){
 const byVariant=target.support_by_variant||structuralLibrary.profile?.rule_support?.[target.revision];
 if(!byVariant)return target;
 const support=byVariant[lib.variant];
 return {prepared:true,context_ready:!!(support?.present&&support?.absent),context_support:support};
}
function librarySupportOrder(target){
 const support=libraryTargetSupport(target);
 return support.context_ready?(originalFragment(target)?1:0):support.prepared?3:2;
}
function preparedFragmentPayload(){
 const targets=selectedTargetRows().filter(originalFragment).map(t=>t.id);if(!targets.length)return {};
 const reason=structuralLibraryBlocker();if(reason)throw Error(reason);
 return {prepared_fragments:{compilation_id:structuralLibrary.profile.compilation_id,targets}};
}
document.addEventListener('change',event=>{if(event.target.id==='library-snapshot')loadStructuralLibrary().catch(e=>notify(e.message));});
