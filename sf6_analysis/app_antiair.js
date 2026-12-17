import {createAntiairBreakdownPanel} from './app_antiair_analysis.js';
import {createContactPanel} from './app_contacts.js';

export function createAntiairPanel({api,currentImage,jump}) {
  const $=id=>document.getElementById(id);
  const outcomes={unknown:'不明',clean_success:'成功（相打ちなし）',trade:'相打ち',beaten:'潰された',whiff:'空振り',guarded:'ガードされた',avoided:'回避された'};
  const eligibility={included:'対象',excluded:'除外',unknown:'不明'};
  const responses={attempted:'試行あり',no_response:'無反応を確認',unknown:'不明'};
  const names={response_rate:'対応率',attempt_success_rate:'試行成功率',trade_rate:'相打ち率'};
  let report=null, selectedId=null, trials=[], page=0, generation=0, busy=false, undo=null, candidateRef=null;
  const breakdown=createAntiairBreakdownPanel({jump});
  const contacts=createContactPanel({api,jump,getContext:()=>{
    if(!report)throw Error('解析CSVを開いてください。');
    return {source_sha256:report.source_sha256,actor_id:$('aaActor').value,start_image:integer('aaStart'),end_image:integer('aaEnd')};
  },addAttempt:item=>{
    if(!report||busy)throw Error('保存が終わるまでお待ちください。');
    if(trials.length>=30)throw Error('試行は30件まで登録できます。');
    if(trials.some(t=>t.contact_candidate_id===item.candidate_id||Number(t.image)===item.image))throw Error('この位置・接触候補の試行は追加済みです。');
    trials.push({image:item.image,outcome:'unknown',move_name:'',contact_candidate_id:item.candidate_id,contact_report_id:item.report_id,contact_image:item.image});
    $('aaResponse').value='attempted';drawTrials();status('接触位置を試行として仮入力しました。動画で技の開始位置に調整し、結果を選んで保存してください。結果はまだ不明です。');
  }});
  function cell(row,value){const td=document.createElement('td');td.textContent=value;row.append(td);return td;}
  function button(parent,text,action){const b=document.createElement('button');b.textContent=text;b.onclick=action;b.disabled=busy;parent.append(b);return b;}
  function status(text){$('aaStatus').textContent=text;}
  function enable(){$('aaEditor').disabled=!report||busy;for(const id of ['aaNew','aaSave','aaAddAttempt','aaTakeStart','aaTakeEnd','aaReload','aaDownloadOpportunities','aaDownloadAttempts','aaDownloadMetrics','aaDownloadJson'])$(id).disabled=!report||busy;$('aaRemove').disabled=!selectedId||busy;$('aaUndo').disabled=!undo||busy;}
  function drawTrials(){
    $('aaTrialRows').replaceChildren();
    trials.forEach((trial,i)=>{
      const tr=document.createElement('tr');
      const at=document.createElement('input');at.type='number';at.min='0';at.step='1';at.value=trial.image;at.setAttribute('aria-label',`試行${i+1}画像`);at.oninput=()=>trial.image=at.value;cell(tr,'').append(at);
      const position=cell(tr,'');button(position,'現在位置',()=>{const value=currentImage();if(value!==null){trial.image=value;drawTrials();}});
      if(trial.contact_candidate_id){const note=document.createElement('p');note.className='note';note.textContent=`接触画像 ${trial.contact_image} から仮入力（開始位置は要確認）`;position.append(note);}
      const result=document.createElement('select');result.setAttribute('aria-label',`試行${i+1}結果`);
      for(const [value,label] of Object.entries(outcomes)){const option=document.createElement('option');option.value=value;option.textContent=label;result.append(option);}result.value=trial.outcome;result.onchange=()=>trial.outcome=result.value;cell(tr,'').append(result);
      const move=document.createElement('input');move.maxLength=120;move.value=trial.move_name;move.placeholder='不明なら空欄';move.setAttribute('aria-label',`試行${i+1}技名`);move.oninput=()=>trial.move_name=move.value;cell(tr,'').append(move);
      button(cell(tr,''),'試行を外す',()=>{trials.splice(i,1);drawTrials();});$('aaTrialRows').append(tr);
    });
  }
  function edit(record=null){
    contacts.reset();
    selectedId=record?.opportunity_id??null;candidateRef=record?.jump_candidate_id??null;
    const now=currentImage()??0;
    $('aaActor').value=record?.actor_id??'p1';$('aaStart').value=record?.start_image??now;$('aaEnd').value=record?.end_image??now;
    $('aaEligibility').value=record?.eligibility??'unknown';$('aaReason').value=record?.exclusion_reason||'distant_jump';$('aaResponse').value=record?.response??'unknown';$('aaNote').value=record?.note??'';
    $('aaReason').disabled=$('aaEligibility').value!=='excluded';
    trials=(record?.attempts??[]).map(t=>({...t}));drawTrials();enable();
    $('aaEditorTitle').textContent=selectedId?'対空記録を編集':'新しい対空記録';
  }
  function render(){
    breakdown.render(report,$('aaFilter').value,busy);
    $('aaRows').replaceChildren();$('aaMetrics').replaceChildren();
    if(!report){$('aaSummary').textContent='解析CSVを開くと、動画で確認した対空を記録できます。';$('aaPage').textContent='';$('aaPrevious').disabled=true;$('aaNext').disabled=true;enable();return;}
    const actor=$('aaFilter').value, items=report.opportunities.filter(o=>!actor||o.actor_id===actor);
    page=Math.min(page,Math.max(0,Math.ceil(items.length/50)-1));const first=page*50;
    $('aaSummary').textContent=`確認・登録したジャンプ ${items.length} 件。未登録のジャンプは集計に含みません。試合全体の成功率ではありません。`;
    for(const item of items.slice(first,first+50)){
      const tr=document.createElement('tr'),td=cell(tr,'');
      for(const [side,label] of [['start','開始'],['end','終了']])button(td,`${label} ${item[side+'_time_s'].toFixed(3)}秒`,()=>jump({image:item[side+'_image'],time:item[side+'_time_s'],timed:report.time_based,player:item.actor_id}));
      cell(tr,`${item.actor_id.toUpperCase()}対空 ← ${item.target_id.toUpperCase()}ジャンプ`);cell(tr,eligibility[item.eligibility]);cell(tr,responses[item.response]);
      const result=cell(tr,'');
      for(const a of report.attempts.filter(a=>a.opportunity_id===item.opportunity_id))button(result,`${outcomes[a.outcome]} ${a.time_s.toFixed(3)}秒`,()=>jump({image:a.image,time:a.time_s,timed:report.time_based,player:a.actor_id}));
      button(cell(tr,''),'記録を編集',()=>{edit(report.records.find(r=>r.opportunity_id===item.opportunity_id));$('aaEditorTitle').scrollIntoView({block:'center'});});$('aaRows').append(tr);
    }
    $('aaPrevious').disabled=page===0||busy;$('aaNext').disabled=first+50>=items.length||busy;
    $('aaPage').textContent=items.length?`${first+1}〜${Math.min(first+50,items.length)} / ${items.length}`:'0 件';
    for(const metric of report.metrics.filter(m=>!actor||m.actor_id===actor)){
      const tr=document.createElement('tr');
      for(const text of [metric.actor_id.toUpperCase(),names[metric.metric],metric.value===null?'算出不可':(100*metric.value).toFixed(1)+'%',`${metric.numerator} / ${metric.denominator}`,metric.unknown_count,metric.excluded_count])cell(tr,text);
      $('aaMetrics').append(tr);
    }
    enable();
  }
  function integer(id){const raw=$(id).value;if(raw===''||!Number.isSafeInteger(Number(raw))||Number(raw)<0)throw Error('画像番号には0以上の整数を指定してください。');return Number(raw);}
  async function mutate(action){
    if(!report||busy)return;
    let data={action,source_sha256:report.source_sha256,revision:report.revision,opportunity_id:selectedId};
    let removed=null;const sequence=generation;
    try{
      if(action==='save'){
        data.record={jump_candidate_id:candidateRef,actor_id:$('aaActor').value,start_image:integer('aaStart'),end_image:integer('aaEnd'),eligibility:$('aaEligibility').value,exclusion_reason:$('aaEligibility').value==='excluded'?$('aaReason').value:'',response:$('aaResponse').value,note:$('aaNote').value,attempts:trials.map(t=>{
          if(String(t.image)===''||!Number.isSafeInteger(Number(t.image))||Number(t.image)<0)throw Error('試行位置は0以上の整数で指定してください。');return {...t,image:Number(t.image)};
        })};
      }else if(action==='remove'){removed=report.records.find(r=>r.opportunity_id===selectedId);}
      else {data.record=undo;data.opportunity_id=undo.opportunity_id;}
      busy=true;render();drawTrials();
      const updated=await(await api('/api/antiair','POST',data)).json();
      if(sequence!==generation)return;
      report=updated;undo=action==='remove'?removed:null;selectedId=null;busy=false;render();edit();status(action==='remove'?'集計から外しました。「取り消し」で復元できます。':'保存しました。集計・CSVに反映しました。');
    }catch(e){if(sequence===generation)status(e.message);}
    finally{if(sequence===generation){busy=false;enable();render();drawTrials();}}
  }
  function clear(){generation++;report=null;selectedId=null;trials=[];undo=null;page=0;busy=false;render();edit();status('');}
  async function load(){const seq=++generation;try{const result=await(await api('/api/antiair')).json();if(seq!==generation)return;report=result;page=0;undo=null;render();edit();status('');}catch(e){if(seq===generation){report=null;render();status(e.message);}}}
  $('aaNew').onclick=()=>{edit();status('動画でジャンプ区間を確認し、開始と終了を指定してください。');};$('aaSave').onclick=()=>mutate('save');$('aaRemove').onclick=()=>mutate('remove');$('aaUndo').onclick=()=>mutate('restore');$('aaReload').onclick=load;
  $('aaEligibility').onchange=()=>{$('aaReason').disabled=$('aaEligibility').value!=='excluded';};
  $('aaAddAttempt').onclick=()=>{if(trials.length>=30)return;trials.push({image:currentImage()??Number($('aaStart').value),outcome:'unknown',move_name:''});$('aaResponse').value='attempted';drawTrials();};
  for(const side of ['Start','End'])$('aaTake'+side).onclick=()=>{const value=currentImage();if(value!==null){$('aa'+side).value=value;contacts.reset();}};
  for(const id of ['aaActor','aaStart','aaEnd'])$(id).addEventListener('input',()=>contacts.reset());
  $('aaFilter').onchange=()=>{page=0;render();};$('aaPrevious').onclick=()=>{page--;render();};$('aaNext').onclick=()=>{page++;render();};
  for(const [id,file] of [['aaDownloadOpportunities','antiair-opportunities.csv'],['aaDownloadAttempts','antiair-attempts.csv'],['aaDownloadMetrics','antiair-metrics.csv'],['aaDownloadJson','antiair.json'],['aaDownloadGroups','antiair-groups.csv'],['aaDownloadContexts','antiair-contexts.csv'],['aaDownloadSnapshots','antiair-snapshots.csv']])$(id).onclick=async()=>{try{const response=await api('/api/'+file),url=URL.createObjectURL(await response.blob()),link=document.createElement('a');link.href=url;link.download=file;link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}catch(e){status(e.message);}};
  clear();return {clear,load,suggest:record=>{if(!report||busy){status('対空欄の読み込み・保存が終わるまでお待ちください。');return;}edit(record);status('ジャンプ候補を下書きしました。開始・終了、対象判定、試行を確認して保存してください。');}};
}
