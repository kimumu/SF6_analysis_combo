import test from 'node:test';
import assert from 'node:assert/strict';
import {clock, filterEvents, sceneCsv} from '../sf6_analysis/app_reviews.js';

const pair = [
  {round:1,start_s:0,end_s:1,category:'コンボ',rating:'好判断',title:'反撃',moves:['立ち強P','強龍炎舞']},
  {round:3,start_s:149.2,end_s:152.5,category:'リーサル',rating:'改善',title:'REPLAY 04',
    observation:'=1+2',advice:'"姿勢",確認',alternative:'しゃがみ中P',moves:['立ち強P'],gauge:{flame:[0,0]}}
];

test('clock uses original media seconds and carries rounded tenths', () => {
  assert.equal(clock(149.2), '02:29.2');
  assert.equal(clock(59.99), '01:00.0');
});
test('filters combine round, topic, rating, moves and case-insensitive terms', () => {
  assert.deepEqual(filterEvents(pair,{query:'立ち強p'}), pair);
  assert.deepEqual(filterEvents(pair,{round:'3',category:'リーサル',rating:'改善',query:'replay 中p'}), [pair[1]]);
  assert.deepEqual(filterEvents(pair,{round:'1',query:'replay'}), []);
});
test('comparisons require a matching scene in another recording', () => {
  const linked = {...pair[1], comparison:'飛び込み'};
  const unrelated = {...pair[0], comparison:'弱忍蜂'};
  assert.deepEqual(filterEvents([linked,unrelated],{query:'立ち強P',pairs:new Set(['飛び込み'])}), [linked]);
  assert.deepEqual(filterEvents([linked],{query:'',pairs:new Set()}), []);
});
test('CSV quotes values, prevents formulas, and contains only filtered scenes', () => {
  const output = sceneCsv({video_name:'movie.mp4'}, [pair[1]]);
  assert.ok(output.startsWith('\ufeff'));
  assert.ok(output.includes('"\u0027=1+2"'));
  assert.ok(output.includes('"""姿勢"",確認"'));
  assert.ok(output.includes('焔 0 → 0'));
  assert.ok(!output.includes('反撃'));
});
