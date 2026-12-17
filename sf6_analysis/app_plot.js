// Pure plot operations: source values stay in their original display units.
export function nearestPoint(points, value, floor = false) {
  if (!points.length) return null;
  // Browsers round media seek times to microseconds; keep an exact CSV seek
  // from being reported as the preceding image because of that rounding.
  const limit = floor ? value + 1e-6 : value;
  let lo = 0, hi = points.length;
  while (lo < hi) {
    const mid = Math.floor((lo + hi) / 2);
    if (points[mid][0] <= limit) lo = mid + 1; else hi = mid;
  }
  if (floor && lo === 0) return null;
  let index = Math.max(0, lo - 1);
  if (!floor && lo < points.length && Math.abs(points[lo][0] - value) < Math.abs(points[index][0] - value)) index = lo;
  // Synthetic rows break lines; do not present them as actual source images.
  if (!Number.isInteger(points[index][3])) {
    if (!floor && index + 1 < points.length) index++;
    else return null;
  }
  return points[index];
}

export function gaugePercent(metric, value) {
  if (value === null) return null;
  return metric === 'drive_stocks' ? value / 6 * 100 : metric === 'sa_stocks' ? value / 3 * 100 : value;
}

export function isGauge(metric) {
  return ['hp_ratio', 'drive_stocks', 'sa_stocks'].includes(metric);
}

export function axisLimits(plots, players = [true, true]) {
  let damage = 1, gauge = 100;
  for (const plot of plots) for (const row of plot.points) for (let p = 1; p <= 2; p++) {
    if (!players[p - 1] || row[p] === null) continue;
    if (isGauge(plot.metric)) gauge = Math.max(gauge, gaugePercent(plot.metric, row[p]));
    else damage = Math.max(damage, row[p]);
  }
  return {gauge, damage: Math.ceil(damage * 1.05)};
}
// CSV times start at the first video PTS; HTML media times use the container origin.
// A microsecond keeps a rounded CSV timestamp on, rather than just before, its frame.
export function mediaTimeForAnalysis(time,offset){
  return Number.isFinite(time)&&Number.isFinite(offset)?Math.max(0,time+offset+.000001):null;
}
export function analysisTimeForMedia(time,offset){
  return Number.isFinite(time)&&Number.isFinite(offset)?Math.max(0,time-offset):null;
}

// Use source timestamps for capturing video even when the graph uses image indices.
// A duplicate timestamp represents an ambiguous displayed image, not a new time.
export function captureImageAt(timeline,mediaTime,offset){
  if(!timeline?.available)return null;
  const time=analysisTimeForMedia(mediaTime,offset),frames=timeline.frames;
  if(time===null||!frames.length)return null;
  let lo=0,hi=frames.length;
  while(lo<hi){const mid=Math.floor((lo+hi)/2);if(frames[mid][0]<=time+1e-6)lo=mid+1;else hi=mid;}
  const index=lo-1;if(index<0)return null;
  if(index>0&&frames[index-1][0]===frames[index][0])return null;
  return frames[index][1];
}
