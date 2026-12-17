import {createAutoAntiairPanel} from './app_auto_antiair.js';
import {createReviews} from './app_reviews.js';
import {nearestPoint, gaugePercent, isGauge, axisLimits, mediaTimeForAnalysis, analysisTimeForMedia, captureImageAt} from './app_plot.js';
import {createComboPanel} from './app_combos.js';
import {createAntiairPanel} from './app_antiair.js';
import {createJumpPanel} from './app_jumps.js';

const $ = id => document.getElementById(id);
const video = $('video');
const colors = {hp_ratio:'#d14d62', drive_stocks:'#11936a', sa_stocks:'#3478d4', damage_display:'#bc7813', combo_damage_display:'#9253c6'};
let plots = [], currentJob = null, loadedKey = null, busy = false, xhr = null, requestSeq = 0;
let shuttingDown = false, geometry = null, hoverX = null, mediaJob = null, blobURL = null;
let seekTimer = null, pendingSeek = null, animation = null, pollRunning = false;
let mediaTimeOffset=0;
let captureTimeline=null;
const analysisTime=()=>analysisTimeForMedia(video.currentTime,mediaTimeOffset);
let displayUpdates=null, updatePage=0;
const ctx = $('chart').getContext('2d'), overlay = $('cursor').getContext('2d');
const comboPanel=createComboPanel({api,currentImage:()=>{
  if(!plots.length)return null;
  if(video.currentSrc||video.getAttribute('src')){video.pause();return captureImageAt(captureTimeline,video.currentTime,mediaTimeOffset);}
  const x=timeBased()&&(video.currentSrc||video.getAttribute('src'))?analysisTime():(hoverX??plots[0].points[0][0]);
  if(x===null)return null;
  return nearestPoint(plots[0].points,x)?.[3]??null;
},jump:({image,time,timed,player})=>{
  hoverX=timeBased()?time:image;
  document.querySelector('#metrics input[value="combo_damage_display"]').checked=true;
  $(player).checked=true;draw();
  const media=mediaTimeForAnalysis(time,mediaTimeOffset);
  if(captureImageAt(captureTimeline,media,mediaTimeOffset)===image)seekTo(time,true,true);
  renderCursor();$('chartwrap').scrollIntoView({block:'center'});
}});

const antiairPanel=createAntiairPanel({api,currentImage:()=>{
  if(!plots.length)return null;
  video.pause();
  const x=timeBased()&&(video.currentSrc||video.getAttribute('src'))?analysisTime():(hoverX??plots[0].points[0][0]);
  if(x===null)return null;
  return nearestPoint(plots[0].points,x)?.[3]??null;
},jump:({image,time,timed,player})=>{
  hoverX=timeBased()?time:image;$(player).checked=true;draw();
  if(timed&&timeBased())seekTo(time,true);
  renderCursor();$('chartwrap').scrollIntoView({block:'center'});
}});

const jumpPanel=createJumpPanel({api,video,currentImage:()=>{
  if(!timeBased())return null;video.pause();
  return analysisTime()===null?null:nearestPoint(plots[0].points,analysisTime(),true)?.[3]??null;
},seek:({image,time,timed,player})=>{
  hoverX=timeBased()?time:image;$(player).checked=true;draw();
  if(timed&&timeBased())seekTo(time,true);
  renderCursor();$('chartwrap').scrollIntoView({block:'center'});
},suggest:record=>antiairPanel.suggest(record)});

const autoAntiairPanel=createAutoAntiairPanel({api,video,isSynchronized:()=>!!captureTimeline?.available&&mediaTimeOffset!==null,currentImage:()=>{
  video.pause();return captureImageAt(captureTimeline,video.currentTime,mediaTimeOffset);
},seek:({image,time,timed,player})=>{
  hoverX=timeBased()?time:image;$(player).checked=true;draw();
  const media=mediaTimeForAnalysis(time,mediaTimeOffset);
  if(captureImageAt(captureTimeline,media,mediaTimeOffset)===image)seekTo(time,true,true);
  renderCursor();$('chartwrap').scrollIntoView({block:'center'});
},suggest:record=>antiairPanel.suggest(record)});

async function api(path, method = 'GET', body = undefined) {
  const response = await fetch(path, {method, headers:{'X-SF6-Token':TOKEN,'Content-Type':'application/json'},body:body===undefined?undefined:JSON.stringify(body)});
  if (!response.ok) {const e = await response.json(); throw Error(e.error || '処理に失敗しました。');}
  return response;
}
function message(text, error = false) {
  $('status').textContent = text;
  $('status').classList.toggle('error',error);
}
function setBusy(value) {
  busy=value;
  for(const id of ['videoButton','csvButton','profile']) $(id).disabled=value;
  $('cancel').disabled=!value; $('progress').hidden=!value;
  if(!value) $('progress').removeAttribute('value');
}
function selected() {
  const keys = new Set([...document.querySelectorAll('#metrics input:checked')].map(el=>el.value));
  return plots.filter(p=>keys.has(p.metric));
}
function timeBased() {return plots.length > 0 && plots.every(p=>p.time_based);}
function stopPendingSeek() {clearTimeout(seekTimer); seekTimer=null; pendingSeek=null;}
function clearVideo() {
  mediaTimeOffset=0;
  stopPendingSeek(); video.pause(); video.removeAttribute('src'); video.load(); mediaJob=null;
  if(blobURL) {URL.revokeObjectURL(blobURL); blobURL=null;}
  $('videoEmpty').hidden=false; $('videoEmpty').textContent='解析する動画を選択してください';
  $('videoTime').textContent='0.000 秒';
  $('videoInfo').textContent='CSVだけを開いた場合は「対応する動画を開く」で同じ録画を選択してください。再解析は行いません。';
}
function setVideo(source, label) {
  clearVideo(); video.src=source; video.playbackRate=Number($('speed').value);
  mediaTimeOffset=source.startsWith('/api/video?')?null:0;
  $('hoverSync').disabled=!timeBased()||mediaTimeOffset===null;
  $('videoEmpty').hidden=true; $('videoInfo').textContent=label;
}
function clearPlot() {
  requestSeq++; plots=[]; loadedKey=null; hoverX=null;captureTimeline=null;
  $('download').disabled=true; $('folder').disabled=true;
  $('coverage').textContent=''; $('values').replaceChildren();
  $('hoverSync').disabled=true;
  displayUpdates=null;updatePage=0;renderUpdates();$('saveUpdates').disabled=true;
  comboPanel.clear();antiairPanel.clear();jumpPanel.clear();autoAntiairPanel.clear();
  $('syncInfo').textContent='動画と解析結果を開くと、同じ時刻を確認できます。';
  $('hover').textContent='グラフ上にマウスを置くと値を確認できます。'; draw();
}
async function refreshPlots() {
  const seq=++requestSeq;
  try {
    const data=await (await api('/api/plots')).json();
    if(seq!==requestSeq) return;
    plots=data.plots;
    captureTimeline=data.video_timeline??null;
    if(video.getAttribute('src')?.startsWith('/api/video?')){
      mediaTimeOffset=data.video_timing?.offset_s??null;
      if(mediaTimeOffset===null)$('videoInfo').textContent='動画とCSVの時刻原点を確認できないため、同期と画像指定を停止しています。';
      else $('videoInfo').textContent='解析に使用した動画を表示しています。対空の開始画像は、この動画の場面を選んで取り込めます。';
    }
    $('hoverSync').disabled=!timeBased()||mediaTimeOffset===null;
    $('syncInfo').textContent=mediaTimeOffset===null?'動画とCSVの時刻原点が未確認のため、動画との同期は無効です。':timeBased()
      ? '再生中は黒い縦線が追従します。ホバー・クリックで動画を一時停止して移動します。'
      : captureTimeline?.available
        ? '重複時刻があるため、グラフは画像番号で表示し、動画とは連動しません。対空の開始画像は、重複していない場面から取り込めます。'
        : 'CSVの時刻が不明・不連続のため、動画との時刻同期は無効です。グラフは動画画像番号で表示します。';
    draw();
    await Promise.all([refreshUpdates(seq),comboPanel.load(),antiairPanel.load(),jumpPanel.load(),autoAntiairPanel.load()]);
  } catch(e) {if(seq===requestSeq) {plots=[]; draw(); message(e.message,true);}}
}
async function refreshUpdates(seq) {
  try {
    const report=await (await api('/api/display-updates')).json();
    if(seq!==requestSeq)return;
    displayUpdates=report;updatePage=0;renderUpdates();$('saveUpdates').disabled=false;
  } catch(e) {if(seq===requestSeq){$('updateSummary').textContent='候補を抽出できませんでした：'+e.message;$('saveUpdates').disabled=true;}}
}
function renderUpdates() {
  $('updateRows').replaceChildren();$('previousUpdates').disabled=true;$('nextUpdates').disabled=true;$('updatePage').textContent='';
  if(!displayUpdates){$('updateSummary').textContent='解析が完了すると候補を表示します。';return;}
  const items=displayUpdates.candidates.filter(row=>(!$('updatePlayer').value||row.player_id===$('updatePlayer').value)&&(!$('updateField').value||row.field===$('updateField').value));
  updatePage=Math.min(updatePage,Math.max(0,Math.ceil(items.length/50)-1));
  const first=updatePage*50;
  const available=displayUpdates.fields.some(row=>row.usable_images>0);
  $('updateSummary').textContent=`全 ${displayUpdates.candidate_count} 件 ／ 絞り込み ${items.length} 件。`+(available?'候補0件でも、ヒットやコンボがなかったとは限りません。':'使用できるダメージ観測がありません。');
  for(const item of items.slice(first,first+50)){
    const tr=document.createElement('tr'),td=document.createElement('td'),button=document.createElement('button');
    button.textContent=timeBased()?`${item.first_new_time_s.toFixed(3)} 秒`:`画像 ${item.first_new_image}`;
    button.title=`前の値の最終画像 ${item.last_previous_image} ／ 新しい値の最初の画像 ${item.first_new_image} ／ 確認画像 ${item.confirmed_image}`;
    button.onclick=()=>{
      const timed=timeBased();
      hoverX=timed?item.first_new_time_s:item.first_new_image;
      document.querySelector(`#metrics input[value="${item.field}"]`).checked=true;
      $(item.player_id).checked=true;draw();
      if(timed&&displayUpdates.time_based)seekTo(hoverX,true);
      renderCursor();$('chartwrap').scrollIntoView({block:'center'});
    };
    td.append(button);tr.append(td);
    for(const value of [item.player_id.toUpperCase(),item.field==='damage_display'?'ダメージ':'コンボダメージ',`${item.previous_value.toLocaleString()} → ${item.display_value.toLocaleString()}`,String(item.confirmed_image)]){
      const cell=document.createElement('td');cell.textContent=value;tr.append(cell);
    }
    $('updateRows').append(tr);
  }
  $('previousUpdates').disabled=updatePage===0;$('nextUpdates').disabled=first+50>=items.length;
  $('updatePage').textContent=items.length?`${first+1}〜${Math.min(first+50,items.length)} / ${items.length}`:'0 件';
}
for(const id of ['updatePlayer','updateField'])$(id).onchange=()=>{updatePage=0;renderUpdates();};
$('previousUpdates').onclick=()=>{updatePage--;renderUpdates();};$('nextUpdates').onclick=()=>{updatePage++;renderUpdates();};
$('saveUpdates').onclick=async()=>{try{const response=await api('/api/display-updates.csv'),url=URL.createObjectURL(await response.blob()),a=document.createElement('a');a.href=url;a.download='display_updates.csv';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}catch(e){message(e.message,true);}};
function sizeCanvas(canvas, width, height) {
  const dpr=window.devicePixelRatio||1;
  canvas.width=Math.round(width*dpr); canvas.height=Math.round(height*dpr);
  canvas.getContext('2d').setTransform(dpr,0,0,dpr,0,0);
}
function draw() {
  const r=$('chartwrap').getBoundingClientRect(), w=r.width, h=r.height;
  sizeCanvas($('chart'),w,h); sizeCanvas($('cursor'),w,h);
  const active=selected();
  geometry=null; $('empty').hidden=false;
  if(!plots.length) {$('empty').textContent='解析が完了するとグラフを表示します'; return;}
  if(!active.length) {$('empty').textContent='表示する項目を1つ以上選択してください'; $('values').replaceChildren(); $('coverage').textContent=''; return;}
  const base=plots[0].points, left=52, right=w-58, top=30, bottom=h-46;
  const xmin=base[0][0], xmax=base.at(-1)[0]===xmin ? xmin+1 : base.at(-1)[0];
  const players=[$('p1').checked,$('p2').checked], limits=axisLimits(active,players);
  const hasGauge=active.some(p=>isGauge(p.metric)), hasDamage=active.some(p=>!isGauge(p.metric));
  const X=x=>left+(x-xmin)/(xmax-xmin)*(right-left);
  const Y=(value,metric)=>bottom-(isGauge(metric) ? gaugePercent(metric,value)/limits.gauge : value/limits.damage)*(bottom-top);
  geometry={X,Y,left,right,top,bottom,xmin,xmax};
  ctx.font='11px "Yu Gothic UI",sans-serif'; ctx.lineWidth=1;
  for(let i=0;i<=4;i++) {
    const y=top+(bottom-top)*i/4;
    ctx.strokeStyle='#e7ecf2'; ctx.beginPath(); ctx.moveTo(left,y); ctx.lineTo(right,y); ctx.stroke();
    ctx.fillStyle='#68788b'; ctx.textAlign='right';
    if(hasGauge) ctx.fillText((limits.gauge*(1-i/4)).toFixed(0),left-8,y+4);
    ctx.textAlign='left';
    if(hasDamage) ctx.fillText(Math.round(limits.damage*(1-i/4)).toLocaleString(),right+8,y+4);
  }
  ctx.textAlign='left'; if(hasGauge) ctx.fillText('ゲージ %',4,14);
  ctx.textAlign='right'; if(hasDamage) ctx.fillText('ダメージ',w-4,14);
  ctx.textAlign='center';
  for(let i=0;i<=4;i++) {const x=xmin+(xmax-xmin)*i/4;ctx.fillText(x.toLocaleString('ja-JP',{maximumFractionDigits:1}),X(x),bottom+22);}
  ctx.fillText(plots[0].x_label,(left+right)/2,h-3);
  ctx.save();ctx.beginPath();ctx.rect(left,top,right-left,bottom-top);ctx.clip();
  for(const plot of active) for(let p=1;p<=2;p++) {
    if(!players[p-1]) continue;
    ctx.strokeStyle=colors[plot.metric];ctx.fillStyle=ctx.strokeStyle;ctx.lineWidth=1.7;ctx.setLineDash(p===1?[]:[6,4]);
    let previous=null;ctx.beginPath();
    for(const row of plot.points) {
      if(row[p]===null) {previous=null;continue;}
      const x=X(row[0]),y=Y(row[p],plot.metric);
      if(previous) {ctx.lineTo(x,previous[1]);ctx.lineTo(x,y);} else {ctx.moveTo(x,y);ctx.fillRect(x-1.3,y-1.3,2.6,2.6);}
      previous=[x,y];
    }
    ctx.stroke();
  }
  ctx.restore();ctx.setLineDash([]);
  const any=active.some(p=>players.some((show,index)=>show && p.adopted[index]>0));
  $('empty').hidden=any;
  if(!any) $('empty').textContent=players.some(Boolean)?'選択した項目で読み取れた値がありません':'P1またはP2を選択してください';
  const count=base.filter(p=>Number.isInteger(p[3])).length;
  $('coverage').textContent=`${count.toLocaleString()} 画像・${active.length} 項目を表示。色＝項目、線種＝プレイヤー。`;
  renderCursor();
}
function renderValues(x, floor=false) {
  const active=selected();$('values').replaceChildren();
  const within=geometry && x>=geometry.xmin && x<=plots[0].points.at(-1)[0];
  for(const plot of active) {
    const point=within ? nearestPoint(plot.points,x,floor) : null;
    const row=document.createElement('tr'), name=document.createElement('td'), swatch=document.createElement('span');
    swatch.className='swatch';swatch.style.background=colors[plot.metric];name.append(swatch,plot.label);row.append(name);
    for(let p=1;p<=2;p++) {
      const cell=document.createElement('td'), value=point?.[p];
      cell.textContent=!$('p'+p).checked?'—':value===null||value===undefined?'欠損':value.toLocaleString('ja-JP',{maximumFractionDigits:3})+' '+plot.unit;
      row.append(cell);
    }
    $('values').append(row);
  }
}
function renderCursor() {
  const r=$('chartwrap').getBoundingClientRect();overlay.clearRect(0,0,r.width,r.height);
  const current=analysisTime();
  $('videoTime').textContent=current===null?'時刻の対応を確認中':current.toFixed(3)+' 秒（解析時刻）';
  if(!geometry||!plots.length) return;
  const g=geometry;
  function line(x,color,dash) {
    if(x<g.xmin||x>g.xmax) return;
    overlay.strokeStyle=color;overlay.lineWidth=1.5;overlay.setLineDash(dash);overlay.beginPath();overlay.moveTo(g.X(x),g.top);overlay.lineTo(g.X(x),g.bottom);overlay.stroke();
  }
  const mediaActive=video.hasAttribute('src') && timeBased() && current!==null;
  if(mediaActive) line(current,'#192a40',[]);
  if(hoverX!==null) line(hoverX,'#68788b',[3,3]);
  const x=hoverX ?? (mediaActive?current:plots[0].points[0][0]);
  const point=nearestPoint(plots[0].points,x,hoverX===null);
  $('hover').textContent=`${timeBased()?x.toFixed(3)+' 秒':'動画画像 '+x.toFixed(0)}${point?' ／ 画像 '+point[3]:''}`;
  renderValues(x,hoverX===null);
}
function animationTick() {animation=null;renderCursor();if(!video.paused&&!video.ended) animation=requestAnimationFrame(animationTick);}
video.addEventListener('play',()=>{stopPendingSeek();hoverX=null;if(animation===null) animation=requestAnimationFrame(animationTick);});
video.addEventListener('pause',renderCursor);
video.addEventListener('timeupdate',()=>{if(animation===null) renderCursor();});
video.addEventListener('seeked',renderCursor);
video.addEventListener('loadedmetadata',()=>{video.playbackRate=Number($('speed').value);$('videoEmpty').hidden=true;renderCursor();});
video.addEventListener('error',()=>{if(!video.hasAttribute('src')) return;$('videoInfo').textContent='このブラウザでは動画を再生できません。H.264のMP4など、ブラウザで再生可能な形式の同じ録画を開いてください。';});
$('speed').onchange=()=>{video.playbackRate=Number($('speed').value);};
function seekTo(x, immediate=false, validatedVideoPosition=false) {
  if((!timeBased()&&!validatedVideoPosition)||!video.hasAttribute('src')||video.readyState<1||!Number.isFinite(video.duration)) return;
  const mediaTime=mediaTimeForAnalysis(x,mediaTimeOffset);if(mediaTime===null)return;
  video.pause();pendingSeek=Math.min(video.duration,mediaTime);
  const apply=()=>{seekTimer=null; if(pendingSeek!==null) {video.currentTime=pendingSeek;pendingSeek=null;}};
  if(immediate) {clearTimeout(seekTimer);apply();} else if(seekTimer===null) seekTimer=setTimeout(apply,80);
}
function pointerX(event) {
  if(!geometry) return null;
  const g=geometry, x=Math.max(g.left,Math.min(g.right,event.offsetX));
  return g.xmin+(x-g.left)/(g.right-g.left)*(g.xmax-g.xmin);
}
$('cursor').addEventListener('pointermove',event=>{
  const x=pointerX(event);if(x===null) return;
  const point=nearestPoint(plots[0].points,x);hoverX=point?.[0]??x;renderCursor();
  if($('hoverSync').checked) seekTo(hoverX);
});
$('cursor').addEventListener('click',event=>{const x=pointerX(event);if(x!==null){hoverX=nearestPoint(plots[0].points,x)?.[0]??x;seekTo(hoverX,true);renderCursor();}});
$('cursor').addEventListener('pointerleave',()=>{hoverX=null;stopPendingSeek();renderCursor();});
$('hoverSync').onchange=()=>{if(!$('hoverSync').checked) stopPendingSeek();};
new ResizeObserver(draw).observe($('chartwrap'));
for(const input of document.querySelectorAll('#metrics input,#p1,#p2')) input.onchange=draw;

function upload(file,kind) {
  if(!file||busy) return;
  clearPlot();clearVideo();setBusy(true);$('filename').textContent=file.name;message('ファイルを読み込み中…');
  xhr=new XMLHttpRequest();xhr.open('POST',`/api/upload?kind=${kind}&profile=${$('profile').value}`);
  xhr.setRequestHeader('X-SF6-Token',TOKEN);xhr.setRequestHeader('X-Filename',encodeURIComponent(file.name));
  xhr.upload.onprogress=e=>{if(e.lengthComputable){$('progress').max=100;$('progress').value=e.loaded/e.total*100;message(`ファイルを読み込み中… ${Math.round(e.loaded/e.total*100)}%`);}};
  xhr.onload=()=>{try{const result=JSON.parse(xhr.responseText);if(xhr.status!==200)throw Error(result.error);currentJob=result.job_id;$('progress').removeAttribute('value');}catch(e){setBusy(false);message(e.message,true);}xhr=null;poll();};
  xhr.onerror=()=>{setBusy(false);message('読み込みに失敗しました。アプリを開き直してください。',true);xhr=null;};
  xhr.send(file);
}
$('videoButton').onclick=()=>$('videoFile').click();$('csvButton').onclick=()=>$('csvFile').click();
$('videoFile').onchange=e=>{upload(e.target.files[0],'video');e.target.value='';};
$('csvFile').onchange=e=>{upload(e.target.files[0],'csv');e.target.value='';};
$('attachVideo').onclick=()=>$('previewFile').click();
$('previewFile').onchange=e=>{
  const file=e.target.files[0];if(!file) return;
  const url=URL.createObjectURL(file);setVideo(url,`確認用動画：${file.name}（CSVと同じ録画か確認してください）`);blobURL=url;
  mediaJob=currentJob;e.target.value='';
};
$('cancel').onclick=async()=>{try{await api('/api/cancel','POST');message('中止しています…');}catch(e){message(e.message,true);}};
$('download').onclick=async()=>{try{const response=await api('/api/csv'),url=URL.createObjectURL(await response.blob()),a=document.createElement('a');a.href=url;a.download=response.headers.get('Content-Disposition')?.match(/filename="([^"]+)"/)?.[1]||'frames.csv';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}catch(e){message(e.message,true);}};
$('folder').onclick=async()=>{try{await api('/api/folder','POST');}catch(e){message(e.message,true);}};
const reviews=createReviews({api,token:TOKEN});
$('quit').onclick=async()=>{if(busy&&!confirm('解析を中止してアプリを終了しますか？'))return;try{await api('/api/quit','POST');shuttingDown=true;clearVideo();reviews.stop();setBusy(false);for(const b of document.querySelectorAll('button'))b.disabled=true;message('終了しました。このタブを閉じてください。');}catch(e){message(e.message,true);}};
async function poll() {
  if(shuttingDown||pollRunning) return;pollRunning=true;
  try {
    const state=await (await api('/api/status')).json();
    if(state.job_id&&state.job_id!==currentJob) {currentJob=state.job_id;clearPlot();clearVideo();}
    const active=['uploading','running','stopping'].includes(state.status);setBusy(active||!!xhr);
    if(!xhr) {if(state.filename)$('filename').textContent=state.filename;message(state.message+(state.error?.message?'\n'+state.error.message:''),state.status==='failed');}
    if(state.has_video&&mediaJob!==state.job_id) {
      setVideo(`/api/video?job=${encodeURIComponent(state.job_id)}&token=${encodeURIComponent(TOKEN)}`,'解析に使用した動画を表示しています。動画とCSVは秒単位の時刻で連動します。');mediaJob=state.job_id;
    }
    if(state.has_csv) {
      $('download').disabled=false;$('folder').disabled=false;
      const key=state.job_id+':'+state.status;if(loadedKey!==key) {loadedKey=key;await refreshPlots();}
    }
  } catch(e) {if(!shuttingDown)message('アプリとの接続が切れました。起動ファイルから開き直してください。',true);}
  finally {pollRunning=false;}
}
setInterval(poll,1000);poll();
