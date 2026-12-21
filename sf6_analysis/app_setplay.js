// The recorded advantage takes precedence over move-name conventions.
export const bands=['+26・27F','+30・31F','投げ後','その他の有利F','有利F不明'];
export const positions=['中央','相手が端','自分が端','不明'];
export const verdicts=['適切','要改善','判断保留'];
export const setplayFields={band:'状況',finisher:'締めルート',frames:'有利F',entry:'準備',attack:'攻めの選択',
  attack_timing:'攻めの早さ',defense:'守りの選択',assessment:'選択評価',execution:'重ね',recovery:'受け身',round:'ラウンド'};

export function maiMove(move) {
  return move.normalize('NFKC').replace(/\s/g,'').replaceAll('必殺忍蜂','忍蜂')
    .replace(/大龍炎舞?|強龍炎(?!舞)/g,'強龍炎舞')
    .replace(/(?:昇[竜龍]拳?|飛翔[竜龍][炎円]陣)/g,'飛翔龍炎陣')
    .replace(/大飛翔龍炎陣/g,'強飛翔龍炎陣').replace(/小飛翔龍炎陣/g,'弱飛翔龍炎陣');
}

export function classify(row, source) {
  const f=row.advantage_f;
  const kd=maiMove(row.knockdown);
  const moves=(source?.moves?.length?source.moves:[kd]).flatMap(m=>maiMove(m).split(/(?:→|>)+/)).filter(Boolean);
  const last=moves.at(-1)||kd;
  const prior=moves.at(-2)||'';
  const thrown=source?.kind==='投げ' || /投げ/.test(kd);
  const band=thrown?'投げ後':f==null?'有利F不明':[26,27].includes(f)?bands[0]:
    [30,31].includes(f)?bands[1]:bands[3];
  const corner=row.zone==='相手が端';
  const loop=thrown && corner && /前投げ/.test(kd+' '+last) && !/後ろ投げ|裏投げ/.test(kd+' '+last);
  const finisher=thrown?kd:/龍炎舞/.test(prior) && /忍蜂|飛翔龍炎陣|SA1/.test(last)?prior+' → '+last:last;
  const frames=f==null?'不明':(f>0?'+':'')+f+'F';
  return {band,finisher,frames,scenario:loop?'端柔道':thrown?
    ({中央:'中央の投げ後',相手が端:'端の投げ後',自分が端:'自分が端の投げ後'}[row.zone]||'位置不明の投げ後'):band};
}

export function setplayRows(log) {
  const byId=new Map(log.damage.map(d=>[d.id,d]));
  return log.wakeups.filter(w=>w.role==='攻め' && w.setplay).map(w=>{
    const source=byId.get(w.setplay.source_id);
    return {...w,...w.setplay,...classify(w,source),source,zone:w.zone||'不明',
      related:w.links.map(id=>byId.get(id)),route:source?.moves.join(' → ')||w.knockdown,
      remaining:w.setplay.remaining_f==null?'不明':(w.setplay.remaining_f>0?'+':'')+w.setplay.remaining_f+'F'};
  });
}

export function guide(r) {
  const edge=r.zone==='相手が端', mid=r.zone==='中央';
  if (!edge && !mid) return r.zone==='自分が端'?
    '舞が端を背負っている。位置入れ替えと相手の受け身を先に確認する。':'位置を確認してから端と中央の択を選ぶ。';
  if (r.scenario==='端柔道')
    return '前投げから前ステで＋3F。遅らせ投げ・打撃・バクステシミーを使い分ける。後ろ歩きで投げを避けられるとは限らない。歩き屈中Pも候補。';
  if (r.band==='投げ後') return mid?
    '中央は距離と受け身を確認。前投げ後、その場受け身には通常の中花蝶扇、後方受け身にはタメ扇も候補。':
    '前投げ後の柔道と区別。入れ替え後の距離と向きを確認する。';
  if (r.band===bands[0]) {
    if (/SA1/i.test(r.finisher)) return edge?
      'SA1後は小足からOD花蝶扇を候補に。ヒットなら追撃、ガードなら投げ、投げ抜けにはバクステを検討。D残量も確認。':
      '中央SA1後は距離を見てタメ花蝶扇。パリィ後の接近と、相手の飛びに備える。';
    return edge?'前ステ後は＋8～9F。引き強K重ね、シミー、タメOD花蝶扇を候補に。無敵技を読むならガードも残す。':
      '中央はラッシュで追うか、引き強Kで距離を補う。小技を刻んだ後の下段は連続して重なると決めつけない。';
  }
  if (r.band===bands[1]) return edge?
    '端は屈中P空振りで＋4～5F。打撃・投げ・シミーを選ぶ。タメ花蝶扇はキャラや焔による条件を要確認。':
    '中央はラッシュで距離を詰める。Dを使えない場合は引き強Kも候補。前ステ後の下段は届くか確認する。';
  if (r.advantage_f===22) return '＋22Fは前ステで＋4F。後ろ歩きシミーに必要な距離に注意。';
  if (r.advantage_f===34) return '＋34Fは立ち中K空振りで＋5F。投げ抜けを読むならシミーも候補。';
  if (r.advantage_f===19 && /SA3/.test(r.finisher)) return 'SA3後はラッシュ引き強Kを検討。前ステは＋1F。';
  return '締め、受け身、残り有利Fを照合。別の有利Fのレシピをそのまま適用しない。';
}

export function playStats(rows) {
  const rated=rows.filter(r=>r.assessment!=='判断保留');
  const good=rated.filter(r=>r.assessment==='適切');
  const meaties=rows.filter(r=>!['不明','対象外'].includes(r.execution));
  return {rated,good,meaties,landed:meaties.filter(r=>r.execution==='重ね成立')};
}

export function dashboard(rows, {el,button,narrow,plot,totals,scores,picks}) {
  const {rated,good}=playStats(rows);
  const pct=(n,count)=>count?Math.round(n*100/count)+'%':'—';
  scores([['選択機会',rows.length],['適切 / 評価可能',rated.length?good.length+' / '+rated.length:'—','cb-plus'],
    ['判断保留',rows.length-rated.length]]);
  const table=el('table','','sp-zones'),head=el('tr');
  const zones=positions.filter(z=>['中央','相手が端'].includes(z)||rows.some(r=>r.zone===z));
  head.append(el('th','状況'),...zones.map(z=>el('th',z)));
  table.append(head);
  for (const band of bands) {
    if (!bands.slice(0,3).includes(band) && !rows.some(r=>r.band===band)) continue;
    const tr=el('tr');
    tr.append(el('th',band));
    for (const zone of zones) {
      const count=rows.filter(r=>r.band===band&&r.zone===zone).length;
      const td=el('td');
      if (count) {
        const cell=button(String(count),()=>narrow({band,zone}));
        cell.setAttribute('aria-label',band+'・'+zone+' '+count+'件で絞り込み');
        cell.setAttribute('aria-pressed',String(picks.zone===zone&&picks.band===band));
        td.append(cell);
      } else td.textContent='—';
      tr.append(td);
    }
    table.append(tr);
  }
  totals.append(table);
  plot.replaceChildren(el('strong','選んだ起き攻め','sp-title'));
  for(const attack of [...new Set(rows.map(r=>r.attack))]) {
    const part=rows.filter(r=>r.attack===attack);
    const bar=button('',()=>narrow({attack}),'sp-choice');
    const track=el('span','','sp-track'), fill=el('span');
    fill.style.width=pct(part.length,rows.length);
    track.append(fill);
    bar.append(el('span',attack),track,el('strong',part.length+'件　'+pct(part.length,rows.length)));
    plot.append(bar);
  }
  const loops=rows.filter(r=>r.scenario==='端柔道' && r.attack!=='不明');
  if(loops.length) {
    const again=loops.filter(r=>r.attack==='投げ').length;
    plot.append(el('p','端柔道　前投げ後の再投げを選択 '+again+' / '+loops.length+'件（'+pct(again,loops.length)+'）'));
  }
  if(rows.length) plot.append(el('p','選択の適切率 '+pct(good.length,rated.length)+'　要改善 '+(rated.length-good.length)+'件。判断保留は評価の分母から除外。'));
}

export function explain(e, {root,badges,el,button,jump,stamp}) {
  badges.append(el('span',e.frames+'・'+e.frame_basis),el('span',e.assessment,'sp-rating'),
    el('span','受け身 '+e.recovery),el('span','重ね '+e.execution));
  if(e.source) root.append(button('コンボ開始 '+stamp(e.source.start_s)+'　'+e.route,()=>jump(e,e.source.start_s),'rv-link'));
  const after=e.remaining_f==null?'':'（調整後 '+e.remaining+'）';
  root.append(el('p',e.entry+after+' → '+e.choice+'　／　相手 '+e.defense+'（'+e.defense_timing+'）','rv-combo'),
    el('p','結果　'+e.result),el('p','評価理由　'+e.reason,'rv-coach'),
    el('p','次の候補　'+e.alternative,'sp-alt'),el('p','舞Wikiの目安　'+guide(e),'sp-guide'));
  for(const d of e.related) root.append(el('p',d.side+' '+(d.hp_loss??'—')+'　'+d.moves.join(' → '),'rv-combo'));
}
