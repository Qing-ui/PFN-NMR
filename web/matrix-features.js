/* UI_LOCALE_V1 */
'use strict';
const matrixView={generation:0,loading:false,busy:false,error:'',case:null,targets:[],features:[],feature:null,query:null,reference:null,
 name:'',title:'',mode:'query',model:'official_tabpfn3',strategy:'native',estimators:1,limit:0,method:'raw',decision:'none',threshold:.5,
 preview:null,previewSignature:null,job:null,result:null,row:0,page:0,pending:null,polling:false};
const matrixDialog=()=>$('#matrix-dialog');
const matrixSource=()=>state.boot?.datasets.find(d=>d.id===matrixView.case);
const matrixSessionKey=()=> 'pfn-matrix-job:'+state.boot.workspace_id;
function matrixMessage(error){return escapeHtml(uiMessage(error||''));}
function matrixCaption(id){const d=matrixSource(),c=d?.classes.find(c=>c.id===id);return c?uiRegisteredClass(c,d):id;}
function matrixImage(id){const index=matrixSource()?.classes.findIndex(c=>c.id===id);return index>=0?`/api/depict?case=${encodeURIComponent(matrixView.case)}&index=${index}`:'';}
function matrixControls(){return ui`<button class="quiet" data-action="matrix-open" ${!dataset()?'disabled':''}>使用预计算特征</button>`;}
function renderMatrixMethods(){return ui`<section class="method-section"><div><h2>预计算自定义特征</h2><p>把已有算法生成的特征接入当前化学任务。参考按实体ID绑定，未知输入复用相同列和状态。</p></div><div><button data-action="matrix-open" ${!dataset()?'disabled':''}>打开特征与预测</button><p class="input-hint">外部算法由用户运行；平台不执行上传的Python。</p></div></section>`;}
function matrixBody(){
 const v=matrixView,{input_kind,...configuration}=matrixPlanConfiguration();
 const b={...configuration,title:v.title};
 if(v.mode==='query')b.query_upload_id=v.query?.upload_id;
 const reference=matrixPlanReference();
 if(reference)b.plan_ref=reference;
 return b;
}
function matrixPlanConfiguration(){
 const v=matrixView;
 const configuration={input_kind:'precomputed',case:v.case,targets:[...v.targets],feature_set_id:v.feature,
  mode:v.mode,model_id:v.model,estimators:v.estimators,class_strategy:v.strategy,code_rows:v.codeRows||8,
  context_per_class:v.limit,probability_method:v.method};
 if(v.decision==='fixed')configuration.decision={method:'fixed',threshold:v.threshold};
 if(v.decision==='official')configuration.decision={method:'official',metric:v.metric||'f1'};
 return configuration;
}
function matrixPlanReference(){
 const plan=matrixView.plan;
 if(plan&&planSignature(plan.configuration)===planSignature(matrixPlanConfiguration()))return {id:plan.id,revision:plan.revision};
}
function matrixPlanStrip(){
 const v=matrixView,plan=v.plan,reference=matrixPlanReference();
 const status=plan?(reference?(plan.readiness?.ready?tx('将使用此方案版本'):tx('此方案版本需检查')):
  tx('设置已修改 · 临时配置')):tx('保存后可从方案库直接输入新样品。');
 return ui`<section class="matrix-plan-strip">
  <div><strong>${plan?escapeHtml(plan.name)+' · v'+plan.number:tx('已保存任务')}</strong><small>${escapeHtml(status)}</small></div>
  <div><button class="quiet" data-action="matrix-save-plan" ${!v.feature||v.busy||v.pending?'disabled':''}>${plan?tx('保存设置'):tx('保存任务')}</button>
  ${plan?ui`<button class="text-button" data-action="matrix-detach-plan">临时配置</button>`:''}</div>
 </section>${plan&&reference&&!plan.readiness?.ready?`<p class="error-text">${matrixMessage(plan.readiness?.blockers?.join('；'))}</p>`:''}`;
}
function matrixMetricControl(){
 if(matrixView.decision!=='official')return '';
 return ui`<label>阈值选择指标<select id="matrix-metric">${Object.entries(decisionMetrics).map(([key,label])=>
  `<option value="${key}" ${matrixView.metric===key?'selected':''}>${escapeHtml(label)}</option>`).join('')}</select></label>`;
}
function matrixCodeRowsControl(){
 if(matrixView.strategy!=='manyclass')return '';
 return ui`<label>ManyClass 编码行数<select id="matrix-code-rows">${[4,8,16].map(value=>
  `<option ${matrixView.codeRows===value?'selected':''}>${value}</option>`).join('')}</select></label>`;
}
function matrixResultPlan(job){
 if(!job.saved_plan)return '';
 const {name,number}=job.saved_plan;
 return ui`<dt>保存的方案</dt><dd>${escapeHtml(name)} · v${number}
  <button class="text-button" data-action="matrix-view-plan">打开对应版本</button></dd>`;
}
function matrixSignature(){return JSON.stringify(matrixBody());}
function matrixChanged(){matrixView.generation++;matrixView.preview=null;matrixView.previewSignature=null;matrixView.error='';}
function matrixModelOptions(){return (state.boot.assets?.models?.models||[]).map(m=>`<option value="${escapeHtml(m.model_id)}" ${matrixView.model===m.model_id?'selected':''}>${escapeHtml(modelLabelForId(m.model_id))}</option>`).join('');}
function matrixMissingInput(){const v=matrixView;return !v.feature?tx('先选择或登记参考特征。'):v.mode==='query'&&!v.query?tx('再选择未知特征包。'):'';}
function matrixUploadTable(value){
 if(!value)return '';
 return ui`<details class="matrix-values"><summary>检查前8行与列定义</summary><div class="table-scroll"><table><thead><tr><th>实体ID</th>${value.column_preview.map(c=>`<th>${escapeHtml(c.name)}<small>${escapeHtml(c.unit)}</small></th>`).join('')}</tr></thead><tbody>${value.row_preview.map((id,i)=>`<tr><th>${escapeHtml(id)}</th>${value.values_preview[i].map(x=>`<td>${x}</td>`).join('')}</tr>`).join('')}</tbody></table></div><p>${escapeHtml(value.fit_policy==='fixed'?tx('声明为固定转换，无外部拟合。'):tx('声明为Context拟合，运行前核对实际Context。'))}</p></details>`;
}
function matrixTargetStrip(){
 const v=matrixView;return ui`<aside class="matrix-target-strip"><h3>本次化学目标</h3><p class="matrix-task-title">${escapeHtml(uiDatasetTitle(matrixSource()))}</p><div data-count="${Math.min(v.targets.length,6)}">${v.targets.slice(0,6).map(t=>`<figure><img src="${matrixImage(t)}" alt="${escapeHtml(matrixCaption(t))}"><figcaption>${escapeHtml(matrixCaption(t))}</figcaption></figure>`).join('')}</div><p>${v.targets.length} 个已选目标 · 结构图来自已知参考或目标定义。</p></aside>`;
}
function matrixEvaluation(value,multi){
 const rows=multi?Object.entries(value).map(([id,v])=>({id,...v})):[{id:tx('当前分类器'),...value}];
 return ui`<p>以下分数只描述已有已知测试行，不是未知样品的身份概率。</p><table><thead><tr><th>化学目标</th><th>已知测试行</th><th>分类准确率</th><th>Macro F1</th><th>未知标签行（不评分）</th></tr></thead><tbody>${rows.map(r=>`<tr><th>${escapeHtml(multi?matrixCaption(r.id):r.id)}</th><td>${r.known_rows??r.rows??0}</td><td>${r.accuracy==null?'—':(r.accuracy*100).toFixed(1)+'%'}</td><td>${r.macro_f1==null?'—':r.macro_f1.toFixed(3)}</td><td>${r.unknown_rows??0}</td></tr>`).join('')}</tbody></table><p>F1衡量分类表现，不是准确率。小样本仅用于流程检查。</p>`;
}
function matrixForm(){
 const v=matrixView,multi=matrixSource()?.target_kind==='multilabel',f=v.features.find(f=>f.id===v.feature);
 return ui`<div class="matrix-columns"><aside class="matrix-source"><h3>参考特征</h3><p>先在当前参考库上登记特征，标签、分组和角色沿用原任务。</p><label>已登记特征<select id="matrix-feature"><option value="">选择参考特征</option>${v.features.map(f=>`<option value="${f.id}" ${v.feature===f.id?'selected':''}>${escapeHtml(f.name)} · ${f.rows} × ${f.columns}${f.ready?'':' · '+tx('文件未就绪')}</option>`).join('')}</select></label>${f?ui`<p>${f.role_counts.context} 条Context · ${f.role_counts.calibration} 条Calibration · ${f.role_counts.evaluation} 条Evaluation</p>`:''}<hr><label>特征名称<input id="matrix-name" maxlength="100" value="${escapeHtml(v.name)}" placeholder="给这组特征取一个名称"></label><button data-action="matrix-reference-file" ${v.busy?'disabled':''}>选择参考特征包</button>${v.reference?ui`<p class="matrix-file-name">${escapeHtml(v.reference.source_name)}</p><p>${v.reference.rows} 行 · ${v.reference.columns} 列</p>${matrixUploadTable(v.reference)}<button data-action="matrix-import" ${v.busy||!v.name.trim()?'disabled':''}>登记到当前参考</button>`:''}<details><summary>如何准备文件</summary><p>先下载参考实体及Context清单。用自己的算法生成float32矩阵，再用导出脚本打包。</p><button data-action="matrix-template" ${v.busy?'disabled':''}>下载参考与Context清单</button><a href="/api/matrix-features/exporter" download>下载打包脚本</a><p>列定义需包含名称、顺序、含义、单位与观测来源。转换声明需包含代码、环境、参数和冻结状态。</p></details></aside><section class="matrix-main"><h3>输入与运行</h3>${matrixPlanStrip()}<div class="matrix-settings"><label>运行名称<input id="matrix-title" maxlength="100" value="${escapeHtml(v.title)}"></label><label>运行方式<select id="matrix-mode"><option value="query" ${v.mode==='query'?'selected':''}>预测未知样品</option><option value="evaluation" ${v.mode==='evaluation'?'selected':''}>检验已有Evaluation特征</option></select></label></div>${v.mode==='query'?ui`<div class="matrix-query-input"><button class="${v.query?'quiet':'primary'}" data-action="matrix-query-file" ${v.busy?'disabled':''}>选择未知特征包</button>${v.query?ui`<p class="matrix-file-name">${escapeHtml(v.query.source_name)}</p><p>${v.query.rows} 行 · ${v.query.columns} 列</p>${matrixUploadTable(v.query)}`:tx('<p>未知输入仅包含特征值及用户样品标识，不需要真实结构或标签。</p>')}</div>`:tx('<p class="matrix-query-input">只预测此特征集覆盖的独立Evaluation行。未知监督不会计为阴性。</p>')}<div class="matrix-settings"><label>调用模型<select id="matrix-model">${matrixModelOptions()}</select></label><label>概率方法<select id="matrix-method"><option value="raw" ${v.method==='raw'?'selected':''}>原始模型概率</option><option value="official_temperature" ${v.method==='official_temperature'?'selected':''} ${multi||v.targets.length>160?'disabled':''}>官方温度校准</option></select></label>${multi?ui`<label>结构判定<select id="matrix-decision"><option value="none" ${v.decision==='none'?'selected':''}>仅显示概率</option><option value="fixed" ${v.decision==='fixed'?'selected':''}>自定判定线</option><option value="official" ${v.decision==='official'?'selected':''}>官方阈值优化</option></select></label>${matrixMetricControl()}${v.decision==='fixed'?ui`<label>判定线（0–1）<input id="matrix-threshold" type="number" min="0" max="1" step="0.01" value="${v.threshold}"></label>`:''}`:''}</div><details><summary>Context与计算设置</summary><div class="matrix-settings"><label>类别策略<select id="matrix-strategy"><option value="native" ${v.strategy==='native'?'selected':''}>原生分类（至多160类）</option><option value="manyclass" ${v.strategy==='manyclass'?'selected':''} ${multi?'disabled':''}>官方ManyClass</option></select></label>${matrixCodeRowsControl()}<label>模型集成数<select id="matrix-estimators">${[1,2,4,8,10].map(n=>`<option ${v.estimators===n?'selected':''}>${n}</option>`).join('')}</select></label><label>每类Context组数<select id="matrix-limit" ${multi?'disabled':''}>${[0,2,4,8,16].map(n=>`<option value="${n}" ${v.limit===n?'selected':''}>${n||tx('全部合格Context')}</option>`).join('')}</select></label></div><p>平台仅用实际Context筛除恒定列；最多4096行、2000个有效特征。Query不更新状态。</p></details>${v.preview?matrixPreview(v.preview):''}</section>${matrixTargetStrip()}</div>`;
}
function matrixPreview(p){return ui`<section class="matrix-check" role="status"><strong>${p.ready?tx('检查通过，可以运行'):tx('输入已对齐，模型尚未就绪')}</strong><p>${p.input_count} 行输入 · ${p.targets.length} 个输出目标</p>${p.blockers.map(b=>`<p class="error-text">${matrixMessage(b)}</p>`).join('')}<details><summary>查看实际Context与有效列</summary><table><thead><tr><th>化学目标</th><th>Context行数</th><th>有效列 / 原始列</th></tr></thead><tbody>${p.items.map(i=>`<tr><th>${escapeHtml(p.target_kind==='multilabel'?matrixCaption(i.id):tx('当前分类器'))}</th><td>${i.prepared.context_rows}</td><td>${i.prepared.retained_columns} / ${i.prepared.raw_columns}</td></tr>`).join('')}</tbody></table><p>这些检查不能证明外部特征算法未使用真实标签或未知结构，请核对自己的计算流程。</p></details></section>`;}
function matrixRun(){
 const j=matrixView.job,stages={checking:tx('核对特征、标签与模型'),reading_features:tx('读取已定位的特征行'),preparing_model:tx('准备本地模型与Context'),calibrating:tx('准备独立Calibration状态'),predicting:tx('执行预测'),saving:tx('保存预测与来源'),complete:tx('运行完成')};
 return ui`<section class="matrix-run"><p class="matrix-file-name">${escapeHtml(j.title)}</p><h3>${statusLabels[j.status]||escapeHtml(j.status)}</h3><p>${escapeHtml(stages[j.progress?.stage]||tx('等待本地串行队列'))}</p>${j.progress?.target_total?ui`<p>目标分类器 ${j.progress.target_index} / ${j.progress.target_total}</p>`:''}<p>${j.input_count} 行输入 · ${j.targets.length} 个输出目标</p>${j.error?`<p class="error-text">${matrixMessage(j.error)}</p>`:''}<p>可以关闭窗口；运行仍可从运行记录打开。</p></section>`;
}
function matrixResultSource(r){
 return ui`<aside class="matrix-result-source"><h3>本次分析</h3><dl><dt>化学任务</dt><dd>${escapeHtml(uiDatasetTitle(matrixSource()))}</dd><dt>输入特征</dt><dd>${escapeHtml(r.feature_set.name)}</dd><dt>实际模型</dt><dd>${escapeHtml(modelLabelForId(r.job.model_id))}</dd>${matrixResultPlan(r.job)}</dl><p>${r.row_ids.length} 行输入 · ${r.classes.length} 个输出目标</p><p>结构图用于核查候选或规则。样品ID和输入特征来自本次上传或参考记录。</p></aside>`;
}
function matrixThresholdDetails(r){
 const lines=Object.entries(r.result.thresholds||{});if(!lines.length)return '';
 return ui`<details><summary>各结构目标的判定依据</summary><table><thead><tr><th>化学目标</th><th>判定线</th><th>来源</th></tr></thead><tbody>${lines.map(([id,line])=>`<tr><th>${escapeHtml(matrixCaption(id))}</th><td>${(line.threshold*100).toFixed(1)}%</td><td>${escapeHtml(line.status==='fallback_insufficient_matrix_support'?tx('独立校准组不足，保留50%'):line.status==='fixed_by_user'?tx('用户指定'):tx('由独立Calibration选出'))}</td></tr>`).join('')}</tbody></table></details>`;
}
function matrixResults(){
 const v=matrixView,r=v.result,i=v.row,multi=r.result.target_kind==='multilabel',order=r.classes.map((id,k)=>({id,k,p:r.probabilities[i][k]})).sort((a,b)=>b.p-a.p),shown=multi?order:order.slice(v.page*24,v.page*24+24);
 return ui`<section class="matrix-results"><div class="matrix-result-heading"><div><h3>${multi?tx('所选结构目标的预测'):tx('类别候选')}</h3><p>${escapeHtml(r.job.title)}</p></div><label>当前输入<select id="matrix-row">${r.row_ids.map((id,k)=>`<option value="${k}" ${k===i?'selected':''}>${escapeHtml(r.parent_ids[k]===id?id:r.parent_ids[k]+' · '+id)}</option>`).join('')}</select></label></div><p>${matrixSource()?.entity==='carbon_resonance'?tx('以下为这条碳峰特征行的局部环境候选；图示来自已定义环境。'):multi?tx('每个结构目标独立判断，概率不相加。'):tx('概率对应所选类别。图示为已知参考或目标定义，不代表确定了未知分子结构。')}</p><div class="matrix-result-body"><div><div class="matrix-chemical-results" data-count="${Math.min(shown.length,3)}">${shown.map((t,k)=>{const line=r.result.thresholds?.[t.id];return ui`<article><div class="matrix-candidate-label">${multi?tx('独立结构目标'):ui`类别候选 ${v.page*24+k+1}`}</div><img src="${matrixImage(t.id)}" alt="${escapeHtml(matrixCaption(t.id))}"><div class="matrix-candidate-value"><strong>${escapeHtml(matrixCaption(t.id))}</strong><b>${(t.p*100).toFixed(1)}%</b></div>${line?ui`<p class="matrix-decision ${r.decisions[i][t.k]?'met':''}">${r.decisions[i][t.k]?tx('达到本次判定线'):tx('未达到本次判定线')}</p>`:''}</article>`;}).join('')}</div>${!multi&&order.length>24?ui`<div class="matrix-pagination"><button data-action="matrix-page" data-value="${v.page-1}" ${v.page===0?'disabled':''}>上一页</button><span>第 ${v.page+1} / ${Math.ceil(order.length/24)} 页</span><button data-action="matrix-page" data-value="${v.page+1}" ${(v.page+1)*24>=order.length?'disabled':''}>下一页</button></div>`:''}<details><summary>特征、模型与检验依据</summary><p>${escapeHtml(r.feature_set.name)} · ${escapeHtml(modelLabelForId(r.job.model_id))}</p><p>${r.result.probability_method==='official_temperature'?tx('官方温度校准'):tx('原始模型概率')}</p><p>特征由外部计算；本次运行未从原始NMR重新编码。</p>${r.result.feature_states.map((s,k)=>ui`<p>${multi?escapeHtml(matrixCaption(r.classes[k])):tx('当前分类器')} · ${s.retained_columns} / ${s.raw_columns} 个有效特征 · Query不更新状态</p>`).join('')}${r.result.evaluation?matrixEvaluation(r.result.evaluation,multi):''}${multi?matrixThresholdDetails(r):''}<details><summary>精确版本与来源</summary><pre>${escapeHtml(JSON.stringify({feature_set_id:r.feature_set.id,feature_schema_sha256:r.result.feature_schema_sha256,external_state_sha256:r.result.external_state_sha256,execution_fingerprint:r.result.execution_fingerprint},null,2))}</pre></details></details></div>${matrixResultSource(r)}</div></section>`;
}
function renderMatrix(){
 if(!matrixDialog()?.open)return;
 const v=matrixView,content=$('#matrix-content'),key=(v.result?'result':v.job?'run':'setup')+':'+(v.job?.id||v.case),same=content.dataset.viewKey===key;
 const scrolls=same?[content.scrollTop,content.querySelector('.matrix-source')?.scrollTop||0,content.querySelector('.matrix-main')?.scrollTop||0,content.querySelector('.matrix-target-strip')?.scrollTop||0]:[0,0,0,0];
 const folds=same?[...content.querySelectorAll('details')].map(e=>[e.querySelector('summary')?.textContent,e.open]):[];
 content.dataset.viewKey=key;content.innerHTML=v.loading?tx('<p class="matrix-loading">正在读取当前任务的特征…</p>'):v.result?matrixResults():v.job?matrixRun():matrixForm();
 for(const e of content.querySelectorAll('details')){const before=folds.find(f=>uiCanonical(f[0])===uiCanonical(e.querySelector('summary')?.textContent));if(before)e.open=before[1];}
 [content,content.querySelector('.matrix-source'),content.querySelector('.matrix-main'),content.querySelector('.matrix-target-strip')].forEach((e,i)=>{if(e)e.scrollTop=scrolls[i];});
 setUiHtml($('#matrix-actions'),()=>ui`<p class="${v.error?'error-text':'matrix-input-hint'}" role="${v.error?'alert':'status'}">${matrixMessage(v.error||(!v.job&&!v.loading?matrixMissingInput():''))}</p><div>${v.result?ui`${renderReportExportButton(true)}<a class="button" href="/api/jobs/${v.job.id}/csv" download>CSV ↓</a><button data-action="matrix-json">JSON ↓</button><a class="button" href="/api/jobs/${v.job.id}/query-bundle" download ${v.job.mode==='query'?'':'hidden'}>原未知特征包 ↓</a><button data-action="matrix-adjust">调整设置</button>`:v.job?ui`${v.job.status==='succeeded'?tx('<button data-action="matrix-reload">重新读取结果</button>'):!['failed','cancelled','interrupted'].includes(v.job.status)?tx('<button data-action="matrix-cancel">取消本次运行</button>'):tx('<button data-action="matrix-adjust">返回设置</button>')}`:ui`<button data-action="matrix-check" ${v.busy||v.loading||v.pending||matrixMissingInput()?'disabled':''}>检查特征与任务</button><button class="primary" data-action="matrix-submit" ${v.busy||!v.pending&&(!v.preview?.ready||v.previewSignature!==matrixSignature())?'disabled':''}>${v.busy?tx('正在处理…'):v.pending?tx('重新提交原请求'):tx('运行本地预测')}</button>`}</div>`);
 if(v.busy||v.pending)$('#matrix-content').querySelectorAll('input,select,button').forEach(el=>el.disabled=true);
}
async function openMatrix(plan=null){
 if(!plan&&(!dataset()||!state.selected.length))throw Error(tx('先选择化学任务和输出目标，再使用自定义特征。'));
 const v=matrixView,seq=++v.generation;
 const c=plan?.configuration;
 Object.assign(v,{case:c?.case||state.case,targets:[...(c?.targets||state.selected)],title:plan?.name||state.title,
  mode:c?.mode||'query',model:c?.model_id||state.model_id||'official_tabpfn3',strategy:c?.class_strategy||state.class_strategy||'native',
  estimators:c?.estimators||1,codeRows:c?.code_rows||8,limit:c?.context_per_class??(isMultilabel()?0:state.context_per_class||0),
  method:c?.probability_method||'raw',decision:c?.decision?.method||'none',threshold:c?.decision?.threshold??.5,metric:c?.decision?.metric||'f1',
  plan,features:plan?[{...plan.bindings.feature_set,ready:plan.readiness.data_ready}]:[],feature:c?.feature_set_id||null,query:null,reference:null,name:'',preview:null,
  previewSignature:null,job:null,result:null,pending:null,error:'',loading:true,busy:false,row:0,page:0});
 matrixDialog().showModal();renderMatrix();
 try{
  const features=await api('/api/matrix-features?case='+encodeURIComponent(v.case));
  if(seq!==v.generation)return;
  if(plan&&!features.some(f=>f.id===v.feature))features.unshift({...plan.bindings.feature_set,ready:plan.readiness.data_ready});
  v.features=features;
  if(!plan)v.feature=features.find(f=>f.ready)?.id||null;
 }
 catch(e){if(seq===v.generation)v.error=e.message;}
 finally{if(seq===v.generation){v.loading=false;renderMatrix();}}
}
function fetchMatrixPlan(reference,options){
 return api(`/api/plans/${encodeURIComponent(reference.id)}?revision=${encodeURIComponent(reference.revision)}`,undefined,options);
}
async function applyMatrixPlan(plan,adjust){
 const ticket=beginWorkspaceTransition('plan',plan.id+':'+plan.revision,tx('正在载入方案：')+plan.name,()=>applyMatrixPlan(plan,adjust));
 try{
  const fresh=await fetchMatrixPlan(plan,{signal:ticket.controller.signal});
  if(!workspaceCurrent(ticket))return false;
  if(fresh.id!==plan.id||fresh.revision!==plan.revision)throw Error(tx('预计算运行与保存的方案版本不一致'));
  if(!planDataset(fresh)||fresh.archived)throw Error(tx('当前方案不可打开，请先恢复来源或取消归档。'));
  if(!adjust&&!fresh.readiness.ready)throw Error(uiMessage(fresh.readiness.blockers.join('；')));
  if(!finishWorkspaceTransition(ticket))return false;
  await openMatrix(fresh);
  return true;
 }catch(error){return failWorkspaceTransition(ticket,error);}
 finally{if(workspaceTransition.pending===ticket){clearTimeout(ticket.timer);workspaceTransition.pending=null;updateWorkspaceTransition();}}
}
async function matrixUpload(file,kind){
 if(!file)return;
 const v=matrixView,seq=++v.generation;v.preview=null;v.error='';v.busy=true;renderMatrix();
 try{
  const response=await fetch('/api/matrix-features/upload?source_name='+encodeURIComponent(file.name),{method:'POST',headers:{'X-PFN-Token':state.boot.token,'Content-Type':'application/octet-stream'},body:file});
  const value=await response.json();if(!response.ok)throw Error(value.error||tx('特征文件读取失败。'));
  if(seq!==v.generation||!matrixDialog().open){api('/api/matrix-features/release',{upload_id:value.upload_id}).catch(()=>{});return;}
  if(value.kind!==kind){await api('/api/matrix-features/release',{upload_id:value.upload_id});throw Error(tx('特征包的用途与当前上传位置不同。'));}
  const old=v[kind==='reference'?'reference':'query'];if(old)api('/api/matrix-features/release',{upload_id:old.upload_id}).catch(()=>{});
  v[kind==='reference'?'reference':'query']=value;
 }catch(e){if(seq===v.generation)v.error=e.message;}
 finally{if(seq===v.generation){v.busy=false;renderMatrix();}}
}
function matrixDownload(value,name){const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([JSON.stringify(value,null,2)],{type:'application/json'}));a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);}
async function readMatrixJob(job,ticket){
 const options={signal:ticket?.controller.signal};
 const values=await Promise.all([api(`/api/jobs/${job.id}/input`,undefined,options),
  job.status==='succeeded'?api(`/api/jobs/${job.id}/result`,undefined,options):null,
  job.plan_ref?fetchMatrixPlan(job.plan_ref,options).catch(()=>null):null]);
 if(ticket&&!workspaceCurrent(ticket))return false;
 const [input,result,plan]=values;
 if(input.job_id!==job.id||input.input_kind!=='precomputed'||result&&result.job.id!==job.id)throw Error(tx('预计算结果与所选运行不一致。'));
 matrixView.generation++;
 Object.assign(matrixView,{case:job.case,targets:[...job.targets],feature:job.feature_set_id,features:[input.feature_set],query:null,reference:null,title:job.title,model:job.model_id,mode:job.mode,strategy:job.class_strategy,estimators:job.estimators,limit:job.context_per_class,
  method:job.probability_method,decision:job.decision?.method||'none',threshold:job.decision?.threshold??.5,metric:job.decision?.metric||'f1',
  codeRows:job.code_rows||8,plan,job,result,row:0,page:0,loading:false,error:'',pending:null,busy:false});
 if(!matrixDialog().open)matrixDialog().showModal();sessionStorage.setItem(matrixSessionKey(),job.id);renderMatrix();pollMatrix();return true;
}
window.openMatrixJob=readMatrixJob;
async function pollMatrix(){
 if(matrixView.polling||!matrixView.job)return;
 matrixView.polling=true;const id=matrixView.job.id;
 try{
  while(matrixView.job?.id===id&&!['succeeded','failed','cancelled','interrupted'].includes(matrixView.job.status)){
   await new Promise(r=>setTimeout(r,1000));const j=await api('/api/jobs/'+id);if(matrixView.job?.id!==id)return;matrixView.job=j;renderMatrix();
  }
  if(matrixView.job?.id===id&&matrixView.job.status==='succeeded'&&!matrixView.result){const r=await api('/api/jobs/'+id+'/result');if(matrixView.job?.id===id){matrixView.result=r;renderMatrix();}}
  await refreshRuns();
 }catch(e){if(matrixView.job?.id===id){matrixView.error=e.message;renderMatrix();}}
 finally{matrixView.polling=false;if(matrixView.job&&matrixView.job.id!==id)queueMicrotask(pollMatrix);}
}
async function postMatrixJob(body){
 const response=await fetch('/api/matrix-jobs',{method:'POST',headers:{'X-PFN-Token':state.boot.token,'Content-Type':'application/json'},body:JSON.stringify(body)});
 const value=await response.json();if(!response.ok){const error=Error(value.error||tx('运行登记未得到确认。'));error.rejected=response.status>=400&&response.status<500;throw error;}
 if(!/^[a-f0-9]{32}$/.test(value.id)||value.input_kind!=='precomputed')throw Error(tx('运行登记未得到确认。'));
 return value;
}
window.handleMatrixAction=async function(action,value){
 if(!action.startsWith('matrix-'))return false;
 const v=matrixView;
 if(action==='matrix-open'){await openMatrix();return true;}
 if(action==='matrix-save-plan'){openSavePlan({matrix:true});return true;}
 if(action==='matrix-detach-plan'){v.plan=null;matrixChanged();renderMatrix();return true;}
 if(action==='matrix-view-plan'){
  const reference=v.job?.plan_ref;
  if(!reference)return true;
  matrixDialog().close();
  Object.assign(savedPlanView,{query:'',offset:0,archived:Boolean(v.plan?.archived)});
  state.view='plans';render();
  await loadSavedPlans(reference.id,reference.revision);
  return true;
 }
 if(action==='matrix-reference-file'||action==='matrix-query-file'){$(action==='matrix-reference-file'?'#matrix-reference-file':'#matrix-query-file').click();return true;}
 if(action==='matrix-page'){v.page=Math.max(0,Number(value));renderMatrix();return true;}
 if(action==='matrix-json'){matrixDownload(v.result,'PFN-NMR-'+v.job.id.slice(0,8)+'.json');return true;}
 if(action==='matrix-adjust'){
  const seq=++v.generation;sessionStorage.removeItem(matrixSessionKey());Object.assign(v,{job:null,result:null,error:'',pending:null,preview:null,loading:true,busy:false});renderMatrix();
  try{const rows=await api('/api/matrix-features?case='+encodeURIComponent(v.case));if(seq===v.generation)v.features=rows;}
  catch(e){if(seq===v.generation)v.error=e.message;}finally{if(seq===v.generation){v.loading=false;renderMatrix();}}return true;
 }
 if(v.busy)return true;
 const seq=v.generation;v.error='';v.busy=true;renderMatrix();
 try{
  if(action==='matrix-import'){
   const result=await api('/api/matrix-features/import',{case:v.case,upload_id:v.reference.upload_id,name:v.name});
   const features=await api('/api/matrix-features?case='+encodeURIComponent(v.case));
   if(seq===v.generation){const staged=v.reference;v.reference=null;v.features=features;v.feature=result.id;v.preview=null;api('/api/matrix-features/release',{upload_id:staged.upload_id}).catch(()=>{});}
  }else if(action==='matrix-template'){
   const data=await api('/api/matrix-features/template',{case:v.case,targets:v.targets,context_per_class:v.limit});if(seq===v.generation)matrixDownload(data,'PFN-NMR-reference-context.json');
  }else if(action==='matrix-check'){
   const signature=matrixSignature(),preview=await api('/api/matrix-jobs/preview',matrixBody());if(seq===v.generation&&signature===matrixSignature()){v.preview=preview;v.previewSignature=signature;}
  }else if(action==='matrix-submit'){
   if(!v.pending){if(!v.preview?.ready||v.previewSignature!==matrixSignature())throw Error(tx('设置已变化，请重新检查。'));v.pending={...matrixBody(),request_key:crypto.randomUUID()};}
   const body=v.pending;sessionStorage.setItem(matrixSessionKey()+':pending',JSON.stringify(body));
   let job;try{job=await postMatrixJob(body);}catch(error){if(error.rejected&&sessionStorage.getItem(matrixSessionKey()+':pending')===JSON.stringify(body)){sessionStorage.removeItem(matrixSessionKey()+':pending');if(v.pending===body)v.pending=null;}throw error;}
   if(sessionStorage.getItem(matrixSessionKey()+':pending')===JSON.stringify(body))sessionStorage.removeItem(matrixSessionKey()+':pending');if(v.pending===body)v.pending=null;
   if(seq===v.generation&&matrixDialog().open){v.job=job;sessionStorage.setItem(matrixSessionKey(),job.id);pollMatrix();}
   else notify(tx('预计算运行已登记，可从运行记录打开。'));
   refreshRuns();
  }else if(action==='matrix-cancel'){const j=await api('/api/jobs/'+v.job.id+'/cancel',{});if(seq===v.generation)v.job=j;pollMatrix();}
  else if(action==='matrix-reload'){const r=await api('/api/jobs/'+v.job.id+'/result');if(seq===v.generation)v.result=r;}
 }catch(e){if(seq===v.generation)v.error=e.message;}
 finally{if(seq===v.generation){v.busy=false;renderMatrix();}}
 return true;
};
document.addEventListener('change',event=>{
 const v=matrixView,id=event.target.id;
 if(id==='matrix-reference-file'||id==='matrix-query-file'){const file=event.target.files[0];event.target.value='';matrixUpload(file,id==='matrix-reference-file'?'reference':'query');return;}
 if(id==='matrix-row'){v.row=Number(event.target.value);v.page=0;renderMatrix();return;}
 const fields={'matrix-feature':'feature','matrix-mode':'mode','matrix-model':'model','matrix-method':'method','matrix-strategy':'strategy','matrix-estimators':'estimators','matrix-limit':'limit','matrix-decision':'decision','matrix-threshold':'threshold','matrix-code-rows':'codeRows','matrix-metric':'metric'};
 if(!fields[id]||v.pending||v.busy)return;
 v[fields[id]]=['matrix-estimators','matrix-limit','matrix-threshold','matrix-code-rows'].includes(id)?Number(event.target.value):event.target.value;matrixChanged();renderMatrix();
});
document.addEventListener('input',event=>{const key={'matrix-name':'name','matrix-title':'title'}[event.target.id];if(!key||matrixView.pending||matrixView.busy)return;matrixView[key]=event.target.value;matrixChanged();const button=$('#matrix-actions [data-action="matrix-submit"]');if(button)button.disabled=true;const register=$('#matrix-content [data-action="matrix-import"]');if(register)register.disabled=!matrixView.name.trim();});
document.addEventListener('DOMContentLoaded',()=>{
 matrixDialog().addEventListener('close',()=>{matrixView.generation++;matrixView.loading=false;matrixView.busy=false;sessionStorage.removeItem(matrixSessionKey());});
});
document.addEventListener('pfn-locale-change',renderMatrix);
window.restoreMatrixSession=async function(intent=workspaceIntent){
 const pending=sessionStorage.getItem(matrixSessionKey()+':pending');
 if(pending){
  const body=JSON.parse(pending),lookup=await api('/api/matrix-jobs/lookup',{request_key:body.request_key});if(intent!==workspaceIntent)return false;
  if(lookup.job){sessionStorage.setItem(matrixSessionKey(),lookup.job.id);sessionStorage.removeItem(matrixSessionKey()+':pending');}
  else{
   const results=await Promise.allSettled([api('/api/matrix-features?case='+encodeURIComponent(body.case)),
    body.query_upload_id?api('/api/matrix-features/upload?id='+encodeURIComponent(body.query_upload_id)):null,
    body.plan_ref?fetchMatrixPlan(body.plan_ref):null]);
   if(intent!==workspaceIntent)return false;
   const [features,query,plan]=results,queryReady=query.status==='fulfilled';
   Object.assign(matrixView,{case:body.case,targets:body.targets,title:body.title,feature:body.feature_set_id,mode:body.mode,model:body.model_id,estimators:body.estimators,
    strategy:body.class_strategy,limit:body.context_per_class,method:body.probability_method,decision:body.decision?.method||'none',threshold:body.decision?.threshold??.5,
    codeRows:body.code_rows||8,metric:body.decision?.metric||'f1',plan:plan.value||null,
    features:features.value||[],query:queryReady&&query.value?{...query.value,upload_id:body.query_upload_id}:null,pending:queryReady?body:null,
    error:query.reason?.message||features.reason?.message||tx('上次运行登记未确认，可重试同一请求。')});
   if(!queryReady)sessionStorage.removeItem(matrixSessionKey()+':pending');
   matrixDialog().showModal();renderMatrix();return true;
  }
 }
 const id=sessionStorage.getItem(matrixSessionKey());return id?openJob(id):false;
};
