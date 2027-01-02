// Sidecars are read-only. Pending inputs are review targets, never confirmed attacks.
export const moveFields = {
  round:'ラウンド', fighter:'攻撃側', band:'始動距離', move:'技名', result:'結果',
  phase:'局面', relation:'前の技との関係', focus:'抽出'
};
export const focusOptions = ['ダメージIDなし','地上戦の打撃','密着・近の地上択','技名の候補・保留','発動保留'];
const bands = ['密着','近','中','遠','不明'];
const nameStatus = name => /保留|不明/.test(name) ? '保留' : name.includes('候補') ? '候補' : '';
const distance = (point,value) => point ? point.band+(value==null?'':' '+value.toFixed(1)) : '—';
const gapText = r => '始動 '+distance(r.g0,r.v0)+' → 接触・持続 '+distance(r.g1,r.v1);
const sec = n => n.toFixed(2)+'秒';
export const moveStart = r => Math.max(0,r.start_s-.5);

export function moveRows(doc,records) {
  const rows=[];
  const fighter = actor => actor==='不明' ? actor : actor+' '+(actor===doc.player?doc.character:doc.opponent);
  for(const block of records.rounds) {
    const byId=new Map();
    for(const m of block.moves) {
      const prev = byId.get(m.prev_id);
      const row={...m,round:block.round,scope:block.scope,band:m.g0.band, fighter:fighter(m.actor),
        note:m.evidence,relation:m.link||'単独・未記録',nameStatus:nameStatus(m.move),
        previous:prev,following:[]};
      if(prev) prev.following.push(row);
      byId.set(m.id,row);
      rows.push(row);
    }
    for(const p of block.pending) rows.push({
      pending:true,round:block.round,scope:block.scope,start_s:p.s,end_s:Math.min(p.s+.6,block.end_s),
      actor:p.actor,fighter:fighter(p.actor),move:'発動保留',note:p.reason,zone:'不明'
    });
  }
  return rows.sort((a,b)=>a.start_s-b.start_s);
}

export function inFocus(row,value) {
  if(value==='発動保留') return !!row.pending;
  if(row.pending) return false;
  switch(value) {
    case 'ダメージIDなし': return !row.damage_ids?.length;
    case '地上戦の打撃': return row.phase==='地上戦' && row.kind==='地上打撃';
    case '密着・近の地上択': return ['密着','近'].includes(row.band) && ['地上打撃','投げ'].includes(row.kind)
      && row.phase!=='コンボ' && !row.motion.includes('空中');
    case '技名の候補・保留': return !!row.nameStatus;
    default: return true;
  }
}

export function moveGroups(items) {
  const groups=new Map();
  for(const m of items) {
    if(m.pending) continue;
    const {fighter,band,move,result}=m;
    const key=JSON.stringify([fighter,band,move]);
    if(!groups.has(key)) groups.set(key,{fighter,band,move,n:0,results:new Map()});
    const bucket=groups.get(key);
    bucket.n++;
    bucket.results.set(result,(bucket.results.get(result)||0)+1);
  }
  return [...groups.values()].sort((a,b)=>a.fighter.localeCompare(b.fighter)||
    bands.indexOf(a.band)-bands.indexOf(b.band)||b.n-a.n||a.move.localeCompare(b.move,'ja'));
}

export function moveHeading(r) {
  return r.fighter+'　'+r.move+(r.pending?'':'　'+r.result+(r.mixed?'（混在）':''));
}
export function moveInfo(r) {
  const meta='R'+r.round+' ・ '+sec(r.start_s);
  if(r.pending) return [meta+' ・ 集計外',r.note];
  return [meta+' ・ '+r.phase,gapText(r)+(r.link?'　'+r.link:'')];
}
export function moveDetail(r,{el,button,root,badges,navigate}) {
  if(r.pending) {
    badges.append(el('span','発動件数に含めていません'));
    return;
  }
  badges.append(el('span',gapText(r)),el('span',r.kind));
  if(r.nameStatus) badges.append(el('span','技名'+r.nameStatus));
  if(r.link) badges.append(el('span',r.link+(r.link==='打ち返し'?'　待ち '+(r.delay_f==null?'不明':r.delay_f+'F'):'')));
  root.append(el('p','攻撃側 '+r.motion[0]+' ／ 相手 '+r.motion[1]));
  const links=el('div','','mv-links');
  function link(m,caption) {
    links.append(button(caption+'　'+sec(m.start_s)+' '+moveHeading(m),()=>navigate(m),'rv-link'));
  }
  if(r.previous) link(r.previous,'← 直前');
  for(const n of r.following) link(n,n.link+' →');
  root.append(links);
  if(r.read) root.append(el('p',r.read+'　'+r.why));
  if(r.damage_ids?.length) root.append(el('small','ダメージID　'+r.damage_ids.join('、')));
}

export function moveDashboard(items,records,{el,button,narrow,plot,totals,coverage,picks,focus,doc}) {
  const rounds=records.rounds;
  const pending=rounds.reduce((n,b)=>n+b.pending.length,0);
  const confirmed=items.filter(r=>!r.pending);
  totals.replaceChildren();plot.replaceChildren();coverage.replaceChildren();
  const scope=rounds.map(b=>'R'+b.round+' '+b.scope+' '+sec(b.start_s)+'〜'+sec(b.end_s));
  const missing=Array.from({length:doc.combat?.rounds||0},(_,i)=>i+1)
    .filter(n=>!rounds.some(b=>b.round===n));
  if(scope.length) coverage.append(el('span',scope.join('　')+(missing.length?'　表示対象外 '+missing.map(n=>'R'+n).join('・'):'')+'　間合いは床の小目盛りによる概算です。'));
  for(const msg of records.errors) coverage.append(el('p',msg,'cb-alert'));
  if(!rounds.length) {
    plot.append(el('p',records.errors.length?'読み込める技振り記録がありません。':'この試合の技振りは未記録です。'));
    return;
  }
  const notes=el('details');
  notes.append(el('summary','計測基準・確認状況'));
  const unchecked=new Set(rounds.flatMap(b=>b.unchecked||[]));
  if(unchecked.size) coverage.append(el('p','件数の確認が途中です。集計は記録済みの発動だけを示します。','cb-alert'));
  for(const b of rounds) {
    notes.append(el('p','R'+b.round+'　'+b.basis));
    for(const msg of b.issues) notes.append(el('p','R'+b.round+'　'+msg,'cb-alert'));
  }
  coverage.append(notes);
  const pendingMode=picks.focus==='発動保留';
  if(!pendingMode) {
    const stats=el('div','','cb-scores mv-stats');
    const resultCount=v=>confirmed.filter(m=>m.result===v).length;
    for(const [label,n,filter] of [
      [unchecked.size?'記録済みの発動':'発動',confirmed.length],['空振り',resultCount('空振り'),{result:'空振り'}],
      ['ガード',resultCount('ガード'),{result:'ガード'}],['発生前潰れ',resultCount('発生前潰れ'),{result:'発生前潰れ'}],
      ['打ち返し',confirmed.filter(m=>m.link==='打ち返し').length,{relation:'打ち返し'}],
      ['始動距離を計測',confirmed.filter(m=>m.v0!=null).length]
    ]) {
      const tile=filter?button('',()=>narrow(filter)):el('div');
      if(filter) tile.setAttribute('aria-pressed',String(Object.entries(filter).every(([k,v])=>picks[k]===v)));
      tile.append(el('small',label),el('strong',unchecked.size && !n?'—':String(n)));
      stats.append(tile);
    }
    totals.append(stats);
    const table=el('table','','mv-table'),thead=el('thead'),head=el('tr');
    for(const key of ['攻撃側','始動','技','発動','結果で絞り込み']) head.append(el('th',key));
    thead.append(head);table.append(thead);
    const body=el('tbody');
    for(const {fighter,band,move,n,results} of moveGroups(confirmed)) {
      const tr=el('tr'), cell=el('td');
      for(const text of [fighter,band,move,String(n)]) tr.append(el('td',text));
      for(const [result,count] of results) {
        const b=button(result+' '+count,()=>narrow({fighter,band,move,result}));
        b.setAttribute('aria-label',[fighter,band,move,result,count+'件'].join(' '));
        cell.append(b);
      }
      tr.append(cell);body.append(tr);
    }
    table.append(body);
    const wrap=el('div','','mv-scroll');wrap.append(table);
    plot.append(confirmed.length?wrap:el('p','条件に合う発動がありません。'));
    const counts=['P1','P2'].map(s=>{
      const n=confirmed.filter(r=>r.actor===s).length;
      return s+' '+(s===doc.player?doc.character:doc.opponent)+' '+(unchecked.has(s)&&!n?'未確認':n+'件');
    });
    totals.append(el('p',counts.join('　')+'　技名の候補・保留 '+confirmed.filter(r=>r.nameStatus).length+'件'));
  } else {
    plot.append(el('p','入力だけでは技の発動を確認できない場面です。発動の集計には含めていません。'));
  }
  if(pending) totals.append(button(pendingMode?'発動一覧に戻る':'発動保留 '+pending+'件を確認（全R）',()=>focus(pendingMode?'':'発動保留'),'mv-pending'));
  const issues=rounds.flatMap(b=>b.issues.filter(i=>!i.startsWith('発動の有無が未解決')));
  if(issues.length) totals.append(el('p','ほかに要確認 '+issues.length+'件。計測基準・確認状況を参照してください。','cb-alert'));
}

export function moveCsv(doc,rows) {
  const header=['動画','動画SHA256','R','範囲','ID','始動秒','終了秒','側','キャラ','技','結果','局面','種類','始動距離帯','始動目盛',
    '接触・持続距離帯','接触・持続目盛','関係','前の技ID','前の技','待ちF','攻撃側の動き','相手の動き','位置（対象視点）',
    '推定','推定理由','ダメージID','観察メモ','結果混在','技名の留保','始動測定秒','始動P1x','始動P2x','始動目盛幅',
    '接触・持続測定秒','接触・持続P1x','接触・持続P2x','接触・持続目盛幅'];
  function point(p) {return [p?.s,p?.x?.[0],p?.x?.[1],p?.tick];}
  return [header,...rows.filter(r=>!r.pending).map(r=>[doc.video_name,doc.video_sha256,r.round,r.scope,r.id,r.start_s,r.end_s,
    r.actor,r.actor===doc.player?doc.character:doc.opponent,r.move,r.result,r.phase,r.kind,r.band,r.v0,r.g1?.band,r.v1,
    r.link,r.prev_id,r.previous?.move,r.delay_f,...r.motion,r.zone,r.read,r.why,r.damage_ids?.join(' '),r.note,
    r.mixed?'あり':'',r.nameStatus,...point(r.g0),...point(r.g1)])];
}
