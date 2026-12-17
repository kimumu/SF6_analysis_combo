"""Re-run a saved anti-air case with identical settings and record the comparison."""
import argparse
import json
from pathlib import Path
import sys

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sf6_analysis.auto_antiair import analyze_auto_antiair
from sf6_analysis.io.video_source import VideoSource


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--video', required=True, type=Path)
    parser.add_argument('--frames', required=True, type=Path)
    parser.add_argument('--baseline', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    baseline = json.loads(args.baseline.read_text(encoding='utf-8'))
    report = analyze_auto_antiair(args.video, args.frames, baseline['settings'])
    if any(report[key] != baseline[key] for key in ('source_sha256', 'video_sha256')):
        raise ValueError('Comparison requires the same video and CSV as the baseline.')
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    summary = dict(before_tracking_version=baseline['tracking_version'],
                   after_tracking_version=report['tracking_version'],
                   before_intervals=baseline['player_intervals'],
                   after_intervals=report['player_intervals'],
                   before_candidates=len(baseline['candidates']),
                   after_candidates=len(report['candidates']),
                   tracking_coverage=report['tracking_coverage'],tracking_gaps=report.get('tracking_gaps',[]))
    (args.output / 'comparison.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
    selected = {t['image'] for t in report['tracks'] if t.get('motion_model') in ('body_parts','reacquired')}
    selected.update(i[key] for i in report['player_intervals'] for key in ('last_image', 'stop_image') if i.get(key) is not None)
    selected.update(g[key] for g in report.get('tracking_gaps',[]) for key in
                    ('last_tracked_image','start_image','search_end_image','resume_image') if g.get(key) is not None)
    if selected:
        with VideoSource(args.video) as stream:
            for frame in stream.frames(0, max(selected)):
                index = frame.video_frame_index
                if index not in selected:
                    continue
                canvas = cv2.resize(frame.frame_bgr, (960, round(960 / (stream.metadata['width']/stream.metadata['height']))))
                h, w = canvas.shape[:2]
                matches = [t for t in report['tracks'] if t['image'] == index]
                for t in matches:
                    color = (180, 255, 0) if t['player_id'] == 'p1' else (0, 190, 255)
                    x, y, bw, bh = [round(t[k] * scale) for k, scale in zip(('x','y','width','height'), (w,h,w,h))]
                    cv2.rectangle(canvas, (x, y), (x+bw, y+bh), color, 2)
                    cv2.putText(canvas, t['player_id']+' '+t.get('motion_model', ''), (x, max(20,y-5)), 0, .6, color, 2)
                cv2.putText(canvas, f'image {index}: '+('tracked' if matches else 'stopped / untracked'), (10,h-15), 0, .7, (0,255,255), 2)
                cv2.imwrite(str(args.output / f'image_{index}.jpg'), canvas)
    print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    main()
