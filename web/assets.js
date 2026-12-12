/* UI_LOCALE_V1 */
'use strict';
const assetStatus={get ready(){return tx("可调用");},get checking(){return tx("正在校验");},get unregistered(){return tx("未登记");},get missing_checkpoint(){return tx("缺少权重");},get size_mismatch(){return tx("文件不符");},get checksum_mismatch(){return tx("校验不符");},get dependency_mismatch(){return tx("依赖不符");},get adapter_unavailable(){return tx("待适配");},get changed(){return tx("需要重验");}};
function officialAsset(){return state.boot?.assets?.models?.models.find(m=>m.model_id==='official_tabpfn3')||{ready:false,status:'unregistered',reason:tx('官方模型尚未登记。')};}
function renderModelBlockers(){
 if(!state.preview||state.preview.model_ready!==false)return '';
 return ui`<div class="asset-blocker" role="status"><strong>NMR 输入检查通过，模型尚未就绪</strong><p>${(state.preview.model_blockers||[]).map(value=>escapeHtml(uiMessage(value))).join('；')}</p><button class="text-button" data-view="methods">查看项目资产与处理方法 →</button></div>`;
}
function renderModelAssets(){
 const assets=state.boot.assets||{},models=assets.models?.models||[],formal=finalModelPoolReady();
 const row=model=>ui`<div class="method-item"><div><b>${escapeHtml(registeredModelLabel(model))}</b>${!model.ready?`<small>${escapeHtml(uiMessage(model.reason))}</small>`:''}<details class="asset-file-details"><summary>本地文件与版本</summary><p class="code">${escapeHtml(model.checkpoint_path||'')}</p><p class="code">SHA256 ${escapeHtml(model.expected_sha256||'')}</p></details></div><span class="tag ${model.ready?'':model.status==='checking'?'neutral':'error'}">${assetStatus[model.status]||escapeHtml(model.status)}</span></div>`;
 const active=models.filter(model=>model.model_id==='official_tabpfn3'||model.deployment?.role||!formal);
 const historical=models.filter(model=>!active.includes(model));
 return ui`<section class="method-section model-assets-section"><div><h2>本地模型资产</h2><button data-action="refresh-assets" ${state.assetsRefreshing||assets.models?.checking?'disabled':''}>${state.assetsRefreshing||assets.models?.checking?tx('正在检查项目资产…'):tx('重新检查项目资产')}</button></div><div class="method-list">${active.map(row).join('')}${historical.length?ui`<details><summary>历史模型版本</summary>${historical.map(row).join('')}</details>`:''}</div></section>`;
}
function renderGettingStarted(){
 const assets=state.boot.assets||{},official=officialAsset(),rules=state.boot.rule_catalog?.frozen_fragments||{},ordinary=state.boot.starter_targets||[];
 const targets=[ordinary.find(t=>t.id==='builtin.benzene'),ordinary.find(t=>t.id.startsWith('builtin.scaffold.')),rules.examples?.[0]].filter(Boolean);
 const ruleName=t=>t.matching==='ring_safe_induced_fragment_v1'?tx('原412 · 完整环系片段'):t.id.startsWith('builtin.scaffold.')?tx('Murcko骨架（精确比较）'):tx('子结构存在性');
 return ui`<div class="workbench"><main class="main-work getting-started"><div class="page-heading"><div><h1>新建预测任务</h1><p>先选择预测目标，再连接参考数据与模型。</p></div><span class="page-tag">本地工作区</span></div><section class="first-use-intro"><h2>先选目标，组合可以保存</h2><p>选择子结构、Murcko骨架或原412片段，按需要增减。目标库与集合保存无需NMR或模型权重。</p><div class="first-use-actions"><button class="primary" data-view="library">选择结构目标 →</button><button data-action="open-reference-import">导入结构与 NMR 参考库 →</button></div></section><ol class="first-use-flow"><li><b>01 · 选择目标</b><span>浏览规则结构，增减并保存组合</span></li><li><b>02 · 连接参考</b><span>导入已知结构与NMR，准备标签并检查支持</span></li><li><b>03 · 输入与预测</b><span>检查未知NMR与模型，再运行预测</span></li></ol>${targets.length?ui`<section class="starter-library"><div class="section-heading"><h2>已安装的结构规则</h2><button class="text-button" data-view="library">打开目标库 →</button></div><div class="starter-target-grid">${targets.map(t=>ui`<div><img src="/api/target-image?revision=${t.revision}" alt="${escapeHtml(t.alias||t.id)}的查询结构"><b>${escapeHtml(uiBuiltinAlias({...t,owner:'builtin'}))}</b><small>${ruleName(t)}</small></div>`).join('')}</div><p class="input-hint">规则图用于选择预测目标，不代表未知分子的结构。稳定ID可以直接使用，名称可选。</p>${rules.status==='installed'?ui`<p class="input-hint">已安装原412词表：${rules.count} 个片段定义。参考支持需连接数据后检查。</p>`:ui`<p class="input-hint">原412词表尚不可用；子结构与Murcko目标仍可选择和保存。</p>`}</section>`:''}</main><aside class="aside-plan"><div class="plan-scroll"><h2>项目就绪情况</h2><p class="subtitle">规则、参考与模型分别检查</p><section class="plan-section"><h3>参考数据</h3><div class="stats"><div><strong>${assets.reference_snapshots||0}</strong><span>已导入快照</span></div><div><strong>${assets.reference_tasks||0}</strong><span>已构建任务</span></div></div><p class="input-hint">没有参考也能保存目标组合。运行前需连接已知参考并准备索引。</p></section><section class="plan-section"><h3>官方通用模型</h3><span class="tag ${official.ready?'':'neutral'}">${assetStatus[official.status]||official.status}</span><p class="startup-model-reason">${escapeHtml(uiMessage(official.reason))}</p><button class="text-button" data-view="methods">模型与项目资产 →</button></section><section class="plan-section"><h3>默认584骨架任务</h3><p class="library-note">${assets.vocabularies?.status==='recovered'?tx('584词表已核验恢复。'):tx('历史词表文件尚未安装。')}运行需要对应参考与已准备标签；新结构的自家骨架自动标注尚未接入。</p></section></div><div class="plan-footer"><p>${assets.import_example_available?tx('当前项目已安装练习参考库，可从导入窗口加载体验。'):tx('尚未安装练习参考库。可下载格式模板，导入自己的真实参考数据。')}</p><button data-action="open-reference-import">打开导入窗口 →</button></div></aside></div>`;
}

async function refreshAssets(force=false){
 const previous=JSON.stringify(state.boot.assets),assets=await api(force?'/api/assets/refresh':'/api/assets',force?{}:undefined);state.boot.assets=assets;
 if(state.preview){const m=selectedModelAsset();state.preview.model_ready=m.ready;state.preview.ready=state.preview.input_ready!==false&&m.ready;state.preview.model_blockers=m.ready?[]:[m.reason];}
 if(previous!==JSON.stringify(assets)&&['methods','workbench'].includes(state.view))render();
}
window.handleAssetAction=async function(action){
 if(action!=='refresh-assets')return false;
 if(state.assetsRefreshing)return true;
 state.assetsRefreshing=true;render();try{await refreshAssets(true);}finally{state.assetsRefreshing=false;render();}return true;
};
