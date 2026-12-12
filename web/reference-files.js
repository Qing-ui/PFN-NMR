/* UI_LOCALE_V1 */
'use strict';
const referencePairs={epoch:0,revision:0,busy:false,panes:{},active:'structure',error:'',report:null,parent:null,fields:{}};
function referenceFilesQuality(report,archive){
 if(!report.input_files?.length)return '';
 return ui`<details class="quality-input-files"><summary>结构与谱表的文件来源</summary>${report.input_files.map(f=>`<p><b>${f.usage==='structure'?tx('结构文件'):tx('NMR谱表')} · ${escapeHtml(f.source_name)}</b><code>SHA-256 ${escapeHtml(f.file_sha256)}</code></p>`).join('')}<p>${archive?.status==='archived'?tx('原始上传文件已归档，可在参考数据库下载核对。'):archive?.status==='staged'?tx('确认保存时，原始文件与导入记录将一并归档。'):archive?.status==='invalid'?tx('原文件记录校验失败，请在原文件与导入记录中检查。'):tx('这份记录未提供原始文件归档；逻辑参考内容和配对摘要保留。')}</p></details>`;
}
function pairPane(){return {source:null,table:null,options:{sheet:'',header_row:1,encoding:'utf-8-sig',delimiter:'auto'},mapping:{},labels:[],decimal:'dot',request:0,busy:false};}
function pairParentValid(){return $('#import-dialog').open&&referencePairs.parent?.session===importFlow.session&&referencePairs.parent.signature===rawImportSignature()&&!importFlow.commit;}
function pairCurrent(epoch,revision){return $('#paired-dialog').open&&epoch===referencePairs.epoch&&(revision==null||revision===referencePairs.revision)&&pairParentValid();}
function releasePairSource(id){if(id)api('/api/reference-files/release',{preview_id:id}).catch(()=>{});}
function pairInvalidate(){referencePairs.revision++;referencePairs.error='';referencePairs.report=null;}
function pairHeaderLabel(header,pane){return pane.source?.format==='sdf'&&header.name==='@title'?tx('SDF记录名称'):pane.source?.format==='sdf'&&header.name==='@structure'?tx('SDF分子结构'):header.name||tx('未命名列');}
function pairBlockingReason(){
 const b=referencePairs,s=b.panes.structure,n=b.panes.nmr;
 if(!pairParentValid())return tx('原导入内容已变化，请关闭配对窗口后重新打开。');
 if(b.busy||s?.busy||n?.busy)return tx('正在读取文件或检查配对…');
 if(!b.fields.name.trim())return tx('请填写参考库名称。');
 if(!b.fields.source_kind)return tx('请选择谱数据类型。');
 if(!s?.table)return tx('请选择并读取结构文件。');
 if(!n?.table)return tx('请选择并读取NMR谱表。');
 if(s.mapping.sample==null||s.mapping.smiles==null)return tx('请选择结构文件的配对ID和结构列。');
 if(n.mapping.sample==null||n.mapping.delta_c==null)return tx('请选择NMR谱表的配对ID和碳位移列。');
 if(s.labels.some(l=>!l.name.trim()||l.column==null))return tx('请补齐标签字段名和来源列，或移除该字段。');
 if(new Set(s.labels.map(l=>l.name.trim())).size!==s.labels.length)return tx('标签字段名不能重复。');
 const sc=[s.mapping.sample,s.mapping.smiles,s.mapping.role,...s.labels.map(l=>l.column)].filter(v=>v!=null),nc=Object.values(n.mapping).filter(v=>v!=null);
 if(new Set(sc).size!==sc.length||new Set(nc).size!==nc.length)return tx('同一来源列不能用于多个字段，请检查结构或NMR映射。');
 if(!Number.isInteger(b.fields.seed)||b.fields.seed<0||b.fields.seed>2147483647)return tx('分组种子需为0至2147483647的整数。');
 return '';
}
function pairCanPrepare(){return !pairBlockingReason();}
function pairColumnSelect(usage,field,label,optional=true){
 const pane=referencePairs.panes[usage],value=pane.mapping[field];
 return ui`<label class="paired-map-row"><span>${label}</span><select data-pair-map="${field}" data-pair-usage="${usage}" ${referencePairs.busy||pane.busy||usage==='structure'&&field==='smiles'&&pane.source?.format==='sdf'?'disabled':''}><option value="">${optional?tx('不使用此列'):tx('请选择对应列')}</option>${pane.table.headers.map(h=>`<option value="${h.index}" ${value===h.index?'selected':''}>${escapeHtml(pairHeaderLabel(h,pane))} · ${h.index+1}</option>`).join('')}</select></label>`;
}
function pairSourceSettings(usage){
 const pane=referencePairs.panes[usage],source=pane.source,structure=usage==='structure',disabled=referencePairs.busy||pane.busy;
 return ui`<section class="paired-source"><header><h3>${structure?tx('1 · 已知结构与标签'):tx('2 · 可观测NMR谱表')}</h3><button data-action="paired-choose" data-value="${usage}" ${disabled?'disabled':''}>${source?tx('更换文件'):tx('选择文件')}</button></header>${source?`<p class="paired-filename">${escapeHtml(source.source_name)}</p>`:ui`<p>${structure?tx('SDF，或含SMILES的CSV／TSV／Excel。'):tx('CSV／TSV／Excel，明确映射配对ID和观测字段。')}</p>`}${pane.busy?tx('<p role="status">正在读取当前文件…</p>'):''}
 ${source&&source.format!=='sdf'?ui`<div class="paired-read-options">${source.format==='xlsx'?ui`<label>工作表<select data-pair-option="sheet" data-pair-usage="${usage}" ${disabled?'disabled':''}>${source.sheets.map(s=>`<option value="${escapeHtml(s.name)}" ${pane.options.sheet===s.name?'selected':''}>${escapeHtml(s.name)}</option>`).join('')}</select></label>`:''}<label>表头行<select data-pair-option="header_row" data-pair-usage="${usage}" ${disabled?'disabled':''}>${Array.from({length:21},(_,i)=>`<option value="${i}" ${pane.options.header_row===i?'selected':''}>${i||tx('没有表头')}</option>`).join('')}</select></label>${source.format!=='xlsx'?ui`<details data-pair-read-details="${usage}"><summary>文本编码与分隔符</summary><label>编码<select data-pair-option="encoding" data-pair-usage="${usage}" ${disabled?'disabled':''}>${['utf-8-sig','gb18030','utf-16','utf-16-le','utf-16-be'].map(v=>`<option value="${v}" ${pane.options.encoding===v?'selected':''}>${v}</option>`).join('')}</select></label><label>分隔符<select data-pair-option="delimiter" data-pair-usage="${usage}" ${disabled?'disabled':''}>${[['auto',tx('自动识别')],[',',tx('逗号')],['\t',tx('制表符')],[';',tx('分号')]].map(([v,label])=>`<option value="${escapeHtml(v)}" ${pane.options.delimiter===v?'selected':''}>${label}</option>`).join('')}</select></label></details>`:''}</div>`:''}
 ${pane.table?`${structure?[['sample',tx('配对ID'),false],['smiles','SMILES',false],['role',tx('数据角色列'),true]].map(([f,l,o])=>pairColumnSelect(usage,f,l,o)).join(''):[['sample',tx('配对ID'),false],['delta_c','δC / ppm',false],['carbon_type',tx('碳类型'),true],['protons',tx('关联 δH / ppm'),true],['peak',tx('碳峰编号'),true]].map(([f,l,o])=>pairColumnSelect(usage,f,l,o)).join('')}
 ${structure?ui`<div class="paired-labels"><header><b>可选类别标签</b><button class="text-button" data-action="paired-add-label" ${disabled||pane.labels.length>=8?'disabled':''}>＋ 添加字段</button></header>${pane.labels.map((l,i)=>ui`<div><input data-pair-label-name="${i}" value="${escapeHtml(l.name)}" maxlength="100" aria-label="标签字段名" placeholder="分类字段名" ${disabled?'disabled':''}><select data-pair-label-column="${i}" aria-label="标签来源列" ${disabled?'disabled':''}><option value="">请选择对应列</option>${pane.table.headers.map(h=>`<option value="${h.index}" ${l.column===h.index?'selected':''}>${escapeHtml(pairHeaderLabel(h,pane))}</option>`).join('')}</select><button data-action="paired-remove-label" data-value="${i}" aria-label="移除标签字段" ${disabled?'disabled':''}>×</button></div>`).join('')}<p>空标签保持未知；可添加大类、细类或其他已有标签，不自动生成自家骨架标签。</p></div>`:ui`<label class="paired-map-row"><span>文本小数符号</span><select id="paired-decimal" ${disabled?'disabled':''}><option value="dot" ${pane.decimal==='dot'?'selected':''}>小数点 · 18.5</option><option value="comma" ${pane.decimal==='comma'?'selected':''}>小数逗号 · 18,5</option></select></label><p>没有峰编号时每行保留独立碳峰；关联氢不按碳类型补全。</p>`}`:''}</section>`;
}
function pairPreview(){
 const b=referencePairs,pane=b.panes[b.active],t=pane.table;
 if(!t)return tx('<div class="paired-empty"><h3>先选择结构和谱表文件</h3><p>确认两份文件中的配对ID列。配对后还会检查结构、峰表和数据角色。</p></div>');
 const images=b.active==='structure'&&pane.mapping.smiles===t.suggested_mapping.smiles?t.images||[]:[];
 return ui`<div class="paired-preview-heading"><h3>${b.active==='structure'?tx('结构文件预览'):tx('NMR源表预览')}</h3><span>${t.row_count} 条源记录</span></div>${images.length?ui`<div class="paired-molecules">${images.map(img=>ui`<figure><img src="${img.image_data}" alt="文件中的已知参考结构"><figcaption><b>${escapeHtml(t.preview_rows.find(r=>r.row===img.row)?.values[pane.mapping.sample]||'')}</b><span>源记录 ${img.row}</span></figcaption></figure>`).join('')}</div>`:''}<div class="paired-table-scroll"><table><thead><tr><th>源记录</th>${t.headers.map(h=>`<th>${escapeHtml(pairHeaderLabel(h,pane))}<small>${h.index+1}</small></th>`).join('')}</tr></thead><tbody>${t.preview_rows.map(row=>`<tr><td>${row.row}</td>${row.values.map(v=>`<td>${escapeHtml(v)}</td>`).join('')}</tr>`).join('')}</tbody></table></div><p class="input-hint">显示前12条。SDF的序号指结构记录；表格的序号指文件行。图片是已知参考结构，尚未作配对判断。</p>`;
}
function pairReport(){
 const r=referencePairs.report;if(!r)return '';
 return ui`<section class="paired-issues"><h3>${r.error_count} 处问题阻止配对</h3><p>${r.stage==='nmr'?tx('问题来自NMR谱表。'):tx('问题来自ID配对。')}</p><p>未保存参考数据。请修正文件或列映射，不会忽略缺配记录。</p><div class="table-scroll"><table><thead><tr><th>源记录 / 行</th><th>列</th><th>样品</th><th>需要修改</th></tr></thead><tbody>${r.errors.map(e=>`<tr><td>${e.row??'—'}</td><td>${e.column??'—'}</td><td>${escapeHtml(e.sample_id||'—')}</td><td>${escapeHtml(uiMessage(e.message))}</td></tr>`).join('')}</tbody></table></div>${r.error_count>r.errors.length?tx('<p>错误超过100处时仅列出前100处。</p>'):''}<button class="text-button" data-action="paired-report">下载配对问题报告</button></section>`;
}
function pairDialogBody(){
 const b=referencePairs,f=b.fields;
 return ui`<div class="paired-metadata"><label>参考库名称<input id="paired-name" maxlength="100" value="${escapeHtml(f.name)}" ${b.busy?'disabled':''}></label><label>谱数据类型<select id="paired-kind" ${b.busy?'disabled':''}><option value="">请明确来源</option><option value="predicted" ${f.source_kind==='predicted'?'selected':''}>预测谱</option><option value="experimental" ${f.source_kind==='experimental'?'selected':''}>实验谱</option></select></label><label>数据角色划分<select id="paired-split" ${b.busy?'disabled':''}><option value="provided" ${f.split_policy==='provided'?'selected':''}>保留文件的角色划分</option><option value="group_hash" ${f.split_policy==='group_hash'?'selected':''}>按结构组新建80/10/10划分</option></select></label><label>${f.split_policy==='group_hash'?tx('分组种子'):tx('未选角色列时')}<input id="paired-seed" type="number" min="0" max="2147483647" value="${f.seed}" ${b.busy?'disabled':''} ${f.split_policy==='group_hash'?'':'hidden'}><select id="paired-default-role" ${b.busy||b.panes.structure.mapping.role!=null?'disabled':''} ${f.split_policy==='provided'?'':'hidden'}>${[['context','Context'],['calibration',tx('校准')],['evaluation',tx('评估')]].map(([v,l])=>`<option value="${v}" ${f.default_role===v?'selected':''}>${l}</option>`).join('')}</select></label></div>
 <p class="paired-policy">按两份文件中去除首尾空格后的ID精确配对，区分大小写。重复ID、任一侧缺配均阻止继续。</p><div class="paired-layout"><div class="paired-settings">${pairSourceSettings('structure')}${pairSourceSettings('nmr')}</div><div class="paired-data"><nav aria-label="参考文件预览">${[['structure',tx('结构与标签')],['nmr',tx('NMR谱表')]].map(([key,label])=>`<button data-action="paired-tab" data-value="${key}" class="${b.active===key?'active':''}">${label}</button>`).join('')}</nav>${pairReport()}${pairPreview()}</div></div>${b.error?`<div class="error-box" role="alert">${b.error.source?escapeHtml(b.error.source)+' · ':''}${escapeHtml(uiMessage(b.error.message||b.error))}</div>`:''}${!pairParentValid()?tx('<p class="error-box">原导入内容已变化，请关闭配对窗口后重新打开。</p>'):''}<footer class="paired-footer"><div><b id="paired-readiness">${pairBlockingReason()||tx('可以配对并进入参考检查。')}</b><p>配对后先检查，再确认导入；不会覆盖已有参考或启动模型。</p><small>每文件最多4 MB。预览期间临时读取，确认导入时将原文件与配对记录一并归档。</small></div><button class="primary" data-action="paired-prepare" ${pairCanPrepare()?'':'disabled'}>${b.busy?tx('正在配对与检查…'):tx('配对并检查参考 →')}</button></footer>`;
}
function renderReferencePairs(){
 const previous={settings:$('#paired-dialog .paired-settings')?.scrollTop||0,data:$('#paired-dialog .paired-data')?.scrollTop||0,table:$('#paired-dialog .paired-table-scroll')?.scrollLeft||0,active:$('#paired-dialog .paired-data nav button.active')?.dataset.value};
 const opened=[...document.querySelectorAll('#paired-dialog [data-pair-read-details][open]')].map(e=>e.dataset.pairReadDetails);
 const current=document.activeElement;let focus='';
 if(current?.closest('#paired-dialog')){
  if(current.id)focus='#'+current.id;
  else if(current.dataset.pairMap)focus='[data-pair-map="'+current.dataset.pairMap+'"][data-pair-usage="'+current.dataset.pairUsage+'"]';
  else if(current.dataset.pairOption)focus='[data-pair-option="'+current.dataset.pairOption+'"][data-pair-usage="'+current.dataset.pairUsage+'"]';
  else if(current.dataset.pairLabelColumn!=null)focus='[data-pair-label-column="'+current.dataset.pairLabelColumn+'"]';
 }
 setUiHtml($('#paired-content'),pairDialogBody);
 for(const key of opened){const detail=$('#paired-dialog [data-pair-read-details="'+key+'"]');if(detail)detail.open=true;}
 if(focus)$('#paired-dialog '+focus)?.focus({preventScroll:true});
 const settings=$('#paired-dialog .paired-settings'),data=$('#paired-dialog .paired-data');if(settings)settings.scrollTop=previous.settings;
 if(data&&previous.active===referencePairs.active)data.scrollTop=previous.data;
 const table=$('#paired-dialog .paired-table-scroll');if(table&&previous.active===referencePairs.active)table.scrollLeft=previous.table;
}
function openReferencePairs(){
 if(importFlow.commit)return;
 for(const pane of Object.values(referencePairs.panes))releasePairSource(pane.source?.preview_id);
 Object.assign(referencePairs,{epoch:referencePairs.epoch+1,revision:0,busy:false,panes:{structure:pairPane(),nmr:pairPane()},active:'structure',error:'',report:null,parent:{session:importFlow.session,signature:rawImportSignature()},fields:{name:$('#import-name').value,source_kind:$('#import-kind').value,split_policy:$('#import-split').value,seed:Number($('#import-seed').value),default_role:'context'}});
 renderReferencePairs();$('#paired-dialog').showModal();
}
async function peekReferencePair(usage){
 const b=referencePairs,pane=b.panes[usage],epoch=b.epoch,request=++pane.request;if(!pane.source)return;
 pane.busy=true;pane.table=null;pairInvalidate();renderReferencePairs();
 try{const table=await api('/api/reference-files/peek',{preview_id:pane.source.preview_id,options:pane.options});
  if(!pairCurrent(epoch)||pane.request!==request)return;pane.table=table;pane.mapping={...table.suggested_mapping};pane.labels=[];
 }catch(e){if(pairCurrent(epoch)&&pane.request===request)b.error={source:pane.source?.source_name||'',message:e.message};}
 finally{if(pairCurrent(epoch)&&pane.request===request){pane.busy=false;renderReferencePairs();}}
}
async function loadReferencePair(usage,file){
 if(!file||referencePairs.busy)return;const b=referencePairs,pane=b.panes[usage],epoch=b.epoch,request=++pane.request;
 releasePairSource(pane.source?.preview_id);pane.source=null;pane.table=null;pane.mapping={};pane.labels=[];pane.busy=true;b.active=usage;pairInvalidate();renderReferencePairs();
 try{
  if(file.size>4*1024*1024)throw Error(tx('每个参考文件最多4 MB'));
  const kind=file.name.split('.').pop().toLowerCase();if(!(usage==='structure'?['sdf','csv','tsv','xlsx']:['csv','tsv','xlsx']).includes(kind))throw Error(tx('结构支持SDF或含SMILES的表格；NMR支持CSV、TSV、XLSX。'));
  const bytes=new Uint8Array(await file.arrayBuffer());let binary='';for(let i=0;i<bytes.length;i+=32768)binary+=String.fromCharCode(...bytes.subarray(i,i+32768));
  if(!pairCurrent(epoch)||pane.request!==request)return;
  const source=await api('/api/reference-files/upload',{usage,source_name:file.name,format:kind,content_base64:btoa(binary)});
  if(!pairCurrent(epoch)||pane.request!==request){releasePairSource(source.preview_id);return;}
  pane.source=source;pane.options={sheet:source.sheets[0]?.name||'',header_row:1,encoding:'utf-8-sig',delimiter:'auto'};pane.busy=false;await peekReferencePair(usage);
 }catch(e){if(pairCurrent(epoch)&&pane.request===request){b.error={source:file.name,message:e.message};pane.busy=false;renderReferencePairs();}}
}
function referencePairPayload(){
 const b=referencePairs,s=b.panes.structure,n=b.panes.nmr;
 return {...b.fields,name:b.fields.name.trim(),structure:{preview_id:s.source.preview_id,options:s.options,mapping:{...s.mapping,labels:Object.fromEntries(s.labels.map(l=>[l.name.trim(),l.column]))}},nmr:{preview_id:n.source.preview_id,options:n.options,mapping:n.mapping,decimal:n.decimal}};
}
async function prepareReferencePair(){
 if(!pairCanPrepare())return;const b=referencePairs,epoch=b.epoch,revision=b.revision,body=referencePairPayload();b.busy=true;b.error='';b.report=null;renderReferencePairs();
 try{
  const result=await api('/api/reference-files/prepare',body);if(!pairCurrent(epoch,revision))return;
  if(!result.valid){b.report=result;return;}
  populateImport(result.payload);rememberPairedSources(result);$('#paired-dialog').close();await previewReferenceImport();
 }catch(e){if(pairCurrent(epoch,revision))b.error=e.message;}
 finally{if(b.epoch===epoch){b.busy=false;if($('#paired-dialog').open)renderReferencePairs();}}
}
Object.assign(libraryActions,{'paired-open':openReferencePairs,'paired-choose':usage=>$('#paired-'+usage+'-file').click(),'paired-tab':usage=>{referencePairs.active=usage;renderReferencePairs();},'paired-prepare':prepareReferencePair,'paired-add-label':()=>{const s=referencePairs.panes.structure;if(s.labels.length<8){s.labels.push({name:'',column:null});pairInvalidate();renderReferencePairs();}},'paired-remove-label':value=>{referencePairs.panes.structure.labels.splice(Number(value),1);pairInvalidate();renderReferencePairs();},'paired-report':()=>downloadJson('PFN-NMR-pairing-issues.json',referencePairs.report)});
document.addEventListener('change',async event=>{
 const el=event.target;
 if(['paired-structure-file','paired-nmr-file'].includes(el.id)){await loadReferencePair(el.id==='paired-structure-file'?'structure':'nmr',el.files[0]);el.value='';return;}
 if(!el.closest('#paired-dialog')||referencePairs.busy)return;
 if(el.dataset.pairOption){const pane=referencePairs.panes[el.dataset.pairUsage];pane.options[el.dataset.pairOption]=el.dataset.pairOption==='header_row'?Number(el.value):el.value;await peekReferencePair(el.dataset.pairUsage);return;}
 if(el.dataset.pairMap){referencePairs.panes[el.dataset.pairUsage].mapping[el.dataset.pairMap]=el.value===''?null:Number(el.value);pairInvalidate();renderReferencePairs();return;}
 if(el.dataset.pairLabelColumn!=null){referencePairs.panes.structure.labels[Number(el.dataset.pairLabelColumn)].column=el.value===''?null:Number(el.value);pairInvalidate();renderReferencePairs();return;}
 const fields={'paired-kind':'source_kind','paired-split':'split_policy','paired-default-role':'default_role'};
 if(fields[el.id]){referencePairs.fields[fields[el.id]]=el.value;pairInvalidate();renderReferencePairs();}
 if(el.id==='paired-decimal'){referencePairs.panes.nmr.decimal=el.value;pairInvalidate();renderReferencePairs();}
});
document.addEventListener('input',event=>{
 const el=event.target;if(!el.closest('#paired-dialog')||referencePairs.busy)return;
 if(el.id==='paired-name')referencePairs.fields.name=el.value;
 else if(el.id==='paired-seed')referencePairs.fields.seed=Number(el.value);
 else if(el.dataset.pairLabelName!=null)referencePairs.panes.structure.labels[Number(el.dataset.pairLabelName)].name=el.value;
 else return;
 pairInvalidate();const button=$('[data-action="paired-prepare"]');if(button)button.disabled=!pairCanPrepare();
 const ready=$('#paired-readiness');if(ready)setUiText(ready,pairBlockingReason()||tx('可以配对并进入参考检查。'));
 $('#paired-dialog .paired-issues')?.remove();$('#paired-dialog .error-box')?.remove();
});
document.addEventListener('pfn-locale-change',()=>{if($('#paired-dialog').open)renderReferencePairs();});
$('#paired-dialog').addEventListener('close',()=>{if($('#paired-dialog').open)return;referencePairs.epoch++;referencePairs.busy=false;for(const pane of Object.values(referencePairs.panes)){pane.request++;pane.busy=false;releasePairSource(pane.source?.preview_id);pane.source=null;}});
