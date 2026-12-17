import test from 'node:test';
import assert from 'node:assert/strict';
import {comparisonRows, pool, roundCount} from '../sf6_analysis/app_compare.js';
import {combatCsvRows, filterLog, rateRows, rateStats, viewRows} from '../sf6_analysis/app_combat.js';

const row={round:1,start_s:0,end_s:1,zone:'中央'};
const doc=(id,rounds,records={})=>({video_sha256:id,events:[row],
  combat:{rounds,damage:[],wakeups:[],...records}});
const hit=(id,hp_loss,zone='中央')=>({...row,id,zone,side:'与',kind:'コンボ',moves:['弱P'],hp_loss,spent:{drive:2,sa:0,flame:0}});
const wake=attack=>({...row,attack,role:'攻め',links:[]});
const read=(groups,view,title,dimension,section)=>comparisonRows(groups,view,dimension)
  .find(line=>line.title===title && (!section||line.section===section));

test('per-round means pool the actual rounds, deduplicate by video and count zero-event rounds',()=>{
  const a=doc('a',2,{damage:[hit('same',2500)],drive:[]});
  const b=doc('b',3,{damage:[hit('same',500)]});
  const mine=pool([a,b,a]),pro=pool([a]);
  assert.equal(mine.rounds,5);
  assert.equal(mine.matches,2);
  assert.equal(mine.drive.rounds,2);
  assert.equal(mine.burnouts.rounds,0);
  const result=read([mine,pro],'overview','与ダメージ（実減少）');
  assert.deepEqual(result.cells.map(c=>c.value),[600,1250]);
  assert.equal(result.delta,-650);
  assert.equal(read([mine,pro],'overview','D規定消費（本）').cells[0].value,0);
  assert.equal(read([mine,pro],'overview','バーンアウト回数').cells[0].value,null);
});

test('choices use the sum of decisions, preserving each group’s own denominator',()=>{
  const a=doc('a',2,{wakeups:[wake('投げ')]});
  const b=doc('b',3,{wakeups:[wake('投げ'),wake('打撃'),wake('シミー')]});
  const g=[pool([a,b]),pool([b])];
  const line=read(g,'wakeups','投げ','attack','選択・発生割合');
  assert.equal(line.cells[0].value,50);
  assert.equal(line.cells[1].value,1/3*100);
  assert.equal(read(g,'wakeups','投げ','attack','回数 / R').cells[0].value,0.4);
  assert.equal(read(g,'defense','ガード','defense','選択・発生割合').cells[0].value,null);
});

test('rates distinguish avoided opportunities, non-attempts, trades, opponent impacts and unknown outcomes',()=>{
  const list=(...outcomes)=>outcomes.map(outcome=>({...row,outcome}));
  const drive=(action,...outcomes)=>list(...outcomes).map(r=>({...r,action}));
  const log={
    antiairs:list('成功','失敗','相打ち','見送り','除外','不明'),
    contacts:[...list('被弾','パリィ','不明'),{...row,outcome:'ガード',impact:true}],
    drive:[...drive('インパクト','ヒット','壁やられ','スタン','返された','ガード','空振り','不明'),
      ...drive('パリィ','通常パリィ','ジャスパ','空振り',undefined),{...row,action:'OD技'}]};
  const stats=rateStats(rateRows(log));
  assert.deepEqual(stats.map(s=>[s.count,s.known.length,s.unknown]),[[1,3,1],[3,6,1],[1,3,1],[1,3,1],[0,1,0],[0,1,0],[3,4,1],[1,4,1]]);
  const docs=[doc('a',2,log),doc('b',3,{contacts:list('被弾')})];
  const groups=[pool(docs),pool([])];
  const line=read(groups,'rates','被弾率');
  assert.equal(line.cells[0].value,50);
  assert.equal(line.cells[1].value,null);
  assert.equal(line.delta,null);
  assert.equal(line.cells[0].rows.at(-1).ref.id,'b');
  assert.equal(line.cells[0].rows.at(-1).ref.index,0);
});

test('position filters use the action location and preserve original scene references',()=>{
  const a=doc('a',3,{damage:[hit('1',800),hit('2',1000,'自分が端'),hit('3',1200,'相手が端')]});
  const group=pool([a],'画面端');
  assert.equal(group.damage.rounds,3);
  assert.deepEqual(group.damage.rows.map(r=>r.ref.index),[1,2]);
  assert.equal(pool([a],'相手が端').damage.rows[0].id,'3');
  assert.equal(filterLog(viewRows(a.combat,'damage'),{zone:'画面端'}).length,2);
  const old=doc('old',undefined,{damage:[{...hit('1',500),zone:undefined,round:2}]});
  assert.equal(roundCount(old),2);
  assert.equal(pool([old],'中央').damage.rounds,0);
  assert.equal(pool([old],'不明').damage.rows.length,1);
  assert.equal(pool([old]).estimated,1);
});

test('linked damage stays with its original match and unknown damage never becomes zero',()=>{
  const docs=[500,800].map((n,i)=>doc(String(i),2,{damage:[hit('1',n)],wakeups:[{...wake('打撃'),links:['1']}]}));
  const groups=[pool(docs),pool([doc('x',2,{damage:[hit('2',null)]})])];
  assert.equal(read(groups,'wakeups','与ダメージ').cells[0].value,325);
  const rhs=read(groups,'overview','与ダメージ（実減少）').cells[1];
  assert.equal(rhs.value,null);
  assert.equal(rhs.missing,1);
});

test('opponent impacts use attempts while overall hits use contacts only',()=>{
  const di=(outcome,effect)=>({...row,impact:true,outcome,impact_effect:effect});
  const log={
    contacts:[di('ガード','スタン'),{...row,outcome:'被弾',move:'スタン後の追撃'},di('被弾'),di('ガード','壁やられ'),
      di('パリィ'),di('ガード'),di('空振り'),di('回避'),di('インパクト返し'),di('潰し'),di('不明')],
    drive:[{...row,action:'インパクト',outcome:'ヒット'}]};
  const rows=rateRows(log);
  const counts=Object.fromEntries(rateStats(rows).map(r=>[r.title,[r.count,r.known.length,r.unknown]]));
  assert.deepEqual(counts['インパクト被弾率'],[1,9,1]);
  assert.deepEqual(counts['壁やられ・スタン込みの被弾率'],[3,9,1]);
  assert.deepEqual(counts['被弾率'],[2,6,1]);
  assert.deepEqual(counts['インパクト成功率'],[1,1,0]);
  assert.equal(rows.length,12);
  assert.equal(filterLog(rows,{trial:'接触'}).length,7);
  assert.equal(filterLog(rows,{trial:'相手のインパクト'}).length,10);
  assert.equal(filterLog(rows,{trial:'相手のインパクト',outcome:'被弾'}).length,1);
  const [head,first]=combatCsvRows({},'rates',rows);
  assert.equal(first[head.indexOf('ガード後')],'スタン');
});

test('incoming impact percentage pools attempts across matches, supports zones and links to the correct trial',()=>{
  const a=doc('a',2,{contacts:[{...row,outcome:'被弾'}, {...row,impact:true,outcome:'ガード',impact_effect:'スタン',zone:'自分が端'}]});
  const b=doc('b',3,{contacts:['被弾','空振り','パリィ'].map(outcome=>({...row,impact:true,outcome}))});
  const empty=pool([doc('other',2,{contacts:[{...row,outcome:'被弾'}]})]);
  const groups=[pool([a,b]),empty];
  for (const view of ['overview','rates']) {
    const result=read(groups,view,'インパクト被弾率');
    assert.equal(result.cells[0].value,25);
    assert.equal(result.cells[0].rows[0].ref.index,1);
    assert.equal(result.cells[1].value,null);
    assert.equal(result.delta,null);
  }
  assert.equal(read(groups,'rates','被弾率').cells[0].value,50);
  assert.equal(read(groups,'rates','相手のインパクトが接触').cells[0].numerator,3);
  assert.equal(read(groups,'rates','相手のインパクト使用').cells[0].numerator,4);
  const corner=[pool([a,b],'画面端'),empty];
  assert.equal(read(corner,'overview','インパクト被弾率').cells[0].value,0);
  assert.equal(read(corner,'rates','壁やられ・スタン込みの被弾率').cells[0].value,100);
});
