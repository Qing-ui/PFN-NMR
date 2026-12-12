/* UI_LOCALE_V1 */
'use strict';
const sourceDraft={token:null,file:null,text:null};
const sourceView={generation:0,snapshot:null,revision:null,data:null,error:'',loading:false,downloading:null};
function resetImportSource(){
 if(sourceDraft.token)api('/api/import-source/release',{source_archive_token:sourceDraft.token}).catch(()=>{});
 Object.assign(sourceDraft,{token:null,file:null,text:null});
}
function rememberImportFile(file){resetImportSource();Object.assign(sourceDraft,{file,text:$('#reference-json').value});}
function rememberPairedSources(result){resetImportSource();Object.assign(sourceDraft,{token:result.source_archive_token,text:$('#reference-json').value});}
async function captureImportSource(payload,current){
 const text=$('#reference-json').value;
 if(sourceDraft.text===text&&sourceDraft.token)return sourceDraft.token;
 const file=sourceDraft.text===text?sourceDraft.file:null;
 const content=file||new Blob([text],{type:'application/json'}),name=file?.name||tx('参考输入.json');
 const response=await fetch('/api/import-source?source_name='+encodeURIComponent(name),{method:'POST',headers:{'X-PFN-Token':state.boot.token,'Content-Type':'application/octet-stream'},body:content});
 const result=await response.json();if(!response.ok)throw Error(result.error||tx('原文件读取失败，请重试。'));
 if(!current()){api('/api/import-source/release',{source_archive_token:result.source_archive_token}).catch(()=>{});return null;}
 resetImportSource();Object.assign(sourceDraft,{token:result.source_archive_token,file,text});return sourceDraft.token;
}
function sourceUsage(value){return ({json:tx('原始JSON'),structure:tx('结构文件'),nmr:tx('NMR谱表')})[value]||value;}
function renderPendingSources(preview){
 const archive=preview.source_archive;if(archive?.status!=='staged')return '';
 return ui`<div class="source-pending-summary"><strong>将保留原始文件</strong><span>${archive.files.map(f=>escapeHtml(f.source_name)).join(' · ')}</span><p>确认导入时一并归档；预览不会建立文件归档。</p></div>`;
}
function sourceField(value){return ({sample:tx('样品ID'),smiles:tx('结构'),role:tx('数据角色'),peak:tx('源峰编号'),delta_c:'δC / ppm',carbon_type:tx('碳类型'),protons:tx('关联 δH / ppm')})[value]||value;}
function sourceMapping(data){
 const p=data.input_provenance;
 if(!p)return ui`<p>JSON按原始records字段导入。结构、谱表、角色与标签均可在原文件和检查报告中核对。</p>`;
 return ['structure','nmr'].map(usage=>{
  const s=p[usage]||{},mapping=s.mapping||{},options=s.options||{};
  const column=col=>{const header=data.columns?.[usage]?.[Number(col)];return header==='@title'?tx('记录名称'):header==='@structure'?tx('分子结构'):header?escapeHtml(header):ui`来源列 ${Number(col)+1}`;};
  const rows=Object.entries(mapping).filter(([k,v])=>k!=='labels'&&v!=null);
  return ui`<section class="source-mapping"><h4>${sourceUsage(usage)}</h4><dl>${rows.map(([key,col])=>ui`<div><dt>${sourceField(key)}</dt><dd>${column(col)}</dd></div>`).join('')}${Object.entries(mapping.labels||{}).map(([name,col])=>ui`<div><dt>${escapeHtml(name)}</dt><dd>${column(col)}</dd></div>`).join('')}</dl><p>${options.sheet?ui`工作表：${escapeHtml(options.sheet)} · `:''}${s.format!=='sdf'&&options.header_row?ui`表头行 ${options.header_row}`:''}</p></section>`;
 }).join('');
}
function renderSourceArchive(){
 if(!$('#source-archive-dialog').open)return;const v=sourceView,d=v.data;
 const title=$('#source-archive-title');
 if(d?.name){uiState.nodes.delete(title);title.textContent=d.name;}else setUiText(title,tx('原文件与导入记录'));
 $('#source-archive-content').innerHTML=v.loading?ui`<p class="source-archive-status" role="status">正在读取原文件记录…</p>`:d?.status==='archived'?ui`<div class="source-archive-layout"><aside class="source-archive-files"><h3>已归档的原文件</h3><p>确认导入时保留原始字节，下载时核对完整SHA。</p>${d.files.map(f=>ui`<section><span>${sourceUsage(f.usage)}</span><h4>${escapeHtml(f.source_name)}</h4><p>${(f.size_bytes/1024).toFixed(1)} KB · ${escapeHtml(f.format.toUpperCase())}</p><button data-action="source-download" data-value="${f.usage}" ${v.downloading?'disabled':''}>${v.downloading===f.usage?tx('正在核对并下载…'):tx('下载原文件')}</button><details><summary>文件校验值</summary><code>${f.sha256}</code></details></section>`).join('')}</aside><section class="source-archive-record"><h3>本次导入</h3>${d.versions.length>1?ui`<label for="source-archive-version">原文件记录版本</label><select id="source-archive-version">${d.versions.map((r,i)=>`<option value="${r.revision}" ${r.revision===d.revision?'selected':''}>${d.versions.length-i} · ${new Date(r.created_at*1000).toLocaleString(uiLocaleTag())}</option>`).join('')}</select>`:''}<dl class="source-import-settings"><div><dt>谱来源</dt><dd>${d.settings.source_kind==='experimental'?tx('实验谱 · 导入者声明'):tx('预测谱 · 导入者声明')}</dd></div><div><dt>数据划分</dt><dd>${d.settings.split_policy==='provided'?tx('保留文件角色'):tx('按结构组划分')}</dd></div><div><dt>保留记录</dt><dd>${d.retained_rows}</dd></div><div><dt>排除记录</dt><dd>${d.excluded_rows}</dd></div></dl><p>原文件保留全部源行；当前参考只使用确认保留的记录。</p><h3>读取与配对</h3>${sourceMapping(d)}<p class="input-hint">文件归档用于核对导入，不认证标签、峰归属或外部来源真实性。</p><details><summary>归档版本与参考绑定</summary><code>${d.revision}</code><code>${d.snapshot_id}</code></details></section></div>`:d?ui`<div class="source-archive-status"><h3>这份参考没有已归档的原文件</h3><p>历史参考的结构、NMR和检查记录仍可使用。未保存的上传文件无法从现有参考完整还原。</p><p>后续通过导入窗口确认保存时，原文件会一并归档。</p></div>`:'';
 $('#source-archive-error').textContent=v.error?uiMessage(v.error):'';
 $('#source-archive-manifest').disabled=!d||d.status!=='archived'||v.loading;
 $('#source-archive-retry').hidden=!v.error;
}
async function openSourceArchive(snapshot,revision=null){
 const v=sourceView,generation=++v.generation;Object.assign(v,{snapshot,revision,data:null,error:'',loading:true,downloading:null});
 if(!$('#source-archive-dialog').open)$('#source-archive-dialog').showModal();renderSourceArchive();
 try{const d=await api('/api/reference-sources?snapshot_id='+encodeURIComponent(snapshot)+(revision?'&revision='+encodeURIComponent(revision):''));if(generation!==v.generation||!$('#source-archive-dialog').open)return;v.data=d;v.revision=d.revision||null;}
 catch(e){if(generation===v.generation)v.error=e.message;}
 finally{if(generation===v.generation){v.loading=false;renderSourceArchive();}}
}
async function downloadSource(usage){
 const v=sourceView,d=v.data;if(!d||v.downloading)return;const generation=v.generation,f=d.files.find(f=>f.usage===usage);if(!f)return;
 v.downloading=usage;v.error='';renderSourceArchive();
 try{const response=await fetch('/api/reference-sources/download?snapshot_id='+encodeURIComponent(d.snapshot_id)+'&revision='+d.revision+'&usage='+encodeURIComponent(usage));if(!response.ok)throw Error((await response.json()).error);const blob=await response.blob();if(generation!==v.generation||!$('#source-archive-dialog').open)return;const url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=f.source_name;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
 catch(e){if(generation===v.generation)v.error=e.message;}
 finally{if(generation===v.generation){v.downloading=null;renderSourceArchive();}}
}
Object.assign(libraryActions,{'snapshot-sources':openSourceArchive,'source-download':downloadSource,'source-retry':()=>openSourceArchive(sourceView.snapshot,sourceView.revision),'source-manifest':()=>{if(sourceView.data)downloadJson('PFN-NMR-import-record.json',sourceView.data);}});
document.addEventListener('change',e=>{if(e.target.id==='source-archive-version')openSourceArchive(sourceView.snapshot,e.target.value);});
$('#source-archive-dialog').addEventListener('close',()=>{sourceView.generation++;sourceView.data=null;});
document.addEventListener('pfn-locale-change',renderSourceArchive);
