export function createComboPanel({api,jump,currentImage}) {
  const $=id=>document.getElementById(id);
  const types={single_attack:'単発技',combo:'コンボ',unknown:'不明'};
  const reasons={no_adjacent_continuous_image:'近くに連続した画像なし',no_stable_gauge_in_window:'0.2秒以内に安定値なし',candidate_boundary:'別の候補の境界',gauge_change_in_window:'途中でゲージが変化'};
  const labels={low:'少',middle:'中',high:'多',unknown:'不明'};
  const endings={display_reset:'表示が0へ戻った',display_decrease:'表示が減った',missing_observation:'読み取り欠損',boundary:'映像・時刻・ラウンドの境界',source_end:'解析範囲の末尾',unconfirmed_change_at_end:'末尾の変化が未確認'};
  const fmt=value=>value===null||value===undefined?'不明':value.toLocaleString('ja-JP',{maximumFractionDigits:3});
  let report=null, page=0, generation=0, selectedId=null;
  function cell(row,text){const td=document.createElement('td');td.textContent=text;row.append(td);return td;}
  function matches(item){return (!$('comboPlayer').value||item.actor_id===$('comboPlayer').value)&&(!$('comboDrive').value||item.start_drive_band===$('comboDrive').value)&&(!$('comboSa').value||item.start_sa_band===$('comboSa').value);}
  function seek(item,side){jump({image:item[side+'_image'],time:item[side+'_time_s'],timed:report.time_based,player:item.actor_id});}
  function showDetails(item){
    selectedId=item.candidate_id;
    $('comboApplyRange').disabled=false;$('comboResetRange').disabled=false;
    $('comboDetail').hidden=false;
    $('comboUnitStatus').textContent=`画像 ${item.start_image}〜${item.end_image} ／ ${item.final_display_damage===null?'終了未確認・最大表示':'最終表示'} ${fmt(item.final_display_damage??item.max_display_damage)} ／ ${item.merged_fragment_count}個の表示区間を1単位にまとめています。`;
    $('comboUnitUpdates').replaceChildren();
    for(const update of item.display_updates??[]){
      const tr=document.createElement('tr'),button=document.createElement('button');button.textContent=`画像 ${update.first_new_image}`;
      button.onclick=()=>jump({image:update.first_new_image,time:update.first_new_time_s,timed:report.time_based,player:item.actor_id});
      cell(tr,'').append(button);cell(tr,`${fmt(update.previous_value)} → ${fmt(update.display_value)}`);
      cell(tr,update.display_value===0?'表示リセット（この単位の終端）':update.direction==='decrease'?'次の表示への切替':'同じ単位内の累計増加');$('comboUnitUpdates').append(tr);
    }
    $('comboJoinEvidence').textContent=(item.gap_evidence??[]).map(g=>`画像 ${g.before_image}→${g.after_image}：累計 ${fmt(g.previous_value)}→${fmt(g.display_value)}、差 ${fmt(g.display_value-g.previous_value)}＝単発表示 ${g.damage_changes.map(d=>fmt(d.damage)).join('＋')}。`).join(' ')||'長い読み取り欠損の接続はありません。';
    $('comboMeasureStart').value=item.measurement_start_image;
    $('comboMeasureEnd').value=item.measurement_end_image;
    $('comboRangeStatus').textContent=`計測区間：${item.measurement_source==='manual'?'手動':'自動'} ／ 欠損を接続：${item.bridged_missing_images}画像`;
    $('comboDetailTitle').textContent=`${item.candidate_id} ／ ${endings[item.end_reason]||item.end_reason} ／ ${types[item.sequence_type]||'不明'}（末尾表示で分類） ／ 技名・ヒット数は不明`;
    $('comboSnapshots').replaceChildren();
    for(const snap of report.snapshots.filter(s=>s.candidate_id===item.candidate_id)){
      const tr=document.createElement('tr');
      for(const text of [snap.snapshot_kind==='before_display'?'計測開始前':'計測終了後',snap.player_id.toUpperCase(),{hp_ratio:'体力比率',drive_stocks:'ドライブ',sa_stocks:'SA'}[snap.field],fmt(snap.value),snap.reference_image===null?'なし':String(snap.reference_image),fmt(snap.reference_time_s),fmt(snap.age_s),snap.method==='nearby_stable'?'近傍で補完':snap.method==='adjacent'?'隣接画像':'なし',snap.reason?'欠損：'+(reasons[snap.reason]||snap.reason):snap.status])cell(tr,text);
      $('comboSnapshots').append(tr);
    }
  }
  function render(){
    for(const id of ['comboRows','comboGroups'])$(id).replaceChildren();
    $('previousCombos').disabled=true;$('nextCombos').disabled=true;$('comboPage').textContent='';
    if(!report){$('comboSummary').textContent='解析結果を開くと候補を表示します。';return;}
    const items=report.candidates.filter(matches), truncated=items.filter(i=>i.left_truncated||i.right_truncated).length;
    page=Math.min(page,Math.max(0,Math.ceil(items.length/50)-1));const first=page*50;
    $('comboSummary').textContent=`全 ${report.candidate_count} 単位 ／ 絞り込み ${items.length} 単位（単発技を含む、先頭・末尾不明 ${truncated} 件）。「内訳・ゲージ」で途中の表示更新を確認できます。${report.manual_ranges_notice??''}`;
    for(const item of items.slice(first,first+50)){
      const tr=document.createElement('tr'),td=cell(tr,'');
      for(const [side,name] of [['start','開始'],['end','終了']]){
        const button=document.createElement('button');button.textContent=`${name} ${fmt(item[side+'_time_s'])}秒`;button.onclick=()=>seek(item,side);td.append(button);
      }
      for(const text of [item.actor_id.toUpperCase(),types[item.sequence_type]||'不明',`${fmt(item.final_display_damage??item.max_display_damage)}${item.final_display_damage===null?'（最大・終了未確認）':''}`,`${fmt(item.drive_before)} → ${fmt(item.drive_after)} (${fmt(item.drive_net_change)})`,`${fmt(item.sa_before)} → ${fmt(item.sa_after)} (${fmt(item.sa_net_change)})`,(item.left_truncated||item.right_truncated?'部分区間':'表示境界あり')+(item.gap_evidence?.length?' ／ 欠損を接続（推定）':'')+(item.measurement_source==='manual'?` ／ 手動計測 ${item.measurement_start_image}〜${item.measurement_end_image}`:'')])cell(tr,text);
      const detail=document.createElement('button');detail.textContent='内訳・ゲージ';detail.onclick=()=>{showDetails(item);$('comboDetail').scrollIntoView({block:'start'});};cell(tr,'').append(detail);$('comboRows').append(tr);
    }
    $('previousCombos').disabled=page===0;$('nextCombos').disabled=first+50>=items.length;
    $('comboPage').textContent=items.length?`${first+1}〜${Math.min(first+50,items.length)} / ${items.length}`:'0 件';
    for(const group of report.groups.filter(matches)){
      const tr=document.createElement('tr');
      for(const text of [group.actor_id.toUpperCase(),labels[group.start_drive_band],labels[group.start_sa_band],String(group.candidate_count),fmt(group.mean_max_display_damage),String(group.truncated_count)])cell(tr,text);
      $('comboGroups').append(tr);
    }
  }
  function clear(){generation++;report=null;selectedId=null;page=0;render();$('comboDetail').hidden=true;for(const id of ['saveCombos','saveSnapshots','saveComboGroups'])$(id).disabled=true;}
  async function load(){
    const current=++generation;
    try{const data=await(await api('/api/combo-candidates')).json();if(current!==generation)return;report=data;page=0;render();for(const id of ['saveCombos','saveSnapshots','saveComboGroups'])$(id).disabled=false;}
    catch(e){if(current===generation)$('comboSummary').textContent='候補を抽出できませんでした：'+e.message;}
  }
  async function saveRange(reset=false){
    if(!report||!selectedId)return;
    const sequence=generation, id=selectedId;
    const a=$('comboMeasureStart').value, b=$('comboMeasureEnd').value;
    if(!reset&&(a===''||b===''||!Number.isInteger(Number(a))||!Number.isInteger(Number(b)))){$('comboRangeStatus').textContent='開始・終了の画像番号を入力してください。';return;}
    $('comboApplyRange').disabled=true;$('comboResetRange').disabled=true;
    try{
      const updated=await(await api('/api/combo-range','POST',{source_sha256:report.source_sha256,definition_version:report.definition_version,candidate_id:id,reset,start_image:Number(a),end_image:Number(b)})).json();
      if(sequence!==generation)return;
      report=updated;render();if(selectedId!==id)return;showDetails(report.candidates.find(c=>c.candidate_id===id));
      $('comboRangeStatus').textContent+=' ／ 保存しました。CSVにも反映されます。';
    }catch(e){if(sequence===generation)$('comboRangeStatus').textContent=e.message;}
    finally{if(sequence===generation){$('comboApplyRange').disabled=false;$('comboResetRange').disabled=false;}}
  }
  $('comboApplyRange').onclick=()=>saveRange();$('comboResetRange').onclick=()=>saveRange(true);
  for(const [side,title] of [['start','Start'],['end','End']]){
    $('comboTake'+title).onclick=()=>{const value=currentImage();if(value!==null)$('comboMeasure'+title).value=value;};
    $('comboSeek'+title).onclick=()=>{const item=report?.candidates.find(c=>c.candidate_id===selectedId);if(item)jump({image:item['measurement_'+side+'_image'],time:item['measurement_'+side+'_time_s'],timed:report.time_based,player:item.actor_id});};
  }
  for(const id of ['comboPlayer','comboDrive','comboSa'])$(id).onchange=()=>{page=0;$('comboDetail').hidden=true;render();};
  $('previousCombos').onclick=()=>{page--;render();};$('nextCombos').onclick=()=>{page++;render();};
  for(const [id,url,name] of [['saveCombos','/api/combo-candidates.csv','combo_candidates.csv'],['saveSnapshots','/api/candidate-snapshots.csv','candidate_snapshots.csv'],['saveComboGroups','/api/candidate-groups.csv','candidate_groups.csv']]){
    $(id).onclick=async()=>{try{const response=await api(url),blob=URL.createObjectURL(await response.blob()),a=document.createElement('a');a.href=blob;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(blob),1000);}catch(e){$('comboSummary').textContent=e.message;}};
  }
  return {clear,load};
}
