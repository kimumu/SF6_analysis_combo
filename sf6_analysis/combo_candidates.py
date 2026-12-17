"""Experimental combo-display episodes and resource context, independent of move/antiair recognition."""
import csv
import io
import json
from collections import defaultdict

from .display_updates import decimal, read_display_updates
from .io.export import write_json_atomic
from .provenance import file_hash
from .combo_context import sample_gauge, measurement_range

VERSION = 'combo_display_episodes_v4'
ADOPTED = {'observed', 'estimated', 'derived'}
GAUGES = {'hp_ratio': ('hp_status', 1), 'drive_stocks': ('drive_status', 6), 'sa_stocks': ('sa_status', 3)}
COLUMNS = ['candidate_id', 'actor_id', 'target_id', 'round_id', 'start_image', 'end_image', 'start_time_s', 'end_time_s',
           'start_reason', 'end_reason', 'left_truncated', 'right_truncated', 'boundary_status',
           'max_display_damage', 'display_increase_count', 'hit_count', 'total_damage', 'starter_move_id',
           'sequence_type', 'classification_reason', 'classification_image', 'classification_damage_display',
           'drive_before', 'drive_after', 'drive_net_change', 'sa_before', 'sa_after', 'sa_net_change',
           'start_drive_band', 'start_sa_band', 'definition_version', 'bridged_missing_images',
           'measurement_start_image', 'measurement_end_image', 'measurement_start_time_s', 'measurement_end_time_s', 'measurement_source',
           'final_display_damage', 'boundary_image', 'merged_fragment_count', 'gap_evidence', 'display_updates']
SNAPSHOT_COLUMNS = ['candidate_id', 'snapshot_kind', 'player_id', 'field', 'reference_image', 'reference_time_s',
                    'age_s', 'value', 'status', 'reason', 'method', 'substituted']
GROUP_COLUMNS = ['actor_id', 'start_drive_band', 'start_sa_band', 'candidate_count', 'mean_max_display_damage',
                 'truncated_count', 'candidate_ids']


def band(value, step):
    if value is None:
        return 'unknown'
    return 'low' if value < step else 'middle' if value < 2*step else 'high'


def table_csv(rows, columns):
    buffer = io.StringIO(newline='')
    writer = csv.DictWriter(buffer, fieldnames=columns)
    writer.writeheader()
    writer.writerows({key: json.dumps(value) if isinstance(value, list) else value for key, value in row.items()} for row in rows)
    return buffer.getvalue().encode('utf-8-sig')


def summarize(candidates):
    groups = defaultdict(list)
    for item in candidates:
        groups[item['actor_id'], item['start_drive_band'], item['start_sa_band']].append(item)
    return [{'actor_id': p, 'start_drive_band': drive, 'start_sa_band': sa, 'candidate_count': len(items),
             'mean_max_display_damage': sum(i['max_display_damage'] for i in items)/len(items),
             'truncated_count': sum(i['left_truncated'] or i['right_truncated'] for i in items),
             'candidate_ids': [i['candidate_id'] for i in items]}
            for (p, drive, sa), items in sorted(groups.items())]


def classify_display_tail(rows, start, end, player, required):
    """Classify the final stable pair, not the equal pair at a combo's first hit."""
    result = {'sequence_type': 'unknown', 'classification_reason': 'unconfirmed_damage_pair',
              'classification_image': None, 'classification_damage_display': None}
    tail = rows[max(start, end-required+1):end+1]
    if len(tail) != required:
        return result
    pairs = []
    for row in tail:
        if any(row[player+'_'+field+'_status'] not in ADOPTED or not row[player+'_'+field+'_display']
               for field in ('damage', 'combo_damage')):
            return result
        pairs.append(tuple(int(decimal(row[player+'_'+field+'_display'])) for field in ('damage', 'combo_damage')))
    if len(set(pairs)) != 1:
        return result
    damage, combo = pairs[0]
    result.update(classification_image=int(rows[end]['video_frame_index']), classification_damage_display=damage)
    if damage <= 0 or damage > combo:
        result['classification_reason'] = 'inconsistent_damage_pair'
    else:
        result.update(sequence_type='single_attack' if damage == combo else 'combo',
                      classification_reason='equal_damage_displays' if damage == combo else 'cumulative_exceeds_damage')
    return result


def observed_number(row, player, field):
    raw = row[player+'_'+field+'_display']
    return int(decimal(raw)) if raw and row[player+'_'+field+'_status'] in ADOPTED else None


def gap_damage_evidence(rows, blocks, left, right, required, max_seconds=.75):
    """Join only when independently read damage changes explain the cumulative delta.

    This is evidence for a provisional unit, not proof that no reset was hidden.
    A brief observed reset/decrease vetoes joining even if it was not confirmed.
    """
    a,b=left['_end'],right['_start'];player=left['actor_id']
    if left['end_reason']!='missing_observation' or not right['left_truncated']:
        return None
    if blocks[a] is None or blocks[a]!=blocks[b] or float(rows[b]['timestamp_s'])-float(rows[a]['timestamp_s'])>max_seconds:
        return None
    old=left['max_display_damage'];new=observed_number(rows[b],player,'combo_damage')
    if new is None or new<=old:
        return None
    for row in rows[a+1:b+1]:
        value=observed_number(row,player,'combo_damage')
        if value is not None and not old<=value<=new:
            return None
    # Find the most recent stable single-damage baseline before the gap.
    baseline=None
    for end in range(a,left['_start']+required-2,-1):
        values=[observed_number(r,player,'damage') for r in rows[end-required+1:end+1]]
        if values[0] is not None and len(set(values))==1:
            baseline=values[0];break
    if baseline is None:
        return None
    events=[];pending=None;count=0;first=None;last_combo=old
    for pos in range(a+1,right['_end']+1):
        if float(rows[pos]['timestamp_s'])-float(rows[b]['timestamp_s'])>.2:
            break
        cumulative=observed_number(rows[pos],player,'combo_damage')
        if cumulative is not None:
            if cumulative<last_combo or cumulative>new:
                break
            last_combo=cumulative
        value=observed_number(rows[pos],player,'damage')
        if value is None:pending=None;count=0;continue
        if value==0:return None
        if value!=pending:pending=value;count=0;first=pos
        count+=1
        if count==required and value!=baseline:
            events.append(dict(image=int(rows[first]['video_frame_index']),damage=value))
            baseline=value
        if pos>=b+required-1 and events and sum(e['damage'] for e in events)==new-old:
            # An equal single/cumulative pair suggests a new standalone sequence.
            if baseline>=new:return None
            return dict(before_image=int(rows[a]['video_frame_index']),after_image=int(rows[b]['video_frame_index']),
                        previous_value=old,display_value=new,damage_changes=events,
                        reason='cumulative_delta_matches_damage_changes',
                        missing_images=sum(observed_number(r,player,'combo_damage') is None for r in rows[a+1:b]))
    return None


def join_supported_fragments(candidates, rows, blocks, required):
    merged=[]
    for player in ('p1','p2'):
        previous=None
        for item in (c for c in candidates if c['actor_id']==player):
            item['gap_evidence']=[];item['merged_fragment_count']=1
            evidence=gap_damage_evidence(rows,blocks,previous,item,required) if previous else None
            if evidence:
                previous['gap_evidence'].append(evidence)
                previous['merged_fragment_count']+=1
                previous['bridged_missing_images']+=item['bridged_missing_images']+evidence['missing_images']
                previous['display_increase_count']+=item['display_increase_count']+1
                for key in ('_end','_boundary','end_reason','right_truncated','max_display_damage'):
                    previous[key]=item[key]
            else:
                merged.append(item);previous=item
    return merged


def read_combo_candidates(path, confirmation_images=3, *, overrides=None, gap_seconds=.2):
    source = read_display_updates(path, confirmation_images)  # Validate the existing CSV contract and source identity.
    with path.open(encoding='utf-8-sig', newline='') as handle:
        rows = list(csv.DictReader(handle))
    blocks = []; block = -1; previous = None
    for row in rows:
        stamp = decimal(row['timestamp_s']) if row['timestamp_s'] else None
        valid = stamp is not None and stamp >= 0 and row['frame_quality'] != 'invalid' and row['phase'] not in ('intro','menu','round_end')
        index = int(row['video_frame_index'])
        continuous = (valid and previous is not None and previous[3] and index == previous[0]+1
                      and row['round_id'] == previous[2] and 0 < stamp-previous[1] <= decimal('0.1'))
        if not continuous:
            block += 1
        blocks.append(block if valid else None)
        previous = (index, stamp, row['round_id'], valid)

    if overrides is None:
        overrides = {}
    candidates = []
    for player in ('p1','p2'):
        active = None; stable = None; pending = None; pending_start = None; count = 0
        last_block = None; gap_anchor = None; gap_count = 0

        def finish(reason, truncated, boundary=None):
            nonlocal active
            if active is not None:
                active.update(end_reason=reason, right_truncated=truncated, _boundary=boundary)
                candidates.append(active); active = None

        for pos, row in enumerate(rows):
            if blocks[pos] != last_block or blocks[pos] is None:
                finish('boundary', True)
                stable = pending = None; count = 0; gap_anchor = None; gap_count = 0
            last_block = blocks[pos]
            raw = row[player+'_combo_damage_display']
            if gap_anchor is not None and float(row['timestamp_s'])-gap_anchor > gap_seconds:
                finish('missing_observation', True)
                stable = pending = None; count = 0; gap_anchor = None; gap_count = 0
            if blocks[pos] is None or row[player+'_combo_damage_status'] not in ADOPTED or not raw:
                # Preserve the first observed onset across a short unreadable gap,
                # but still require a fresh consecutive confirmation afterwards.
                if stable is None:pending = None
                count = 0
                if stable is not None:
                    if gap_anchor is None:
                        gap_anchor = float(rows[max(0,pos-1)]['timestamp_s'])
                    gap_count += 1
                continue
            value = int(decimal(raw))
            if value == stable and gap_anchor is None:
                pending = None; count = 0
                if active is not None:
                    active['_end'] = pos
                continue
            if value != pending:
                pending, pending_start, count = value, pos, 0
            count += 1
            if count < confirmation_images:
                continue
            # Only a confirmed decrease/reset splits episodes; elapsed time alone never does.
            old = stable
            if active is not None and gap_count:
                active['bridged_missing_images'] += gap_count
            gap_anchor = None; gap_count = 0
            if active is not None and value < stable:
                finish('display_reset' if value == 0 else 'display_decrease', False, pending_start)
            if value > 0:
                if active is None:
                    active = {'actor_id': player, 'target_id': 'p2' if player == 'p1' else 'p1',
                              '_start': pending_start, '_end': pos, 'max_display_damage': value,
                              'display_increase_count': 0, 'bridged_missing_images': 0, 'left_truncated': old is None,
                              'start_reason': 'first_positive_observation' if old is None else 'after_zero' if old == 0 else 'display_decrease'}
                else:
                    active['_end'] = pos
                    active['max_display_damage'] = max(active['max_display_damage'], value)
                    active['display_increase_count'] += int(value > old)
            stable = value; pending = None; count = 0
        finish('missing_observation' if gap_anchor is not None else 'unconfirmed_change_at_end' if pending is not None else 'source_end', True)

    candidates=join_supported_fragments(candidates,rows,blocks,confirmation_images)
    candidates.sort(key=lambda c: (c['_start'], c['actor_id']))
    snapshots = []
    positions = {int(row['video_frame_index']): pos for pos, row in enumerate(rows)}
    fences = {p: {c[k] for c in candidates if c['actor_id'] == p for k in ('_start', '_end')} for p in ('p1','p2')}
    known_ids = {f'combo_candidate_{i:06d}' for i in range(1,len(candidates)+1)}
    if not isinstance(overrides, dict) or set(overrides)-known_ids:
        raise ValueError('手動区間の候補IDが一致しません。')
    for i, item in enumerate(candidates, 1):
        candidate_id = f'combo_candidate_{i:06d}'
        measure_start, measure_end = measurement_range(item, overrides.get(candidate_id), rows, blocks, positions)
        start, end = item.pop('_start'), item.pop('_end')
        boundary=item.pop('_boundary')
        item['boundary_image']=int(rows[boundary]['video_frame_index']) if boundary is not None else None
        item['final_display_damage']=None if item['right_truncated'] else observed_number(rows[end],item['actor_id'],'combo_damage')
        item['display_updates']=[u for u in source['candidates'] if u['player_id']==item['actor_id']
            and u['field']=='combo_damage_display' and int(rows[start]['video_frame_index'])<=u['first_new_image']<=int(rows[boundary if boundary is not None else end]['video_frame_index'])]
        item.update(measurement_start_image=int(rows[measure_start]['video_frame_index']),
                    measurement_end_image=int(rows[measure_end]['video_frame_index']),
                    measurement_start_time_s=float(rows[measure_start]['timestamp_s']),
                    measurement_end_time_s=float(rows[measure_end]['timestamp_s']),
                    measurement_source='manual' if candidate_id in overrides else 'automatic')
        item.update(classify_display_tail(rows, start, end, item['actor_id'], confirmation_images))
        item.update(candidate_id=f'combo_candidate_{i:06d}', round_id=rows[start]['round_id'] or None,
                    start_image=int(rows[start]['video_frame_index']), end_image=int(rows[end]['video_frame_index']),
                    start_time_s=float(rows[start]['timestamp_s']), end_time_s=float(rows[end]['timestamp_s']),
                    boundary_status='gap_inferred' if item['gap_evidence'] else 'unresolved', hit_count=None, total_damage=None, starter_move_id=None,
                    definition_version=VERSION)
        context = {}
        for kind, edge, direction in [('before_display', measure_start, -1), ('after_display', measure_end, 1)]:
            for player in ('p1','p2'):
                for field, (status_field, maximum) in GAUGES.items():
                    sampled = sample_gauge(rows, blocks, edge, direction, player, field, status_field, maximum,
                                           fences[item['actor_id']]-{start,end})
                    context[kind, player, field] = sampled['value']
                    snapshots.append({'candidate_id': item['candidate_id'], 'snapshot_kind': kind,
                                      'player_id': player, 'field': field, **sampled})
        for short, field in [('drive','drive_stocks'),('sa','sa_stocks')]:
            before = context['before_display', item['actor_id'], field]
            after = context['after_display', item['actor_id'], field]
            item[short+'_before'] = before; item[short+'_after'] = after
            item[short+'_net_change'] = after-before if before is not None and after is not None else None
        item['start_drive_band'] = band(item['drive_before'], 2)
        item['start_sa_band'] = band(item['sa_before'], 1)
    if file_hash(path) != source['source_sha256']:
        raise ValueError('候補抽出中にCSVが変更されました。')
    return {'schema_version':'1.0', 'definition_version':VERSION, 'source_csv':str(path.resolve()),
            'source_sha256':source['source_sha256'], 'time_based':source['time_based'], 'frames':len(rows),
            'confirmation_images':confirmation_images, 'gap_seconds':gap_seconds, 'gauge_window_seconds':.2, 'candidate_count':len(candidates), 'candidates':candidates,
            'snapshots':snapshots, 'groups':summarize(candidates), 'manual_ranges':overrides, 'acceptance_status':'not_assessed',
            'capabilities':{'combo_detection':'damage_supported_display_units','sequence_type':'stable_tail_damage_comparison','hit_count':'unsupported','moves':'unsupported',
                            'antiair':'unsupported','resource_spent':'unsupported','resource_context':'bounded_measurement_window'},
            'limitations':['display_episodes_are_not_confirmed_combos','display_persistence_is_included_in_duration',
                          'unsupported_missing_observations_split_candidates','gap_joins_are_provisional','short_gaps_may_hide_boundaries','equal_or_higher_next_damage_sequences_may_merge',
                          'classification_is_provisional_until_next_boundary','hit_counter_not_read',
                          'max_display_damage_is_not_verified_total_damage','net_change_is_not_resource_spent',
                          'before_display_is_not_before_action','source_may_be_partial']}


def export_combo_candidates(path, output, confirmation_images=3):
    if output.exists():
        raise ValueError('新しい出力フォルダーを指定してください。')
    report = read_combo_candidates(path, confirmation_images)
    output.mkdir(parents=True, exist_ok=False)
    (output/'combo_candidates.csv').write_bytes(table_csv(report['candidates'], COLUMNS))
    (output/'candidate_snapshots.csv').write_bytes(table_csv(report['snapshots'], SNAPSHOT_COLUMNS))
    (output/'candidate_groups.csv').write_bytes(table_csv(report['groups'], GROUP_COLUMNS))
    write_json_atomic(output/'combo_candidates.json', report)
    return report
