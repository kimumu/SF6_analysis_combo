export function createJumpPanel({api,video,currentImage,seek,suggest}) {
  const $=id=>document.getElementById(id),canvas=$('jpCanvas'),ctx=canvas.getContext('2d');
  const reasons={range_end:'指定区間の末尾',cancelled:'中止',scene_change:'画面が大きく変化',camera_motion_unknown:'カメラ移動を推定できない',player_tracking_lost:'キャラクターを追跡できない',abrupt_motion:'動きが不連続',out_of_view:'画面外',time_boundary:'時間軸の境界',returned_to_baseline:'基準の高さへ復帰'};
  let source=null,seed=null,bitmap=null,box=null,drag=null,result=null,generation=0,timer=null,running=false;
  function message(text){$('jpStatus').textContent=text;}
  function enable(){ $('jpCapture').disabled=!source||running;$('jpRun').disabled=!source||!seed||!box||running;$('jpCancel').disabled=!running;for(const id of ['jpCsv','jpTracks','jpJson'])$(id).disabled=!result||running; }
  function draw(){canvas.hidden=!bitmap;ctx.clearRect(0,0,canvas.width,canvas.height);if(bitmap)ctx.drawImage(bitmap,0,0);if(box){ctx.strokeStyle='#00ffb4';ctx.lineWidth=4;ctx.strokeRect(box[0]*canvas.width,box[1]*canvas.height,box[2]*canvas.width,box[3]*canvas.height);}}
  function syncBox(){['X','Y','W','H'].forEach((k,i)=>$('jp'+k).value=box?(100*box[i]).toFixed(2):'');draw();enable();}
  function position(event){const r=canvas.getBoundingClientRect();return [Math.max(0,Math.min(1,(event.clientX-r.left)/r.width)),Math.max(0,Math.min(1,(event.clientY-r.top)/r.height))];}
  canvas.onpointerdown=event=>{if(!bitmap||running)return;drag=position(event);canvas.setPointerCapture(event.pointerId);};
  canvas.onpointermove=event=>{if(!drag)return;const p=position(event);box=[Math.min(drag[0],p[0]),Math.min(drag[1],p[1]),Math.abs(p[0]-drag[0]),Math.abs(p[1]-drag[1])];syncBox();};
  canvas.onpointerup=()=>{drag=null;};canvas.onpointercancel=()=>{drag=null;};
  for(const id of ['jpX','jpY','jpW','jpH'])$(id).oninput=()=>{const values=['X','Y','W','H'].map(k=>Number($('jp'+k).value)/100);box=values.every(Number.isFinite)?values:null;draw();enable();};
  $('jpCapture').onclick=async()=>{
    try{
      if(!video.getAttribute('src')?.startsWith('/api/video?')||video.readyState<2)throw Error('動画を選択して解析した結果から実行してください。別途開いた動画では追跡できません。');
      video.pause();const image=currentImage();if(image===null)throw Error('CSVの時刻と対応する動画位置を選択してください。');
      const seq=generation;
      // Snapshot the displayed image; no upload, network model or LLM is involved.
      const captured=await createImageBitmap(video);
      if(seq!==generation){captured.close();return;}
      bitmap?.close();bitmap=captured;canvas.width=bitmap.width;canvas.height=bitmap.height;seed={image};box=null;
      $('jpGrounded').checked=false;$('jpSeed').textContent=`開始画像 ${image}。地上のキャラクター1人を囲んでください。`;syncBox();
    }catch(e){message(e.message);}
  };
  function render(report){
    result=report;$('jpRows').replaceChildren();
    if(!report){enable();return;}
    message(`${report.processed_images}画像を処理 ／ 候補 ${report.candidates.length}件 ／ 終了：${reasons[report.stop_reason]||report.stop_reason}。候補0件でもジャンプなしとは限りません。`);
    for(const item of report.candidates){
      const tr=document.createElement('tr');
      function cell(text){const td=document.createElement('td');td.textContent=text;tr.append(td);return td;}
      cell(item.jumper_id.toUpperCase());
      for(const [side,label] of [['start','開始'],['end','終了']]){const b=document.createElement('button');b.textContent=`${label} ${item[side+'_time_s'].toFixed(3)}秒`;b.onclick=()=>seek({image:item[side+'_image'],time:item[side+'_time_s'],timed:report.time_based,player:item.jumper_id});cell('').append(b);}
      cell(item.right_truncated?'末尾不明':'基準の高さへ復帰');cell((100*item.peak_lift).toFixed(1)+'%');
      const b=document.createElement('button');b.textContent='対空欄に下書き';b.onclick=()=>{suggest({opportunity_id:null,actor_id:item.suggested_actor_id,start_image:item.start_image,end_image:item.end_image,eligibility:'unknown',response:'unknown',attempts:[],note:'上方向の動きから抽出した候補。ジャンプ・対空機会・結果を動画で確認してください。',jump_candidate_id:item.candidate_id});$('aaEditorTitle').scrollIntoView({block:'center'});};cell('').append(b);$('jpRows').append(tr);
    }
    enable();
  }
  async function poll(seq){
    try{const data=await(await api('/api/jumps')).json();if(seq!==generation)return;source=data.source_sha256;running=data.status==='running';
      if(running){message(`追跡中：${data.processed_images}画像…`);enable();timer=setTimeout(()=>poll(seq),750);}
      else if(data.status==='failed'){render(null);message('追跡できませんでした：'+data.error);}
      else {render(data.result);if(!data.result)message('地上のキャラクターを指定して、短い区間を追跡できます。');}
    }catch(e){if(seq===generation){running=false;enable();message(e.message);}}
  }
  $('jpRun').onclick=async()=>{if(!source||!seed||!box||running)return;const seq=generation;try{if(!$('jpGrounded').checked)throw Error('開始画像で指定したキャラクターが地上にいることを確認してください。');running=true;enable();render(null);await api('/api/jumps','POST',{source_sha256:source,player_id:$('jpPlayer').value,seed_image:seed.image,duration_s:Number($('jpDuration').value),box});if(seq===generation)poll(seq);}catch(e){if(seq===generation){running=false;enable();message(e.message);}}};
  $('jpCancel').onclick=async()=>{try{await api('/api/jumps/cancel','POST');message('中止を要求しました。');}catch(e){message(e.message);}};
  for(const [id,url,file] of [['jpCsv','/api/jumps.csv','jump_candidates.csv'],['jpTracks','/api/jump-tracking.csv','jump_tracking.csv'],['jpJson','/api/jumps.json','jump_report.json']])$(id).onclick=async()=>{try{const response=await api(url),urlObject=URL.createObjectURL(await response.blob()),link=document.createElement('a');link.href=urlObject;link.download=file;link.click();setTimeout(()=>URL.revokeObjectURL(urlObject),1000);}catch(e){message(e.message);}};
  function clear(){generation++;clearTimeout(timer);running=false;source=null;seed=null;box=null;bitmap?.close();bitmap=null;render(null);draw();$('jpSeed').textContent='開始画像を指定してください。';message('');}
  function load(){const seq=++generation;clearTimeout(timer);return poll(seq);}
  clear();return {clear,load};
}
