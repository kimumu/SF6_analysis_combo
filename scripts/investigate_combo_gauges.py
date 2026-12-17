"""Read-only diagnosis of a saved HUD run; writes separate investigation artifacts."""
import argparse
import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sf6_analysis.combo_candidates import read_combo_candidates, table_csv, COLUMNS, SNAPSHOT_COLUMNS


def read_csv(path):
    with path.open(encoding='utf-8-sig', newline='') as handle:
        return list(csv.DictReader(handle))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--profile', type=Path, help='Archived profile matching the source run hash')
    args = parser.parse_args()
    run, out = args.run.resolve(), args.output.resolve()
    if out == run or run in out.parents:
        raise ValueError('Use an output directory outside the source run')
    out.mkdir(parents=True, exist_ok=True)
    meta = json.loads((run/'metadata.json').read_text(encoding='utf-8'))
    input_hash_checks = {}
    for name in ('frames', 'observations', 'recognition_evidence'):
        digest = hashlib.sha256((run/(name+'.csv')).read_bytes()).hexdigest()
        input_hash_checks[name] = digest == meta['files'][name]['sha256']
    if not all(input_hash_checks.values()):
        raise ValueError('Source CSV differs from its recorded hash')
    profile_path = args.profile or Path(meta['hud_profile']['path'])
    profile = json.loads(profile_path.read_text(encoding='utf-8'))
    if hashlib.sha256(profile_path.read_bytes()).hexdigest() != meta['hud_profile']['sha256']:
        raise ValueError('Profile differs from the saved run')
    rows = read_csv(run/'frames.csv')
    # A reproducible subset where both numeric label readers adopted the display.
    # This is a visibility proxy, not human ground truth.
    numeric_visible = {int(r['video_frame_index']) for r in rows if all(r[p+'_combo_damage_display'] for p in ('p1','p2'))}
    reasons = defaultdict(Counter)
    observations = {}
    for r in read_csv(run/'observations.csv'):
        if r['field'] in ('hp_ratio','drive_stocks','sa_level','sa_partial_ratio','sa_stocks'):
            key = (int(r['video_frame_index']), r['player_id'], r['field'])
            observations[key] = r
            reasons[r['player_id']+'_'+r['field']][r['reason'] or 'adopted'] += 1
    summary = {'source_run':str(run), 'source_video':meta['input'], 'profile_sha256':meta['hud_profile']['sha256'],
               'frames':len(rows), 'both_numeric_displays_adopted_frames':len(numeric_visible),
               'note':'Availability counts, not recognition accuracy. Automatic combo ranges; no manual overrides.',
               'input_hash_checks':input_hash_checks,
               'availability':{}, 'observation_reasons':dict(reasons)}
    for player in ('p1','p2'):
        for field in ('hp_ratio','drive_stocks','sa_level','sa_partial_ratio','sa_stocks','combo_damage_display'):
            k=player+'_'+field
            summary['availability'][k]={'all':sum(bool(r[k]) for r in rows),
                'both_numeric_displays_adopted':sum(bool(r[k]) for r in rows if int(r['video_frame_index']) in numeric_visible)}
    combo = read_combo_candidates(run/'frames.csv')
    (out/'combo_candidates.csv').write_bytes(table_csv(combo['candidates'],COLUMNS))
    (out/'candidate_snapshots.csv').write_bytes(table_csv(combo['snapshots'],SNAPSHOT_COLUMNS))
    summary['combos']={'count':combo['candidate_count'], 'sequence_types':dict(Counter(c['sequence_type'] for c in combo['candidates'])),
        'actor_net_change_available':{g:sum(c[g+'_net_change'] is not None for c in combo['candidates']) for g in ('drive','sa')},
        'snapshots':{}}
    for field in ('hp_ratio','drive_stocks','sa_stocks'):
        ss=[s for s in combo['snapshots'] if s['field']==field]
        summary['combos']['snapshots'][field]={'total':len(ss),'available':sum(s['value'] is not None for s in ss),
            'reasons':dict(Counter(s['reason'] or 'adopted' for s in ss)), 'methods':dict(Counter(s['method'] for s in ss))}
    # Diagnostic only: ignore fences/stability to distinguish absent source values
    # from values rejected by the existing bounded reference rules.
    positions={int(r['video_frame_index']):i for i,r in enumerate(rows)}
    candidates={c['candidate_id']:c for c in combo['candidates']}
    window_counts=defaultdict(Counter)
    for snap in combo['snapshots']:
        if snap['value'] is not None: continue
        c=candidates[snap['candidate_id']]
        before=snap['snapshot_kind']=='before_display'
        pos=positions[c['measurement_start_image' if before else 'measurement_end_image']]
        stamp=float(rows[pos]['timestamp_s']); direction=-1 if before else 1
        found=False
        for j in range(pos+direction,len(rows) if direction>0 else -1,direction):
            if abs(float(rows[j]['timestamp_s'])-stamp)>.2: break
            if rows[j][snap['player_id']+'_'+snap['field']]: found=True
        window_counts[snap['field']]['missing_snapshots']+=1
        window_counts[snap['field']]['any_value_in_time_window' if found else 'no_value_in_time_window']+=1
    summary['missing_snapshot_time_windows']=dict(window_counts)
    gates=defaultdict(Counter); examples=defaultdict(list); details=[]; sa_gates=defaultdict(Counter)
    with (run/'recognition_evidence.csv').open(encoding='utf-8-sig',newline='') as handle:
        for row in csv.DictReader(handle):
            p,field,idx=row['player_id'],row['field'],int(row['video_frame_index'])
            if field not in ('drive_stocks','sa_stocks'): continue
            e=json.loads(row['evidence_json'])
            if field=='sa_stocks':
                obs=observations[idx,p,field]
                if not obs['value'] and idx in numeric_visible:
                    sa_gates[p][obs['reason']] += 1
                    lev=observations[idx,p,'sa_level']; part=observations[idx,p,'sa_partial_ratio']
                    for label,bad in [('digit_clipped',e.get('digit_touches_crop')),('digit_missing',not lev['value']),('partial_missing',not part['value'])]:
                        if bad: sa_gates[p][label] += 1
                    if len(examples[p+'_sa_'+obs['reason']])<3: examples[p+'_sa_'+obs['reason']].append(idx)
                continue
            if 'normal_rows' not in e: continue
            m=profile['fields'][p+'_drive']['drive_model']; rr=e['normal_rows']; amounts=[r['stocks'] for r in rr]
            failed=[]
            if min(amounts)<.2: failed.append('low_amount')
            if max(amounts)-min(amounts)>m['max_row_spread']*6: failed.append('row_spread')
            if any(c>m['max_gap_active'] and b>m['max_gap_brightness_ratio'] for r in rr for c,b in zip(r['gap_active_fractions'],r['gap_brightness_ratios'])): failed.append('separator')
            for scope,fits in [('whole',[r['whole_bar'] for r in rr]),('cell',[c for r in rr for c in r['cells_from_filled_edge']])]:
                for key in ('unknown','misfit','uncertainty'):
                    if any(c[key]>m['max_'+key] for c in fits): failed.append(scope+'_'+key)
                if any(c['overlap'] for c in fits): failed.append(scope+'_overlap')
            obs=observations[idx,p,field]
            rec={'image':idx,'player':p,'value':obs['value'],'reason':obs['reason'],'numeric_visible':idx in numeric_visible,
                 'failed_normal_gates':';'.join(failed),'amount_min':min(amounts),'amount_max':max(amounts),
                 'max_cell_unknown':max(c['unknown'] for r in rr for c in r['cells_from_filled_edge']),
                 'max_cell_misfit':max(c['misfit'] for r in rr for c in r['cells_from_filled_edge'])}
            details.append(rec)
            if not obs['value'] and idx in numeric_visible:
                gates[p]['missing']+=1
                gates[p].update(failed)
                gates[p+'_combinations']['+'.join(failed) or 'state_confirmation_only']+=1
                tag=p+'_'+('+'.join(failed) or 'state_confirmation_only')
                if len(examples[tag])<3: examples[tag].append(idx)
    summary['drive_missing_gates_numeric_visible']=dict(gates)
    summary['sa_missing_gates_numeric_visible']=dict(sa_gates)
    summary['example_images']=dict(examples)
    with (out/'drive_gates.csv').open('w',encoding='utf-8-sig',newline='') as handle:
        writer=csv.DictWriter(handle,fieldnames=list(details[0])); writer.writeheader(); writer.writerows(details)
    (out/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:summary[k] for k in ('source_run','frames','availability','combos','missing_snapshot_time_windows')},ensure_ascii=False,indent=2))


if __name__=='__main__': main()
