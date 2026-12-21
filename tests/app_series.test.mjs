import test from 'node:test';
import assert from 'node:assert/strict';
import {seriesDay,setupBatch} from '../sf6_analysis/app_reviews.js';

test('the shortcut uses local calendar dates across month and year boundaries',()=>{
  assert.equal(seriesDay(new Date(2027,0,1,0,1)),'2026-12-31');
  assert.equal(seriesDay(new Date(2024,2,1)),'2024-02-29');
});

test('one prompt is scoped to the saved series, not the full scan',async()=>{
  class Node {
    constructor() {this.children=[];this.value='';this.hidden=false;}
    setAttribute() {}
    append(...children) {this.children.push(...children);}
    replaceChildren(...children) {this.children=children;}
    scrollIntoView() {}
  }
  const dom=new Map();
  const $=id=>{if(!dom.has(id)) dom.set(id,new Node());return dom.get(id);};
  globalThis.document={getElementById:$,createElement:()=>new Node()};
  globalThis.location={hash:''};
  globalThis.history={replaceState:(_state,_unused,url)=>{location.hash=url;}};
  const calls=[];
  const api=async(path,method,data)=>{
    calls.push({path,method,data});
    if(path.endsWith('/prepare')) return {json:()=>({
      folder:'folder',pending:3,batch:'scan',prompt:'original',
      items:[7,121,160].map((duration_s,i)=>({name:'game'+i,status:'未解析',
        number:i+1,duration_s,short:duration_s<30}))
    })};
    return {json:()=>({batch:'saved',player:'自動',role:'自分',character:'舞',
      prompt:'review saved only',duration_s:281,pending:2,held:0,done:0,
      clips:[121,160].map((duration_s,i)=>({video_name:'game'+(i+1),number:i+1,duration_s,status:'待機中'}))
    })};
  };
  const series=setupBatch(api,()=>{});
  try {
    await $('rvBatchYesterday').onclick();
    assert.equal(calls[0].data.game_replays,true);
    assert.equal(calls[0].data.recorded_on,seriesDay());
    assert.equal($('rvBatchQueue').textContent,'2本を連続解析にセット');
    $('rvBatchNone').onclick();
    assert.equal($('rvBatchQueue').disabled,true);
    $('rvBatchAll').onclick();
    assert.equal($('rvBatchQueue').textContent,'3本を連続解析にセット');
    await $('rvBatchYesterday').onclick();
    await $('rvBatchQueue').onclick();
    assert.deepEqual(calls.at(-1).data,{batch:'scan',numbers:[2,3]});
    assert.equal($('rvSeriesList').children.length,2);
    assert.equal($('rvSeriesPrompt').value,'review saved only');
    assert.equal($('rvBatchRequest').hidden,true);
    assert.equal(location.hash,'#series=saved');
    assert.ok(calls.every(c=>c.method==='POST' && c.path.startsWith('/api/reviews/')));
  } finally {
    series.stop();
    delete globalThis.document;
    delete globalThis.location;
    delete globalThis.history;
  }
});
