export function parseCSV(text, columns) {
  text = text.replace(/^\uFEFF/, '');
  const records=[]; let row=[], value='', quoted=false, closed=false;
  for(let i=0;i<text.length;i++) {
    const c=text[i];
    if(quoted) {
      if(c==='"') {if(text[i+1]==='"'){value+='"';i++;}else{quoted=false;closed=true;}}
      else value+=c;
    } else if(c===','||c==='\n'||c==='\r') {
      row.push(value);value='';closed=false;
      if(c!==','){records.push(row);row=[];if(c==='\r'&&text[i+1]==='\n')i++;}
    } else if(c==='"'&&!value&&!closed) quoted=true;
    else {if(closed||c==='"')throw Error('CSVの引用符が不正です');value+=c;}
  }
  if(quoted)throw Error('CSVの引用符が閉じていません');
  if(row.length||value||closed){row.push(value);records.push(row);}
  if(JSON.stringify(records.shift())!==JSON.stringify(columns))throw Error('ラベルCSVの列が一致しません');
  return records.map(values=>{
    if(values.length!==columns.length)throw Error('CSVの列数が一致しません');
    return Object.fromEntries(columns.map((key,i)=>[key,values[i]]));
  });
}

export function serializeCSV(rows,columns) {
  const quote = value => '"'+String(value??'').replaceAll('"','""')+'"';
  return '\uFEFF'+[columns,...rows.map(row=>columns.map(key=>row[key]))].map(row=>row.map(quote).join(',')).join('\r\n')+'\r\n';
}

export function labelError(row,spec) {
  if(!['true','false'].includes(row.reviewed)||!['true','false',''].includes(row.visible)||!['true','false',''].includes(row.readable))return '確認・可視性の値が不正です';
  if(row.readable==='true'&&row.visible!=='true')return '読める場合は「表示あり」にしてください';
  const values=[row.value,row.minimum,row.maximum], has=values.map(x=>x!=='');
  if(has[1]!==has[2]||(has[0]&&has[1]))return '正解値か、下限・上限のどちらかを入力してください';
  if(row.readable!=='true'&&has.some(Boolean))return '読めない・不明の場合、数値は空欄にしてください';
  if(spec.type==='enum') {
    if(has[1]||has[2]||(has[0]&&!['normal','burnout'].includes(row.value)))return '状態はnormalかburnoutで入力してください（範囲指定不可）';
  } else {
    for(const v of values.filter(x=>x!=='')) {
      const n=Number(v), max=spec.unit==='ratio'?1:row.field==='drive_stocks'?6:['sa_level','sa_stocks'].includes(row.field)?3:Infinity;
      if(!/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/.test(v)||!Number.isFinite(n)||n<0||n>max||(spec.type==='integer'&&!Number.isInteger(n)))return '正解値の形式・範囲を確認してください';
    }
    if(has[1]&&Number(row.minimum)>Number(row.maximum))return '下限が上限を超えています';
  }
  if(row.reviewed==='true'&&!row.condition.trim())return '確認済みには条件名を入力してください';
  if(row.reviewed==='true'&&row.readable==='true'&&!has.some(Boolean))return '読める確認済み項目には正解値が必要です';
  return null;
}

export function mergeLabels(original,incoming,specs) {
  const key=row=>[row.video_frame_index,row.player_id,row.field].join(':');
  const map=new Map(original.map(row=>[key(row),row])), found=new Map();
  const identity=['sample_id','video_sha256','video_frame_index','pts','time_base_num','time_base_den','player_id','field'];
  for(const row of incoming) {
    const k=key(row), expected=map.get(k);
    if(!expected||found.has(k)||identity.some(field=>row[field]!==expected[field]))throw Error('別の素材・時刻・項目、または重複した行が含まれています');
    const error=labelError(row,specs['p1_'+row.field]);
    if(error)throw Error(`画像 ${row.video_frame_index} / ${row.player_id} / ${row.field}: ${error}`);
    found.set(k,{...row});
  }
  if(found.size!==map.size)throw Error('このパッケージに必要な行が不足しています');
  return original.map(row=>found.get(key(row)));
}
