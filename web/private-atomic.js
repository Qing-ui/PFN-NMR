/* UI_LOCALE_V1 */
'use strict';
const privateCarbon = {snapshot:'',hydrogen:3,busy:false,epoch:0,afterImport:false};

function renderPrivateCarbon(){
 const snapshots=lib.snapshots.filter(s=>!s.corpus&&!s.archive_reference);
 setUiHtml($('#private-carbon-content'),()=>ui`
  <div class="plan-section">
   <label>参考库<select id="private-carbon-snapshot">
    <option value="">选择参考库</option>
    ${snapshots.map(s=>`<option value="${escapeHtml(s.snapshot_id)}" ${s.snapshot_id===privateCarbon.snapshot?'selected':''}>${escapeHtml(s.name)}</option>`).join('')}
   </select></label>
   <div class="snapshot-actions"><button id="private-carbon-import">导入参考库</button><button id="private-carbon-template" class="quiet">下载归属格式示例</button></div>
   <label>碳类型<select id="private-carbon-hydrogen">${[0,1,2,3].map(h=>`<option value="${h}" ${h===privateCarbon.hydrogen?'selected':''}>${['CH₀','CH','CH₂','CH₃'][h]}</option>`).join('')}</select></label>
   <label>原子归属<select id="private-carbon-assignment"><option value="smiles_atom_map_v1">峰 ID 对应 SMILES 原子映射号</option></select></label>
  </div>`);
 $('#private-carbon-build').disabled=privateCarbon.busy||!privateCarbon.snapshot;
}

async function openPrivateCarbon(snapshot){
 if(privateCarbon.busy)return;
 const epoch=++privateCarbon.epoch;
 await refreshLibraryData();
 if(epoch!==privateCarbon.epoch)return;
 if(snapshot)privateCarbon.snapshot=snapshot;
 if(!lib.snapshots.some(s=>!s.corpus&&s.snapshot_id===privateCarbon.snapshot))privateCarbon.snapshot='';
 if(!privateCarbon.snapshot){
  const available=lib.snapshots.filter(s=>!s.corpus&&!s.archive_reference);
  if(available.length===1)privateCarbon.snapshot=available[0].snapshot_id;
 }
 renderPrivateCarbon();
 setUiText($('#private-carbon-error'),'');
 $('#private-carbon-dialog').showModal();
}
libraryActions['private-carbon']=openPrivateCarbon;

document.addEventListener('change',event=>{
 if(event.target.id==='private-carbon-snapshot'){
  privateCarbon.snapshot=event.target.value;
  $('#private-carbon-build').disabled=!privateCarbon.snapshot||privateCarbon.busy;
 }
 if(event.target.id==='private-carbon-hydrogen')privateCarbon.hydrogen=Number(event.target.value);
});

document.addEventListener('click',async event=>{
 const action=event.target.closest('button')?.id;
 try{
  if(action==='private-carbon-template')downloadJson('PFN-NMR-assigned-carbon-example.json',await api('/api/private-carbon-example'));
  if(action==='private-carbon-import'){
   privateCarbon.afterImport=true;
   $('#private-carbon-dialog').close();
   await openReferenceImport();
  }
 }catch(error){setUiText($('#private-carbon-error'),error.message);}
});

$('#import-dialog').addEventListener('close',()=>{
 if(!privateCarbon.afterImport)return;
 privateCarbon.afterImport=false;
 openPrivateCarbon(lib.snapshot).catch(error=>notify(error.message));
});

$('#private-carbon-build').addEventListener('click',async()=>{
 if(privateCarbon.busy||!privateCarbon.snapshot)return;
 const epoch=privateCarbon.epoch;
 const request={snapshot_id:privateCarbon.snapshot,hydrogen_count:privateCarbon.hydrogen,
                assignment:$('#private-carbon-assignment').value};
 privateCarbon.busy=true;
 $('#private-carbon-build').disabled=true;
 setUiText($('#private-carbon-error'),tx('正在准备逐碳参考…'));
 try{
  const prepared=await api('/api/tasks/private-carbon',request);
  state.boot=await api('/api/bootstrap');
  await refreshLibraryData();
  if(epoch!==privateCarbon.epoch||!$('#private-carbon-dialog').open){
   notify(tx('逐碳任务已保存，可从参考数据库打开。'));
   return;
  }
  $('#private-carbon-dialog').close();
  await setDataset(prepared.case,{step:1});
 }catch(error){
  setUiText($('#private-carbon-error'),error.message);
 }finally{
  privateCarbon.busy=false;
  $('#private-carbon-build').disabled=!privateCarbon.snapshot;
 }
});

libraryActions['private-carbon-family']=async value=>{
 const current=dataset(),hydrogen=Number(value);
 if(privateCarbon.busy||current.asset_kind!=='private_carbon'||hydrogen===atomicHydrogenCount())return;
 const caseId=state.case,step=state.step;
 const settings={model_id:state.model_id,variant:state.variant,estimators:state.estimators,
                 probability_method:state.probability_method};
 const context=state.context_per_class;
 privateCarbon.busy=true;
 document.querySelectorAll('[data-action="private-carbon-family"]').forEach(button=>button.disabled=true);
 try{
  const prepared=await api('/api/tasks/private-carbon',{
   snapshot_id:current.snapshot,hydrogen_count:hydrogen,assignment:'smiles_atom_map_v1'});
  state.boot=await api('/api/bootstrap');
  if(state.case!==caseId||state.step!==step){notify(tx('逐碳任务已保存，可从参考数据库打开。'));return;}
  await setDataset(prepared.case,{step,contextPerClass:context,librarySettings:settings});
 }catch(error){
  notify(error.message);
 }finally{
  privateCarbon.busy=false;
  document.querySelectorAll('[data-action="private-carbon-family"]').forEach(button=>button.disabled=false);
 }
};
