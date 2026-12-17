import test from 'node:test';
import assert from 'node:assert/strict';
import {nearestPoint, gaugePercent, axisLimits, mediaTimeForAnalysis, analysisTimeForMedia,captureImageAt} from '../sf6_analysis/app_plot.js';

test('duplicate startup timestamps block only the ambiguous frame, not the whole video',()=>{
  const timeline={available:true,frames:[[0,0],[.005366667,1],[.016633333,2],[.016633333,3],[.05,4],[2.6444,100]]};
  const offset=.051766667;
  assert.equal(captureImageAt(timeline,mediaTimeForAnalysis(.016633333,offset),offset),null);
  assert.equal(captureImageAt(timeline,mediaTimeForAnalysis(.03,offset),offset),null);
  assert.equal(captureImageAt(timeline,mediaTimeForAnalysis(.05,offset),offset),4);
  assert.equal(captureImageAt(timeline,mediaTimeForAnalysis(2.6444,offset),offset),100);
  assert.equal(captureImageAt(timeline,2,null),null);
  assert.equal(captureImageAt({available:false,frames:[]},2,0),null);
});

test('nonzero first-video PTS selects the intended image when seeking and reading back',()=>{
  const offset=.03903333333333334;
  const csv=[[4.3888,1,1,162],[4.416533333,1,1,163],[4.4443,1,1,164]];
  const media=csv.map(p=>[p[0]+offset,...p.slice(1)]);
  assert.equal(nearestPoint(media,4.4443,true)[3],162); // The former unadjusted seek.
  const target=mediaTimeForAnalysis(4.4443,offset);
  assert.equal(nearestPoint(media,target,true)[3],164);
  assert.equal(nearestPoint(csv,analysisTimeForMedia(target,offset),true)[3],164);
  assert.equal(mediaTimeForAnalysis(4,null),null);
  assert.equal(analysisTimeForMedia(4,null),null);
});

test('hover chooses nearest image, playback chooses image at or before time', () => {
  const points=[[0,100,100,0],[.1,null,90,1],[.2,80,80,2]];
  assert.equal(nearestPoint(points,.16),points[2]);
  assert.equal(nearestPoint(points,.16,true),points[1]);
  assert.equal(nearestPoint(points,-1,true),null);
  assert.equal(nearestPoint(points,.2,true),points[2]);
  assert.equal(nearestPoint(points,.2-.0000003,true),points[2]);
  assert.equal(nearestPoint([],0),null);
});

test('synthetic gap rows are not exposed as actual video images', () => {
  const timed=[[0,100,100,0],[.2,null,null,8.5],[.2,50,50,9]];
  assert.equal(nearestPoint(timed,.18),timed[2]);
  assert.equal(nearestPoint(timed,.2,true),timed[2]);
  const indexed=[[0,100,100,0],[8.5,null,null,8.5],[9,50,50,9]];
  assert.equal(nearestPoint(indexed,8.6,true),null);
  assert.equal(nearestPoint(indexed,8.6),indexed[2]);
});

test('gauges share a percentage axis while retaining zero and missing', () => {
  assert.equal(gaugePercent('hp_ratio',50),50);
  assert.equal(gaugePercent('drive_stocks',3),50);
  assert.equal(gaugePercent('sa_stocks',1.5),50);
  assert.equal(gaugePercent('drive_stocks',0),0);
  assert.equal(gaugePercent('sa_stocks',null),null);
});

test('overlaid damage uses an independent axis and hidden players do not scale it', () => {
  const plots=[{metric:'hp_ratio',points:[[0,80,90,0]]},
    {metric:'drive_stocks',points:[[0,6,null,0]]},
    {metric:'sa_stocks',points:[[0,3,2,0]]},
    {metric:'damage_display',points:[[0,1000,9000,0]]},
    {metric:'combo_damage_display',points:[[0,2000,null,0]]}];
  assert.deepEqual(axisLimits(plots),{gauge:100,damage:9450});
  assert.deepEqual(axisLimits(plots,[true,false]),{gauge:100,damage:2100});
  assert.equal(plots[1].points[0][1],6);
});
