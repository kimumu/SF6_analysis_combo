// Codex reviews use seconds in the original video. They never require a frame job.
import {createCombat, combatCsvRows, inZone} from './app_combat.js';
import {createComparison} from './app_compare.js';
import {moveStart} from './app_moves.js';
const $ = id => document.getElementById(id);
function element(tag, text = '', className = '') {
  const node = document.createElement(tag);
  node.textContent = text;
  if (className) node.className = className;
  return node;
}
export function clock(seconds) {
  const ticks = Math.round(seconds * 10);
  const pad = n => String(n).padStart(2, '0');
  return pad(Math.floor(ticks / 600)) + ':' + pad(Math.floor(ticks / 10) % 60) + '.' + ticks % 10;
}
export function filterEvents(events, {round, category, rating, query, pairs, zone}) {
  const words = query.trim().toLowerCase().split(/\s+/);
  return events.filter(e => {
    if (!inZone(e,zone) || (pairs && !pairs.has(e.comparison)) || (round && String(e.round) !== round) || (category && e.category !== category) ||
        (rating && e.rating !== rating)) return false;
    const text = [e.title, e.observation, e.advice, e.alternative, e.comparison, ...metrics(e), ...(e.moves || [])].join(' ').toLowerCase();
    return words.every(word => text.includes(word));
  });
}
function metrics(e) {
  const out = [];
  if (e.damage != null) out.push(e.damage_side + 'ダメージ ' + e.damage.toLocaleString('ja-JP'));
  if (e.opponent_hp_before != null) out.push('相手残り ' + e.opponent_hp_before.toLocaleString('ja-JP'));
  if (e.advantage_f != null) out.push((e.advantage_f > 0 ? '+' : '') + e.advantage_f + 'F');
  for (const [key, name] of Object.entries({drive:'D', sa:'SA', flame:'焔'})) {
    if (e.gauge?.[key]) out.push(name + ' ' + e.gauge[key].map(v => v ?? '?').join(' → '));
  }
  if (e.uncertain) out.push('要確認');
  return out;
}
export function sceneCsv(doc, events) {
  const rows = [['動画','区分','選手','キャラ','相手','R','開始秒','終了秒','画面位置','項目','評価','場面','技順','数値','観察','練習ポイント','代替案（未検証）','比較']];
  for (const e of events) rows.push([doc.video_name, doc.role, doc.player, doc.character, doc.opponent, e.round,
    e.start_s, e.end_s, e.zone||'不明', e.category, e.rating, e.title, e.moves?.join(' → '), metrics(e).join(' / '),
    e.observation, e.advice, e.alternative, e.comparison]);
  return encodeCsv(rows);
}
function encodeCsv(rows) {
  const quote = value => {
    const text = String(value ?? '').replace(/"/g, '""');
    return '"' + (/^\s*[=+\-@＝＋－＠]/u.test(text) ? "'" : '') + text + '"';
  };
  return '\ufeff' + rows.map(row => row.map(quote).join(',')).join('\r\n') + '\r\n';
}
function download(name, data, type) {
  const a = element('a');
  a.href = URL.createObjectURL(new Blob([data], {type}));
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}
function kicker(e, time = '') {
  const info = element('span', '', 'rv-kicker');
  info.append(element('span', e.rating, 'rv-pill'), 'R' + e.round + ' ・ ' + e.category + ' ・ ' + (e.zone||'位置不明') + time);
  return info;
}

export function seriesDay(now=new Date()) {
  const day=new Date(now.getFullYear(),now.getMonth(),now.getDate()-1);
  return [day.getFullYear(),String(day.getMonth()+1).padStart(2,'0'),String(day.getDate()).padStart(2,'0')].join('-');
}

function setupSeries(api, showMatch) {
  const box=$('rvSeries'), notice=$('rvSeriesNotice'), list=$('rvSeriesList');
  const refresh=$('rvSeriesRefresh'), copy=$('rvSeriesCopy'), prompt=$('rvSeriesPrompt');
  let active=null, timer, serial=0, stamp='';
  function stop() { clearTimeout(timer);serial++; }
  function draw(state) {
    active=state.batch;
    if(active && !$('rvBatch').hidden && location.hash!=='#view=compare') history.replaceState(null,'','#series='+active);
    box.hidden=!active;
    if(!active) return;
    const count=state.clips.length;
    $('rvSeriesTitle').textContent='連続解析　'+state.done+' / '+count+' 試合を登録';
    $('rvSeriesBar').max=count;
    $('rvSeriesBar').value=state.done;
    $('rvSeriesSummary').textContent=state.role+' ・ '+state.character+' ・ '+(state.player==='自動'?'映像から判別':state.player)+
      '　合計 '+clock(state.duration_s)+'　待機中 '+state.pending+'　保留 '+state.held;
    prompt.value=state.prompt;
    prompt.hidden=copy.hidden=!state.prompt;
    notice.textContent=state.prompt?
      '依頼文をCodexに1回送ると、待機中の動画を1本ずつ解析します。体力・技順・接触の照合を通った試合を個別に登録し、要確認の試合は保留します。解析時に映像が動画理解サービスに送信されます。':
      state.held?'待機中の試合はありません。保留理由を確認して再試行できます。':'全試合の登録が完了しました。';
    list.replaceChildren();
    for(const item of state.clips) {
      const line=element('div'), name=element('span',item.number+'. '+item.video_name);
      line.append(name,element('small',clock(item.duration_s)));
      if(item.status==='登録済み') {
        const open=element('button','結果を開く');
        open.onclick=()=>showMatch(item.video_sha256);
        line.append(open);
      } else if(item.status==='保留') {
        line.append(element('strong','保留　'+item.reason,'rv-held'));
        if(!item.reason.startsWith('登録済みJSON')) {
          const retry=element('button','待機に戻す');
          retry.onclick=()=>load({batch:active,retry:item.number});
          line.append(retry);
        }
      } else line.append(element('strong',item.status));
      list.append(line);
    }
  }
  async function load(data={},poll=false) {
    stop();
    const ticket=serial;
    if(!poll) refresh.disabled=true;
    try {
      const result=await (await api('/api/reviews/series','POST',data)).json();
      if(ticket!==serial) return;
      const next=JSON.stringify(result);
      if(!poll || next!==stamp) draw(result);
      stamp=next;
      if(result.pending && !$('rvBatch').hidden)
        timer=setTimeout(()=>load({batch:active},true),12000);
      return result;
    } catch(error) {
      if(ticket!==serial) return;
      $('rvBatchStatus').textContent=error.message;
      if(active) notice.textContent='進捗を読み込めません。'+error.message;
    } finally { if(ticket===serial) refresh.disabled=false; }
  }
  refresh.onclick=()=>load({batch:active});
  copy.onclick=async()=>{
    try {
      await navigator.clipboard.writeText(prompt.value);
      notice.textContent='コピーしました。Codexに貼り付けて送信すると、残りの試合を順番に解析します。';
    } catch {
      $('rvSeriesDetails').open=true;
      prompt.select();
      notice.textContent='依頼文を選択しました。Ctrl+C でコピーできます。';
    }
  };
  return {load,stop};
}

export function setupBatch(api, showMatch) {
  const series=setupSeries(api,showMatch);
  const panel=$('rvBatch'), toggle=$('rvBatchOpen'), folder=$('rvBatchFolder');
  const pick=$('rvBatchPick'), scan=$('rvBatchScan'), message=$('rvBatchStatus');
  const list=$('rvBatchList'), request=$('rvBatchRequest'), prompt=$('rvBatchPrompt');
  const role=$('rvBatchRole'), player=$('rvBatchPlayer'), character=$('rvBatchChar'), only=$('rvBatchOnly');
  const auto=$('rvBatchAuto');
  const day=$('rvBatchDate'), game=$('rvBatchGame'), yesterday=$('rvBatchYesterday');
  const actions=$('rvBatchActions'), queue=$('rvBatchQueue');
  const fields=[folder,role,player,character,only,day];
  toggle.hidden=false;
  toggle.onclick=()=>{
    panel.hidden=!panel.hidden;
    toggle.setAttribute('aria-expanded',String(!panel.hidden));
    if(panel.hidden) {
      series.stop();
      if(location.hash.startsWith('#series=')) history.replaceState(null,'','#');
    } else series.load();
  };
  $('rvBatchClose').onclick=toggle.onclick;
  $('rvBatchRefresh').onclick=()=>location.reload();
  const requested=new URLSearchParams(location.hash.slice(1)).get('series');
  if(requested) {
    panel.hidden=false;
    toggle.setAttribute('aria-expanded','true');
    $('rvSeriesDetails').open=true;
    series.load({batch:requested});
  }
  function reset() {
    list.replaceChildren();
    actions.hidden=true;
    request.hidden=true;
    prompt.value='';
    message.textContent='「未解析の動画を確認」で対象を確認してください。';
  }
  for(const field of fields) field.oninput=reset;
  async function run(action) {
    const buttons=[pick,scan,auto,game,yesterday,...fields];
    for(const b of buttons) b.disabled=true;
    try { await action(); }
    catch(error) {message.textContent=error.message;}
    finally {for(const b of buttons) b.disabled=false;}
  }
  pick.onclick=()=>run(async()=>{
    reset();
    message.textContent='Windowsで録画フォルダを選んでください。';
    const result=await (await api('/api/reviews/folder','POST',{})).json();
    if(result.folder) folder.value=result.folder;
    reset();
  });
  scan.onclick=()=>run(()=>checkFolder(false));
  auto.onclick=()=>run(()=>checkFolder(true));
  game.onclick=()=>run(()=>checkFolder(false,true));
  yesterday.onclick=()=>run(()=>{
    day.value=seriesDay();
    only.checked=true;
    return checkFolder(false,true);
  });
  async function checkFolder(autoReplays,gameReplays=false) {
    if(autoReplays) {
      role.value='自分';
      player.value='自動';
      folder.value='';
    }
    reset();
    message.textContent='録画の長さと内容の重複を確認中です。大きな動画は時間がかかります。';
    const data={auto_replays:autoReplays,game_replays:gameReplays,recorded_on:day.value,folder:folder.value.trim(),role:role.value,player:player.value,
      character:character.value.trim(),sf6_only:only.checked};
    const result=await (await api('/api/reviews/prepare','POST',data)).json();
    folder.value=result.folder;
    const choices=[];
    const selection=()=>choices.filter(c=>c.checked).map(c=>Number(c.value));
    for(const [id,checked] of [['rvBatchAll',true],['rvBatchNone',false]]) {
      $(id).onclick=()=>{for(const c of choices) c.checked=checked;updateRequest();};
    }
    actions.hidden=!result.pending;
    queue.onclick=()=>run(async()=>{
      const numbers=selection();
      if(!numbers.length) return;
      queue.disabled=true;
      try {
        const saved=await series.load({batch:result.batch,numbers});
        if(!saved?.batch) return;
        reset();
        message.textContent=numbers.length+'本を連続解析にセットしました。映像はまだ送信していません。';
        $('rvSeriesDetails').open=true;
        $('rvSeries').scrollIntoView({block:'start',behavior:'smooth'});
      } finally {queue.disabled=false;}
    });
    function updateRequest() {
      const selected=selection();
      queue.textContent=selected.length+'本を連続解析にセット';
      queue.disabled=!selected.length;
      const subset=selected.length!==result.pending;
      prompt.value=selected.length ? result.prompt+(subset?
        ' 対象は受付番号 '+selected.join('、')+' のみです。next と pending に --only '+selected.join(' ')+' を指定してください。':''):'';
      request.hidden=!prompt.value;
      message.textContent=result.items.length+'件を確認。未解析 '+result.pending+'件のうち '+selected.length+'件を選択中です。'+
        (result.items.some(c=>c.short && c.number)?'30秒未満の録画は初期選択から外しています。':'');
    }
    for(const clip of result.items) {
      const line=element('div','',clip.status==='未解析'?'rv-pending':'');
      const name=element('label');
      if(clip.number) {
        const box=element('input');
        box.type='checkbox';
        box.checked=!clip.short;
        box.value=String(clip.number);
        box.onchange=updateRequest;
        choices.push(box);
        name.append(box,clip.number+'. ');
      }
      name.append(element('span',clip.name));
      line.append(name,element('small',clip.duration_s?clock(clip.duration_s):''),
        element('strong',clip.short&&clip.number?'短い録画':clip.status));
      list.append(line);
    }
    const count=result.items.length;
    if(result.pending) updateRequest();
    else message.textContent=count ? count+'件を確認。新しい解析対象はありません。' :
      '該当する動画がありません。保存場所、ファイル名の条件、録画形式を確認してください。';
  }
  $('rvBatchCopy').onclick=async()=>{
    try {
      await navigator.clipboard.writeText(prompt.value);
      message.textContent='コピーしました。Codexへ送信し、登録完了後に「解析結果を再読み込み」を押してください。';
    } catch {
      prompt.select();
      message.textContent='依頼文を選択しました。Ctrl+C でコピーできます。';
    }
  };
  return series;
}

export function createReviews({api, token}) {
  const series=token?setupBatch(api,id=>{
    $('rvBatch').hidden=true;
    $('rvBatchOpen').setAttribute('aria-expanded','false');
    series.stop();
    refresh(id);
  }):null;
  const video = $('rvVideo'), list = $('rvList'), track = $('rvTrack'), detail = $('rvDetail');
  const pointer = element('i');
  let doc, catalog = [], visible = [], selected, clipping = false, animation = 0;
  let generation = 0, pendingTime = 0, stopped = false, clipEnd = null;
  const attachments = new Map();
  let clipStart = 0;
  const combat = createCombat({element, clock, jump:(e,time)=>{
    select(e,true,time);
    if (video.getAttribute('src')) video.scrollIntoView?.({block:'center'});
  }, update:(changed,preferred) => {
    if (changed && combat.view === 'events') reset();
    else render(preferred);
  }});
  const comparisonPanel=createComparison({element,clock,api,
    jump:(id,view,start,index)=>openMatch(id,null,start,view,index,null,true),
    exportCsv:(name,rows)=>download(name,encodeCsv(rows),'text/csv;charset=utf-8')
  });
  function comparisonMode(on) {
    $('cpPanel').hidden=!on;
    $('cpOpen').textContent=on?'1試合の分析に戻る':'複数試合を比較';
    $('cpOpen').setAttribute('aria-pressed',String(on));
    for(const id of ['rvSingle','rvMeta','rvDownload','rvCsv','rvSummary','cbViews','rvBody']) $(id).hidden=on;
    $('rvEmpty').hidden=true;
    if(!on) comparisonPanel.cancel();
  }
  async function openComparison() {
    if(!catalog.length || stopped) return;
    generation++;
    pause();
    status();
    comparisonMode(true);
    history.replaceState(null,'','#view=compare');
    await comparisonPanel.open(catalog);
  }
  $('cpOpen').onclick=()=>$('cpPanel').hidden?openComparison():
    openMatch(doc?.video_sha256||catalog[0].video_sha256,null,selected?.start_s,combat.view,combat.rows?.indexOf(selected),null,true);
  const detailed = () => combat.view !== 'events';
  const title = e => detailed() ? combat.heading(e) : e.title;
  function color(e) {
    if (!detailed()) return e.rating;
    if (combat.view==='setplays') return e.assessment==='適切'?'好判断':e.assessment==='要改善'?'改善':'注目';
    return e.side ? (e.side === '与' ? '好判断' : '改善') : '注目';
  }

  function status(message = '') {
    $('rvStatus').textContent = message;
    $('rvStatus').hidden = !message;
  }
  function pause() {
    clipping = false;
    video.pause();
    cancelAnimationFrame(animation);
    $('rvPlay').textContent = '区間再生';
  }
  function showTime(t) {
    $('rvClock').textContent = combat.view==='moves' ? t.toFixed(2)+'秒' : clock(t);
    pointer.style.left = Math.min(100, 100 * t / doc.duration_s) + '%';
  }
  function describe(e) {
    detail.replaceChildren();
    if (!e) return;
    detail.dataset.rating = color(e);
    if (detailed()) {
      detail.append(element('small',clock(e.start_s)+' – '+clock(e.end_s)));
      combat.detail(e,detail);
      return;
    }
    detail.append(kicker(e, '　' + clock(e.start_s) + ' – ' + clock(e.end_s)), element('h2', e.title));
    const stats = element('div', '', 'rv-metrics');
    for (const value of metrics(e)) stats.append(element('span', value));
    if (stats.childElementCount) detail.append(stats);
    if (e.moves) detail.append(element('p', e.moves.join(' → '), 'rv-combo'));
    detail.append(element('p', e.observation));
    const coach = element('p', '', 'rv-coach');
    coach.append(element('strong', '練習ポイント'), e.advice);
    detail.append(coach);
    if (e.alternative) detail.append(element('p', '代替案（トレモ未検証）　' + e.alternative));
    if (!e.comparison) return;
    for (const other of catalog) {
      if (other.video_sha256 === doc.video_sha256 || !other.pairs.includes(e.comparison)) continue;
      const link = element('button', other.role + 'の場面へ　' + e.comparison + ' →', 'rv-link');
      link.title = other.title;
      link.onclick = () => openMatch(other.video_sha256, e.comparison);
      detail.append(link);
    }
  }
  function select(e, seek = true, at = e && combat.view==='moves' ? moveStart(e) : e?.start_s) {
    if (seek) pause();
    selected = e;
    const index = visible.indexOf(e);
    $('rvPrev').disabled = index <= 0;
    $('rvNext').disabled = index < 0 || index + 1 >= visible.length;
    $('rvPlay').disabled = !e || !video.getAttribute('src');
    for (const parent of [list, track]) {
      parent.querySelector('[aria-current=true]')?.removeAttribute('aria-current');
      if (e) parent.children[index].setAttribute('aria-current', 'true');
    }
    describe(e);
    if (!e) {
      if (seek && doc && ($('rvBatch').hidden || !location.hash.startsWith('#series=')))
        history.replaceState(null, '', '#review='+doc.video_sha256+'&view='+combat.view+'&split=1');
      return;
    }
    clipStart = at;
    const row = list.children[index], box = row.getBoundingClientRect(), view = list.getBoundingClientRect();
    if (box.top < view.top || box.bottom > view.bottom) list.scrollTop += box.top - view.top - 8;
    if (seek) {
      pendingTime = clipStart;
      clipEnd = null;
      const suffix = detailed() ? '&view=' + combat.view + '&row=' + combat.rows.indexOf(e) + '&split=1' : '';
      const detailTime = at!==e.start_s ? '&at='+at : '';
      if ($('rvBatch').hidden || !location.hash.startsWith('#series='))
        history.replaceState(null, '', '#review=' + doc.video_sha256 + '&t=' + e.start_s + suffix + detailTime);
      if (video.readyState) video.currentTime = pendingTime;
      showTime(pendingTime);
    }
  }
  function render(prefer = selected) {
    const pairs = new Set(catalog.filter(item => item.video_sha256 !== doc.video_sha256).flatMap(item => item.pairs));
    visible = detailed() ? combat.render($('rvSearch').value) : filterEvents(doc.events, {round:$('rvRound').value, category:$('rvCategory').value,
      rating:$('rvRating').value, zone:$('rvZone').value, query:$('rvSearch').value, pairs:$('rvCompare').checked ? pairs : null});
    list.replaceChildren();
    track.replaceChildren();
    if (combat.view==='moves') $('rvHeading').textContent = combat.pendingOnly ? '発動保留（集計外）' : '技振り明細';
    $('rvCount').textContent = combat.unrecorded ? '記録なし' : visible.length + ' / ' + combat.totalCount + ' 件';
    $('rvCsv').disabled = !visible.length || combat.pendingOnly;
    if (!visible.length) {
      const message=combat.unrecorded?'この試合で表示できる技振り記録はありません。':
        !combat.totalCount?'表示できる明細がありません。':'該当する場面がありません。絞り込みを解除してください。';
      list.append(element('p',message));
    }
    for (const e of visible) {
      const row = element('button', '', 'rv-row'), body = element('span');
      if (detailed()) {
        const [meta, sub] = combat.info(e);
        body.append(element('span',meta+' ・ '+(e.zone||'位置不明'),'rv-kicker'),element('strong',title(e),'cb-entry'),element('small',sub));
      } else {
        body.append(kicker(e), element('strong', e.title));
        const info = metrics(e).slice(0, 2);
        if (pairs.has(e.comparison)) info.push('比較あり');
        if (info.length) body.append(element('small', info.join('　')));
      }
      row.append(element('time', clock(e.start_s)), body);
      const mark = element('button');
      mark.style.left = 100 * e.start_s / doc.duration_s + '%';
      mark.style.width = 100 * (e.end_s - e.start_s) / doc.duration_s + '%';
      mark.title = clock(e.start_s) + '　' + title(e);
      mark.setAttribute('aria-label', mark.title);
      mark.dataset.rating = row.dataset.rating = color(e);
      mark.onclick = row.onclick = () => select(e);
      track.append(mark);
      list.append(row);
    }
    track.append(pointer);
    select(visible.includes(prefer) ? prefer : visible[0]);
  }
  function reset(prefer) {
    for (const [key, id, label] of [['round','rvRound','全ラウンド'],['category','rvCategory','全項目'],['rating','rvRating','全評価']]) {
      const choices = [...new Set(doc.events.map(e => e[key]))];
      $(id).replaceChildren(new Option(label,''), ...choices.map(v => new Option(key === 'round' ? 'R' + v : v, v)));
    }
    $('rvZone').replaceChildren(new Option('全位置',''),...['中央','画面端','自分が端','相手が端','不明'].map(z=>new Option(z,z)));
    $('rvSearch').value = '';
    $('rvCompare').checked = false;
    render(prefer);
  }
  for (const id of ['rvRound','rvCategory','rvRating','rvZone','rvCompare']) $(id).onchange = () => render();
  $('rvSearch').oninput = () => render();
  $('rvReset').onclick = () => reset(selected);
  $('rvPrev').onclick = () => select(visible[visible.indexOf(selected) - 1]);
  $('rvNext').onclick = () => select(visible[visible.indexOf(selected) + 1]);
  function sync() {
    if (!doc || !video.readyState || video.seeking) return;
    let t = video.currentTime;
    // A preceding jab can overlap the half-second lead-in of the selected move.
    const leadIn = combat.view==='moves' && selected && t>=clipStart-.001 && t<selected.start_s;
    if (clipping && selected && t >= selected.end_s) {
      if ($('rvLoop').checked) t = clipStart;
      else {
        t = clipEnd = selected.end_s;
        pause();
      }
      video.currentTime = t;
    } else if (!leadIn && !clipping && $('rvFollow').checked && (!video.paused || clipEnd === null || Math.abs(t - clipEnd) > 0.001)) {
      clipEnd = null;
      // Keep the chosen side of a simultaneous trade while both intervals overlap.
      const current = selected && selected.start_s <= t && t < selected.end_s ? selected :
        visible.find(e => e.start_s <= t && t < e.end_s);
      if (current && current !== selected) select(current, false);
    }
    showTime(t);
  }
  function tick() {
    sync();
    if (!video.paused) animation = requestAnimationFrame(tick);
  }
  video.onplay = () => { clipEnd = null; cancelAnimationFrame(animation); tick(); };
  video.onpause = () => { if (video.paused) { pause(); sync(); } };
  video.ontimeupdate = video.onseeked = sync;
  video.onloadedmetadata = () => {
    video.currentTime = pendingTime;
    video.playbackRate = Number($('rvRate').value);
    if (Math.abs(video.duration - doc.duration_s) > 0.5) status('元動画と解析の長さが異なります。時刻を確認してください。');
  };
  video.onerror = () => {
    if (!video.getAttribute('src')) return;
    $('rvMissing').hidden = false;
    $('rvPlay').disabled = true;
    status('動画を再生できません。「元動画を選び直す」で同じ録画を指定してください。');
  };
  $('rvRate').onchange = () => { video.playbackRate = Number($('rvRate').value); };
  $('rvPlay').onclick = async () => {
    if (clipping) return pause();
    const current = generation;
    clipping = true;
    pendingTime = clipStart;
    video.currentTime = pendingTime;
    $('rvPlay').textContent = '一時停止';
    try { await video.play(); }
    catch (error) {
      if (current === generation && error.name !== 'AbortError') { pause(); status(error.message); }
    }
  };
  function source(url) {
    pause();
    if (url) video.src = url;
    else video.removeAttribute('src');
    video.load();
    $('rvMissing').hidden = Boolean(url);
    $('rvPlay').disabled = !url || !selected;
  }
  async function openMatch(id, comparison, start, requestedView, rowIndex, at, split) {
    const current = ++generation;
    pause();
    status('元動画を照合中…');
    $('rvMatch').value = id;
    try {
      const data = await (await api('/api/reviews/item?id=' + encodeURIComponent(id))).json();
      if (generation !== current || stopped) return;
      comparisonMode(false);
      doc = data.review;
      // Old bookmarks were indexed across both directions in each combined view.
      const oldRows = requestedView==='damage' ? doc.combat?.damage : requestedView==='wakeups' ? doc.combat?.wakeups : null;
      const legacy = oldRows?.[rowIndex];
      const previous = split ? null : (legacy && legacy.start_s===start ? legacy : oldRows?.find(r=>r.start_s===start));
      if(previous?.side==='被') requestedView='taken';
      if(previous?.role==='守り') requestedView='defense';
      combat.load(doc,comparison ? 'events' : requestedView,data.move_logs);
      selected = null;
      $('rvEmpty').hidden = true;
      $('rvBody').hidden = false;
      $('rvDownload').disabled = false;
      $('rvSummary').textContent = doc.summary;
      $('rvMeta').textContent = doc.player + '　' + doc.character + ' vs ' + doc.opponent + '　' + clock(doc.duration_s);
      $('rvFile').textContent = doc.video_name;
      source(attachments.get(id) || (data.available && '/api/video?review=' + id + '&token=' + encodeURIComponent(token)));
      const target = combat.rows.find(e => comparison ? e.comparison === comparison : e.start_s === start);
      const indexed = detailed() ? combat.rows[Number(rowIndex)] : null;
      const preferred=indexed && indexed.start_s===start ? indexed : target;
      if(combat.view==='moves' && preferred?.pending) combat.showPending(preferred);
      else reset(preferred || combat.rows[0]);
      if (at!=null && selected && Number(at)<selected.end_s &&
          ((combat.view==='burnouts' && Number(at)>=0) ||
           (combat.view==='setplays' && selected.source?.start_s===Number(at))))
        select(selected,true,Number(at));
      status($('rvMissing').hidden ? '' : '元動画が見つからないか内容が異なります。動画を選び直すとこのタブで再生できます。');
    } catch (error) {
      if (current === generation) { $('rvMatch').value = doc?.video_sha256 || ''; status(error.message); }
    }
  }
  async function refresh(id, compare=false) {
    try {
      const data = await (await api('/api/reviews')).json();
      if (stopped) return;
      catalog = data.items;
      $('rvMatch').replaceChildren(...catalog.map(item => new Option(item.role + ' ｜ ' + item.title+(item.has_moves?'　[技振り]':''), item.video_sha256)));
      $('rvMatch').disabled = !catalog.length;
      const fragment = new URLSearchParams(location.hash.slice(1));
      const requested = id || fragment.get('review');
      const match = catalog.find(item => item.video_sha256 === requested)
        || (!requested && fragment.get('view')==='moves' && catalog.find(item=>item.has_moves));
      $('cpOpen').disabled=!catalog.length;
      if (catalog.length && (compare || (!id && fragment.get('view')==='compare'))) await openComparison();
      else if (catalog.length) await openMatch((match || catalog[0]).video_sha256, null,
        !id && fragment.has('t') ? Number(fragment.get('t')) : undefined,
        !id && fragment.get('view'),fragment.get('row'),fragment.get('at'),fragment.has('split'));
      else $('rvEmpty').hidden = false;
      if (data.invalid.length) status('読み込めない保存済みJSONが ' + data.invalid.length + ' 件あります。');
    } catch (error) { status(error.message); }
  }
  $('rvMatch').onchange = event => openMatch(event.target.value);
  $('rvAttach').onclick = () => $('rvMedia').click();
  $('rvMedia').onchange = async event => {
    const file = event.target.files[0], current = generation;
    event.target.value = '';
    if (!file) return;
    try {
      status('選択した動画を照合中…');
      const hash = await crypto.subtle.digest('SHA-256', await file.arrayBuffer());
      if (current !== generation) return;
      const id = Array.from(new Uint8Array(hash), n => n.toString(16).padStart(2,'0')).join('');
      if (id !== doc.video_sha256) return status('解析時の動画と一致しません。編集前の録画を指定してください。');
      if (attachments.has(id)) URL.revokeObjectURL(attachments.get(id));
      attachments.set(id, URL.createObjectURL(file));
      pendingTime = selected ? clipStart : 0;
      source(attachments.get(id));
      status();
    } catch (error) { if (current === generation) status(error.message); }
  };
  $('rvImport').onclick = () => $('rvInput').click();
  $('rvInput').onchange = async event => {
    const files = Array.from(event.target.files);
    event.target.value = '';
    if (!files.length) return;
    const loaded=new Set(),failed=[];
    let duplicates=0, last;
    $('rvImport').disabled = true;
    try {
      for(const file of files) {
        if(stopped) return;
        try {
          if (file.size > 2097152) throw Error('解析JSONは2MB以内です。');
          const body = JSON.parse((await file.text()).replace(/^\uFEFF/,''));
          if(loaded.has(body?.video_sha256)) { duplicates++;continue; }
          const {id}=await (await api('/api/reviews','POST',body)).json();
          loaded.add(id);
          last=id;
        } catch(error) {
          failed.push(file.name+'（'+(error instanceof SyntaxError?'JSON書式エラー':error.message)+'）');
        }
      }
      if(last) await refresh(last,files.length>1 || !$('cpPanel').hidden);
      if(!stopped && (failed.length || duplicates || files.length>1)) {
        status(loaded.size+'試合を読み込みました。'+(duplicates?'同じ動画の重複 '+duplicates+'件をスキップ。':'')+
          (failed.length?' 読み込み失敗 '+failed.join('、'):'')+($('rvStatus').textContent||''));
      }
    } finally { $('rvImport').disabled = stopped; }
  };
  $('rvDownload').onclick = () => download(doc.video_name + '.codex.json', JSON.stringify(doc,null,2), 'application/json');
  $('rvCsv').onclick = () => download(doc.video_name + '.' + combat.view + '.csv',
    detailed() ? encodeCsv(combatCsvRows(doc,combat.view,visible)) : sceneCsv(doc,visible), 'text/csv;charset=utf-8');
  window.addEventListener('hashchange', () => {
    if (stopped) return;
    const query = new URLSearchParams(location.hash.slice(1));
    if(query.get('view')==='compare') {openComparison();return;}
    const id = query.get('review') || (query.has('view') && doc?.video_sha256);
    if (catalog.some(item => item.video_sha256 === id)) {
      openMatch(id, null, query.has('t') ? Number(query.get('t')) : undefined,query.get('view') || 'events',
        query.get('row'),query.get('at'),query.has('split'));
    }
  });
  refresh();
  return {stop() {
    series?.stop();
    stopped = true;
    comparisonPanel.cancel();
    generation++;
    source(null);
    for (const url of attachments.values()) URL.revokeObjectURL(url);
    status('終了しました。このタブを閉じてください。');
  }};
}
