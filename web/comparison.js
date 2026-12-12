/* UI_LOCALE_V1 */
'use strict';

const nmrComparison={source:null,mode:'carbon',selected:null,nearby:null,zoom:false,referenceId:null,pending:null,
 pairingTolerance:null,pairingDraft:'2',pairingError:'',pairingExpanded:false,pairingResult:null};
const comparisonIndexes=new WeakMap();
const carbonTypeName={get '-1'(){return tx("类型未记录");},0:'C',1:'CH',2:'CH₂',3:'CH₃'};
const carbonPairingCellLimit=1000000;

function validPairingTolerance(value){return Number.isFinite(value)&&value>=0.01&&value<=10;}
function sortedCarbonRows(rows){return rows.map((row,index)=>({index,ppm:row[1]})).sort((a,b)=>a.ppm-b.ppm||a.index-b.index);}

function pairCarbonPeaks(query,reference,tolerance){
 if(!validPairingTolerance(tolerance))throw new RangeError('Invalid carbon peak tolerance');
 const columns=reference.length+1;
 if((query.length+1)*columns>carbonPairingCellLimit)return null;
 const left=sortedCarbonRows(query),right=sortedCarbonRows(reference);
 // Within a common absolute tolerance, crossing pairs can be uncrossed
 // without losing a match or increasing total absolute deviation.
 const steps=new Uint8Array((left.length+1)*columns);
 let counts=new Uint32Array(columns),costs=new Float64Array(columns);
 let nextCounts=new Uint32Array(columns),nextCosts=new Float64Array(columns);
 for(let i=1;i<=left.length;i++){
  for(let j=1;j<columns;j++){
   let count=counts[j],cost=costs[j],step=1;
   if(nextCounts[j-1]>count||nextCounts[j-1]===count&&nextCosts[j-1]<cost){
    count=nextCounts[j-1];cost=nextCosts[j-1];step=2;
   }
   const a=left[i-1].ppm,b=right[j-1].ppm,delta=Math.abs(a-b);
   const roundoff=4*Number.EPSILON*Math.max(1,Math.abs(a),Math.abs(b));
   const pairCount=counts[j-1]+1,pairCost=costs[j-1]+delta;
   if(delta<=tolerance+roundoff&&(pairCount>count||pairCount===count&&pairCost<=cost)){
    count=pairCount;cost=pairCost;step=3;
   }
   steps[i*columns+j]=step;nextCounts[j]=count;nextCosts[j]=cost;
  }
  [counts,nextCounts]=[nextCounts,counts];
  [costs,nextCosts]=[nextCosts,costs];
 }
 const pairs=[];
 for(let i=left.length,j=right.length;i&&j;){
  const step=steps[i*columns+j];
  if(step===3){const a=left[--i],b=right[--j];pairs.push({query:a.index,reference:b.index,delta_ppm:b.ppm-a.ppm});}
  else if(step===1)i--;
  else j--;
 }
 return pairs.reverse();
}

function comparisonPairing(detail){
 const rank=referenceView.scope==='carbon'?referenceView.rank:null;
 if(rank?.method===assignedReferenceMethod)return null;
 const tolerance=referenceView.scope==='carbon'?(rank?.tolerance??null):nmrComparison.pairingTolerance;
 if(tolerance===null)return null;
 if(nmrComparison.pairingResult?.detail===detail&&nmrComparison.pairingResult.tolerance===tolerance&&nmrComparison.pairingResult.rank===rank)return nmrComparison.pairingResult;
 const query=nmrComparison.source.record.carbon_rows,reference=detail.carbon_rows;
 const weighted=rank?.method===recqcReferenceMethod;
 let pairs;
 if(weighted){
  const left=sortedCarbonRows(query),right=sortedCarbonRows(reference);
  const item=rank.records.find(record=>record.sample_id===detail.sample_id);
  pairs=item.pair_assignments.map(([q,r,score])=>({query:left[q].index,reference:right[r].index,delta_ppm:right[r].ppm-left[q].ppm,score}));
 }else pairs=pairCarbonPeaks(query,reference,tolerance);
 const bySide={query:new Map(),reference:new Map()};
 for(const pair of pairs||[]){
  bySide.query.set(pair.query,pair);
  bySide.reference.set(pair.reference,pair);
 }
 return nmrComparison.pairingResult={detail,tolerance,pairs,bySide,rank};
}

async function captureNmrComparison(saved=null){
 if(state.step!==4||!state.result||state.job?.mode!=='query'||state.job?.status!=='succeeded')return null;
 const jobId=state.job.id,caseId=state.case;
 const predictionId=saved?.prediction_row_id||saved?.sample_id||currentResultRow()?.sample_id;
 const mapping=state.result.query_row_mapping?.find(row=>row.row_id===predictionId);
 const id=mapping?.sample_id||predictionId;
 if(saved&&(saved.job_id!==state.job.id||saved.case!==state.case))return null;
 if(!state.result.predictions.some(row=>row.sample_id===predictionId)||saved&&id!==saved.sample_id)return null;
 const input=state.records.find(row=>row.sample_id===id);
 if(!input?.carbon_rows?.length)return null;
 const record={sample_id:input.sample_id,carbon_rows:input.carbon_rows.map(r=>[...r]),proton_rows:input.proton_rows.map(r=>[...r])};
 const serialized=JSON.stringify(record);
 const digest=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(serialized));
 const input_sha256=Array.from(new Uint8Array(digest),v=>v.toString(16).padStart(2,'0')).join('');
 if(saved&&saved.input_sha256!==input_sha256)return null;
 if(state.job?.id!==jobId||state.case!==caseId||state.step!==4)return null;
 const current=state.records.find(row=>row.sample_id===id);
 if(!current||JSON.stringify({sample_id:current.sample_id,carbon_rows:current.carbon_rows,proton_rows:current.proton_rows})!==serialized)return null;
 record.carbon_rows.forEach(Object.freeze);record.proton_rows.forEach(Object.freeze);
 Object.freeze(record.carbon_rows);Object.freeze(record.proton_rows);Object.freeze(record);
 return {record,binding:{job_id:jobId,case:caseId,sample_id:id,input_sha256,...(mapping?{prediction_row_id:predictionId}:{})}};
}
function setNmrComparison(source,view=null){
 const tolerance=source&&validPairingTolerance(view?.pairing_tolerance_ppm)?view.pairing_tolerance_ppm:null;
 Object.assign(nmrComparison,{source,mode:view?.mode==='hsqc'?'hsqc':'carbon',selected:null,nearby:null,zoom:false,referenceId:null,pending:source?view:null,
  pairingTolerance:tolerance,pairingDraft:String(tolerance??2),pairingError:'',pairingExpanded:false,pairingResult:null});
}
function comparisonAvailable(){
 const b=nmrComparison.source?.binding;
 return !!(b&&state.job?.id===b.job_id&&state.case===b.case&&state.step===4&&state.job.mode==='query');
}
function comparisonIndex(record){
 if(comparisonIndexes.has(record))return comparisonIndexes.get(record);
 const carbon=record.carbon_rows||[],hydrogens=new Map(),byId=new Map(carbon.map((row,i)=>[row[0],i])),points=[];
 for(const h of record.proton_rows||[]){
  if(!hydrogens.has(h[1]))hydrogens.set(h[1],[]);
  hydrogens.get(h[1]).push(h[0]);
  const index=byId.get(h[1]);
  if(index!==undefined&&Number.isFinite(h[0])&&Number.isFinite(carbon[index][1]))points.push({row:index,h:h[0],c:carbon[index][1]});
 }
 const value={carbon,hydrogens,points};comparisonIndexes.set(record,value);return value;
}
function comparisonRecords(detail){return {query:nmrComparison.source.record,reference:detail};}
function selectedComparisonPeak(detail){
 const chosen=nmrComparison.selected;if(!chosen)return null;
 const record=comparisonRecords(detail)[chosen.side],row=record?.carbon_rows?.[chosen.row];
 if(!row)return null;
 return {record,row,side:chosen.side,index:chosen.row,h:comparisonIndex(record).hydrogens.get(row[0])||[]};
}
function comparisonDomain(detail){
 let cMin=0,cMax=230,hMin=0,hMax=12;
 for(const record of Object.values(comparisonRecords(detail))){
  for(const row of record.carbon_rows){if(Number.isFinite(row[1])){cMin=Math.min(cMin,row[1]);cMax=Math.max(cMax,row[1]);}}
  for(const row of record.proton_rows){if(Number.isFinite(row[0])){hMin=Math.min(hMin,row[0]);hMax=Math.max(hMax,row[0]);}}
 }
 const peak=selectedComparisonPeak(detail);
 if(nmrComparison.zoom&&peak){
  cMin=peak.row[1]-10;cMax=peak.row[1]+10;
  if(peak.h.length){hMin=Math.min(...peak.h)-1;hMax=Math.max(...peak.h)+1;}
 }
 return {cMin,cMax,hMin,hMax};
}
function comparisonPeakAttributes(side,index,record,pairing=null){
 const row=record.carbon_rows[index],selected=nmrComparison.selected?.side===side&&nmrComparison.selected.row===index;
 const peer=nmrComparison.selected,pair=pairing?.bySide[side].get(index);
 const pairedSelection=!!(pair&&peer&&peer.side!==side&&pair[peer.side]===peer.row);
 return ui`class="comparison-peak ${side} ${selected?'selected':''} ${pairedSelection?'paired-selection':''} ${pairing?.pairs&&!pair?'unpaired':''}" role="button" tabindex="0" data-action="comparison-peak" data-value="${side}:${index}" aria-pressed="${selected}" aria-label="${side==='query'?tx('你的样品'):tx('已知参考')}第${index+1}条碳观测，${escapeHtml(row[1])} ppm，${escapeHtml(carbonTypeName[row[2]]||tx('类型未记录'))}"`;
}
function comparisonTicks(minimum,maximum){
 const raw=(maximum-minimum)/6,power=10**Math.floor(Math.log10(raw));
 const unit=[1,2,5,10].find(v=>v>=raw/power)||10,step=unit*power,values=[];
 for(let value=Math.ceil(minimum/step)*step;value<=maximum+step*1e-8;value+=step)values.push(Number(value.toPrecision(12)));
 if(!values.length)return [minimum,maximum];
 if(values[0]-minimum>=step*.5)values.unshift(minimum);
 if(maximum-values[values.length-1]>=step*.5)values.push(maximum);
 return values;
}
function comparisonHydrogenText(values){
 const groups=[];
 for(const value of values){const last=groups[groups.length-1];if(last?.value===value)last.count++;else groups.push({value,count:1});}
 return groups.map(g=>`δH ${Number(g.value).toFixed(3)} ppm${g.count>1?'（'+g.count+tx('条相同观测）'):''}`).join('、');
}
function renderNearbyObservations(detail,pairing){
 const nearby=nmrComparison.nearby;
 if(!nearby)return '';
 const records=comparisonRecords(detail);
 return ui`<section class="comparison-nearby" aria-labelledby="comparison-nearby-title">
 <header><h4 id="comparison-nearby-title" tabindex="-1">选择此处的观测峰</h4><button class="text-button" data-action="comparison-close-nearby">收起</button></header>
 <ul>${nearby.values.map(value=>{
  const [side,index]=value.split(':'),record=records[side],row=record.carbon_rows[index];
  const h=comparisonIndex(record).hydrogens.get(row[0])||[];
  const pair=pairing?.bySide[side].get(Number(index));
  const label=side==='query'?tx('你的样品'):tx('已知参考');
  return ui`<li><button data-action="comparison-peak" data-value="${value}"><b>${label} · ${tx('观测峰')} ${Number(index)+1} · δC ${row[1]} ppm</b>
  <span>${carbonTypeName[row[2]]||tx('类型未记录')} · ${h.length?'δH '+h.join(' / ')+' ppm':tx('没有记录关联氢')}${pair?ui` · 位移差 ${pairingDelta(pair.delta_ppm)} ppm`:''}</span></button></li>`;
 }).join('')}</ul></section>`;
}
function chooseNearbyObservations(event,peak){
 const chart=peak.closest('.comparison-chart'),transform=chart?.getScreenCTM();
 if(!transform)return false;
 const point=new DOMPoint(event.clientX,event.clientY).matrixTransform(transform.inverse());
 const values=new Set();
 for(const hit of chart.querySelectorAll('.comparison-hit')){
  const x=hit.x.baseVal.value,y=hit.y.baseVal.value;
  if(point.x>=x&&point.x<=x+hit.width.baseVal.value&&point.y>=y&&point.y<=y+hit.height.baseVal.value)values.add(hit.parentElement.dataset.value);
 }
 if(values.size<2)return false;
 nmrComparison.nearby={detail:referenceView.detail,values:[...values],anchor:peak.dataset.value};
 refreshNmrComparison();
 document.getElementById('comparison-nearby-title')?.focus();
 return true;
}
function closeNearbyObservations(){
 const value=nmrComparison.nearby?.anchor;
 nmrComparison.nearby=null;
 refreshNmrComparison();
 if(value)document.querySelector(`#nmr-comparison .comparison-peak[data-value="${value}"]`)?.focus();
}
function carbonComparisonPlot(detail,domain,pairing){
 const width=900,left=72,right=24,chartWidth=width-left-right;
 const x=value=>left+(domain.cMax-value)/(domain.cMax-domain.cMin)*chartWidth;
 const bands=[['query',122],['reference',270]],records=comparisonRecords(detail);
 const axes=bands.map(([side,y])=>`<text x="${left}" y="${y-82}">${side==='query'?tx('你的样品'):tx('已知参考')}</text><line class="comparison-axis" x1="${left}" x2="${width-right}" y1="${y}" y2="${y}"/>${comparisonTicks(domain.cMin,domain.cMax).map(v=>`<line class="comparison-grid" x1="${x(v)}" x2="${x(v)}" y1="${y-70}" y2="${y+5}"/><text class="comparison-tick" text-anchor="middle" x="${x(v)}" y="${y+24}">${Number(v.toFixed(2))}</text>`).join('')}`).join('');
 const peaks=bands.map(([side,y])=>records[side].carbon_rows.map((row,i)=>{
  if(!Number.isFinite(row[1])||row[1]<domain.cMin||row[1]>domain.cMax)return '';
  const p=x(row[1]);
  return `<g ${comparisonPeakAttributes(side,i,records[side],pairing)}><title>${side==='query'?tx('你的样品'):tx('参考')} δC ${escapeHtml(row[1])} ppm</title><rect class="comparison-hit" x="${p-6}" y="${y-72}" width="12" height="78"/><line class="comparison-stick" x1="${p}" x2="${p}" y1="${y}" y2="${y-65}"/></g>`;
 }).join('')).join('');
 return ui`<svg class="comparison-chart carbon-comparison" viewBox="0 0 900 330" role="group" aria-label="你的样品与已知参考的碳谱，共用化学位移坐标">${axes}${peaks}<text text-anchor="end" x="876" y="326">δC / ppm</text></svg>`;
}
function pairingDelta(value){return (value>0?'+':'')+value.toFixed(3);}
function renderCarbonPairing(detail,peak,pairing){
 if(referenceView.rank?.method===assignedReferenceMethod)return tx('<button class="text-button" data-action="reference-tab" data-value="assigned">查看 2.0 实际配对与评分 →</button>');
 const q=nmrComparison.source.record.carbon_rows,r=detail.carbon_rows;
 const count=pairing?.pairs?.length;
 const selected=renderSelectedPair(detail,peak,pairing);
 const hint=count?tx('淡色表示未配对峰。点击谱峰可核对对应位移。'):tx('在当前容差内没有配对峰。');
 const summary=count===undefined?'':ui`<div class="pairing-summary" role="status"><strong>${count} 组碳峰配对</strong><span>样品 ${count} / ${q.length} 峰 · 参考 ${count} / ${r.length} 峰</span>${selected||`<small>${hint}</small>`}</div>`;
 if(referenceView.scope==='carbon'&&pairing){
  const basis=pairing.rank?.method===recqcReferenceMethod?
   ui`ReCQC 碳谱匹配 · 满分 ± ${pairing.rank.green_ppm} ppm · 截止 ± ${pairing.tolerance} ppm`:
   ui`筛选容差 ± ${pairing.tolerance} ppm`;
  return `<section class="carbon-pairing ranked-pairing"><div>${basis}</div>${summary}</section>`;
 }
 return ui`<section class="carbon-pairing"><form id="carbon-pairing-form" novalidate><label for="carbon-pairing-tolerance">碳峰配对容差 <span>±</span><input id="carbon-pairing-tolerance" type="number" min="0.01" max="10" step="any" required value="${escapeHtml(nmrComparison.pairingDraft)}"><span>ppm</span></label><button type="submit">${pairing?tx('更新配对'):tx('配对碳峰')}</button>${pairing?tx('<button type="button" class="quiet" data-action="comparison-pairing-clear">清除配对</button>'):''}</form>${nmrComparison.pairingError?ui`<p class="comparison-missing" role="alert">${escapeHtml(uiMessage(nmrComparison.pairingError))}</p>`:''}${pairing&&count===undefined?tx('<p class="comparison-missing" role="status">这两份谱的峰数超过配对预算，可继续查看原谱。</p>'):''}${summary}</section>`;
}
function renderCarbonPairTable(detail,pairing){
 if(!pairing?.pairs?.length)return '';
 const q=nmrComparison.source.record.carbon_rows,r=detail.carbon_rows,selected=nmrComparison.selected;
 return ui`<details class="pairing-details" ${nmrComparison.pairingExpanded?'open':''}><summary>查看配对峰表 <span>${pairing.pairs.length}</span></summary><div class="pairing-table" tabindex="0" role="region" aria-label="碳峰配对明细"><table><thead><tr><th scope="col">样品 δC / ppm</th><th scope="col">参考 δC / ppm</th><th scope="col">位移差 / ppm</th></tr></thead><tbody>${pairing.pairs.map(pair=>ui`<tr class="${selected&&pair[selected.side]===selected.row?'current-pair':''}"><td><button class="text-button" data-action="comparison-peak" data-value="query:${pair.query}">${q[pair.query][1].toFixed(3)}</button></td><td><button class="text-button" data-action="comparison-peak" data-value="reference:${pair.reference}">${r[pair.reference][1].toFixed(3)}</button></td><td>${pairingDelta(pair.delta_ppm)}</td></tr>`).join('')}</tbody></table></div><p>位移差为参考减样品。每条观测最多配对一次，峰表保留重复位移。</p></details>`;
}
function renderSelectedPair(detail,peak,pairing){
 if(!peak||!pairing?.pairs)return '';
 const pair=pairing.bySide[peak.side].get(peak.index);
 if(!pair)return tx('<span class="pairing-selection">这条碳峰在当前容差下未配对。</span>');
 const q=nmrComparison.source.record.carbon_rows[pair.query][1];
 const r=detail.carbon_rows[pair.reference][1];
 return ui`<span class="pairing-selection">样品 ${q.toFixed(3)} → 参考 ${r.toFixed(3)} ppm · 位移差 ${pairingDelta(pair.delta_ppm)} ppm</span>`;
}
function hsqcComparisonPlot(detail,domain){
 const left=76,top=30,w=794,h=342;
 const x=v=>left+(domain.hMax-v)/(domain.hMax-domain.hMin)*w;
 const y=v=>top+(v-domain.cMin)/(domain.cMax-domain.cMin)*h;
 const axes=comparisonTicks(domain.hMin,domain.hMax).map(v=>`<line class="comparison-grid" data-axis="h" data-value="${v}" x1="${x(v)}" x2="${x(v)}" y1="${top}" y2="${top+h}"/><text class="comparison-tick" text-anchor="middle" x="${x(v)}" y="${top+h+26}">${Number(v.toFixed(2))}</text>`).join('')+
  comparisonTicks(domain.cMin,domain.cMax).map(v=>`<line class="comparison-grid" data-axis="c" data-value="${v}" x1="${left}" x2="${left+w}" y1="${y(v)}" y2="${y(v)}"/><text class="comparison-tick" text-anchor="end" x="${left-12}" y="${y(v)+5}">${Number(v.toFixed(2))}</text>`).join('');
 const points=Object.entries(comparisonRecords(detail)).map(([side,record])=>comparisonIndex(record).points.map(p=>{
  if(p.c<domain.cMin||p.c>domain.cMax||p.h<domain.hMin||p.h>domain.hMax)return '';
  const px=x(p.h),py=y(p.c);
  return `<g ${comparisonPeakAttributes(side,p.row,record)}><title>${side==='query'?tx('你的样品'):tx('参考')} δH ${escapeHtml(p.h)} / δC ${escapeHtml(p.c)} ppm</title><rect class="comparison-hit" x="${px-7}" y="${py-7}" width="14" height="14"/>${side==='query'?`<circle class="comparison-point" cx="${px}" cy="${py}" r="4.5"/>`:`<path class="comparison-point" d="M${px} ${py-6} L${px+6} ${py} L${px} ${py+6} L${px-6} ${py}Z"/>`}</g>`;
 }).join('')).join('');
 return ui`<svg class="comparison-chart hsqc-comparison" viewBox="0 0 900 440" role="group" aria-label="已有碳氢关联对照，横轴氢位移，纵轴碳位移">${axes}${points}<text x="14" y="18">δC / ppm</text><text text-anchor="end" x="870" y="430">δH / ppm</text></svg>`;
}
function comparisonReferenceStructure(detail){
 const evidence=coverageEvidence(detail);
 if(evidence){
  const atomic=evidence.basis==='carbon_centers';
  const unit=atomic?tx('个碳原子'):tx('个重原子');
  const title=atomic?tx('候选环境命中的碳中心'):tx('候选目标命中的位置');
  return ui`<aside class="comparison-structure comparison-structure-coverage"><h3>${title}</h3><img src="${escapeHtml(coverageImage(detail,evidence.targets))}" alt="全部命中位置高亮"><div class="comparison-structure-match"><b>${evidence.covered} / ${evidence.total_atoms} ${unit}</b><small>${evidence.targets.length} 个目标 · 琥珀色为命中位置</small><button data-action="reference-tab" data-value="coverage">逐个查看目标 →</button></div></aside>`;
 }
 return ui`<aside class="comparison-structure"><h3>${detail.match_count?tx('已知参考与目标片段'):tx('已知参考结构')}</h3><img src="${refUrl('/api/reference-image',detail.sample_id,detail.match_index)}" alt="${detail.match_count?tx('已知参考结构，目标片段高亮'):tx('已知参考结构')}">${detail.match_count>1?ui`<div class="comparison-match-controls"><span>目标片段命中数 · <b>${detail.match_count}</b></span><button data-action="reference-match" data-value="${detail.match_index-1}" ${detail.match_index===0?'disabled':''}>上一处</button><button data-action="reference-match" data-value="${detail.match_index+1}" ${detail.match_index+1>=detail.match_count?'disabled':''}>下一处</button></div>`:''}${detail.match_count?tx('<p>琥珀色显示结构中的目标片段。</p>'):''}</aside>`;
}
function comparisonContent(detail){
 if(!comparisonAvailable())return tx('<p class="input-hint">从样品结果选择参考后，可将这份输入谱放在一起核查。</p>');
 if(nmrComparison.nearby?.detail!==detail)nmrComparison.nearby=null;
 if(nmrComparison.referenceId!==detail.sample_id){
  if(nmrComparison.selected?.side==='reference'){nmrComparison.selected=null;nmrComparison.zoom=false;}
  nmrComparison.nearby=null;
  nmrComparison.referenceId=detail.sample_id;
 }
 if(nmrComparison.pending){
  const saved=nmrComparison.pending,selected=saved.selected;
  if(selected&&['query','reference'].includes(selected.side)&&Number.isInteger(selected.row)&&selected.row>=0&&
     (selected.side==='query'||saved.reference_sample_id===detail.sample_id)&&comparisonRecords(detail)[selected.side].carbon_rows[selected.row]){
   nmrComparison.selected={side:selected.side,row:selected.row};nmrComparison.zoom=saved.zoom===true;
  }
  nmrComparison.pending=null;
 }
 persistNmrComparisonView();
 const source=nmrComparison.source,domain=comparisonDomain(detail),peak=selectedComparisonPeak(detail),q=comparisonIndex(source.record),r=comparisonIndex(detail);
 const pairing=nmrComparison.mode==='carbon'?comparisonPairing(detail):null;
 const count=record=>record.carbon_rows.filter(row=>row[1]>=domain.cMin&&row[1]<=domain.cMax).length;
 const countH=index=>index.points.filter(p=>p.c>=domain.cMin&&p.c<=domain.cMax&&p.h>=domain.hMin&&p.h<=domain.hMax).length;
 const selection=peak?ui`<strong title="${peak.row[1]}">${peak.side==='query'?tx('你的样品'):tx('参考')} · ${tx('观测峰')} ${peak.index+1} · δC ${Number(peak.row[1]).toFixed(3)} ppm</strong><span title="${escapeHtml(peak.h.join(', '))}">${escapeHtml(carbonTypeName[peak.row[2]]||tx('类型未记录'))} · ${peak.h.length?tx('已记录关联：')+comparisonHydrogenText(peak.h):tx('没有记录关联氢')}</span>`:tx('<strong>点选一条碳峰或一个关联点</strong><span>查看这条观测的位移、碳类型和已记录的关联氢。</span>');
 const noH=nmrComparison.mode==='hsqc'&&(!q.points.length||!r.points.length)?ui`<p class="comparison-missing">${!q.points.length?tx('你的样品没有记录可绘制的碳氢关联。'):''}${!r.points.length?tx('这条参考没有记录可绘制的碳氢关联。'):''}可切回碳谱对照。</p>`:'';
 return ui`<div class="comparison-layout">${comparisonReferenceStructure(detail)}<section class="comparison-spectra"><div class="comparison-toolbar"><div role="group" aria-label="谱图类型"><button data-action="comparison-mode" data-value="carbon" class="${nmrComparison.mode==='carbon'?'active':''}" aria-pressed="${nmrComparison.mode==='carbon'}">碳谱对照</button><button data-action="comparison-mode" data-value="hsqc" class="${nmrComparison.mode==='hsqc'?'active':''}" aria-pressed="${nmrComparison.mode==='hsqc'}">碳氢关联（HSQC）</button></div><button data-action="comparison-zoom" ${!peak?'disabled':''}>${nmrComparison.zoom?tx('恢复全谱'):tx('放大所选峰附近')}</button></div><div class="comparison-legend"><span class="query-key">● 你的样品 · ${escapeHtml(source.record.sample_id)}</span><span class="reference-key">◇ 已知参考 · ${escapeHtml(detail.sample_id)}</span></div>${noH}${nmrComparison.mode==='carbon'?renderCarbonPairing(detail,peak,pairing):''}<div class="comparison-plot-scroll">${nmrComparison.mode==='carbon'?carbonComparisonPlot(detail,domain,pairing):hsqcComparisonPlot(detail,domain)}</div>${renderNearbyObservations(detail,pairing)}<div class="comparison-selection" aria-live="polite">${selection}</div>${renderCarbonPairTable(detail,pairing)}<p class="comparison-caption">${nmrComparison.mode==='carbon'?ui`当前窗口：你的谱显示 ${count(source.record)} 条碳观测（共 ${q.carbon.length} 条），参考显示 ${count(detail)} 条（共 ${r.carbon.length} 条）。峰高仅作显示。`:ui`当前窗口：你的谱显示 ${countH(q)} 条碳氢关联（共 ${q.points.length} 条），参考显示 ${countH(r)} 条（共 ${r.points.length} 条）。相同位置的重复观测可能重叠。`} 位移接近不等于已确定原子归属。</p><button class="text-button" data-action="comparison-export">下载本次谱图对照数据 ↓</button></section></div>`;
}
function renderNmrComparison(detail){return `<section id="nmr-comparison" class="nmr-comparison">${comparisonContent(detail)}</section>`;}
function persistNmrComparisonView(){
 try{
  const saved=JSON.parse(sessionStorage.getItem('pfn-reference-view-v1')||'null');
  if(!comparisonAvailable()||saved?.case!==referenceView.case||saved?.target!==referenceView.target||saved?.comparison?.input_sha256!==nmrComparison.source.binding.input_sha256)return;
  saved.comparison_view={mode:nmrComparison.mode,selected:nmrComparison.selected,zoom:nmrComparison.zoom,reference_sample_id:nmrComparison.referenceId};
  if(nmrComparison.pairingTolerance!==null)saved.comparison_view.pairing_tolerance_ppm=nmrComparison.pairingTolerance;
  sessionStorage.setItem('pfn-reference-view-v1',JSON.stringify(saved));
 }catch{}
}
function refreshNmrComparison(){
 const el=document.getElementById('nmr-comparison');
 if(el&&referenceView.detail&&state.view==='references'){
  const current=el.querySelector('.comparison-spectra');
  const currentDetails=current?.querySelector('.pairing-details');
  if(currentDetails&&nmrComparison.pairingTolerance!==null)nmrComparison.pairingExpanded=currentDetails.open;
  const tableFocus=document.activeElement.closest('.pairing-table button')?.dataset.value;
  const template=document.createElement('template');setUiHtml(template,()=>(comparisonContent(referenceView.detail)));
  const next=template.content.querySelector('.comparison-spectra');
  if(!current||!next){setUiHtml(el,()=>(comparisonContent(referenceView.detail)));return;}
  const scrollTop=current.querySelector('.pairing-table')?.scrollTop||0;
  const scrollLeft=current.querySelector('.comparison-plot-scroll')?.scrollLeft||0;
  current.replaceWith(next);
  const table=next.querySelector('.pairing-table');
  if(table)table.scrollTop=scrollTop;
  if(tableFocus)[...table?.querySelectorAll('button')||[]].find(button=>button.dataset.value===tableFocus)?.focus({preventScroll:true});
  const plot=next.querySelector('.comparison-plot-scroll');
  if(plot)plot.scrollLeft=scrollLeft;
 }
}
window.handleComparisonAction=async function(action,value){
 if(!action.startsWith('comparison-'))return false;
 if(!comparisonAvailable()||!referenceView.detail)throw new Error('当前样品对照已失效，请从结果重新打开参考。');
 if(action==='comparison-mode'){
  if(!['carbon','hsqc'].includes(value))return false;
  nmrComparison.mode=value;nmrComparison.nearby=null;refreshNmrComparison();return true;
 }
 if(action==='comparison-close-nearby'){closeNearbyObservations();return true;}
 if(action==='comparison-peak'){
  const [side,index]=value.split(':'),row=Number(index);
  if(!['query','reference'].includes(side)||!Number.isInteger(row)||row<0||!comparisonRecords(referenceView.detail)[side]?.carbon_rows[row])return false;
  const nearby=nmrComparison.nearby;
  nmrComparison.selected={side,row};nmrComparison.nearby=null;refreshNmrComparison();
  if(nearby)document.querySelector(`#nmr-comparison .comparison-peak[data-value="${value}"]`)?.focus({preventScroll:true});
  return true;
 }
 if(action==='comparison-zoom'){nmrComparison.zoom=!nmrComparison.zoom;nmrComparison.nearby=null;refreshNmrComparison();return true;}
 if(action==='comparison-pairing-clear'){
  Object.assign(nmrComparison,{pairingTolerance:null,pairingResult:null,pairingExpanded:false,pairingError:''});
  refreshNmrComparison();
  document.querySelector('#carbon-pairing-form [type="submit"]')?.focus();
  return true;
 }
 if(action==='comparison-export'){
  const pairing=comparisonPairing(referenceView.detail);
  const weighted=pairing?.rank?.method===recqcReferenceMethod;
  downloadJson('PFN-NMR-spectrum-comparison.json',{schema_version:1,purpose:'observed_spectrum_comparison',
   query:nmrComparison.source.record,query_binding:nmrComparison.source.binding,
   reference:{sample_id:referenceView.detail.sample_id,carbon_rows:referenceView.detail.carbon_rows,proton_rows:referenceView.detail.proton_rows,
    source:referenceView.detail.source,source_kind:referenceView.detail.source_kind},
   view:{mode:nmrComparison.mode,domain:comparisonDomain(referenceView.detail),selected:nmrComparison.selected,
    axes:nmrComparison.mode==='hsqc'?{horizontal:'delta_h_ppm_descending',vertical:'delta_c_ppm_increasing_downward'}:{horizontal:'delta_c_ppm_descending',vertical:'separate_observation_tracks'}},
   ...(pairing?.pairs?{carbon_peak_pairing:{method:weighted?recqcReferenceMethod:'ordered_max_cardinality_min_abs_delta_v1',tolerance_ppm:pairing.tolerance,
    ...(weighted?{green_ppm:pairing.rank.green_ppm}:{}),
    row_index_base:0,delta:'reference_minus_query',pairs:pairing.pairs}}:{}),
   note:'Observed values preserved. No atom assignment, molecule identification or model refit performed.'});return true;
 }
 return false;
};
document.addEventListener('input',event=>{
 if(event.target.id==='carbon-pairing-tolerance')nmrComparison.pairingDraft=event.target.value;
});
document.addEventListener('submit',event=>{
 if(event.target.id!=='carbon-pairing-form')return;
 event.preventDefault();
 const tolerance=Number(nmrComparison.pairingDraft);
 if(!validPairingTolerance(tolerance)){
  nmrComparison.pairingError='请输入 0.01 到 10 ppm 之间的配对容差。';
  refreshNmrComparison();
  document.getElementById('carbon-pairing-tolerance')?.focus();
  return;
 }
 Object.assign(nmrComparison,{pairingTolerance:tolerance,pairingDraft:String(tolerance),pairingError:''});
 refreshNmrComparison();
 document.querySelector('#carbon-pairing-form [type="submit"]')?.focus();
});
document.addEventListener('toggle',event=>{
 if(event.target.matches?.('.pairing-details')&&event.target.isConnected)nmrComparison.pairingExpanded=event.target.open;
},true);
document.addEventListener('click',event=>{
 const peak=event.target.closest?.('#nmr-comparison .comparison-peak');
 if(event.detail&&peak&&chooseNearbyObservations(event,peak)){
  event.preventDefault();event.stopPropagation();
 }
},true);
document.addEventListener('keydown',event=>{
 if(event.key==='Escape'&&event.target.closest?.('.comparison-nearby')){
  event.preventDefault();closeNearbyObservations();return;
 }
 const peak=event.target.closest?.('.comparison-peak');
 if(!peak||!['Enter',' '].includes(event.key))return;
 event.preventDefault();
 window.handleComparisonAction('comparison-peak',peak.dataset.value).then(()=>{
  document.querySelector(`#nmr-comparison [data-value="${peak.dataset.value}"]`)?.focus();
 }).catch(e=>notify(e.message));
});
