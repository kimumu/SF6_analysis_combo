const $=id=>document.getElementById(id);
let rows=DATA.rows.map(row=>({...row})), selected=0, dirty=false;
const labels={hp_ratio:'体力比率',drive_stocks:'ドライブ本数',drive_state:'ドライブ状態',sa_level:'SA整数',sa_partial_ratio:'SA端数比率',damage_display:'ダメージ',combo_damage_display:'コンボダメージ'};
function message(text,error=false){$('message').textContent=text;$('message').classList.toggle('error',error);}
function progress(){
  const reviewed=rows.filter(r=>r.reviewed==='true').length;
  $('progress').textContent=`${reviewed} / ${rows.length} 項目を確認済み${dirty?' ・未保存':''}`;
}
function changed(){dirty=true;progress();}
function showCrop(){const frame=DATA.frames[selected];const path=frame?.crops[$('cropChoice').value];$('crop').hidden=!path;if(path)$('crop').src=path;else $('crop').removeAttribute('src');}
function inputCell(row,key,choices){
  const td=document.createElement('td');let input;
  if(choices){input=document.createElement('select');for(const [value,text] of choices)input.add(new Option(text,value));input.value=row[key];}
  else {input=document.createElement('input');input.type=key==='reviewed'?'checkbox':'text';if(key==='reviewed')input.checked=row[key]==='true';else input.value=row[key];}
  input.setAttribute('aria-label',`${row.player_id} ${row.field} ${key}`);
  if(key==='note')input.className='note';
  input.oninput=()=>{row[key]=key==='reviewed'?String(input.checked):input.value;changed();td.parentElement.classList.remove('error-row');};
  td.append(input);return td;
}
function render(){
  const frame=DATA.frames[selected];if(!frame){message('確認できる画像がありません。抽出結果を確認してください。',true);return;}
  $('frame').value=String(selected);$('previous').disabled=selected===0;$('next').disabled=selected===DATA.frames.length-1;
  $('timing').textContent=`元画像 ${frame.video_frame_index} / PTS ${frame.pts??'不明'} / time base ${frame.time_base_num??'?'} / ${frame.time_base_den??'?'}`;
  $('original').src=frame.image;$('originalLink').href=frame.image;
  const old=$('cropChoice').value;$('cropChoice').replaceChildren();
  for(const key of Object.keys(frame.crops))$('cropChoice').add(new Option(key,key));
  if(Object.hasOwn(frame.crops,old))$('cropChoice').value=old;showCrop();
  $('rows').replaceChildren();
  for(const row of rows.filter(r=>Number(r.video_frame_index)===frame.video_frame_index)){
    const tr=document.createElement('tr');
    for(const text of [row.player_id.toUpperCase(),labels[row.field]||row.field]){const td=document.createElement('td');td.textContent=text;tr.append(td);}
    tr.append(inputCell(row,'visible',[['','不明'],['true','表示あり'],['false','非表示']]),inputCell(row,'readable',[['','不明'],['true','読める'],['false','読めない']]));
    for(const key of ['value','minimum','maximum','condition','note','reviewed'])tr.append(inputCell(row,key));
    $('rows').append(tr);
  }
  progress();
}
for(let i=0;i<DATA.frames.length;i++)$('frame').add(new Option(`${i+1} / ${DATA.frames.length}（元画像 ${DATA.frames[i].video_frame_index}）`,String(i)));
$('previous').onclick=()=>{selected--;render();};$('next').onclick=()=>{selected++;render();};
$('frame').onchange=()=>{selected=Number($('frame').value);render();};$('cropChoice').onchange=showCrop;
$('load').onclick=()=>$('file').click();
$('file').onchange=async event=>{
  const file=event.target.files[0];if(!file)return;
  if(dirty&&!confirm('未保存の編集を、読み込むCSVの内容で置き換えますか？')){event.target.value='';return;}
  try{const text=await file.text();rows=mergeLabels(DATA.rows,parseCSV(text,DATA.columns),DATA.specs);dirty=false;render();message('CSVを読み込みました。続けて確認できます。');}
  catch(e){message(e.message,true);}finally{event.target.value='';}
};
$('save').onclick=()=>{
  try{
    mergeLabels(DATA.rows,rows,DATA.specs);
    const blob=new Blob([serializeCSV(rows,DATA.columns)],{type:'text/csv;charset=utf-8'}),url=URL.createObjectURL(blob),a=document.createElement('a');
    a.href=url;a.download='labels.reviewed.csv';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);dirty=false;progress();
    message('CSVのダウンロードを開始しました。保存先を確認してください。元のlabels.csvは変更しません。');
  }catch(e){
    const bad=rows.find(row=>labelError(row,DATA.specs['p1_'+row.field]));
    if(bad){selected=DATA.frames.findIndex(frame=>frame.video_frame_index===Number(bad.video_frame_index));render();}
    message(e.message,true);
  }
};
addEventListener('beforeunload',event=>{if(dirty){event.preventDefault();event.returnValue='';}});
render();
if(DATA.status!=='complete')message('抽出が途中または失敗しています。package.jsonを確認してください。揃った画像だけを表示します。',true);
