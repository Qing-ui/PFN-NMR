/* UI_LOCALE_V1 */
'use strict';
function selectedModelId(){return state.model_id||'official_tabpfn3';}
function selectedModelAsset(){return state.boot?.assets?.models?.models.find(m=>m.model_id===selectedModelId())||{ready:false,status:'unregistered',reason:tx('所选模型尚未登记。'),model_id:selectedModelId()};}
function registeredModelLabel(m){const role=m.deployment?.role;const names={taxonomy:'分类专业模型',fragment:'片段专业模型',carbon:'逐碳专业模型',general:'通用模型 · 50万'};if(names[role])return tx(names[role]);return m.model_id==='official_tabpfn3'?tx('官方 TabPFN 3.0'):m.provenance?.kind==='original_placeholder'?(m.specialist_slot+' · '+tx('原始权重占位')):m.label||m.model_id;}
function selectedModelLabel(){return registeredModelLabel(selectedModelAsset());}
function modelLabelForId(id){return registeredModelLabel(state.boot?.assets?.models?.models.find(m=>m.model_id===id)||{model_id:id});}
function modelTaskContract(model,task){
 const contract=model.compatibility;
 if(contract?.context_contracts)return contract.context_contracts.find(c=>c.entity===task.entity&&c.target_kind===task.target_kind);
 return contract?.case_contracts?contract.case_contracts[task.id]:contract;
}
function modelFeatureSchema(task){
 return task.target_kind==='multilabel'?task.input_protocol_sha256:task.preflight.index?.schema_hash;
}
function defaultModelId(task){
 if(!task)return 'official_tabpfn3';
 const schema=modelFeatureSchema(task);
 const models=[...(state.boot.assets?.models?.models||[])].sort((a,b)=>(b.deployment?.priority||0)-(a.deployment?.priority||0));
 return models.find(model=>{
  const contract=modelTaskContract(model,task),contextual=!!model.compatibility?.context_contracts;
  return model.ready&&model.provenance?.kind==='fine_tuned'&&contract&&
   contract.entity===task.entity&&contract.target_kind===task.target_kind&&contract.variants.includes('full')&&
   contract.feature_schema_sha256===schema&&contract.feature_protocol_sha256===task.input_protocol_sha256&&
   (contextual||contract.class_policy==='subset'&&task.classes.every(target=>contract.classes.includes(target.id)));
 })?.model_id||'official_tabpfn3';
}
function modelChoiceIssue(model=selectedModelAsset()){
 if(model.model_id==='official_tabpfn3')return '';
 const compatibility=model.compatibility,task=dataset();
 if(!compatibility)return tx('所选模型尚无已验证适配器，不能自动替换成官方模型');
 if(compatibility.inherit_official_v3)return '';
 const contract=modelTaskContract(model,task),contextual=!!compatibility.context_contracts;
 if(!contract||contract.entity!==task.entity||contract.target_kind!==task.target_kind||
    !contextual&&(!contract.cases.includes(state.case)||task.comparison))return tx('所选微调模型未声明兼容此任务；请明确选择其他模型');
 if(state.feature_recipe||!contract.variants.includes(state.variant)||contract.feature_schema_sha256!==modelFeatureSchema(task)||
    contract.feature_protocol_sha256!==task.input_protocol_sha256)return tx('所选微调模型与当前特征协议或变体不兼容');
 if(!contextual&&(state.selected.some(id=>!contract.classes.includes(id))||
    contract.class_policy==='exact'&&JSON.stringify(state.selected)!==JSON.stringify(contract.classes)))return tx('所选微调模型与当前输出词表不兼容');
 if(contract.target_kind==='single_label'&&state.selected.length>160&&!contract.manyclass)return tx('所选微调模型尚未声明ManyClass兼容性');
 return '';
}
function finalModelPoolReady(){
 const models=state.boot.assets?.models?.models||[];
 return ['taxonomy','fragment','carbon','general'].every(role=>models.some(m=>m.ready&&m.deployment?.role===role));
}
function renderModelSelector(locked){
 const models=(state.boot.assets?.models?.models||[]).filter(m=>m.model_id===selectedModelId()||!modelChoiceIssue(m)&&(!finalModelPoolReady()||m.deployment?.role||m.model_id==='official_tabpfn3')),known=models.some(m=>m.model_id===selectedModelId()),issue=modelChoiceIssue();
 return ui`<div class="quick-model"><label class="model-choice">预测模型<select id="analysis-model" ${locked?'disabled':''}>${models.map(m=>`<option value="${escapeHtml(m.model_id)}" ${m.model_id===selectedModelId()?'selected':''}>${escapeHtml(registeredModelLabel(m))}${m.ready?'':' · '+escapeHtml(assetStatus[m.status]||m.status)}</option>`).join('')}${known?'':`<option value="${escapeHtml(selectedModelId())}" selected>${escapeHtml(selectedModelId())}</option>`}</select></label>${issue?ui`<p class="error" role="alert">${escapeHtml(issue)}</p>${!locked?ui`<button class="text-button" data-action="use-compatible-model">使用兼容的通用模型</button>`:''}`:''}${selectedModelAsset().provenance?.kind==='original_placeholder'?tx('<p class="analysis-help">当前使用原始V3权重占位，仅验证接入链路，尚未微调。</p>'):''}</div>`;
}
document.addEventListener('change',event=>{if(event.target.id==='analysis-model'){state.model_id=event.target.value;invalidate();render();}});
document.addEventListener('click',event=>{if(event.target.closest('[data-action="use-compatible-model"]')){state.model_id='official_tabpfn3';invalidate();render();}});
