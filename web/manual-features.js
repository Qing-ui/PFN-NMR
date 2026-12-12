/* UI_LOCALE_V1 */
'use strict';
const manualDefaults={kind:'manual_bins_v1',grids:[{c:{start:0,stop:230,width:10},h:{start:0,stop:14,width:.5},hsqc_c:{start:0,stop:230,width:20},hsqc_h:{start:0,stop:14,width:1}}],aggregation:'count',hsqc_pairs:'unique',c_type:true,summary:true,outside:'separate'};
const manualAxes=[['c','¹³C'],['h','¹H'],['hsqc_c','HSQC δC'],['hsqc_h','HSQC δH']];
const manualEditor={epoch:0,request:0,busy:false,form:null,report:null,error:'',origin:null,choice:null,base:null};
function validManualFeatureRecipe(value){
 if(!value||Object.keys(value).sort().join(',')!==Object.keys(manualDefaults).sort().join(',')||value.kind!=='manual_bins_v1'||!['count','presence'].includes(value.aggregation)||!['unique','observations'].includes(value.hsqc_pairs)||!['separate','ignore'].includes(value.outside)||typeof value.summary!=='boolean'||typeof value.c_type!=='boolean'||!Array.isArray(value.grids)||value.grids.length<1||value.grids.length>3)return false;
 const finite=n=>typeof n==='number'&&Number.isFinite(n)&&Math.abs(n)<=100000;
 return value.grids.every(grid=>grid&&Object.keys(grid).sort().join(',')==='c,h,hsqc_c,hsqc_h'&&manualAxes.every(([k])=>{const a=grid[k];if(!a||typeof a!=='object')return false;const keys=Object.keys(a).sort().join(',');return keys==='edges'?Array.isArray(a.edges)&&a.edges.length>=2&&a.edges.length<=129&&a.edges.every((n,i)=>finite(n)&&(!i||n>a.edges[i-1])):keys==='start,stop,width'&&[a.start,a.stop,a.width].every(finite)&&a.start<a.stop&&a.width>0;}));
}
function manualForm(config){return {...structuredClone(config),grids:config.grids.map(g=>Object.fromEntries(manualAxes.map(([k])=>{const a=g[k];return [k,{mode:a.edges?'edges':'uniform',start:String(a.start??a.edges?.[0]??0),stop:String(a.stop??a.edges?.at(-1)??230),width:String(a.width??1),edges:a.edges?.join(', ')||''}]})))};}
function manualConfig(){const f=manualEditor.form,n=s=>String(s).trim()===''?NaN:Number(s);return {...f,grids:f.grids.map(g=>Object.fromEntries(manualAxes.map(([k])=>[k,g[k].mode==='edges'?{edges:g[k].edges.trim().split(/[,;\s]+/).filter(Boolean).map(n)}:{start:n(g[k].start),stop:n(g[k].stop),width:n(g[k].width)}])))};}
function manualOriginValid(){return manualEditor.origin===JSON.stringify(requestBody())&&state.step<3&&state.view==='workbench'&&!state.submitBusy;}
function manualCurrent(epoch,request){return $('#manual-feature-dialog').open&&manualEditor.epoch===epoch&&manualEditor.request===request&&manualOriginValid();}
function manualInvalidate(){manualEditor.request++;manualEditor.report=null;manualEditor.error='';manualEditor.busy=false;renderManualPreview();}
function manualReady(){return !!manualEditor.report&&manualEditor.checked===JSON.stringify(manualConfig())&&manualOriginValid();}
function manualAxisPlot(edges,label){const left=38,right=562,low=edges[0],high=edges.at(-1),x=v=>left+(v-low)/(high-low)*(right-left);return ui`<svg class="manual-axis-plot" viewBox="0 0 600 76" role="img" aria-label="${label}分箱边界"><text x="8" y="17">${label} / ppm</text>${edges.slice(0,-1).map((v,i)=>`<rect x="${x(v)}" y="27" width="${x(edges[i+1])-x(v)}" height="20" class="${i%2?'alternate':''}"><title>[${v}, ${edges[i+1]}) ppm</title></rect>`).join('')}<text x="${left}" y="66">${low}</text><text x="${right}" y="66" text-anchor="end">${high}</text></svg>`;}
function manualPreviewBody(){
 const e=manualEditor,r=e.report;
 if(e.busy)return tx('<p role="status">正在核对边界与列数…</p>');
 if(e.error)return `<div class="error-box" role="alert">${escapeHtml(uiMessage(e.error))}</div>`;
 if(!manualOriginValid())return tx('<div class="error-box">当前分析已变化，请关闭后重新打开分箱配置。</div>');
 if(!r)return tx('<div class="manual-preview-empty"><h3>先检查网格</h3><p>预览会展开实际边界和列数，不读取参考谱，也不运行模型。</p><p>各区间左闭右开，终点属于范围外；最后一个箱不足设定宽度时保留短箱。</p></div>');
 return ui`<h3>${r.features} 列特征 · ${r.grids.length} 组网格</h3><p>边界由配置给定，不从谱表学习。多组网格分别编码同一份观测，可用于全局和局部精细区间。</p>${r.grids.map((grid,i)=>ui`<section class="manual-grid-preview"><h4>网格 ${i+1}</h4>${manualAxes.map(([key,label])=>manualAxisPlot(grid.axes[key],label)).join('')}<p>${manualAxes.map(([key,label])=>label+': '+(grid.axes[key].length-1)).join(' · ')} ${tx('范围内分箱')}</p></section>`).join('')}<details><summary>查看实际边界与有序特征列</summary><pre>${escapeHtml(JSON.stringify(r,null,2))}</pre></details>`;
}
function renderManualPreview(){setUiHtml($('#manual-feature-preview'),manualPreviewBody);const apply=$('[data-action="manual-apply"]');if(apply)apply.disabled=!manualReady()||manualEditor.busy;const check=$('[data-action="manual-check"]');if(check)check.disabled=manualEditor.busy;}
function manualEditorBody(){
 const f=manualEditor.form;
 return ui`<p class="manual-intro">设置范围与箱宽，或输入显式边界。修改只在点击应用后进入当前分析。所有位移单位为ppm，小数使用点号。</p><div class="manual-editor-layout"><section class="manual-fields"><div class="manual-policy"><label>分箱聚合<select data-manual-policy="aggregation"><option value="count" ${f.aggregation==='count'?'selected':''}>计数 · 保留观测次数</option><option value="presence" ${f.aggregation==='presence'?'selected':''}>有无 · 每箱0或1</option></select></label><label>范围外观测<select data-manual-policy="outside"><option value="separate" ${f.outside==='separate'?'selected':''}>独立上下溢出箱</option><option value="ignore" ${f.outside==='ignore'?'selected':''}>不进入分箱计数</option></select></label><label>HSQC相同坐标<select data-manual-policy="hsqc_pairs"><option value="unique" ${f.hsqc_pairs==='unique'?'selected':''}>每份谱去重</option><option value="observations" ${f.hsqc_pairs==='observations'?'selected':''}>保留明确关联次数</option></select></label><div><label><input type="checkbox" data-manual-policy="c_type" ${f.c_type?'checked':''}>碳类型分箱（含未知）</label><label><input type="checkbox" data-manual-policy="summary" ${f.summary?'checked':''}>原始观测统计特征</label></div></div>${f.grids.map((g,i)=>ui`<section class="manual-grid-fields"><header><h3>网格 ${i+1}</h3>${f.grids.length>1?`<button class="text-button" data-action="manual-remove" data-value="${i}">${tx('移除网格')}</button>`:''}</header>${manualAxes.map(([key,label])=>{const a=g[key];return ui`<div class="manual-axis-fields"><div><b>${label} / ppm</b><select aria-label="${label}边界方式" data-manual-grid="${i}" data-manual-axis="${key}" data-manual-field="mode"><option value="uniform" ${a.mode==='uniform'?'selected':''}>范围与箱宽</option><option value="edges" ${a.mode==='edges'?'selected':''}>显式边界</option></select></div>${a.mode==='edges'?ui`<label>按升序填写边界<input value="${escapeHtml(a.edges)}" data-manual-grid="${i}" data-manual-axis="${key}" data-manual-field="edges" placeholder="0, 20, 40, 80, 230"></label>`:`<div class="manual-range-fields">${[['start',tx('起点')],['stop',tx('终点')],['width',tx('箱宽')]].map(([field,name])=>`<label>${name}<input inputmode="decimal" value="${escapeHtml(a[field])}" data-manual-grid="${i}" data-manual-axis="${key}" data-manual-field="${field}" maxlength="50"></label>`).join('')}</div>`}</div>`;}).join('')}</section>`).join('')}<button class="text-button" data-action="manual-add" ${f.grids.length>=3?'disabled':''}>＋ 添加局部或多尺度网格</button><p class="input-hint">最多3组网格、每轴128个范围内分箱、总计4096列。网格重叠时分别编码，不相加成一套计数。未提供的氢不补齐。</p><button class="text-button" data-action="manual-reset">恢复初始网格</button></section><section class="manual-preview" id="manual-feature-preview"></section></div><footer><button data-action="manual-check">检查边界与列数</button><button class="primary" data-action="manual-apply" disabled>应用到当前分析</button></footer>`;
}
function renderManualEditor(){setUiHtml($('#manual-feature-content'),manualEditorBody);renderManualPreview();}
function openManualFeatures(){
 if(state.step>=3||state.submitBusy||dataset()?.entity!=='molecule')return;
 const config=state.feature_recipe?.kind==='manual_bins_v1'?state.feature_recipe:manualEditor.choice||manualDefaults,base=JSON.stringify([state.case,config]);
 if(manualEditor.base!==base){manualEditor.form=manualForm(config);manualEditor.base=base;}
 manualEditor.origin=JSON.stringify(requestBody());manualEditor.epoch++;manualEditor.request++;manualEditor.report=null;manualEditor.error='';manualEditor.busy=false;
 renderManualEditor();if(!$('#manual-feature-dialog').open)$('#manual-feature-dialog').showModal();
}
async function checkManualFeatures(){
 if(manualEditor.busy||!manualOriginValid())return;const config=manualConfig();
 if(!validManualFeatureRecipe(config)){manualEditor.error=tx('请填写有效范围、正箱宽或严格递增的边界。');renderManualPreview();return;}
 const epoch=manualEditor.epoch,request=++manualEditor.request;manualEditor.busy=true;manualEditor.error='';manualEditor.report=null;renderManualPreview();
 try{const r=await api('/api/features/manual-preview',{configuration:config});if(!manualCurrent(epoch,request))return;manualEditor.report=r;manualEditor.checked=JSON.stringify(config);}
 catch(error){if(manualCurrent(epoch,request))manualEditor.error=error.message;}
 finally{if(manualEditor.epoch===epoch&&manualEditor.request===request&&$('#manual-feature-dialog').open){manualEditor.busy=false;renderManualPreview();}}
}
window.handleManualFeaturesAction=async function(action,value){
 if(!action.startsWith('manual-'))return false;
 if(action==='manual-open')openManualFeatures();
 if(action==='manual-check')await checkManualFeatures();
 if(action==='manual-apply'&&manualReady()){state.feature_recipe=structuredClone(manualEditor.report.configuration);manualEditor.choice=structuredClone(state.feature_recipe);$('#manual-feature-dialog').close();invalidate();render();}
 if(action==='manual-reset'){manualEditor.form=manualForm(manualDefaults);manualInvalidate();renderManualEditor();}
 if(action==='manual-remove'){manualEditor.form.grids.splice(Number(value),1);manualInvalidate();renderManualEditor();}
 if(action==='manual-add'&&manualEditor.form.grids.length<3){const low=manualEditor.form.grids.length===1?20:100,high=low+60;const g={c:{start:low,stop:high,width:5},h:{start:0,stop:6,width:.5},hsqc_c:{start:low,stop:high,width:10},hsqc_h:{start:0,stop:6,width:1}};manualEditor.form.grids.push(manualForm({...manualDefaults,grids:[g]}).grids[0]);manualInvalidate();renderManualEditor();}
 return true;
};
document.addEventListener('input',event=>{const e=event.target;if(e.dataset.manualGrid!==undefined&&e.dataset.manualField!=='mode'){manualEditor.form.grids[Number(e.dataset.manualGrid)][e.dataset.manualAxis][e.dataset.manualField]=e.value;manualInvalidate();}});
document.addEventListener('change',event=>{const e=event.target;
 if(e.dataset.manualPolicy){manualEditor.form[e.dataset.manualPolicy]=e.type==='checkbox'?e.checked:e.value;manualInvalidate();}
 if(e.dataset.manualField==='mode'){manualEditor.form.grids[Number(e.dataset.manualGrid)][e.dataset.manualAxis].mode=e.value;manualInvalidate();renderManualEditor();}
});
document.addEventListener('pfn-locale-change',()=>{if($('#manual-feature-dialog').open)renderManualEditor();});
document.addEventListener('DOMContentLoaded',()=>{$('#manual-feature-dialog').addEventListener('close',()=>{manualEditor.epoch++;manualEditor.request++;manualEditor.busy=false;});});
function renderManualRecipeControls(locked){return ui`<section class="adaptive-controls"><label for="feature-recipe-kind">分箱方式<select id="feature-recipe-kind" ${locked?'disabled':''}><option value="fixed">归档固定网格（默认）</option><option value="manual" selected>手动网格分箱</option><option value="adaptive" ${!adaptiveFeatureAvailable()?'disabled':''}>Context分位数分箱（实验）</option></select></label><p class="analysis-help">${state.feature_recipe.grids.length} 组网格 · ${state.feature_recipe.aggregation==='count'?tx('计数'):tx('有无')} · ${tx('边界由配置给定')}</p><button class="quiet" data-action="manual-open" ${locked?'disabled':''}>配置与预览网格</button><p class="analysis-help">参考谱与未知谱共用边界，不学习新的分箱规则。</p></section>`;}
function renderManualFeatureResult(result){const f=result.feature_recipe,p=f.protocol;return ui`<section class="adaptive-feature-result manual-feature-result"><h3>本次手动网格</h3><p>边界由保存的配置给定，未从参考或未知谱学习。${f.context_cache.reused?tx('本次复用已保存的Context特征。'):tx('本次按选定网格生成Context特征。')}</p><p>${p.features} 个原始特征列，模型实际使用 ${result.feature_state.retained_columns} 列。</p><div class="table-scroll"><table><thead><tr><th>网格</th><th>观测轴</th><th>范围 / ppm</th><th>范围内分箱</th></tr></thead><tbody>${p.grids.flatMap((g,i)=>manualAxes.map(([k,label])=>`<tr><td>${i+1}</td><td>${label}</td><td>${g.axes[k][0]} – ${g.axes[k].at(-1)}</td><td>${g.axes[k].length-1}</td></tr>`)).join('')}</tbody></table></div><p>${p.configuration.outside==='separate'?tx('各轴另设上下溢出箱。'):tx('范围外观测不进入分箱计数。')}${tx('多组网格分别编码；原始氢观测不补齐。')}</p><details><summary>查看分箱边界与特征列</summary><pre>${escapeHtml(JSON.stringify(p,null,2))}</pre></details></section>`;}
