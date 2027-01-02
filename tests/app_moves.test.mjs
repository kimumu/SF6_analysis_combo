import test from 'node:test';
import assert from 'node:assert/strict';
import {moveRows, moveStart, moveInfo, moveGroups, inFocus} from '../sf6_analysis/app_moves.js';
import {combatCsvRows, filterLog} from '../sf6_analysis/app_combat.js';

const doc={player:'P2',character:'舞',opponent:'豪鬼',video_name:'example.mp4',video_sha256:'1'.repeat(64)};
const a={id:'a',start_s:.2,end_s:.5,move:'弱P候補',actor:'P1',g0:{band:'近',s:.15,x:[100,300],tick:20},
  v0:10,g1:null,phase:'地上戦',kind:'地上打撃',motion:['前進','静止'],result:'ガード',evidence:'青い光'};
const b={...a,id:'b',actor:'P2',start_s:.55,end_s:1,move:'弱K',link:'打ち返し',prev_id:'a',delay_f:0,
  result:'ヒット',damage_ids:['d'],g0:{band:'近',s:.5},v0:null};
const block={round:1,scope:'抜粋',end_s:2,moves:[a,b],pending:[{s:1.8,actor:'P1',reason:'入力のみ'}]};
const rows=moveRows(doc,{rounds:[block]});

test('links are local to a round, preserve player side and never mutate saved moves',()=>{
  const more=moveRows(doc,{rounds:[block,{...block,round:2,pending:[],moves:[{...a,start_s:4},{...b,start_s:5}]}]});
  assert.equal(more[0].fighter,'P1 豪鬼');
  assert.equal(more[1].fighter,'P2 舞');
  assert.deepEqual(more[0].following,[more[1]]);
  assert.equal(more[4].previous,more[3]);
  assert.equal(a.following,undefined);
  assert.equal(moveStart(rows[0]),0);
  assert.ok(Math.abs(moveStart(rows[1])-.05)<1e-8);
  assert.match(moveInfo(rows[0])[1],/近 10\.0/);
  assert.equal(rows[2].end_s,2);
});

test('combine move filters and search using the preceding move',()=>{
  assert.deepEqual(filterLog(rows,{fighter:'P2 舞',focus:'地上戦の打撃',relation:'打ち返し'},'弱Ｐ'),[rows[1]]);
  assert.deepEqual(filterLog(rows,{focus:'技名の候補・保留'}),[rows[0]]);
  assert.deepEqual(filterLog(rows,{focus:'ダメージIDなし'}),[rows[0]]);
  assert.deepEqual(filterLog(rows,{focus:'発動保留'}),[rows[2]]);
  assert.equal(inFocus({...rows[0],phase:'コンボ'},'密着・近の地上択'),false);
  assert.equal(inFocus({...rows[0],motion:['空中','静止']},'密着・近の地上択'),false);
  assert.equal(inFocus(rows[0],'密着・近の地上択'),true);
});

test('count activations by fighter, band, move and result, excluding pending inputs',()=>{
  const groups=moveGroups([...rows,{...rows[0],result:'空振り'}]);
  assert.equal(groups.length,2);
  assert.equal(groups[0].n,2);
  assert.equal(groups[0].results.get('ガード'),1);
  assert.equal(groups[0].results.get('空振り'),1);
  assert.equal(groups[1].n,1);
});

test('CSV preserves source, zero-frame delay and unavailable measurements',()=>{
  const csv=combatCsvRows(doc,'moves',rows);
  assert.equal(csv.length,3);
  assert.ok(csv.every(r=>r.length===csv[0].length));
  const col=name=>csv[0].indexOf(name);
  assert.equal(csv[1][col('動画SHA256')],doc.video_sha256);
  assert.equal(csv[1][col('始動P1x')],100);
  assert.equal(csv[2][col('始動目盛')],null);
  assert.equal(csv[2][col('前の技')],a.move);
  assert.equal(csv[2][col('待ちF')],0);
  assert.equal(csv[2][col('キャラ')],'舞');
});
