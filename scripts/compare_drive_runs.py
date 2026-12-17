"""Compare saved runs and the same combo candidates after a drive-only change."""
import argparse
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sf6_analysis.combo_candidates import read_combo_candidates, export_combo_candidates


def load(run):
    with (run/'frames.csv').open(encoding='utf-8-sig', newline='') as handle:
        return list(csv.DictReader(handle))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('before',type=Path)
    parser.add_argument('after',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    before,after=load(args.before),load(args.after)
    if len(before)!=len(after): raise ValueError('Frame counts differ')
    allowed={'run_id','match_id','frame_quality'} | {
        p+'_'+f for p in ('p1','p2') for f in ('drive_stocks','drive_state','drive_status','burnout_recovery_ratio')}
    differences={k:sum(a[k]!=b[k] for a,b in zip(before,after)) for k in before[0] if k not in allowed}
    if any(differences.values()): raise ValueError('Non-drive values differ: '+str(differences))
    bc=read_combo_candidates(args.before/'frames.csv'); ac=read_combo_candidates(args.after/'frames.csv')
    identity=('actor_id','start_image','end_image','max_display_damage','sequence_type')
    same_candidates=([tuple(c[k] for k in identity) for c in bc['candidates']]==
                     [tuple(c[k] for k in identity) for c in ac['candidates']])
    if not same_candidates: raise ValueError('Combo candidates differ')
    report={'before':str(args.before.resolve()),'after':str(args.after.resolve()),'frames':len(before),
            'unchanged_non_drive_columns':list(differences),'same_candidates':same_candidates,
            'candidate_count':ac['candidate_count'],'players':{},'combo_net_changes':{}}
    for p in ('p1','p2'):
        key=p+'_drive_stocks'
        shared=[(a,b) for a,b in zip(before,after) if a[key] and b[key]]
        deltas=[abs(float(a[key])-float(b[key])) for a,b in shared]
        report['players'][p]={'before_available':sum(bool(r[key]) for r in before),
            'after_available':sum(bool(r[key]) for r in after),
            'newly_available':sum(not a[key] and bool(b[key]) for a,b in zip(before,after)),
            'newly_missing':sum(bool(a[key]) and not b[key] for a,b in zip(before,after)),
            'shared_count':len(shared),'shared_max_abs_change':max(deltas,default=None),
            'shared_mean_abs_change':sum(deltas)/len(deltas) if deltas else None}
    for gauge in ('drive','sa'):
        report['combo_net_changes'][gauge]={name:sum(c[gauge+'_net_change'] is not None for c in result['candidates'])
            for name,result in [('before',bc),('after',ac)]}
    report['note']='Availability and regression comparison, not independent ground-truth accuracy. Automatic measurement ranges.'
    args.output.mkdir(parents=True,exist_ok=False)
    export_combo_candidates(args.after/'frames.csv',args.output/'combos')
    (args.output/'comparison.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,indent=2))


if __name__=='__main__': main()
