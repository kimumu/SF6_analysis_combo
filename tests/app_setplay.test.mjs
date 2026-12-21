import test from 'node:test';
import assert from 'node:assert/strict';
import {classify,guide,playStats,setplayRows} from '../sf6_analysis/app_setplay.js';
import {combatCsvRows,filterLog,viewRows} from '../sf6_analysis/app_combat.js';
import {pool,comparisonRows} from '../sf6_analysis/app_compare.js';

function game(id='a',coverage='全件') {
  const row={round:1,zone:'相手が端',start_s:2,end_s:4};
  const wake={...row,role:'攻め',attack:'打撃',defense:'ガード',links:['after'],knockdown:'弱忍蜂',
    advantage_f:27,setplay:{source_id:'before',entry:'前ステップ',choice:'引き強K',frame_basis:'表示確認',
      remaining_f:9,recovery:'その場',execution:'重ね成立',assessment:'適切',reason:'後退を防ぐ',alternative:'投げ'}};
  const hit={...row,side:'与',kind:'コンボ',spent:{drive:0,sa:0,flame:0}};
  return {video_sha256:id,events:[],combat:{rounds:2,setplay_coverage:coverage,wakeups:[wake],
    damage:[{...hit,id:'before',start_s:1,zone:'中央',moves:['弱P','弱必殺忍蜂'],hp_loss:1500},
      {...hit,id:'after',moves:['引き強K'],hp_loss:800}]}};
}

test('routes distinguish the same knockdown advantage, including SA1 and flame variants',()=>{
  const route=(advantage_f,moves,zone='相手が端')=>{
    const row={advantage_f,knockdown:moves.at(-1),zone};
    return {...row,...classify(row,{moves})};
  };
  for(const f of [26,27]) {
    assert.equal(route(f,['弱必殺忍蜂']).band,'+26・27F');
    assert.match(guide(route(f,['SA1'])),/小足/);
    assert.match(guide(route(f,['SA1'],'中央')),/タメ/);
  }
  for(const f of [30,31]) {
    for(const moves of [['大龍炎舞','大昇竜'],['強龍炎舞','強飛翔龍炎陣'],
      ['大龍炎舞＞大飛翔龍円陣'],['強龍炎舞','強昇龍']]) {
      const a=route(f,moves);
      assert.equal(a.finisher,'強龍炎舞 → 強飛翔龍炎陣');
      for (const name of ['大昇竜','強昇龍','飛翔龍円陣','昇竜']) {
        assert.equal(filterLog([{...a,setplay:{}}],{},name).length,1);
      }
      assert.equal(a.band,'+30・31F');
      assert.match(guide(a),/屈中P/);
      assert.match(guide(route(f,moves,'中央')),/ラッシュ/);
    }
    assert.equal(route(f,['強龍炎舞','弱忍蜂']).finisher,'強龍炎舞 → 弱忍蜂');
    assert.equal(route(f,['OD龍炎舞','ＳＡ１']).band,'+30・31F');
  }
  assert.equal(route(30,['強龍炎舞','昇竜']).finisher,'強龍炎舞 → 飛翔龍炎陣');
  assert.equal(route(undefined,['弱忍蜂']).band,'有利F不明');
  assert.equal(route(34,['強龍炎舞','強昇龍']).band,'その他の有利F');
});

test('a forward throw loop requires the opponent in the corner',()=>{
  const row={knockdown:'前投げ',zone:'相手が端'};
  assert.equal(classify(row).scenario,'端柔道');
  assert.equal(classify({...row,zone:'中央'}).scenario,'中央の投げ後');
  for (const zone of ['不明','自分が端']) assert.notEqual(classify({...row,zone}).scenario,'端柔道');
  assert.notEqual(classify({...row,knockdown:'後ろ投げ'}).scenario,'端柔道');
});

test('one opportunity per recorded attack, separate origin, result and wake position in CSV',()=>{
  const d=game(), c=d.combat;
  c.wakeups.push({role:'守り',links:[]},{role:'攻め',links:[]});
  const rows=viewRows(c,'setplays');
  assert.equal(rows.length,1);
  assert.equal(filterLog(rows,{zone:'相手が端',band:'+26・27F',finisher:'弱忍蜂'}).length,1);
  assert.equal(filterLog(rows,{zone:'中央'}).length,0);
  const [keys,values]=combatCsvRows(d,'setplays',rows);
  assert.equal(keys.length,values.length);
  for(const [k,v] of Object.entries({'画面位置':'相手が端','締めルート':'弱忍蜂','調整後F':9,'与実減少':800,
    'ダウン元ID':'before','関連ID':'after','具体択':'引き強K'})) assert.equal(values[keys.indexOf(k)],v,k);
  c.wakeups[0].setplay.source_id=null;
  assert.equal(setplayRows(c)[0].route,'弱忍蜂');
  c.wakeups=[];
  assert.deepEqual(setplayRows(c),[]);
});

test('conditional group counts include recorded empty rounds, excluding partial and unrecorded matches',()=>{
  const a=game(), b=game('b','既存記録'), c=game('c'), pro=game('pro');
  c.combat.wakeups=[];
  Object.assign(b.combat.wakeups[0].setplay,{assessment:'判断保留',execution:'不明'});
  pro.combat.damage[0].moves=['SA1'];
  const mine=pool([a,a,b,c,game('x','一部'),game('y','未記録')]);
  assert.equal(mine.setplays.rounds,6);
  assert.equal(mine.setplays.rows.length,2);
  assert.equal(playStats(mine.setplays.rows).rated.length,1);
  assert.equal(pool([a],'中央').setplays.rows.length,0);
  const lines=comparisonRows([mine,pool([pro])],'setplays','attack',{band:'+26・27F',finisher:'弱忍蜂'});
  const cells=title=>lines.find(l=>l.title===title).cells;
  assert.deepEqual(cells('セットプレイの機会').map(c=>c.value),[2/6,0]);
  assert.deepEqual(cells('選択の適切率').map(c=>c.value),[100,null]);
  assert.equal(cells('選択の適切率')[0].missing,1);
  assert.equal(cells('重ね成立率')[0].denominator,1);
  assert.equal(cells('起き攻め後の与ダメージ')[0].value,800);
  assert.equal(cells('端柔道の再投げ選択率')[0].value,null);
});
