"""Diagnostic ablations on sampled video frames; never changes shipped profiles."""
import copy
import csv
import json
import sys
from collections import Counter
from pathlib import Path

import av
import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sf6_analysis.profiles import load_profile
from sf6_analysis.recognizers.drive import DriveRecognizer


def main():
    out = Path(sys.argv[1]).resolve()
    summary = json.loads((out/'summary.json').read_text(encoding='utf-8'))
    run = Path(summary['source_run'])
    meta = json.loads((run/'metadata.json').read_text(encoding='utf-8'))
    with (run/'frames.csv').open(encoding='utf-8-sig') as handle:
        rows = list(csv.DictReader(handle))
    visible = [int(r['video_frame_index']) for r in rows if all(r[p+'_combo_damage_display'] for p in ('p1','p2'))]
    selected = set(visible[::10])
    base = load_profile(Path(meta['hud_profile']['path']))
    variants = {}
    for name in ('baseline','hue20','uncertainty06','unknown10_uncertainty06','combined'):
        profile = copy.deepcopy(base)
        for p in ('p1','p2'):
            model = profile.data['fields'][p+'_drive']['drive_model']
            if name in ('hue20','combined'): model['filled_hsv'][0][0] = 20
            if name in ('uncertainty06','unknown10_uncertainty06','combined'): model['max_uncertainty'] = .06
            if name in ('unknown10_uncertainty06','combined'): model['max_unknown'] = .10
        variants[name] = DriveRecognizer(profile)
    counts = {name:{p:Counter() for p in ('p1','p2')} for name in variants}
    records=[]
    with av.open(meta['input']['path']) as container:
        for idx,frame in enumerate(container.decode(video=0)):
            if idx not in selected: continue
            image = frame.to_ndarray(format='bgr24')
            for name,recognizer in variants.items():
                for p in ('p1','p2'):
                    result=recognizer.recognize(image,p)
                    counts[name][p]['frames']+=1
                    counts[name][p]['raw_adopted']+=int(result.stocks is not None)
                    records.append({'image':idx,'player':p,'variant':name,'stocks':result.stocks,'state':result.state,'reason':result.reason})
    # Inspect exact pixel colors from the already extracted example frame.
    # Lossy JPEG is for visual display only. Decode the original again for pixel statistics.
    with av.open(meta['input']['path']) as container:
        for idx,frame in enumerate(container.decode(video=0)):
            if idx==395:
                example=frame.to_ndarray(format='bgr24'); break
    m=base.data['fields']['p1_drive']['drive_model']; y,intervals=m['normal_rows'][0]
    hsv=cv2.cvtColor(example[y:y+1,intervals[-2][0]:intervals[-2][1]],cv2.COLOR_BGR2HSV)[0]
    colors={'image':395,'player':'p1','row':y,'interval':intervals[-2],
            'hue_counts':dict(Counter(map(int,hsv[:,0]))),
            'saturation_range':[int(hsv[:,1].min()),int(hsv[:,1].max())],
            'value_range':[int(hsv[:,2].min()),int(hsv[:,2].max())]}
    report={'note':'Exploratory raw recognizer acceptance only; no state continuity or correctness labels. Numeric-display subset sampled every tenth eligible image. Thresholds not deployed.',
            'counts':counts,'pixel_example':colors}
    (out/'probe_summary.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    with (out/'probe_frames.csv').open('w',encoding='utf-8-sig',newline='') as handle:
        writer=csv.DictWriter(handle,fieldnames=list(records[0])); writer.writeheader(); writer.writerows(records)
    print(json.dumps(report,indent=2))


if __name__=='__main__': main()
