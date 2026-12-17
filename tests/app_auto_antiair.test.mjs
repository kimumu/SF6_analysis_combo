import test from 'node:test';
import assert from 'node:assert/strict';
import {createAutoAntiairPanel} from '../sf6_analysis/app_auto_antiair.js';

class Element {
  children=[];value='';textContent='';hidden=false;disabled=false;
  context={rects:[],clearRect(){},drawImage(){},fillText(){},strokeRect(...args){this.rects.push(args);}};
  append(child){this.children.push(child);}
  replaceChildren(){this.children=[];}
  getContext(){return this.context;}
  scrollIntoView(){}
  getBoundingClientRect(){return {left:0,top:0,width:1000,height:600};}
  setPointerCapture(){}
}

function reportFixture(){
  return {processed_images:4,candidates:[],metrics:[],shared_end_image:101,
    stop_reason:'paired_tracking_lost_or_overlap',time_based:true,
    tracking_coverage:{start_image:100,end_image:109,tracked_images:2,eligible_images:10,
      untracked_images:8,tracked_fraction:.2},
    player_intervals:['p1','p2'].map(player_id=>({player_id,first_image:100,first_time_s:1,
      last_image:101,last_time_s:1.1,stop_image:102,stop_time_s:1.2,body_parts_images:player_id==='p1'?1:0,
      stop_reason:player_id==='p1'?'player_tracking_lost':'other_player_lost'})),
    tracks:['p1','p2'].map((player_id,i)=>({player_id,image:101,status:'tracked',x:.1+i*.5,y:.2,
      width:.2,height:.6,motion_model:i===0?'body_parts':'rigid'}))};
}

async function harness(t, report=reportFixture()){
  const nodes=new Map();
  const get=id=>{if(!nodes.has(id))nodes.set(id,new Element());return nodes.get(id);};
  const previous={document:globalThis.document,createImageBitmap:globalThis.createImageBitmap};
  globalThis.document={getElementById:get,createElement:()=>new Element()};
  let closes=0;
  globalThis.createImageBitmap=async()=>({width:640,height:360,close(){closes++;}});
  t.after(()=>Object.assign(globalThis,previous));
  get('autoPlayer').value='p1';get('autoDuration').value='10';
  const jumps=[],position={image:101};
  const events=new Map(),sync={ready:true};
  const video={readyState:2,currentTime:1.1,seeking:false,getAttribute:()=>'/api/video?job=x',pause(){},addEventListener:(name,fn)=>events.set(name,fn)};
  const panel=createAutoAntiairPanel({api:async()=>({json:async()=>({source_sha256:'test',status:'complete',result:report})}),
    video,isSynchronized:()=>sync.ready,currentImage:()=>position.image,seek:target=>{assert.ok(['p1','p2'].includes(target.player));jumps.push(target);},suggest(){}});
  await panel.load();
  return {get,panel,video,position,jumps,events,sync,closes:()=>closes};
}

test('coverage separates untracked frames and seeking uses the exact failure timestamp',async t=>{
  const {get,jumps}=await harness(t);
  assert.match(get('autoCoverage').textContent,/2 \/ 10画像（20.0%）/);
  assert.match(get('autoCoverage').textContent,/未追跡 8画像/);
  assert.equal(get('autoCoverageBar').value,.2);
  const [p1,p2]=get('autoTrackingRows').children;
  assert.equal(p1.children[4].textContent,'このPを見失った');
  assert.equal(p2.children[4].textContent,'相手側の追跡失敗で停止');
  p1.children[3].children[0].onclick();
  assert.deepEqual(jumps,[{image:102,time:1.2,timed:true,player:'p1'}]);
});

test('review draws only saved positions and does not reuse the last box beyond tracking',async t=>{
  const {get,position,closes}=await harness(t);
  await get('autoReview').onclick();
  const preview=get('autoReviewCanvas');
  assert.equal(preview.hidden,false);
  assert.equal(preview.context.rects.length,2);
  assert.match(get('autoReviewStatus').textContent,/姿勢変化を補って/);
  position.image=102;
  await get('autoReview').onclick();
  assert.equal(preview.context.rects.length,2); // No new rectangles on the untracked image.
  assert.match(get('autoReviewStatus').textContent,/追跡対象外/);
  assert.equal(closes(),2);
});

test('source change while capturing cannot publish the previous tracking preview',async t=>{
  const {get,panel}=await harness(t);
  let resolve,closed=false;
  globalThis.createImageBitmap=()=>new Promise(done=>{resolve=done;});
  const capture=get('autoReview').onclick();
  panel.clear();resolve({width:640,height:360,close(){closed=true;}});await capture;
  assert.equal(get('autoTracking').hidden,true);
  assert.equal(get('autoReviewCanvas').hidden,true);
  assert.equal(get('autoReviewStatus').textContent,'');
  assert.equal(closed,true);
});

test('seeking during capture does not label a different video image as the saved track',async t=>{
  const {get,video}=await harness(t);
  let resolve;
  globalThis.createImageBitmap=()=>new Promise(done=>{resolve=done;});
  const capture=get('autoReview').onclick();video.currentTime=3;
  resolve({width:640,height:360,close(){}});await capture;
  assert.equal(get('autoReviewCanvas').hidden,true);
});

test('legacy results do not fabricate coverage or a timestamp for the stop button',async t=>{
  const report=reportFixture();delete report.tracking_coverage;
  for(const i of report.player_intervals)delete i.stop_time_s;
  const {get}=await harness(t,report);
  assert.equal(get('autoCoverageBar').hidden,true);
  assert.match(get('autoCoverage').textContent,/以前の結果/);
  assert.equal(get('autoTrackingRows').children[0].children[3].children[0].disabled,true);
  assert.equal(get('autoGaps').hidden,true);
  assert.equal(get('autoTrackingRows').children[0].children[6].textContent,'—');
});

test('recovery gap links use saved times and missing frames have no rectangles',async t=>{
  const report=reportFixture();
  report.tracking_gaps=[{start_image:99,start_time_s:.9,search_end_image:101,search_end_time_s:1.1,
    resume_image:101,resume_time_s:1.1,outcome:'recovered',reasons:{p1:'player_tracking_lost',p2:'other_player_lost'}}];
  report.player_intervals.forEach(i=>i.reacquired_images=1);
  report.tracks.forEach(t=>t.motion_model='reacquired');
  const {get,jumps,position}=await harness(t,report);
  assert.equal(get('autoGaps').hidden,false);
  const row=get('autoGapRows').children[0];
  assert.equal(row.children[3].textContent,'両者を再確認して再開');
  assert.match(row.children[4].textContent,/P1: このPを見失った/);
  row.children[2].children[0].onclick();
  assert.deepEqual(jumps,[{image:101,time:1.1,timed:true,player:'p1'}]);
  await get('autoReview').onclick();
  assert.match(get('autoReviewStatus').textContent,/追跡を再開した画像/);
  position.image=99;
  await get('autoReview').onclick();
  assert.equal(get('autoReviewCanvas').context.rects.length,2);
  assert.match(get('autoReviewStatus').textContent,/追跡対象外/);
});

test('failed recovery never invents a resume link',async t=>{
  const report=reportFixture();
  report.tracking_gaps=[{start_image:102,start_time_s:1.2,search_end_image:106,search_end_time_s:1.6,
    resume_image:null,resume_time_s:null,outcome:'reacquisition_timeout',reasons:{p1:'player_tracking_lost'}}];
  const {get}=await harness(t,report);
  const row=get('autoGapRows').children[0];
  assert.equal(row.children[2].textContent,'—');
  assert.equal(row.children[2].children.length,0);
  assert.match(row.children[3].textContent,/0.5秒以内/);
});

test('empty selection shows instructions instead of a black canvas; capture displays a frame',async t=>{
  const {get}=await harness(t);
  assert.equal(get('autoCanvas').hidden,true);
  assert.equal(get('autoEmpty').hidden,false);
  assert.equal(get('autoSetup').hidden,true);
  assert.equal(get('autoCapture').disabled,false);
  await get('autoCaptureFromVideo').onclick();
  assert.equal(get('autoCanvas').hidden,false);
  assert.equal(get('autoEmpty').hidden,true);
  assert.match(get('autoSeed').textContent,/開始画像 101 を取り込みました/);
  assert.match(get('autoNextStep').textContent,/P1/);
  assert.equal(get('autoRun').disabled,true);
});

test('capture readiness explains loading, seeking, decode errors, and mismatched video',async t=>{
  const {get,video,events,sync}=await harness(t);
  video.readyState=1;events.get('loadedmetadata')();
  assert.equal(get('autoCapture').disabled,true);assert.match(get('autoCaptureHint').textContent,/読み込み中/);
  video.readyState=2;events.get('loadeddata')();assert.equal(get('autoCapture').disabled,false);
  video.seeking=true;events.get('seeking')();assert.match(get('autoCaptureHint').textContent,/移動中/);
  video.seeking=false;events.get('seeked')();assert.equal(get('autoCapture').disabled,false);
  video.error={};events.get('error')();assert.match(get('autoCaptureHint').textContent,/再生できない/);
  video.error=null;sync.ready=false;events.get('loadeddata')();assert.match(get('autoCaptureHint').textContent,/時刻が対応/);
  sync.ready=true;video.getAttribute=()=>'blob:preview';events.get('loadeddata')();
  assert.equal(get('autoCaptureFromVideo').disabled,true);assert.match(get('autoCaptureHint').textContent,/確認用動画/);
});

test('ambiguous video time gives a way to recover instead of an empty black selection',async t=>{
  const {get,position}=await harness(t);position.image=null;
  await get('autoCapture').onclick();
  assert.equal(get('autoCanvas').hidden,true);
  assert.match(get('autoStatus').textContent,/動画を少し進めて/);
});

test('drawing each player guides the next step and requires confirmation before running',async t=>{
  const {get}=await harness(t);await get('autoCapture').onclick();
  const canvas=get('autoCanvas');
  canvas.onpointerdown({clientX:200,clientY:150,pointerId:1});
  canvas.onpointermove({clientX:350,clientY:500});canvas.onpointerup();
  assert.equal(get('autoPlayer').value,'p2');assert.match(get('autoNextStep').textContent,/次にP2/);
  canvas.onpointerdown({clientX:650,clientY:150,pointerId:2});
  canvas.onpointermove({clientX:800,clientY:500});canvas.onpointerup();
  assert.match(get('autoBoxesStatus').textContent,/P1：指定済み ／ P2：指定済み/);
  assert.equal(get('autoRun').disabled,true);
  get('autoGrounded').checked=true;get('autoGrounded').onchange();
  assert.equal(get('autoRun').disabled,false);
  get('autoDuration').value='0';get('autoDuration').oninput();assert.equal(get('autoRun').disabled,true);
  get('autoDuration').value='10';get('autoDuration').oninput();
  get('autoX').value='22';get('autoX').oninput();
  assert.equal(get('autoGrounded').checked,false);
  assert.match(get('autoNextStep').textContent,/重なりすぎ/);
});

test('a capture racing with a seek or source change cannot publish a mislabeled image',async t=>{
  const {get,video,panel,closes}=await harness(t);
  let resolve,closed=0;
  globalThis.createImageBitmap=()=>new Promise(done=>{resolve=done;});
  let capture=get('autoCapture').onclick();
  assert.equal(get('autoCapture').disabled,true);
  video.currentTime=2;resolve({width:640,height:360,close(){closed++;}});await capture;
  assert.match(get('autoStatus').textContent,/動画位置が変わりました/);
  assert.equal(get('autoCanvas').hidden,true);
  capture=get('autoCapture').onclick();panel.clear();resolve({width:640,height:360,close(){closed++;}});await capture;
  assert.equal(get('autoCanvas').hidden,true);assert.equal(closed,2);
});
