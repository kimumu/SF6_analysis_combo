import test from 'node:test';
import assert from 'node:assert/strict';
import {combatLog, filterLog, groups, total, wakeMatrix, wakeRows, combatCsvRows, viewRows, driveGroups} from '../sf6_analysis/app_combat.js';

const hit = {round:1, start_s:4, end_s:8, id:'one', side:'与', kind:'コンボ', phase:'起き攻め', starter:'確定反撃',
  hit:'PC', punished:'OD昇龍拳', moves:['しゃがみ中P','立ち強P'], damage:3570,hp_loss:3310,spent:{drive:2,sa:0,flame:2}};
const other = {...hit,id:'two',side:'被',damage:null,hp_loss:420,hit:'CH',starter:'けん制',punished:undefined};
const log = {damage:[hit,other],wakeups:[{round:1,role:'攻め',attack:'様子見',attack_timing:'対象外',
  defense:'無敵技',defense_timing:'最速',links:['one','two']}]};

test('combat takes precedence over excerpts, missing display values do not change means',()=>{
  const doc={combat:log,events:[{damage:1750}]};
  assert.equal(combatLog(doc),log);
  assert.deepEqual(total(log.damage,'damage'),{sum:3570,missing:1,known:1,mean:3570});
  assert.equal(total(log.damage,'hp_loss').sum,3730);
  assert.equal(total([other],'damage').sum,null);
  assert.equal(total(log.damage,'sa',r=>r.spent.sa).sum,0);
});
test('opposite sides and independent classifications are grouped without overlap',()=>{
  const [bucket]=groups(log.damage,'phase','hp_loss');
  assert.deepEqual(bucket.sides.map(v=>v.sum),[3310,420]);
  assert.equal(groups(log.damage,'starter','hp_loss').length,2);
  assert.deepEqual(filterLog(log.damage,{side:'与',hit:'PC',sa:'0',drive:'2',starter:'確定反撃'},'ＯＤ 立ち強p'),[hit]);
  assert.deepEqual(filterLog(log.damage,{round:'1',side:'被',phase:'起き攻め'},'カウンター'),[other]);
  assert.deepEqual(filterLog(log.damage,{punished:'OD昇龍拳'}),[hit]);
});
test('one wakeup can include damage in both directions and empty choices stay zero',()=>{
  const rows=wakeRows(log);
  assert.deepEqual(rows[0].related,[hit,other]);
  const {cells,attacks,defenses}=wakeMatrix(rows);
  assert.equal(cells[attacks.indexOf('様子見')][defenses.indexOf('無敵技')],1);
  assert.equal(cells[attacks.indexOf('シミー')][defenses.indexOf('バクステ')],0);
  assert.equal(filterLog(rows,{defense_timing:'遅らせ'}).length,0);
  assert.deepEqual(combatCsvRows({},'wakeups',rows)[1].slice(-3,-1),[3310,420]);
  assert.equal(combatCsvRows({},'damage',[hit])[1].includes('OD昇龍拳'),true);
});
test('old reviews provide display-only fallback, no inferred meter consumption',()=>{
  const data=combatLog({events:[{title:'コンボ',damage:250,damage_side:'与',gauge:{sa:[2,1]}},{title:'空振り'}]});
  assert.equal(data.damage.length,1);
  assert.equal(data.damage[0].hp_loss,null);
  assert.equal(data.damage[0].spent.sa,null);
  assert.deepEqual(data.wakeups,[]);
});

test('views isolate each direction and each role before filtering and export',()=>{
  const mixed={...log,wakeups:[...log.wakeups,{...log.wakeups[0],role:'守り',links:[]}]};
  assert.deepEqual(viewRows(mixed,'damage').map(r=>r.id),['one']);
  assert.deepEqual(viewRows(mixed,'taken').map(r=>r.id),['two']);
  assert.equal(viewRows(mixed,'wakeups')[0].role,'攻め');
  assert.equal(viewRows(mixed,'defense')[0].role,'守り');
  assert.equal(viewRows(mixed,'defense').length,1);
  assert.equal(combatCsvRows({},'taken',viewRows(mixed,'taken'))[1][9],'被');
  assert.equal(viewRows(log,'taken')[0].condition,'');
  assert.deepEqual(viewRows(log,'drive'),[]);
  assert.deepEqual(viewRows(log,'burnouts'),[]);
});

test('drive costs differ from HUD deltas and unknown stock is not zero',()=>{
  const data={drive:[
    {action:'パリィ',move:'波動',cost:0.5,before:4.2,after:4.2},
    {action:'ドライブラッシュ',move:'前進',cost:0.5,before:4.2,after:3.6},
    {action:'キャンセルドライブラッシュ',move:'中足',cost:3,before:0.9,after:0},
    {action:'OD技',move:'扇',cost:2,before:null,after:null},
  ]};
  const rows=viewRows(data,'drive');
  const groups=driveGroups(rows);
  assert.equal(groups.length,5);
  assert.deepEqual(groups.map(g=>g.low),[0,1,0,0,0]);
  assert.deepEqual(groups.map(g=>g.budget.sum),[0.5,3,2,0.5,0]);
  assert.deepEqual(filterLog(rows,{afterBand:'0本'},'中足'),[rows[2]]);
  assert.deepEqual(filterLog(rows,{afterBand:'不明'}),[rows[3]]);
  assert.deepEqual(combatCsvRows({},'drive',rows)[2].slice(-4,-1),[0.5,4.2,3.6]);
});

test('burnout uses linked health loss, ignores overkill and does not infer stuns',()=>{
  const bo={...log,damage:[hit,{...other,damage:5000}],burnouts:[
    {cause:'中足ガード',links:['two'],stun:true,stun_s:6},
    {cause:'ラッシュ',links:[],stun:false},{cause:'不明',links:[],stun:null}]};
  assert.equal(viewRows(bo,'taken')[0].condition,'バーンアウト中');
  assert.equal(viewRows(bo,'damage')[0].condition,'');
  const rows=viewRows(bo,'burnouts');
  assert.deepEqual(rows.map(r=>r.stunStatus),['あり','なし','不明']);
  assert.deepEqual(combatCsvRows({},'burnouts',rows).slice(1).map(v=>v.at(-3)),[420,0,0]);
  assert.equal(filterLog(rows,{stunStatus:'あり'},'中足').length,1);
});
