export function createContactPanel({api,getContext,jump,addAttempt}) {
  const $=id=>document.getElementById(id);
  const kinds={both_hp_decreased:'両者の体力減少',target_hp_decreased:'相手の体力減少',actor_hp_decreased:'対空側の体力減少',display_changed_only:'ダメージ表示のみ更新'};
  const fields={hp_ratio:'体力比率',damage_display:'ダメージ表示',combo_damage_display:'コンボダメージ表示'};
  let generation=0,report=null,context=null;
  function cell(row,text){const td=document.createElement('td');td.textContent=text;row.append(td);return td;}
  function key(){return JSON.stringify(getContext());}
  function reset(){generation++;report=null;context=null;$('contactRows').replaceChildren();$('contactStatus').textContent='区間を指定して接触の根拠を確認できます。';$('contactInspect').disabled=false;for(const id of ['contactCsv','contactEvidenceCsv','contactJson'])$(id).disabled=true;}
  function query(value){return '?'+new URLSearchParams(value).toString();}
  function render(){
    $('contactRows').replaceChildren();
    for(const item of report.candidates){
      const tr=document.createElement('tr'),seek=document.createElement('button');seek.textContent=item.time_s.toFixed(3)+'秒';seek.onclick=()=>jump({image:item.image,time:item.time_s,timed:report.time_based,player:report.actor_id});cell(tr,'').append(seek);
      cell(tr,kinds[item.evidence_kind]);
      for(const p of ['p1','p2'])cell(tr,item[p+'_hp_loss_ratio']===null?'減少根拠なし':(item[p+'_hp_loss_ratio']*100).toFixed(2)+'%');
      const detail=document.createElement('details'),summary=document.createElement('summary');summary.textContent='根拠 '+item.evidence_ids.length+'件';detail.append(summary);
      for(const e of report.evidence.filter(e=>item.evidence_ids.includes(e.evidence_id))){const p=document.createElement('p');p.textContent=`${e.player_id.toUpperCase()} ${fields[e.field]}: ${e.previous_value} → ${e.value}（直前画像 ${e.before_image}、変化 ${e.image}、安定確認 ${e.confirmed_image}）`;detail.append(p);}cell(tr,'').append(detail);
      const add=document.createElement('button');add.textContent='対空試行なら仮追加';add.onclick=()=>{try{if(key()!==JSON.stringify(context))throw Error('区間が変わりました。再度抽出してください。');addAttempt(item); }catch(e){$('contactStatus').textContent=e.message;}};cell(tr,'').append(add);$('contactRows').append(tr);
    }
    const coverage=Object.entries(report.hp_coverage).map(([p,c])=>`${p.toUpperCase()} ${c.accepted_images}/${c.selected_images}画像`).join('、');
    $('contactStatus').textContent=`接触候補 ${report.candidates.length}件。体力の有効値: ${coverage}。候補がなくても、空振り・ガード・無反応とは判定できません。`;
    for(const id of ['contactCsv','contactEvidenceCsv','contactJson'])$(id).disabled=false;
  }
  $('contactInspect').onclick=async()=>{
    reset();const seq=generation;
    try{context=getContext();const requested=JSON.stringify(context);$('contactInspect').disabled=true;$('contactStatus').textContent='接触の根拠を抽出しています…';
      const result=await(await api('/api/contacts'+query(context))).json();if(seq!==generation||key()!==requested)return;report=result;render();
    }catch(e){if(seq===generation)$('contactStatus').textContent=e.message;}
    finally{if(seq===generation)$('contactInspect').disabled=false;}
  };
  for(const [id,file] of [['contactCsv','contacts.csv'],['contactEvidenceCsv','contact-evidence.csv'],['contactJson','contacts.json']])$(id).onclick=async()=>{
    const seq=generation;
    try{if(!report||key()!==JSON.stringify(context))throw Error('区間が変わりました。再度抽出してください。');const response=await api('/api/'+file+query(context));const blob=await response.blob();if(seq!==generation)return;const url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=file;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}catch(e){if(seq===generation)$('contactStatus').textContent=e.message;}
  };
  reset();return {reset};
}
