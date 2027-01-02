import {maiMove, setplayRows, setplayFields, dashboard, explain, bands, verdicts} from './app_setplay.js';
import {moveRows, moveFields, moveDashboard, moveDetail, moveInfo, moveHeading, moveCsv, inFocus, focusOptions} from './app_moves.js';

// The combat log is independent of the editorial clips. A combo may span several clips.
const $ = id => document.getElementById(id);
const fmt = value => value == null ? '—' : value.toLocaleString('ja-JP');
const names = {NH:'ノーマル', CH:'カウンター', PC:'パニカン', 与:'与ダメージ', 被:'被ダメージ',
  攻め:'起き攻め', 守り:'被起き攻め'};
const label = (key, v) => key === 'round' ? 'R' + v :
  ['hit','side','role'].includes(key) ? names[v] || v : v;
const attackOptions = ['打撃','投げ','シミー','様子見','飛び道具'];
const defenseOptions = ['ガード','バクステ','ジャンプ','投げ抜け','無敵技','暴れ','パリィ','歩き'];
const timingOptions = ['最速','遅らせ','不明','対象外'];
const starterOptions = ['飛び','インパクト','対空','けん制','差し返し','確定反撃','打撃','投げ','飛び道具','切り返し'];
const resources = {drive:'D', sa:'SA', flame:'焔'};
const dmgFields = {round:'ラウンド',phase:'局面',kind:'種類',starter:'始動',hit:'初段判定',
  punished:'反撃対象',first:'始動技',drive:'D消費',sa:'SA消費',flame:'焔消費'};
const wakeFields = {round:'ラウンド',attack:'攻めの選択',defense:'守りの選択',
  attack_timing:'攻めの早さ',defense_timing:'守りの早さ',knockdown:'ダウン技'};
const unique = values => [...new Set(values)];
const sum = values => values.reduce((a, b) => a + b, 0);
const meter = d => Object.entries(resources).map(([key,title]) => title + ' ' + fmt(d.spent[key])).join('　');
const timing = t => t === '対象外' ? '' : t === '不明' ? '（早さ不明）' : '（' + t + '）';

export function combatLog(doc) {
  if (doc.combat) return doc.combat;
  return {
    coverage:'旧JSONからの抜粋です。ダメージ記載のある解説のみ表示します。消費ゲージ・実減少・起き攻めの組み合わせは未記録です。',
    damage:doc.events.filter(e => e.damage != null).map((e, i) => ({
      zone:e.zone,id:'legacy'+i, round:e.round,start_s:e.start_s,end_s:e.end_s,side:e.damage_side,
      damage:e.damage,hp_loss:null,kind:'不明',phase:'不明',starter:'不明',hit:'不明',
      moves:e.moves || [e.title],note:e.observation,spent:{drive:null,sa:null,flame:null}
    })),
    wakeups:[]
  };
}
export function inZone(row, zone) {
  return !zone || (zone==='画面端' ? ['自分が端','相手が端'].includes(row.zone) : (row.zone || '不明')===zone);
}
export function field(row, key) {
  if (key==='zone' || key==='outcome') return row[key] || '不明';
  if (key === 'first') return row.moves[0];
  if (Object.hasOwn(resources, key)) return String(row.spent[key] ?? '不明');
  if (key === 'punished') return row.punished || '該当なし';
  return String(row[key]);
}
export function filterLog(rows, picks, search = '') {
  const terms = search.normalize('NFKC').toLowerCase().trim().split(/\s+/);
  return rows.filter(row => {
    if (!Object.entries(picks).every(([key,value]) => {
      if (!value) return true;
      if (key==='focus') return inFocus(row,value);
      if (key==='zone') return inZone(row,value);
      if (key==='trial') return matchesTrial(row,value);
      return field(row,key) === value;
    })) return false;
    const text = [row.zone,row.trial,row.outcome,row.impact_effect,row.note,row.phase,row.starter,row.kind,row.hit,names[row.hit],row.punished,...(row.moves || []),
      row.action,row.move,row.cause,row.finish,row.condition,row.stunStatus,row.attack,row.defense,row.knockdown,row.result,row.attack_timing,row.defense_timing,
      row.frames,row.finisher,row.scenario,row.entry,row.choice,row.route,row.execution,row.assessment,row.reason,row.alternative,row.recovery,
      ...(row.related || []).flatMap(d => d.moves),
      ...(row.fighter ? [row.fighter,row.band,row.relation,row.previous?.move,row.read,row.why,row.id,...(row.motion||[])] : [])
    ].join(' ').normalize('NFKC').toLowerCase();
    return terms.every(t => text.includes(t) || (row.setplay &&
      row.finisher.toLowerCase().includes(maiMove(t))));
  });
}
export function total(rows, metric, get = r => r[metric]) {
  const values = rows.map(get).filter(v => v != null);
  return {sum:values.length || !rows.length ? sum(values) : null, known:values.length,
    missing:rows.length - values.length, mean:values.length ? Math.round(sum(values)/values.length) : null};
}
export function groups(rows, key, metric) {
  const grouped = new Map();
  for (const d of rows) {
    const value = field(d,key);
    if (!grouped.has(value)) grouped.set(value, []);
    grouped.get(value).push(d);
  }
  return Array.from(grouped, ([value,items]) => {
    const sides = ['与','被'].map(side => total(items.filter(d => d.side === side),metric));
    return {value, count:items.length, sides, ...total(items,metric)};
  }).sort((a,b) => (b.sum ?? -1) - (a.sum ?? -1));
}
export function wakeRows(log) {
  const damage = new Map(log.damage.map(d => [d.id,d]));
  return log.wakeups.map(w => ({...w, related:w.links.map(id => damage.get(id))}));
}
export function wakeMatrix(rows) {
  const attacks = unique([...attackOptions,...rows.map(w=>w.attack)]);
  const defenses = unique([...defenseOptions,...rows.map(w=>w.defense)]);
  return {attacks,defenses,cells:attacks.map(a=>defenses.map(d=>rows.filter(w=>w.attack===a && w.defense===d).length))};
}
function losses(rows, metric) {
  return ['与','被'].map(side=>total(rows.filter(d=>d.side===side),metric));
}
const amount = t => fmt(t.sum) + (t.missing ? '※' : '');

const driveTypes = ['ドライブラッシュ','キャンセルドライブラッシュ','OD技','パリィ','インパクト'];
const driveFields = {round:'ラウンド',action:'用途',move:'技・状況',beforeBand:'使用前',afterBand:'使用後'};
const burnFields = {round:'ラウンド',cause:'原因',stunStatus:'スタン',finish:'終了理由'};
const tabs = {events:'cbEvents',moves:'cbMoves',damage:'cbDamage',taken:'cbTaken',wakeups:'cbWake',setplays:'cbSetplay',defense:'cbDefense',drive:'cbDrive',burnouts:'cbBurn',rates:'cbRates'};
const titles = {moves:'技振り',damage:'与ダメージ',taken:'被ダメージ',wakeups:'起き攻め',setplays:'セットプレイ選択',defense:'被起き攻め',drive:'ドライブゲージ',burnouts:'バーンアウト',rates:'成功率・被弾率'};
const isDamage = v => v==='damage' || v==='taken';
const isWake = v => v==='wakeups' || v==='defense';
const band = n => n==null?'不明':n===0?'0本':n<1?'0本超〜1本未満':n<3?'1〜3本未満':'3本以上';
const stock = n => n==null ? '—' : fmt(n)+'本';
const balance = r => stock(r.before)+' → '+stock(r.after);
const taken = r => total(r.related,'hp_loss');
const status = v => v===true?'あり':v===false?'なし':'不明';

export function rateRows(log) {
  const mark=(r,trial)=>({...r,trial,outcome:r.outcome || '不明'});
  return [
    ...(log.antiairs || []).map(r=>mark(r,'対空')),
    ...(log.contacts || []).map(r=>({
      ...mark(r,r.impact?'相手のインパクト':'接触'),
      contact:['被弾','ガード','パリィ','不明'].includes(r.outcome)
    })),
    ...(log.drive || []).filter(r=>['インパクト','パリィ'].includes(r.action)).map(r=>mark(r,r.action))
  ].sort((a,b)=>a.start_s-b.start_s);
}

// Incoming impacts have their own denominator. Only actual contacts enter the overall hit rate.
function matchesTrial(row,trial) {
  if (trial==='接触') return row.trial==='接触' || (row.trial==='相手のインパクト' && row.contact);
  if (trial==='相手のインパクト') return row.trial===trial || (row.trial==='接触' && row.impact===true);
  return row.trial===trial;
}
export function rateStats(rows) {
  const spec=[
    ['対空成功率','対空',['成功'],'対空を出して一方的に落とした割合。相打ちと失敗も分母に含む。',{include:r=>r.outcome!=='見送り'}],
    ['インパクト成功率','インパクト',['ヒット','壁やられ','スタン'],'自分が出したうち、ヒット・壁やられ・スタンになった割合。'],
    ['被弾率','接触',['被弾'],'被弾 ÷（被弾＋ガード＋パリィ）。投げ・相打ちを含み、削りはガード。コンボ・多段技は各1件。'],
    ['ジャスパ成功率','パリィ',['ジャスパ'],'ジャストパリィ ÷ パリィ入力。通常パリィと空振りも分母に含む。'],
    ['インパクト被弾率','相手のインパクト',['被弾'],'直撃 ÷ 相手のインパクト使用数。ガード後のスタンや追撃は直撃に含めません。'],
    ['壁やられ・スタン込みの被弾率','相手のインパクト',['被弾','壁やられ','スタン'],
      '相手のインパクトで直撃、壁やられ、スタンになった割合。1回の発動につき最大1件。',{detail:true,effect:true}],
    ['対空を出した割合','対空',['成功','相打ち','失敗'],'見送りを含む対空機会のうち技を出した割合。',{detail:true}],
    ['対空機会あたりの成功率','対空',['成功'],'見送りを含む対空機会のうち一方的に落とした割合。',{detail:true}]
  ];
  return spec.map(([title,trial,success,help,{include=()=>true,detail=false,effect=false}={}])=>{
    const population=rows.filter(r=>matchesTrial(r,trial) && r.outcome!=='除外' && include(r));
    const known=population.filter(r=>r.outcome!=='不明');
    const count=known.filter(r=>success.includes(effect && r.impact_effect ? r.impact_effect : r.outcome)).length;
    return {title,trial,help,detail,known,count,unknown:population.length-known.length};
  });
}

export function viewRows(log, view) {
  if (view==='rates') return rateRows(log);
  if (view==='setplays') return setplayRows(log);
  if (isDamage(view)) {
    const ids = new Set((log.burnouts || []).flatMap(b=>b.links));
    return log.damage.filter(d=>d.side===(view==='damage'?'与':'被')).map(d=>({...d,
      condition: view==='damage'||!log.burnouts ? '' : ids.has(d.id)?'バーンアウト中':'通常時'}));
  }
  if (isWake(view)) return wakeRows(log).filter(w=>w.role===(view==='wakeups'?'攻め':'守り'));
  if (view==='drive') return (log.drive || []).map(r=>({...r,beforeBand:band(r.before),afterBand:band(r.after)}));
  const damage = new Map(log.damage.map(d=>[d.id,d]));
  return (log.burnouts || []).map(b=>({...b,related:b.links.map(id=>damage.get(id)),stunStatus:status(b.stun)}));
}

export function driveGroups(items) {
  return unique([...driveTypes,...items.map(r=>r.action)]).map(action=>{
    const rows=items.filter(r=>r.action===action);
    return {action,count:rows.length,budget:total(rows,'cost'),low:rows.filter(r=>r.after!=null && r.after<1).length};
  });
}

export function combatCsvRows(doc, view, rows) {
  if (view==='moves') return moveCsv(doc,rows);
  const common = ['動画','区分','選手','対象','相手','R','開始秒','終了秒'];
  let fields, values;
  if (view==='rates') {
    fields=['分類','技・状況','結果','相手のインパクト','ガード後','メモ'];
    values=r=>[r.trial,r.move,r.outcome,r.impact?'あり':'',r.impact_effect,r.note];
  } else if (isDamage(view)) {
    fields=['ID','方向','実減少','表示値','種類','局面','始動','判定','反撃対象','技順','D規定','SA消費','焔消費','始動前D','被弾時','メモ'];
    values=r=>[r.id,r.side,r.hp_loss,r.damage,r.kind,r.phase,r.starter,r.hit,r.punished,
      r.moves.join(' → '),r.spent.drive,r.spent.sa,r.spent.flame,r.setup_drive,r.condition,r.note];
  } else if (view==='setplays') {
    fields=['状況','締めルート','ダウン元ID','コンボ開始秒','技順','有利F','根拠','受け身','準備','調整後F','攻め','具体択','早さ',
      '守り','守りの早さ','重ね','結果','選択評価','理由','次の候補','関連ID','与実減少','被実減少','メモ'];
    values=r=>[r.scenario,r.finisher,r.source_id,r.source?.start_s,r.route,r.advantage_f,r.frame_basis,r.recovery,r.entry,r.remaining_f,
      r.attack,r.choice,r.attack_timing,r.defense,r.defense_timing,r.execution,r.result,r.assessment,r.reason,r.alternative,r.links.join(' '),
      ...losses(r.related,'hp_loss').map(t=>t.missing?null:t.sum),r.note];
  } else if (isWake(view)) {
    fields=['対象の側','ダウン技','攻め有利F','攻め','攻めの早さ','守り','守りの早さ','結果','関連ID','与実減少','被実減少','メモ'];
    values=r=>[r.role,r.knockdown,r.advantage_f,r.attack,r.attack_timing,r.defense,r.defense_timing,r.result,r.links.join(' '),
        ...losses(r.related,'hp_loss').map(t=>t.missing ? null : t.sum),r.note];
  } else if (view==='drive') {
    fields=['用途','技・状況','結果','規定消費D','使用前D概算','使用後D概算','メモ'];
    values=r=>[r.action,r.move,r.outcome,r.cost,r.before,r.after,r.note];
  } else {
    fields=['原因','直前D概算','終了理由','スタン','スタン秒','被ダメージ実減少','被ダメージID','メモ'];
    values=r=>[r.cause,r.before,r.finish,r.stunStatus,r.stun_s,taken(r).missing?null:taken(r).sum,r.links.join(' '),r.note];
  }
  const withZone=(items,zone)=>[...items.slice(0,2),zone,...items.slice(2)];
  return [[...common,...withZone(fields,'画面位置')], ...rows.map(r=>[doc.video_name,doc.role,doc.player,doc.character,doc.opponent,
    r.round,r.start_s,r.end_s,...withZone(values(r),r.zone || '不明')])];
}

export function createCombat({element:el, update, jump, clock:stamp}) {
  const panel = $('cbPanel'), plot = $('cbPlot'), controls = $('cbControls'), totals = $('cbTotals');
  let log, doc, rows, view = 'events', metric = 'hp_loss', groupBy = 'starter', picks = {};
  let records;
  const moveSet = () => rows.filter(r=>!!r.pending===(picks.focus==='発動保留'));
  function focus(value, preferred) {
    if(preferred || (picks.focus==='発動保留') !== (value==='発動保留')) {
      picks={};
      $('rvSearch').value='';
    }
    picks.focus=value;
    options();
    update(false,preferred);
  }
  const button = (title, action, cls = '') => {
    const b = el('button', title, cls);
    b.type = 'button';
    b.onclick = action;
    return b;
  };
  function selector(title, labels, current, handler, empty = true) {
    const wrapper = el('label',title);
    const select = el('select');
    select.setAttribute('aria-label', title);
    if (empty) select.append(new Option('すべて',''));
    for (const [key, name] of labels) select.append(new Option(name, key));
    select.value = current || '';
    select.onchange = () => handler(select.value);
    wrapper.append(select);
    controls.append(wrapper);
  }
  function options() {
    controls.replaceChildren();
    const fields = {zone:'画面位置',...(view==='moves'?moveFields:view==='setplays'?setplayFields:isDamage(view) ? dmgFields : isWake(view) ? wakeFields :
      view==='rates' ? {round:'ラウンド',trial:'分類',outcome:'結果'} : view==='drive'?driveFields:burnFields)};
    if (view==='taken' && log.burnouts) fields.condition='被弾時';
    const base = {zone:['中央','画面端','自分が端','相手が端','不明'],hit:['NH','CH','PC'],starter:starterOptions,action:driveTypes,attack:attackOptions,
      defense:defenseOptions,attack_timing:timingOptions,defense_timing:timingOptions};
    if (view==='setplays') Object.assign(base,{band:bands,assessment:verdicts});
    if (view==='rates' && rows.some(r=>r.contact)) base.trial=['接触'];
    if (isDamage(view)) {
      selector('集計値',[['hp_loss','実減少'],['damage','表示ダメージ']],metric,value=>{
        metric=value; update();
      },false);
      selector('グラフの分類',Object.entries(fields),groupBy,value=>{groupBy=value; update();},false);
    }
    const source=view==='moves'?moveSet():rows;
    for (const [key, title] of Object.entries(fields)) {
      if(view==='moves' && key==='focus') {
        const choices=focusOptions.filter(v=>v!=='発動保留'||rows.some(r=>r.pending));
        selector(title,[['','全発動'],...choices.map(v=>[v,v])],picks.focus,v=>focus(v),false);
        continue;
      }
      if(view==='moves' && picks.focus==='発動保留' && !['round','fighter'].includes(key)) continue;
      const values = unique([...(base[key] || []),...source.map(row=>field(row,key))]);
      selector(title,values.map(v=>[v,label(key,v)]),picks[key],value=>{picks[key]=value; update();});
    }
    controls.append(button('絞り込み解除',()=>{picks={};$('rvSearch').value='';options();update();},'cb-clear'));
  }
  function switchView(next) {
    view = Object.hasOwn(tabs,next) ? next : 'events';
    picks = {};
    if(groupBy==='condition' && (view!=='taken'||!log.burnouts)) groupBy='starter';
    $('cbViews').hidden = false;
    $('spGuide').hidden = view!=='setplays';
    for (const [key, id] of Object.entries(tabs)) $(id).setAttribute('aria-pressed',String(view===key));
    const ordinary = view === 'events';
    panel.hidden = ordinary;
    $('rvSceneFilters').hidden = $('rvCompareLabel').hidden = !ordinary;
    $('rvHeading').textContent = ordinary ? '場面一覧' : titles[view]+'明細';
    $('rvHint').textContent = view==='moves' ? '原本の始動0.5秒前に移動します。始動と接触・持続の距離は床の小目盛りで表示します。' :
      ordinary ? '注目場面の抜粋です。件数は試合全体の成功率を表しません。' :
      '行を選ぶと元動画と内訳が開きます。上のグラフは絞り込んだ行の集計です。';
    $('rvCsv').textContent = ordinary ? '場面CSV保存' : '明細CSV保存';
    $('rvSearch').value = '';
    rows=ordinary ? doc.events : view==='moves' ? moveRows(doc,records) : viewRows(log,view);
    if(!ordinary) options();
  }
  for (const [key, id] of Object.entries(tabs)) $(id).onclick = () => {
    if (!doc || key === view) return;
    switchView(key); update(true);
  };
  function narrow(fields) {
    const matched = Object.entries(fields).every(([k,v])=>picks[k]===v);
    for (const [k,v] of Object.entries(fields)) picks[k] = matched ? '' : v;
    options();update();
  }
  function scores(entries) {
    const line=el('div','','cb-scores');
    for(const [key,value,cls=''] of entries) {
      const entry=el('div','',cls);
      entry.append(el('small',key),el('strong',String(value)));
      line.append(entry);
    }
    totals.replaceChildren(line);
  }
  function showDamage(items) {
    const stats=total(items,metric);
    const isGiven=view==='damage';
    scores([[titles[view],amount(stats),isGiven?'cb-plus':'cb-minus'],['件数',items.length],['平均',fmt(stats.mean)]]);
    const table=el('table','','cb-spent'), head=el('tr'), line=el('tr');
    for (const key of ['攻撃側','D規定','SA','焔','前段D']) head.append(el('th',key));
    for (const value of [isGiven?doc.character:doc.opponent,
      ...Object.keys(resources).map(k=>amount(total(items,k,d=>d.spent[k]))),
      fmt(sum(items.map(d=>d.setup_drive||0)))]) line.append(el('td',value));
    table.append(head,line);
    totals.append(table,el('p','ヒットした技・コンボの消費。前段Dはガード連係など始動前の記録分です。'));
    if(stats.missing) totals.append(el('p','※ 未確認 '+stats.missing+' 件を合計・平均から除外。','cb-alert'));
    if(items.some(d=>Object.values(d.spent).includes(null))) totals.append(el('p','※ 未確認の技を消費合計から除外。','cb-alert'));
    const buckets=groups(items,groupBy,metric);
    const max=Math.max(1,...buckets.map(g=>g.sum||0));
    const headLine=el('div','','cb-legend');
    headLine.append(el('strong',(groupBy==='zone'?'画面位置':dmgFields[groupBy]||'被弾時')+'別　'+(metric==='hp_loss'?'実減少':'表示ダメージ')),
      el('small','棒で絞り込み'));
    const bars=el('div','','cb-bars');
    for (const g of buckets) {
      const entry=button('',()=>narrow({[groupBy]:g.value}),'cb-group');
      const name=label(groupBy,g.value);
      entry.title=name+'　'+g.count+'件　'+titles[view]+' '+amount(g);
      entry.append(el('span',name),el('small',g.count+'件'),bar(g.sum,max,isGiven?'cb-given':'cb-taken'),
        el('strong',amount(g),isGiven?'cb-plus':'cb-minus'));
      bars.append(entry);
    }
    plot.replaceChildren(headLine,bars);
  }
  function bar(number,max,cls) {
    const track=el('span','','cb-bar'),fill=el('span','',cls);
    fill.style.width=((number||0)*100/max)+'%';
    track.append(fill);
    return track;
  }
  function showWake(items) {
    const [given,received]=losses(items.flatMap(w=>w.related),'hp_loss');
    const own=view==='wakeups'?'攻め':'守り';
    scores([[titles[view],items.length+'回'],['与ダメージ',amount(given),'cb-plus'],['被ダメージ',amount(received),'cb-minus']]);
    totals.append(el('p',doc.character+'が'+(own==='攻め'?'攻める':'守る')+'場面のみ。最初の選択を1件とし、その後の攻防で生じたダメージも含みます。'));
    for(const [key,title] of [['attack_timing','攻め'],['defense_timing','守り']]) {
      const line=el('div','','cb-tempo');
      line.append(el('strong',(own===title?doc.character:doc.opponent)+'の'+title));
      for(const t of timingOptions) {
        const count=items.filter(r=>r[key]===t).length;
        const b=button(t+' '+count,()=>narrow({[key]:t}));
        b.disabled=!count;line.append(b);
      }
      totals.append(line);
    }
    if(given.missing||received.missing) totals.append(el('p','※ 実減少が未確認の記録を除外。','cb-alert'));
    const matrix=wakeMatrix(items), table=el('table','','cb-matrix');
    const header=el('tr');
    const defending=view==='defense';
    const left=defending?matrix.defenses:matrix.attacks, right=defending?matrix.attacks:matrix.defenses;
    const cellCount=(i,j)=>defending?matrix.cells[j][i]:matrix.cells[i][j];
    header.append(el('th',defending?'守り ＼ 攻め':'攻め ＼ 守り'));
    for(const value of right) header.append(el('th',value));
    header.append(el('th','計'));
    table.append(header);
    const peak=Math.max(1,...matrix.cells.flat());
    left.forEach((a,i)=>{
      const tr=el('tr');
      tr.append(el('th',a));
      right.forEach((b,j)=>{
        const count=cellCount(i,j), td=el('td',count?'':'·');
        if(count) {
          const choice=defending?{defense:a,attack:b}:{attack:a,defense:b};
          const cell=button(String(count),()=>narrow(choice));
          cell.title=a+' × '+b+'　'+count+'件';
          cell.setAttribute('aria-label',cell.title);
          cell.style.backgroundColor='rgba(42,105,220,'+(.08+.29*count/peak)+')';
          td.append(cell);
        }
        tr.append(td);
      });
      tr.append(el('th',String(sum(right.map((_,j)=>cellCount(i,j))))));
      table.append(tr);
    });
    const counts=el('tr');
    counts.append(el('th','合計'));
    right.forEach((_,j)=>counts.append(el('th',String(sum(left.map((_,i)=>cellCount(i,j)))))));
    counts.append(el('th',String(items.length)));
    table.append(counts);
    plot.replaceChildren(el('strong','行は'+doc.character+'の'+own+'、列は'+doc.opponent+'の'+(defending?'攻め':'守り')+'　'),
      el('small','数字で絞り込み。点は記録なし。'),table);
  }
  function showDrive(items) {
    const uses=driveGroups(items);
    const budget=total(items,'cost');
    const low=sum(uses.map(u=>u.low));
    scores([['使用回数',items.length+'回'],['規定消費',amount(budget)+'本'],['使用後1本未満',low+'回','cb-minus']]);
    totals.append(el('p','構えからすぐ走る場合はラッシュにまとめ、パリィ成立後に走る場合は追加分のみをラッシュに計上します。'),
      el('p','残量はHUDの概算。パリィの回復や長押し、残量不足で使い切った場合など、前後差と規定消費は異なります。'));
    if(budget.missing || items.some(r=>r.after==null)) totals.append(el('p','※ 不明な消費・残量は各集計から除外。','cb-alert'));
    const max=Math.max(1,...uses.map(u=>u.budget.sum||0));
    const legend=el('div','','cb-legend');
    legend.append(el('strong',doc.character+'の用途別　規定消費'),el('small','棒で絞り込み　／　右端は使用後1本未満の回数'));
    const bars=el('div','','cb-drive-bars');
    for (const u of uses) {
      const row=button('',()=>narrow({action:u.action}),'cb-use');
      row.disabled=!u.count;
      row.append(el('span',u.action),el('span',u.count+'回'),bar(u.budget.sum,max,'cb-blue'),
        el('strong',amount(u.budget)+'本'),el('span',u.low+'回',u.low?'cb-minus':''));
      bars.append(row);
    }
    plot.replaceChildren(legend,bars);
  }
  function showBurn(items) {
    const hits=items.flatMap(b=>b.related), loss=total(hits,'hp_loss');
    const known=items.filter(r=>r.stun!=null),stuns=known.filter(r=>r.stun).length;
    scores([['バーンアウト',items.length+'回'],['被ダメージ',amount(loss),'cb-minus'],['スタン',stuns+'回']]);
    totals.append(el('p','端のインパクトでスタンした場合は、そこからの追撃まで1件にまとめ、KO時は残り体力までを計上します。'));
    if(known.length<items.length) totals.append(el('p','スタン有無が不明な区間 '+(items.length-known.length)+'件。','cb-alert'));
    if(loss.missing) totals.append(el('p','※ 実減少が不明な被弾は合計から除外。','cb-alert'));
    const chips=total(hits.filter(d=>d.kind==='削り'),'hp_loss');
    totals.append(el('p','削りのみの記録　'+amount(chips)+'　／　被弾・削りの明細　'+hits.length+'件'));
    const list=el('div','','cb-episodes');
    for (const r of items) {
      const row=button('',()=>jump(r),'cb-episode');
      row.append(el('strong','R'+r.round+'　'+stamp(r.start_s)+' – '+stamp(r.end_s)),
        el('span',r.cause),el('span','スタン'+r.stunStatus),el('strong','被 '+amount(taken(r)),'cb-minus'));
      list.append(row);
    }
    plot.replaceChildren(el('strong',doc.character+'のバーンアウト区間　'),el('small','行を選択して原因・被弾を確認'),list);
  }
  function showRates(items) {
    const stats=rateStats(items);
    const entries=el('div','','cb-rate-list');
    for(const s of stats) {
      const n=s.known.length;
      const b=button('',()=>narrow({trial:s.trial}),'cb-rate');
      b.append(el('span',s.title),el('strong',n?(100*s.count/n).toFixed(1)+'%':'—'),
        el('small',s.count+' / '+n+(s.unknown?'　不明 '+s.unknown:'')));
      b.disabled=!rows.some(r=>matchesTrial(r,s.trial));
      entries.append(b);
    }
    totals.replaceChildren(entries);
    plot.replaceChildren(...stats.map(s=>el('p',s.title+'　'+s.help)));
  }
  function render(query) {
    if(view==='moves') {
      const items=filterLog(moveSet(),picks,query);
      moveDashboard(items,records,{el,button,narrow,plot,totals,coverage:$('cbCoverage'),picks,focus,doc});
      return items;
    }
    const items=filterLog(rows,picks,query);
    const unrecorded=view==='setplays' ? !log.setplay_coverage||log.setplay_coverage==='未記録' :
      (view==='drive'||view==='burnouts') && !log[view];
    if(unrecorded) totals.replaceChildren();
    else if(view==='setplays') dashboard(items,{el,button,narrow,plot,totals,scores,picks});
    else if(view==='rates') showRates(items);
    else if(isDamage(view)) showDamage(items);
    else if(isWake(view)) showWake(items);
    else if(view==='drive') showDrive(items);
    else showBurn(items);
    if(!items.length) plot.replaceChildren(el('p',unrecorded ? 'このJSONでは'+titles[view]+'は未記録です。' :
      rows.length ? '該当なし。絞り込みを解除してください。' : 'この試合の'+titles[view]+'の記録は0件です。'));
    $('cbCoverage').textContent=view==='setplays'?
      '記録範囲　'+(log.setplay_coverage||'未記録')+'。攻め側のみ。位置は相手の起き上がり時点。端柔道は相手が端での前投げ後。選択評価と重ねの成否、結果を分けて確認します。':
      view==='rates'? [log.rate_note,'結果不明・除外は分母外。— は母数なし。選択中の条件で再集計します。'].filter(Boolean).join('　') : isDamage(view)?log.coverage+'　実減少はKO時に残り体力を上限とします。NH＝通常、CH＝カウンター、PC＝パニカン。' :
      isWake(view)?'最速はリバーサル表示などの根拠がある場合のみ。早さを特定できない場合は「不明」です。' :
      log.drive_note||'対象は '+doc.player+' '+doc.character+'。';
    return items;
  }
  function heading(e) {
    if(view==='moves') return moveHeading(e);
    if(view==='setplays') return e.choice+'　／　'+e.assessment;
    if(view==='rates') return e.outcome+(e.impact_effect?' → '+e.impact_effect:'')+'　'+e.move;
    if(view==='drive') return e.action+'　'+e.move+(e.outcome?' ・ '+e.outcome:'');
    if(view==='burnouts') return '被 '+amount(taken(e))+'　'+e.cause;
    if(isDamage(view)) return e.side+' '+fmt(e[metric])+'　'+e.moves[0];
    return (view==='defense'?e.defense+' × '+e.attack:e.attack+' × '+e.defense)+'　'+e.result;
  }
  function info(e) {
    if(view==='moves') return moveInfo(e);
    if(view==='setplays') return ['R'+e.round+'　'+e.finisher+'　'+e.frames+(e.scenario==='端柔道'?' ・ 端柔道':''),
      e.entry+' ・ '+e.attack+timing(e.attack_timing)+' × '+e.defense+'　'+e.result];
    if(view==='rates') return ['R'+e.round+'　'+e.trial,e.note];
    if(view==='drive') return ['R'+e.round+'　規定 '+stock(e.cost),'残量　'+balance(e)];
    if(view==='burnouts') return ['R'+e.round+'　直前 '+stock(e.before)+'　'+e.finish,
      'スタン'+e.stunStatus+(e.stun_s!=null?'　'+stamp(e.stun_s):'')+'　被弾・削り '+e.related.length+'件'];
    if(isDamage(view)) return ['R'+e.round+'　'+e.phase+' ・ '+e.starter+' ・ '+e.hit+(e.condition?' ・ '+e.condition:''),
      meter(e)+(e.punished?'　対象 '+e.punished:'')];
    const [g,t]=losses(e.related,'hp_loss');
    return ['R'+e.round+'　'+label('role',e.role)+' ・ '+e.knockdown, '攻 '+e.attack_timing+' ／ 守 '+e.defense_timing+'　与 '+amount(g)+'　被 '+amount(t)];
  }
  function detail(e,root) {
    const top=el('div',info(e)[0],'rv-kicker');
    const badges=el('div','','rv-metrics');
    root.append(top,el('h2',heading(e)),badges);
    badges.append(el('span',e.zone||'位置不明'));
    if(view==='moves') {
      moveDetail(e,{el,button,badges,root,navigate:m=>focus('',m)});
    } else if(view==='setplays') {
      explain(e,{root,badges,el,button,jump,stamp});
    } else if(view==='rates') {
      badges.append(el('span',e.trial),el('span',e.outcome));
      if(e.impact_effect) badges.append(el('span',e.impact_effect));
    } else if(view==='drive') {
      for(const [title,n] of [['使用前',e.before],['使用後',e.after]]) {
        const line=el('div','','cb-meter');
        line.append(el('span',title),bar(n,6,n==null?'':n<1?'cb-taken':n<3?'cb-amber':'cb-given'),el('strong',stock(n)));
        root.append(line);
      }
      if(e.after===0) badges.append(el('span','使い切り'));
      else if(e.after!=null && e.after<1) badges.append(el('span','残り1本未満'));
    } else if(view==='burnouts') {
      badges.append(el('span','スタン'+e.stunStatus));
      if(e.stun_s!=null) badges.append(button('スタン '+stamp(e.stun_s)+' へ',()=>jump(e,e.stun_s)));
      const prior=log.drive?.filter(d=>d.round===e.round && d.start_s<=e.start_s).at(-1);
      if(prior) root.append(button('直前の使用　'+stamp(prior.start_s)+'　'+prior.action+'　'+balance(prior),
        ()=>jump(e,prior.start_s),'rv-link'));
      for(const d of e.related) {
        const at=Math.max(e.start_s,d.start_s);
        root.append(button(stamp(at)+'　'+d.moves[0]+'　被 '+fmt(d.hp_loss),()=>jump(e,at),'cb-hit'));
      }
    } else if(isDamage(view)) {
      for (const s of [e.kind,label('hit',e.hit),'実減少 '+fmt(e.hp_loss),'表示 '+fmt(e.damage),meter(e)])
        badges.append(el('span',s));
      if(e.setup_drive) badges.append(el('span','前段D '+e.setup_drive));
      if(e.post_poison) badges.append(el('span','実減少のうち表示終了後の毒 '+fmt(e.post_poison.hp_loss)));
      if(e.punished) root.append(el('p','反撃対象　'+e.punished,'rv-coach'));
      root.append(el('p',e.moves.join(' → '),'rv-combo'));
    } else {
      if(e.advantage_f!=null) badges.append(el('span','攻め側 '+(e.advantage_f>0?'+':'')+e.advantage_f+'F'));
      badges.append(el('span','攻め　'+e.attack+timing(e.attack_timing)),el('span','守り　'+e.defense+timing(e.defense_timing)));
      for(const d of e.related) root.append(el('p',d.side+' '+fmt(d.hp_loss)+'　'+d.moves.join(' → ')+'　'+meter(d),'rv-combo'));
    }
    root.append(el('p',e.note,'rv-coach'));
  }
  return {
    get view(){return view;},get rows(){return rows;},
    get totalCount(){return view==='moves'?moveSet().length:rows.length;},
    get unrecorded(){return view==='moves'&&!records.rounds.length;},
    get pendingOnly(){return view==='moves'&&picks.focus==='発動保留';},
    load(next,requested,sidecars={rounds:[],errors:[]}) {
      records=sidecars;
      doc=next; log=combatLog(next); metric=doc.combat?'hp_loss':'damage';
      switchView(requested || view);
    },
    showPending(e) {focus('発動保留',e);},
    render,heading,info,detail
  };
}
