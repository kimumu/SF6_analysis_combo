import {viewRows, rateStats, inZone, field} from './app_combat.js';

import {bands, verdicts, playStats} from './app_setplay.js';

const sections={overview:'概要',rates:'成功率・被弾率',damage:'与ダメージ',taken:'被ダメージ',
  wakeups:'起き攻め',setplays:'セットプレイ選択',defense:'被起き攻め',drive:'ドライブゲージ',burnouts:'バーンアウト',events:'場面解説'};
const dmg={starter:'始動',phase:'局面',kind:'種類',hit:'初段判定',first:'始動技',punished:'反撃対象',
  drive:'D消費',sa:'SA消費',flame:'焔消費',route:'技順'};
const wake={attack:'攻めの選択',defense:'守りの選択',attack_timing:'攻めの早さ',defense_timing:'守りの早さ',
  duel:'攻め × 守り',attackSpeed:'攻め × 早さ',defenseSpeed:'守り × 早さ',knockdown:'ダウン技',result:'結果'};
const dimensions={
  setplays:{attack:'攻めの選択',scenario:'ダウン状況',finisher:'締めルート',frames:'有利F',entry:'準備',choice:'具体択',
    attackSpeed:'攻め × 早さ',duel:'攻め × 守り',assessment:'選択評価',execution:'重ね',recovery:'受け身',result:'結果'},
  damage:dmg,taken:{...dmg,condition:'被弾時'},wakeups:wake,defense:{defense:wake.defense,...wake},
  drive:{action:'用途',move:'技・状況',beforeBand:'使用前',afterBand:'使用後'},
  burnouts:{cause:'原因',stunStatus:'スタン',finish:'終了理由'},
  events:{category:'分析項目',rating:'評価',review:'分析項目 × 評価'},
  rates:{trialResult:'分類 × 結果',move:'技・状況'}
};
const defaults={
  assessment:verdicts,
  action:['ドライブラッシュ','キャンセルドライブラッシュ','OD技','パリィ','インパクト'],
  attack:['打撃','投げ','シミー','様子見','飛び道具'],defense:['ガード','バクステ','ジャンプ','投げ抜け','無敵技','暴れ','パリィ','歩き'],
  starter:['飛び','インパクト','対空','けん制','差し返し','確定反撃','打撃','投げ','飛び道具','切り返し'],
  hit:['NH','CH','PC'],zone:['中央','自分が端','相手が端','不明'],
  category:['立ち回り','対空','コンボ','起き攻め','被起き攻め','セットプレイ選択','守り','ゲージ','手癖','リーサル']
};
const roles=['自分','プロ'];
const sources={damage:'damage',taken:'damage',wakeups:'wakeups',setplays:'wakeups',defense:'wakeups',drive:'drive',
  burnouts:'burnouts',events:'events',対空:'antiairs',接触:'contacts',パリィ:'drive',インパクト:'drive'};
const sum=items=>items.reduce((n,v)=>n+v,0);
const unique=items=>[...new Set(items)];
const num=(value,digits=2)=>value.toLocaleString('ja-JP',{maximumFractionDigits:digits});
const getLog=(doc,key)=>key==='events'?doc.events:doc.combat?.[key];

export function roundCount(doc) {
  if(doc.combat?.rounds) return doc.combat.rounds;
  return Math.max(1,...unique(Object.values(sources)).flatMap(key=>(getLog(doc,key)||[]).map(r=>r.round)));
}

// Keep match identity and the index in the unfiltered single-match view, including simultaneous trades.
export function pool(matches,zone='') {
  const docs=[...new Map(matches.map(d=>[d.video_sha256,d])).values()];
  const group={matches:docs.length,rounds:sum(docs.map(roundCount)),
    estimated:docs.filter(d=>!d.combat?.rounds).length,unplaced:0};
  for(const key of unique(Object.values(sources))) {
    for(const d of docs) group.unplaced+=(getLog(d,key)||[]).filter(r=>!r.zone || r.zone==='不明').length;
  }
  for(const [name,source] of Object.entries(sources)) {
    const view=Object.hasOwn(sections,name)?name:'rates';
    const rows=[];
    let rounds=0;
    for(const doc of docs) {
      const log=getLog(doc,source);
      if(!log) continue;
      if(view==='setplays' && !['全件','既存記録'].includes(doc.combat?.setplay_coverage)) continue;
      // Old logs without positions cannot supply a zero for a named zone.
      if(zone && zone!=='不明' && log.length && !log.some(r=>r.zone && r.zone!=='不明')) continue;
      rounds+=roundCount(doc);
      const items=view==='events'?doc.events:viewRows(doc.combat,view);
      items.forEach((row,index)=>{
        // The contacts log also records opponent impacts that missed. Keep each original row exactly once.
        const sourceName=row.trial==='相手のインパクト'?'接触':row.trial;
        if((view==='rates' && sourceName!==name) || !inZone(row,zone)) return;
        rows.push({...row,ref:{id:doc.video_sha256,title:doc.title,view,index}});
      });
    }
    group[name]={rows,rounds};
  }
  group.rates={rows:['対空','接触','パリィ','インパクト'].flatMap(key=>group[key].rows)};
  group.stats=rateStats(group.rates.rows);
  return group;
}

function fraction(rows,numerator,denominator,unit='',missing=0) {
  const value=denominator && numerator!=null ? numerator/denominator*(unit==='%'?100:1) : null;
  return {rows,numerator,denominator,unit,value,missing};
}
function amount(rows,get,denominator,unit) {
  const values=rows.map(get).filter(n=>n!=null);
  return fraction(rows,rows.length && !values.length?null:sum(values),denominator??values.length,unit,rows.length-values.length);
}
function bucket(r,key) {
  switch(key) {
    case 'duel': return r.attack+' × '+r.defense;
    case 'attackSpeed': return r.attack+'・'+r.attack_timing;
    case 'defenseSpeed': return r.defense+'・'+r.defense_timing;
    case 'review': return r.category+'・'+r.rating;
    case 'trialResult': return r.trial+'・'+r.outcome+(r.impact_effect?' → '+r.impact_effect:'');
    case 'route': return r.moves.join(' → ');
    default: return field(r,key) || '不明';
  }
}
const loss=r=>r.hp_loss;
function related(r,side) {
  const values=r.related.filter(d=>d.side===side).map(loss);
  return values.includes(null)?null:sum(values);
}
const each=()=>1;
const combo=r=>r.kind==='コンボ';
const all=()=>true;
export function comparisonRows(groups,view='overview',dimension=Object.keys(dimensions[view]||{})[0],filters={}) {
  if(view==='setplays') groups=groups.map(g=>({...g,setplays:{...g.setplays,
    rows:g.setplays.rows.filter(r=>(!filters.band||r.band===filters.band)&&(!filters.finisher||r.finisher===filters.finisher))}}));
  const lines=[];
  const add=(section,title,make,help='')=>{
    const cells=groups.map(make);
    const delta=cells.every(c=>c.value!=null)?cells[0].value-cells[1].value:null;
    lines.push({section,title,cells,delta,help});
  };
  function per(key,title,get=each,filter=all) {
    add('1ラウンド平均',title,g=>amount(g[key].rows.filter(filter),get,g[key].rounds,'/R'));
  }
  function mean(key,title,get,filter=all) {
    add('1件平均',title,g=>amount(g[key].rows.filter(filter),get,null,'/件'));
  }
  if(view==='overview' || view==='rates') {
    groups[0].stats.forEach(({title,help,detail},i)=>{
      if(view==='overview' && detail) return;
      add('成功率・被弾率',title,g=>{
        const s=g.stats[i];
        return fraction(s.known,s.count,s.known.length,'%',s.unknown);
      },help);
    });
    if(view==='rates') {
      per('対空','対空機会',each,r=>!['不明','除外'].includes(r.outcome));
      per('対空','見送り',each,r=>r.outcome==='見送り');
      per('接触','被弾',each,r=>r.outcome==='被弾');
      per('接触','相手のインパクト使用',each,r=>r.impact);
      per('接触','相手のインパクトが接触',each,r=>r.impact && r.contact && r.outcome!=='不明');
      per('接触','インパクト直撃',each,r=>r.impact && r.outcome==='被弾');
      per('インパクト','インパクト使用');
      per('パリィ','パリィ入力');
    }
  }
  for(const key of ['damage','taken']) if(view==='overview'||view===key) {
    const title=sections[key];
    per(key,title+'（実減少）',loss);
    per(key,title+'・コンボ数',each,combo);
    if(view===key) {
      per(key,'表示ダメージ',r=>r.damage);
      per(key,'全件数（削り含む）');
      per(key,'コンボの実減少',loss,combo);
      for(const [k,label] of [['drive','D規定'],['sa','SA'],['flame','焔']]) {
        per(key,'攻撃側の'+label+'消費',r=>r.spent[k]);
        mean(key,'コンボの'+label+'消費',r=>r.spent[k],combo);
      }
      per(key,'始動前のD消費（記録分）',r=>r.setup_drive||0);
      mean(key,'全件の実減少',loss);
    }
    mean(key,title+'・コンボの実減少',loss,combo);
  }
  for(const key of ['wakeups','defense']) if(view==='overview'||view===key) {
    per(key,sections[key]+'回数');
    if(view===key) for(const side of ['与','被']) {
      per(key,side+'ダメージ',r=>related(r,side));
      mean(key,side+'ダメージ',r=>related(r,side));
    }
  }
  if(view==='setplays') {
    per(view,'セットプレイの機会');
    add('選択と実行','選択の適切率',g=>{
      const rows=g.setplays.rows;
      const {good,rated}=playStats(rows);
      return fraction(rated,good.length,rated.length,'%',rows.length-rated.length);
    },'適切 ÷（適切＋要改善）。判断保留は除外');
    add('選択と実行','重ね成立率',g=>{
      const {landed,meaties}=playStats(g.setplays.rows);
      return fraction(meaties,landed.length,meaties.length,'%');
    },'重ねの判定ができた打撃・飛び道具のみ');
    add('選択と実行','端柔道の再投げ選択率',g=>{
      const rows=g.setplays.rows.filter(r=>r.scenario==='端柔道' && r.attack!=='不明');
      return fraction(rows,rows.filter(r=>r.attack==='投げ').length,rows.length,'%');
    },'端の前投げ後にもう一度投げを選んだ割合');
    for(const side of ['与','被']) mean(view,'起き攻め後の'+side+'ダメージ',r=>related(r,side));
  }
  if(view==='overview'||view==='drive') {
    per('drive','D規定消費（本）',r=>r.cost);
    if(view==='drive') {
      per('drive','使用回数');
      mean('drive','使用前の残量（本）',r=>r.before);
      mean('drive','使用後の残量（本）',r=>r.after);
      per('drive','使用後1本未満',each,r=>r.after!=null&&r.after<1);
    }
  }
  if(view==='overview'||view==='burnouts') {
    per('burnouts','バーンアウト回数');
    per('burnouts','バーンアウト中の被ダメージ',r=>related(r,'被'));
    per('burnouts','スタン回数',r=>r.stun==null?null:Number(r.stun));
    if(view==='burnouts') {
      mean(view,'継続秒数',r=>r.end_s-r.start_s);
      mean(view,'被ダメージ',r=>related(r,'被'));
      mean(view,'直前のD残量（本）',r=>r.before);
      add('割合','スタン発生率',g=>{
        const rows=g[view].rows.filter(r=>r.stun!=null);
        return fraction(rows,rows.filter(r=>r.stun).length,rows.length,'%',g[view].rows.length-rows.length);
      });
    }
  }
  if(view==='events') per(view,'解説の件数（抜粋）');
  if(dimension) {
    const maps=groups.map(g=>{
      const map=new Map();
      for(const r of g[view].rows) {
        const key=bucket(r,dimension);
        if(!map.has(key)) map.set(key,[]);
        map.get(key).push(r);
      }
      return map;
    });
    const keys=unique([...(defaults[dimension]||[]),...maps.flatMap(m=>[...m.keys()])]);
    for(const key of keys) {
      const title=dimension==='hit'?({NH:'NH ノーマル',CH:'CH カウンター',PC:'PC パニカン'}[key]||key):key;
      const byGroup=(g,i)=>maps[i].get(key)||[];
      add(view==='rates'?'記録の内訳':'選択・発生割合',title,(g,i)=>{
        const rows=byGroup(g,i);
        const base=view==='rates' && dimension==='trialResult' ? g[view].rows.filter(r=>key.startsWith(r.trial+'・')):g[view].rows;
        return fraction(rows,rows.length,base.length,'%');
      });
      if(view==='rates') continue;
      const metric=(name,get)=>add(name,title,(g,i)=>amount(byGroup(g,i),get,g[view].rounds,'/R'));
      metric('回数 / R',each);
      if(view==='damage'||view==='taken') metric('実減少 / R',loss);
      if(view==='drive') metric('規定消費（本） / R',r=>r.cost);
      if(view==='wakeups'||view==='defense'||view==='burnouts') {
        if(view!=='burnouts') metric('与ダメージ / R',r=>related(r,'与'));
        metric('被ダメージ / R',r=>related(r,'被'));
      }
    }
  }
  const order=unique(lines.map(l=>l.section));
  return lines.sort((a,b)=>order.indexOf(a.section)-order.indexOf(b.section));
}

const hints={
  overview:'成功率は分子と分母を併記。数値を選ぶと、判定に使った場面を確認できます。',
  rates:'インパクト被弾率は直撃を集計し、壁やられ・スタン込みの割合を別に表示します。内訳には不明・除外も含めます。',
  damage:'攻撃側は各列の選手。コンボは1件として集計し、KO時の実減少は残り体力が上限です。',
  taken:'攻撃側は対戦相手です。被弾時の分類ではバーンアウト中の記録を比較できます。',
  setplays:'選択後の結果と重ねの精度を分けて比較します。「全件」「既存記録」の試合が対象で、一部記録と未記録は除外します。',
  wakeups:'ダウンを取った後の初手を1件とします。与・被ダメージにはその後の攻防も含みます。',
  defense:'起き上がる側が各列の選手です。「守り × 早さ」で最速・遅らせの内訳を比較できます。',
  drive:'パリィ回復や残量不足の影響があるため、規定消費と実際の残量差は異なります。残量は概算です。',
  burnouts:'画面位置はバーンアウト開始時点。スタンや追撃も開始時の区間に紐づけています。被弾地点は「被ダメージ」で確認できます。',
  events:'解説は注目場面の抜粋です。ここでの割合は解説件数に占める構成比です。'
};

function display(c) {
  if(c.value==null) return '—';
  return (c.unit==='%'?c.value.toFixed(1)+'%':num(c.value))+(c.missing?'※':'');
}
function baseText(c) {
  if(!c.denominator && c.unit!=='%') return '対象なし';
  const unit=c.unit==='/R'?' R':c.unit==='/件'?' 件':'';
  return (c.numerator==null?'—':num(c.numerator))+' / '+c.denominator+unit+(c.missing?'　不明 '+c.missing:'');
}

export function createComparison({element:el,clock,api,jump,exportCsv}) {
  const $=id=>document.getElementById(id);
  const assignments=new Map(), nav=new Map(), rolesForDoc=d=>assignments.get(d.video_sha256)??d.role;
  let docs=[], groups=[], view='overview', serial=0, errors=[];
  const band=$('cpBand'), finisher=$('cpFinisher');
  function setupFilters() {
    if(view!=='setplays') return;
    const rows=groups.flatMap(g=>g.setplays.rows);
    const updateOptions=(control,values)=>{
      const previous=control.value;
      control.replaceChildren(new Option('すべて',''),...values.map(v=>new Option(v,v)));
      control.value=values.includes(previous)?previous:'';
    };
    updateOptions(band,bands);
    updateOptions(finisher,unique(rows.filter(r=>!band.value||r.band===band.value).map(r=>r.finisher)));
  }
  const zone=$('cpZone'), dimension=$('cpDimension'), evidence=$('cpEvidence');
  const byRole=role=>docs.filter(d=>rolesForDoc(d)===role);
  zone.replaceChildren(new Option('すべて',''),...['中央','画面端','自分が端','相手が端','不明'].map(k=>new Option(k,k)));
  function choose(next) {
    view=next;
    for(const [k,b] of nav) b.setAttribute('aria-pressed',String(k===view));
    $('cpClass').hidden=view==='overview';
    $('cpSituation').hidden=$('cpFinish').hidden=view!=='setplays';
    const fields=dimensions[view]||{};
    dimension.replaceChildren(...Object.entries({...fields,zone:'画面位置'}).map(([k,v])=>new Option(v,k)));
    draw();
  }
  for(const [k,label] of Object.entries(sections)) {
    const tab=el('button',label);
    tab.onclick=()=>choose(k);
    nav.set(k,tab);
    $('cpTabs').append(tab);
  }
  function showRows(label,cell) {
    const close=el('button','閉じる');
    close.onclick=()=>{evidence.hidden=true;};
    const header=el('div','','rv-toolbar');
    header.append(el('strong',label+'　'+cell.rows.length+'件'),close);
    const list=el('div','','cp-clips');
    for(const r of cell.rows) {
      const text=r.setplay?r.finisher+' '+r.frames+'　'+r.entry+' → '+r.choice+'　'+r.assessment:r.title || (r.trial?r.trial+'・'+r.outcome+(r.impact_effect?' → '+r.impact_effect:'')+'　'+r.move:
        r.action?r.action+'　'+r.move:r.moves?r.moves.join(' → ')+'　'+(r.hp_loss??'—'):
        r.cause || r.attack+' × '+r.defense+'　'+r.result);
      const b=el('button');
      b.append(el('small',r.ref.title+'　R'+r.round+'　'+clock(r.start_s)+'　'+(r.zone||'位置不明')),el('span',text));
      b.onclick=()=>jump(r.ref.id,r.ref.view,r.start_s,r.ref.index);
      list.append(b);
    }
    evidence.replaceChildren(header,list);
    evidence.hidden=false;
    evidence.scrollIntoView?.({block:'nearest'});
  }
  function draw() {
    if(!groups.length) return;
    evidence.hidden=true;
    const key=view==='overview'?undefined:dimension.value;
    setupFilters();
    const filters=view==='setplays'?{band:band.value,finisher:finisher.value}:{};
    const lines=comparisonRows(groups,view,key,filters);
    $('cpExplanation').textContent=hints[view]+(view==='setplays'?
      '　集計対象　'+groups.map((g,i)=>roles[i]+' '+g.setplays.rounds+'R').join(' ／ '):'');
    $('cpHint').textContent='「自分が端」は各列の選手が端。差は自分 − プロ。— は分母なし・未記録。棒の長さは割合なら100%、平均なら行の最大値が基準です。';
    const table=$('cpTable'), head=el('thead'), tr=el('tr');
    tr.append(el('th','項目'),...groups.map((g,i)=>el('th',roles[i]+'　'+g.matches+'試合 / '+g.rounds+'R')),el('th','差'));
    head.append(tr);
    table.replaceChildren(head);
    let previous,body;
    for(const line of lines) {
      if(previous!==line.section) {
        previous=line.section;
        body=el('tbody');
        const heading=el('tr'),label=el('th',previous);
        label.colSpan=4;
        heading.append(label);body.append(heading);table.append(body);
      }
      const row=el('tr'),title=el('th',line.title);
      title.scope='row';
      if(line.help) title.append(el('small',line.help));
      row.append(title);
      const percent=line.cells[0].unit==='%';
      const peak=percent?100:Math.max(...line.cells.map(c=>c.value||0))||1;
      line.cells.forEach((c,i)=>{
        const td=el('td');
        const link=el(c.rows.length?'button':'div','','cp-value');
        const label=roles[i]+'　'+line.title;
        if(c.rows.length) {
          link.title=label+'の場面へ';
          link.onclick=()=>showRows(label,c);
        }
        link.append(el('strong',display(c)),el('small',baseText(c)));
        const bar=el('span','','cp-bar'),fill=el('span');
        fill.style.width=(100*(c.value||0)/peak)+'%';
        bar.append(fill);link.append(bar);
        td.append(link);row.append(td);
      });
      const diff=line.delta;
      const delta=diff==null?null:Number(diff.toFixed(percent?1:2));
      row.append(el('td',delta==null?'—':(delta>0?'+':'')+num(delta)+(percent?' pt':'')));
      body.append(row);
    }
    $('cpCsv').onclick=()=>{
      const csv=[['画面位置','比較項目','分類','集計','項目','単位',...roles.flatMap(r=>['値','合計・分子','分母','不明'].map(k=>r+' '+k)),'差（自分−プロ、割合はpt）']];
      for(const line of lines) csv.push([zone.value||'すべて',view==='setplays'?
        [sections[view],filters.band||'全状況',filters.finisher||'全ルート'].join(' ／ '):sections[view],key?(dimensions[view][key]||'画面位置'):'',
        line.section,line.title,line.cells[0].unit,...line.cells.flatMap(c=>[c.value,c.numerator,c.denominator,c.missing]),line.delta]);
      csv.push([],['区分','試合','動画','ラウンド数','集計方法']);
      for(const r of roles) for(const d of byRole(r)) csv.push([r,d.title,d.video_name,roundCount(d),d.combat?.rounds?'記録':'推定']);
      exportCsv('比較_'+sections[view]+'.csv',csv);
    };
  }
  function refresh() {
    groups=roles.map(r=>pool(byRole(r),zone.value));
    $('cpSize').textContent=groups.map((g,i)=>roles[i]+' '+g.matches+'試合・'+g.rounds+'R').join('　／　');
    const messages=[...errors];
    groups.forEach((g,i)=>{
      if(!g.matches) messages.push(roles[i]+'の対象試合を選んでください。');
      if(g.estimated) messages.push(roles[i]+' '+g.estimated+'試合の総Rは最大R番号から推定。');
      if(g.unplaced) messages.push(roles[i]+' 位置不明 '+g.unplaced+'件。');
      if(g.matches) {
        const missing=Object.entries({damage:'ダメージ',wakeups:'起き攻め',drive:'ドライブ',burnouts:'バーンアウト',対空:'対空',接触:'接触'})
          .filter(([k])=>g[k].rounds<g.rounds).map(([,label])=>label);
        if(missing.length) messages.push(roles[i]+'の一部または全試合で未記録の項目を除外（'+missing.join('・')+'）。');
      }
    });
    $('cpWarning').textContent=messages.join('　');
    $('cpWarning').hidden=!messages.length;
    draw();
  }
  function selectors() {
    const list=$('cpMatches');
    list.replaceChildren();
    for(const doc of docs) {
      const row=el('label'),select=el('select');
      select.append(...roles.map(r=>new Option(r,r)),new Option('除外','その他'));
      select.setAttribute('aria-label',doc.title+'の集計区分');
      select.value=rolesForDoc(doc);
      select.onchange=()=>{assignments.set(doc.video_sha256,select.value);refresh();};
      const name=el('span',doc.title);
      name.append(el('small',doc.character+' vs '+doc.opponent+'　'+doc.player+'　'+doc.video_name));
      row.append(select,name,el('strong',roundCount(doc)+'R'+(doc.combat?.rounds?'':' 推定')));
      list.append(row);
    }
  }
  $('cpDefault').onclick=()=>{assignments.clear();selectors();refresh();};
  zone.onchange=refresh;
  dimension.onchange=draw;
  band.onchange=finisher.onchange=draw;
  async function open(catalog) {
    const current=++serial, loaded=[], failed=[];
    $('cpSize').textContent='集計中…';
    $('cpCsv').disabled=true;
    $('cpTable').replaceChildren();
    $('cpMatches').replaceChildren();
    evidence.hidden=true;
    for(const item of catalog) {
      if(current!==serial) return;
      try {
        const result=await (await api('/api/reviews/item?id='+encodeURIComponent(item.video_sha256)+'&summary=1')).json();
        loaded.push(result.review);
      } catch(error) {failed.push(item.title+' を読み込めませんでした。');}
    }
    if(current!==serial) return;
    docs=loaded;errors=failed;
    selectors();
    refresh();
    if(!dimension.value) choose(view);
    $('cpCsv').disabled=!docs.length;
  }
  return {open,cancel(){serial++;}};
}
