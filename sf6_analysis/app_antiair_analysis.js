export function createAntiairBreakdownPanel({jump}) {
  const $=id=>document.getElementById(id);
  const labels={move:'技別',drive:'ドライブ別',sa:'SA別',drive_sa:'ドライブ×SA',move_drive_sa:'技×ドライブ×SA'};
  const outcomes={unknown:'不明',clean_success:'成功（相打ちなし）',trade:'相打ち',beaten:'潰された',whiff:'空振り',guarded:'ガードされた',avoided:'回避された'};
  const responses={unknown:'不明',attempted:'試行あり',no_response:'無反応を確認'};
  let report=null,actor='',busy=false,selected=null,page=0,detailPage=0;
  function cell(row,value){const td=document.createElement('td');td.textContent=value;row.append(td);return td;}
  function button(parent,label,action){const b=document.createElement('button');b.textContent=label;b.disabled=busy;b.onclick=action;parent.append(b);}
  function gauge(value){return value===null?'不明':value.toFixed(2)+'本';}
  function band(value,type){return value===null?'—':({unknown:'不明',low:type==='drive'?'0〜2未満':'0〜1未満',middle:type==='drive'?'2〜4未満':'1〜2未満',high:type==='drive'?'4〜6':'2〜3'})[value];}
  function drawDetails(){
    $('aaGroupDetails').hidden=!selected;$('aaContextRows').replaceChildren();if(!selected||!report)return;
    const ids=[...selected.denominator_ids,...selected.unknown_ids,...selected.excluded_ids];
    const items=report.analysis.contexts.filter(c=>ids.includes(c.context_id));
    detailPage=Math.min(detailPage,Math.max(0,Math.ceil(items.length/50)-1));
    for(const c of items.slice(detailPage*50,detailPage*50+50)){
      const tr=document.createElement('tr');button(cell(tr,''),`${c.time_s.toFixed(3)}秒 / 画像${c.image}`,()=>jump({image:c.image,time:c.time_s,timed:report.time_based,player:c.actor_id}));
      cell(tr,c.move_name|| (c.unit==='attempt'?'技名不明':'—'));
      cell(tr,c.eligibility==='excluded'?'除外':selected.unknown_ids.includes(c.context_id)?'不明（分母外）':'分母に含む');
      cell(tr,c.unit==='attempt'?outcomes[c.outcome]:responses[c.response]);cell(tr,gauge(c.drive_before));cell(tr,gauge(c.sa_before));
      const detail=document.createElement('details'),summary=document.createElement('summary');summary.textContent='ゲージ参照位置';detail.append(summary);
      for(const s of report.analysis.snapshots.filter(s=>s.context_id===c.context_id)){
        const p=document.createElement('p');const name=s.field==='drive_stocks'?'ドライブ':'SA';
        if(s.reference_image===null)p.textContent=`${name}: 不明（直前0.2秒以内に採用できる値なし）`;
        else {p.append(`${name}: ${gauge(s.value)} / ${s.method==='adjacent'?'直前画像':'近傍の安定値'} / ${(s.age_s*1000).toFixed(0)}ms前 `);button(p,`画像${s.reference_image}`,()=>jump({image:s.reference_image,time:s.reference_time_s,timed:report.time_based,player:c.actor_id}));}detail.append(p);
      }cell(tr,'').append(detail);$('aaContextRows').append(tr);
    }
    $('aaContextPage').textContent=`${items.length?detailPage*50+1:0}〜${Math.min(detailPage*50+50,items.length)} / ${items.length} 件（${selected.unit==='attempt'?'試行':'機会'}）`;
    $('aaContextPrevious').disabled=busy||detailPage===0;$('aaContextNext').disabled=busy||(detailPage+1)*50>=items.length;
  }
  function draw(){
    $('aaGroupRows').replaceChildren();
    const metric=$('aaGroupMetric').value,dimensions=metric==='response_rate'?['drive','sa','drive_sa']:['move','drive','sa','move_drive_sa'];
    const old=$('aaGroupBy').value;$('aaGroupBy').replaceChildren();for(const d of dimensions){const option=document.createElement('option');option.value=d;option.textContent=labels[d];$('aaGroupBy').append(option);}if(dimensions.includes(old))$('aaGroupBy').value=old;
    const groups=(report?.analysis.groups??[]).filter(g=>(!actor||g.actor_id===actor)&&g.metric===metric&&g.group_by===$('aaGroupBy').value);
    page=Math.min(page,Math.max(0,Math.ceil(groups.length/50)-1));
    for(const g of groups.slice(page*50,page*50+50)){
      const tr=document.createElement('tr');for(const v of [g.actor_id.toUpperCase(),g.move_name===null?'—':g.move_name||'技名不明',band(g.drive_band,'drive'),band(g.sa_band,'sa'),g.value===null?'算出不可':(g.value*100).toFixed(1)+'%',`${g.numerator} / ${g.denominator}`,g.unknown_count,g.excluded_count])cell(tr,v);
      button(cell(tr,''),'内訳・動画',()=>{selected=g;detailPage=0;drawDetails();});$('aaGroupRows').append(tr);
    }
    $('aaGroupPage').textContent=`${groups.length?page*50+1:0}〜${Math.min(page*50+50,groups.length)} / ${groups.length} 群`;
    for(const id of ['aaGroupMetric','aaGroupBy','aaDownloadGroups','aaDownloadContexts','aaDownloadSnapshots'])$(id).disabled=!report||busy;
    $('aaGroupPrevious').disabled=busy||page===0;$('aaGroupNext').disabled=busy||(page+1)*50>=groups.length;drawDetails();
  }
  for(const id of ['aaGroupMetric','aaGroupBy'])$(id).onchange=()=>{selected=null;page=0;draw();};
  $('aaGroupPrevious').onclick=()=>{page--;draw();};$('aaGroupNext').onclick=()=>{page++;draw();};
  $('aaContextPrevious').onclick=()=>{detailPage--;drawDetails();};$('aaContextNext').onclick=()=>{detailPage++;drawDetails();};
  return {render(value,player,locked){
    if(value?.revision!==report?.revision||value?.source_sha256!==report?.source_sha256||player!==actor){selected=null;page=0;}
    report=value;actor=player;busy=locked;draw();
  }};
}
