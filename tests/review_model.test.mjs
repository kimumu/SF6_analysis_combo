import test from 'node:test';
import assert from 'node:assert/strict';
import {parseCSV,serializeCSV,labelError,mergeLabels} from '../sf6_analysis/evaluation/review_model.js';

const row={sample_id:'test',video_sha256:'a'.repeat(64),video_frame_index:'1',pts:'9007199254740993',time_base_num:'1',time_base_den:'60',player_id:'p1',field:'hp_ratio',visible:'',readable:'',value:'',minimum:'',maximum:'',reviewed:'false',condition:'',note:''};
const specs={p1_hp_ratio:{type:'decimal',unit:'ratio'}};
test('CSV round trip preserves exact integer timestamp, BOM, Japanese, commas, quotes and newlines',()=>{
  const value={...row,note:'日本語, "test"\r\n続き'};
  assert.deepEqual(parseCSV(serializeCSV([value],Object.keys(row)),Object.keys(row)),[value]);
});
test('CSV parser rejects malformed columns and quotes',()=>{
  for(const value of ['x\n1','x,y\n1','x,y\n"a"b,2','x,y\n"a,2','x,y\na"b,2'])
    assert.throws(()=>parseCSV(value,['x','y']));
});
test('reviewed zero is valid; missing is not zero',()=>{
  const known={...row,visible:'true',readable:'true',value:'0',reviewed:'true',condition:'stable'};
  assert.equal(labelError(known,specs.p1_hp_ratio),null);
  assert.ok(labelError({...known,value:''},specs.p1_hp_ratio));
  assert.equal(labelError({...row,reviewed:'true',condition:'hidden'},specs.p1_hp_ratio),null);
});
test('intervals, range limits, visibility and finite values are checked',()=>{
  const known={...row,visible:'true',readable:'true',reviewed:'true',condition:'transition',minimum:'.2',maximum:'.4'};
  assert.equal(labelError(known,specs.p1_hp_ratio),null);
  for(const edit of [{value:'0'},{minimum:'.5'},{maximum:''},{visible:'false'},{readable:''},{condition:''},{minimum:'NaN'},{maximum:'1.1'}])
    assert.ok(labelError({...known,...edit},specs.p1_hp_ratio));
});
test('drive states and integer stocks cannot be invented or fractional',()=>{
  const known={...row,field:'drive_state',visible:'true',readable:'true',value:'burnout',condition:'transition',reviewed:'true'};
  assert.equal(labelError(known,{type:'enum'}),null);
  assert.ok(labelError({...known,value:'unknown'},{type:'enum'}));
  assert.ok(labelError({...known,field:'sa_level',value:'1.5'},{type:'integer'}));
});
test('import requires exact source, time, rows and fields; preserves originals',()=>{
  const changed={...row,note:'manual',condition:'stable',reviewed:'true'};
  assert.deepEqual(mergeLabels([row],[changed],specs),[changed]);
  assert.equal(row.reviewed,'false');
  for(const field of ['sample_id','video_sha256','pts','time_base_den','field','video_frame_index'])
    assert.throws(()=>mergeLabels([row],[{...changed,[field]:'wrong'}],specs));
  assert.throws(()=>mergeLabels([row],[changed,changed],specs));
  assert.throws(()=>mergeLabels([row],[],specs));
});
