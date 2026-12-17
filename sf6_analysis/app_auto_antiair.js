export function createAutoAntiairPanel({api,video,currentImage,seek,suggest,isSynchronized=()=>true}) {
  const $=id=>document.getElementById(id),canvas=$('autoCanvas'),ctx=canvas.getContext('2d');
  const outcomes={success_candidate:'成功候補',trade_candidate:'相打ち候補',beaten_candidate:'潰された候補',excluded_candidate:'対象外候補',unknown:'不明'};
  const reasons={no_grounded_action_evidence:'地上側の動作根拠なし',tracking_or_interval_incomplete:'区間末尾・追跡が不完全',distant_jump:'距離が離れている',air_to_air:'両者が上昇',ground_state_unknown:'地上状態不明',grounded_motion_and_nearby_both_hp_losses:'地上側の動き＋両者の体力減少',grounded_motion_target_hp_and_damage_display:'地上側の動き＋相手体力減少＋ダメージ更新',grounded_motion_actor_hp_loss:'地上側の動き＋対空側の体力減少',insufficient_or_ambiguous_contact_evidence:'接触の根拠不足・曖昧'};
  const stops={range_end:'指定区間または映像・ラウンド境界',cancelled:'中止',player_tracking_lost:'このPを見失った',other_player_lost:'相手側の追跡失敗で停止',identity_overlap:'両者が重なり識別できない',camera_motion_unknown:'背景の移動を推定できない',scene_change:'画面の大きな変化',abrupt_motion:'追跡位置の急な変化',out_of_view:'指定範囲が画面外',reacquisition_timeout:'0.5秒以内に両者を再確認できない',reacquisition_incomplete:'区間末尾までに再確認できない',recovered:'両者を再確認して再開'};
  let source=null,seed=null,bitmap=null,boxes={p1:null,p2:null},drag=null,result=null,generation=0,timer=null,running=false,page=0,reviewGeneration=0,capturing=false;
  function message(s){$('autoStatus').textContent=s;}
  function captureProblem(){
    if(running)return '対空を解析中です。終了するか「自動対空を中止」を押してください。';
    if(!source)return 'まずページ上部の「動画を選択して解析」で録画を開き、解析が終わるまでお待ちください。';
    if(!video.getAttribute('src')?.startsWith('/api/video?'))return 'CSVだけでは開始画像を表示できません。「動画を選択して解析」から元の録画を開いてください。別途開いた確認用動画は自動対空には使えません。';
    if(video.error)return '動画を再生できないため画像を取り込めません。ブラウザーで再生できるH.264のMP4などを「動画を選択して解析」から開いてください。';
    if(video.seeking)return '動画の移動中です。映像が表示されるまでお待ちください。';
    if(video.readyState<2)return '動画の映像を読み込み中です。「① 動画の位置を選ぶ」で上の動画を確認してください。';
    if(!isSynchronized())return '動画と解析結果の時刻が対応していません。「動画を選択して解析」から録画を開き直してください。';
    return '';
  }
  function validBox(b){return b?.length===4&&b.every(Number.isFinite)&&b[0]>=0&&b[1]>=0&&b[2]>=.03&&b[2]<=.6&&b[3]>=.05&&b[3]<=.9&&b[0]+b[2]<=1&&b[1]+b[3]<=1;}
  function setupProblem(){
    if(!bitmap)return 'まず開始画像を取り込んでください。';
    if(!validBox(boxes.p1))return 'P1（緑）を選び、画像上で頭から足までを囲んでください。';
    if(!validBox(boxes.p2))return '次にP2（橙）を選び、もう1人を囲んでください。';
    const [x,y,w,h]=boxes.p1,[xx,yy,ww,hh]=boxes.p2;
    const overlap=Math.max(0,Math.min(x+w,xx+ww)-Math.max(x,xx))*Math.max(0,Math.min(y+h,yy+hh)-Math.max(y,yy));
    if(overlap/Math.min(w*h,ww*hh)>.3)return '2人の枠が重なりすぎています。離れた場面を取り込むか、枠を描き直してください。';
    if(!$('autoGrounded').checked)return '2人の枠を確認し、「両者が地上にいて…」にチェックしてください。';
    const seconds=Number($('autoDuration').value);
    if(!Number.isFinite(seconds)||seconds<.5||seconds>60)return '調べる秒数を0.5〜60秒で指定してください。';
    return '';
  }
  function enable(){
    const problem=captureProblem();
    for(const id of ['autoCapture','autoCaptureFromVideo'])$(id).disabled=!!problem||capturing;
    const hint=capturing?'動画の場面を取り込んでいます…':problem||(bitmap?'別の場面に変える場合は、動画で位置を選んで取り込み直してください。2人の枠は指定し直します。':'取り込み可能です。上の動画で両者が地上にいる場面を選び、画像に取り込んでください。');
    $('autoCaptureHint').textContent=hint;$('autoVideoHint').textContent=hint;
    for(const id of ['autoPlayer','autoDuration','autoGrounded','autoX','autoY','autoW','autoH'])$(id).disabled=!bitmap||running||capturing;
    $('autoSetup').hidden=!bitmap;$('autoEmpty').hidden=!!bitmap;canvas.hidden=!bitmap;
    const next=setupProblem();$('autoNextStep').textContent=running?'解析中です。完了すると下に候補と追跡範囲を表示します。':next||'準備できました。「対空を自動認識」を押すと、この開始画像から解析します。';
    $('autoBoxesStatus').textContent=['p1','p2'].map(p=>`${p.toUpperCase()}：${validBox(boxes[p])?'指定済み':'未指定'}`).join(' ／ ');
    $('autoRun').disabled=!source||!!next||running||capturing;
    $('autoCancel').disabled=!running;for(const id of ['autoCsv','autoMetrics','autoTracks','autoEvidence','autoJson','autoReview'])$(id).disabled=!result||running;
  }
  function draw(){canvas.hidden=!bitmap;ctx.clearRect(0,0,canvas.width,canvas.height);if(bitmap)ctx.drawImage(bitmap,0,0);for(const p of ['p1','p2']){const b=boxes[p];if(!b)continue;ctx.strokeStyle=p==='p1'?'#00ffb4':'#ffbe50';ctx.fillStyle=ctx.strokeStyle;ctx.lineWidth=4;ctx.font='24px sans-serif';ctx.strokeRect(b[0]*canvas.width,b[1]*canvas.height,b[2]*canvas.width,b[3]*canvas.height);ctx.fillText(p.toUpperCase(),b[0]*canvas.width,Math.max(24,b[1]*canvas.height-5));}}
  function syncBox(){const b=boxes[$('autoPlayer').value];['X','Y','W','H'].forEach((k,i)=>$('auto'+k).value=b?(100*b[i]).toFixed(2):'');draw();enable();}
  function position(e){const r=canvas.getBoundingClientRect();return [Math.max(0,Math.min(1,(e.clientX-r.left)/r.width)),Math.max(0,Math.min(1,(e.clientY-r.top)/r.height))];}
  canvas.onpointerdown=e=>{if(!bitmap||running||capturing)return;drag=position(e);$('autoGrounded').checked=false;canvas.setPointerCapture(e.pointerId);};
  canvas.onpointermove=e=>{if(!drag||running||capturing)return;const p=position(e);boxes[$('autoPlayer').value]=[Math.min(p[0],drag[0]),Math.min(p[1],drag[1]),Math.abs(p[0]-drag[0]),Math.abs(p[1]-drag[1])];syncBox();};
  canvas.onpointerup=()=>{if(!drag)return;drag=null;if($('autoPlayer').value==='p1'&&validBox(boxes.p1)&&!validBox(boxes.p2))$('autoPlayer').value='p2';syncBox();};canvas.onpointercancel=()=>{drag=null;};
  $('autoPlayer').onchange=syncBox;
  for(const k of ['X','Y','W','H'])$('auto'+k).oninput=()=>{boxes[$('autoPlayer').value]=['X','Y','W','H'].map(k=>$('auto'+k).value===''?NaN:Number($('auto'+k).value)/100);$('autoGrounded').checked=false;draw();enable();};
  $('autoGrounded').onchange=$('autoDuration').oninput=enable;
  $('autoShowVideo').onclick=()=>{$('autoVideoGuide').hidden=false;enable();$('videoSection').scrollIntoView({block:'start'});};
  $('autoBackToSetup').onclick=()=>$('autoSection').scrollIntoView({block:'start'});
  $('autoCaptureFromVideo').onclick=()=>$('autoCapture').onclick();
  for(const event of ['loadeddata','loadedmetadata','emptied','error','seeking','seeked'])video.addEventListener(event,enable);
  $('autoCapture').onclick=async()=>{if(capturing||running)return;const seq=generation;let captured=null;try{
    const problem=captureProblem();if(problem)throw Error(problem);
    video.pause();const image=currentImage();if(image===null)throw Error('この位置の画像を一意に特定できません。動画を少し進めて、別の場面で取り込んでください。');
    const time=video.currentTime,src=video.getAttribute('src');capturing=true;enable();
    captured=await createImageBitmap(video);if(seq!==generation)return;
    if(video.seeking||time!==video.currentTime||src!==video.getAttribute('src'))throw Error('取り込み中に動画位置が変わりました。一時停止して、もう一度取り込んでください。');
    if(!captured.width||!captured.height)throw Error('動画の画像を取得できません。上の動画に映像が表示されてから取り込んでください。');
    bitmap?.close();bitmap=captured;captured=null;canvas.width=bitmap.width;canvas.height=bitmap.height;seed=image;boxes={p1:null,p2:null};$('autoGrounded').checked=false;$('autoPlayer').value='p1';
    $('autoSeed').textContent=`開始画像 ${seed} を取り込みました。動画を動かしても、この画像は変わりません。`;syncBox();message('開始画像を取り込みました。');$('autoSetup').scrollIntoView({block:'start'});
  }catch(e){if(seq===generation)message('画像を取り込めませんでした：'+e.message);}finally{captured?.close();if(seq===generation){capturing=false;enable();}}};
  function renderTracking(report){
    $('autoTracking').hidden=!report;$('autoTrackingRows').replaceChildren();
    $('autoGapRows').replaceChildren();$('autoGaps').hidden=!(report?.tracking_gaps?.length);
    if(!report)return;
    const coverage=report.tracking_coverage;
    $('autoCoverage').textContent=coverage?`画像 ${coverage.start_image}〜${coverage.end_image} のうち両者を追跡できたのは ${coverage.tracked_images} / ${coverage.eligible_images}画像（${(coverage.tracked_fraction*100).toFixed(1)}%）。未追跡 ${coverage.untracked_images}画像。これは認識精度や対空成功率ではありません。`:'以前の結果には追跡範囲の集計がありません。新しい処理で再実行すると表示されます。';
    $('autoCoverageBar').hidden=!coverage;$('autoCoverageBar').value=coverage?.tracked_fraction??0;
    for(const interval of report.player_intervals??[]){
      const tr=document.createElement('tr');
      const cell=text=>{const td=document.createElement('td');td.textContent=text;tr.append(td);return td;};
      cell(interval.player_id.toUpperCase());
      for(const side of ['first','last','stop']){
        const image=interval[side+'_image'],time=interval[side+'_time_s'];
        const td=cell('');
        if(!Number.isInteger(image)){td.textContent='—';continue;}
        const b=document.createElement('button');b.textContent=`画像 ${image}${Number.isFinite(time)?` / ${time.toFixed(3)}秒`:''}`;
        b.disabled=running||!Number.isFinite(time);
        b.onclick=()=>seek({image,time,timed:report.time_based,player:interval.player_id});td.append(b);
      }
      cell(stops[interval.stop_reason]||interval.stop_reason);cell(interval.body_parts_images??'—');cell(interval.reacquired_images??'—');$('autoTrackingRows').append(tr);
    }
    for(const gap of report.tracking_gaps??[]){
      const tr=document.createElement('tr');
      const cell=text=>{const td=document.createElement('td');td.textContent=text;tr.append(td);return td;};
      for(const side of ['start','search_end','resume']){
        const image=gap[side+'_image'],time=gap[side+'_time_s'],td=cell('');
        if(!Number.isInteger(image)){td.textContent='—';continue;}
        const b=document.createElement('button');b.textContent=`画像 ${image}${Number.isFinite(time)?` / ${time.toFixed(3)}秒`:''}`;
        const player=Object.keys(gap.reasons??{}).find(p=>gap.reasons[p]==='player_tracking_lost')??'p1';
        b.disabled=running||!Number.isFinite(time);b.onclick=()=>seek({image,time,timed:report.time_based,player});td.append(b);
      }
      cell(stops[gap.outcome]||gap.outcome);
      cell(Object.entries(gap.reasons??{}).map(([p,r])=>`${p.toUpperCase()}: ${stops[r]||r}`).join(' / '));
      $('autoGapRows').append(tr);
    }
  }
  $('autoReview').onclick=async()=>{let captured=null;try{
    if(!result||running)return;
    if(!video.getAttribute('src')?.startsWith('/api/video?')||video.readyState<2||video.seeking)throw Error('解析した動画の移動が完了してから確認してください。');
    video.pause();const image=currentImage(),time=video.currentTime,report=result,seq=generation,review=++reviewGeneration;
    if(image===null)throw Error('CSVと対応する動画位置を指定してください。');
    captured=await createImageBitmap(video);
    if(seq!==generation||report!==result||review!==reviewGeneration||running||time!==video.currentTime)return;
    const preview=$('autoReviewCanvas'),context=preview.getContext('2d');preview.width=captured.width;preview.height=captured.height;context.drawImage(captured,0,0);preview.hidden=false;
    const rows=report.tracks.filter(t=>t.image===image&&['seed','tracked'].includes(t.status));
    for(const t of rows){context.strokeStyle=t.player_id==='p1'?'#00ffb4':'#ffbe50';context.fillStyle=context.strokeStyle;context.lineWidth=4;context.font='24px sans-serif';context.strokeRect(t.x*preview.width,t.y*preview.height,t.width*preview.width,t.height*preview.height);context.fillText(t.player_id.toUpperCase(),t.x*preview.width,Math.max(24,t.y*preview.height-5));}
    $('autoReviewStatus').textContent=rows.length===2?`画像 ${image} の保存済み追跡位置。${rows.some(t=>t.motion_model==='reacquired')?'両者を再確認して追跡を再開した画像です。':''}${rows.some(t=>t.motion_model==='body_parts')?'部位ごとの動きで姿勢変化を補っています。':''}枠が本人を捉えているか確認してください。`:`画像 ${image} は両者の追跡対象外です。対空なしとは判定していません。`;
  }catch(e){$('autoReviewStatus').textContent=e.message;}finally{captured?.close();}};
  function render(report){if(result!==report){reviewGeneration++;$('autoReviewCanvas').hidden=true;$('autoReviewStatus').textContent='';}result=report;renderTracking(report);$('autoRows').replaceChildren();$('autoMetricRows').replaceChildren();if(!report){enable();return;}
    const end={range_end:'指定区間の末尾',cancelled:'中止',paired_tracking_lost_or_overlap:'追跡喪失または両者の重なり',no_paired_tracking:'両者を追跡できない'};
    message(`処理 ${report.processed_images}画像（P別の合計）／候補 ${report.candidates.length}件／両者の追跡末尾 ${report.shared_end_image??'なし'}／終了：${end[report.stop_reason]||report.stop_reason}。未追跡区間は判定していません。`);
    page=Math.min(page,Math.max(0,Math.ceil(report.candidates.length/50)-1));
    function cell(row,text){const td=document.createElement('td');td.textContent=text;row.append(td);return td;}
    function button(parent,text,fn){const b=document.createElement('button');b.textContent=text;b.disabled=running;b.onclick=fn;parent.append(b);}
    for(const c of report.candidates.slice(page*50,page*50+50)){
      const tr=document.createElement('tr');cell(tr,`${c.actor_id.toUpperCase()} ← ${c.jumper_id.toUpperCase()}`);
      for(const side of ['start','end'])button(cell(tr,''),`${c[side+'_time_s'].toFixed(3)}秒`,()=>seek({image:c[side+'_image'],time:c[side+'_time_s'],timed:report.time_based,player:c.actor_id}));
      cell(tr,outcomes[c.outcome]);cell(tr,reasons[c.reason]||c.reason);
      const detail=document.createElement('details'),summary=document.createElement('summary');summary.textContent='判定根拠';detail.append(summary);
      const p=document.createElement('p');p.textContent=`動きの強さ ${c.pose_motion_peak.toFixed(3)}、最小距離 ${c.min_gap_heights===null?'不明':c.min_gap_heights.toFixed(2)}体分、体力有効率 ${(c.actor_hp_coverage*100).toFixed(0)}% / ${(c.target_hp_coverage*100).toFixed(0)}%`;detail.append(p);
      if(c.attempt_image!==null)button(detail,`動作候補 ${c.attempt_time_s.toFixed(3)}秒`,()=>seek({image:c.attempt_image,time:c.attempt_time_s,timed:report.time_based,player:c.actor_id}));
      for(const e of report.evidence.filter(e=>c.evidence_ids.includes(e.evidence_id))){const p=document.createElement('p');p.textContent=`${e.player_id.toUpperCase()} ${e.field}: ${e.previous_value} → ${e.value} / 画像${e.image}`;detail.append(p);}cell(tr,'').append(detail);
      button(cell(tr,''),'動画確認用に下書き',()=>{suggest({opportunity_id:null,actor_id:c.actor_id,start_image:c.start_image,end_image:c.end_image,eligibility:'unknown',response:c.attempt_image===null?'unknown':'attempted',attempts:c.attempt_image===null?[]:[{image:c.attempt_image,outcome:'unknown',move_name:''}],note:`自動対空 ${c.candidate_id}: ${outcomes[c.outcome]}。技の開始、ジャンプ、地上状態、結果を動画確認してください。`});$('aaEditorTitle').scrollIntoView({block:'center'});});$('autoRows').append(tr);
    }
    for(const m of report.metrics){const tr=document.createElement('tr');for(const v of [m.actor_id.toUpperCase(),m.candidate_count,m.success_count,m.trade_count,m.beaten_count,m.unknown_count,m.excluded_count,`${m.classified_count} / ${m.candidate_count}`,m.provisional_success_fraction===null?'算出不可':`${(100*m.provisional_success_fraction).toFixed(1)}% (${m.success_count}/${m.classified_count})`])cell(tr,v);$('autoMetricRows').append(tr);}
    $('autoPage').textContent=`${report.candidates.length?page*50+1:0}〜${Math.min(page*50+50,report.candidates.length)} / ${report.candidates.length}`;$('autoPrevious').disabled=running||page===0;$('autoNext').disabled=running||(page+1)*50>=report.candidates.length;enable();
  }
  async function poll(seq){try{const state=await(await api('/api/auto-antiair')).json();if(seq!==generation)return;source=state.source_sha256;running=state.status==='running';if(running){message(`自動認識中：${state.processed_images}画像（P別の合計）…`);enable();timer=setTimeout(()=>poll(seq),750);}else if(state.status==='failed'){render(null);message('自動認識できませんでした：'+state.error);}else{render(state.result);if(!state.result)message('開始画像の両者を指定して自動認識を実行できます。');}}catch(e){if(seq===generation){running=false;enable();message(e.message);}}}
  $('autoRun').onclick=async()=>{if(running||capturing)return;const seq=generation;try{const problem=setupProblem();if(problem||!source)throw Error(problem||'動画を選択して解析してください。');running=true;page=0;render(null);await api('/api/auto-antiair','POST',{source_sha256:source,seed_image:seed,duration_s:Number($('autoDuration').value),boxes,both_grounded:true});if(seq===generation)poll(seq);}catch(e){if(seq===generation){running=false;enable();message(e.message);}}};
  $('autoCancel').onclick=async()=>{try{await api('/api/auto-antiair/cancel','POST');message('中止を要求しました。');}catch(e){message(e.message);}};
  $('autoPrevious').onclick=()=>{page--;render(result);};$('autoNext').onclick=()=>{page++;render(result);};
  for(const [id,file] of [['autoCsv','auto-antiair-candidates.csv'],['autoMetrics','auto-antiair-metrics.csv'],['autoTracks','auto-antiair-tracking.csv'],['autoEvidence','auto-antiair-evidence.csv'],['autoJson','auto-antiair.json']])$(id).onclick=async()=>{try{const response=await api('/api/'+file),url=URL.createObjectURL(await response.blob()),link=document.createElement('a');link.href=url;link.download=file;link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}catch(e){message(e.message);}};
  function clear(){generation++;reviewGeneration++;clearTimeout(timer);running=false;capturing=false;drag=null;source=null;seed=null;boxes={p1:null,p2:null};bitmap?.close();bitmap=null;page=0;$('autoGrounded').checked=false;render(null);draw();$('autoSeed').textContent='';$('autoPrevious').disabled=$('autoNext').disabled=true;message('');}
  function load(){const seq=++generation;clearTimeout(timer);return poll(seq);}
  clear();return {clear,load};
}
