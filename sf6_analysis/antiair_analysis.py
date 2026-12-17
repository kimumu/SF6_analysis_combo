"""Auditable move/resource breakdowns of video-reviewed anti-air records."""
from collections import defaultdict

from .combo_candidates import band
from .combo_context import sample_gauge
from .provenance import json_hash

VERSION = 'antiair_breakdown_v1'
CONTEXT_COLUMNS = ['context_id', 'unit', 'opportunity_id', 'actor_id', 'image', 'time_s',
                   'move_name', 'eligibility', 'response', 'outcome', 'drive_before', 'sa_before',
                   'drive_band', 'sa_band']
SNAPSHOT_COLUMNS = ['context_id', 'actor_id', 'field', 'reference_image', 'reference_time_s',
                    'age_s', 'value', 'status', 'reason', 'method', 'substituted']
GROUP_COLUMNS = ['group_id', 'unit', 'actor_id', 'group_by', 'move_name', 'drive_band', 'sa_band',
                 'metric', 'value', 'numerator', 'denominator', 'unknown_count', 'excluded_count',
                 'numerator_ids', 'denominator_ids', 'unknown_ids', 'excluded_ids']


def analyze(opportunities, attempts, rows, points):
    positions = {int(row['video_frame_index']): i for i, row in enumerate(rows)}
    blocks = [points[int(row['video_frame_index'])][1] for row in rows]
    by_id = {o['opportunity_id']: o for o in opportunities}
    # Do not search past another reviewed opportunity/attempt when borrowing a stable value.
    fences = {p: set() for p in ('p1', 'p2')}
    for o in opportunities:
        fences[o['actor_id']].update(positions[o[k]] for k in ('start_image', 'end_image'))
    for a in attempts:
        fences[a['actor_id']].add(positions[a['image']])
    contexts, snapshots = [], []
    for unit, items in [('opportunity', opportunities), ('attempt', attempts)]:
        for item in items:
            o = by_id[item['opportunity_id']]
            image = item['start_image'] if unit == 'opportunity' else item['image']
            context_id = unit+'_'+(item['opportunity_id'] if unit == 'opportunity' else item['attempt_id'])
            values = {}
            for field, status, maximum in [('drive_stocks', 'drive_status', 6), ('sa_stocks', 'sa_status', 3)]:
                sample = sample_gauge(rows, blocks, positions[image], -1, item['actor_id'], field,
                                      status, maximum, fences[item['actor_id']])
                snapshots.append(dict(context_id=context_id, actor_id=item['actor_id'], field=field, **sample))
                values[field] = sample['value']
            contexts.append(dict(context_id=context_id, unit=unit, opportunity_id=item['opportunity_id'],
                actor_id=item['actor_id'], image=image, time_s=points[image][0],
                move_name=item.get('move_name', ''), eligibility=o['eligibility'], response=o['response'],
                outcome=item.get('outcome'), drive_before=values['drive_stocks'], sa_before=values['sa_stocks'],
                drive_band=band(values['drive_stocks'], 2), sa_band=band(values['sa_stocks'], 1)))

    buckets = defaultdict(list)
    for c in contexts:
        dimensions = ('drive', 'sa', 'drive_sa') if c['unit'] == 'opportunity' else ('move', 'drive', 'sa', 'move_drive_sa')
        for dimension in dimensions:
            keys = dimension.split('_')
            key = (c['unit'], c['actor_id'], dimension, c['move_name'] if 'move' in keys else None,
                   c['drive_band'] if 'drive' in keys else None, c['sa_band'] if 'sa' in keys else None)
            buckets[key].append(c)
    groups = []
    for key, items in buckets.items():
        unit, actor, dimension, move, drive, sa = key
        outcome_field = 'response' if unit == 'opportunity' else 'outcome'
        known = [c for c in items if c['eligibility'] == 'included' and c[outcome_field] != 'unknown']
        unknown = [c for c in items if c['eligibility'] == 'unknown' or
                   (c['eligibility'] == 'included' and c[outcome_field] == 'unknown')]
        excluded = [c for c in items if c['eligibility'] == 'excluded']
        targets = [('response_rate', 'attempted')] if unit == 'opportunity' else [
            ('attempt_success_rate', 'clean_success'), ('trade_rate', 'trade')]
        for metric, outcome in targets:
            yes = [c for c in known if c[outcome_field] == outcome]
            groups.append(dict(group_id='ag_'+json_hash([VERSION, *key, metric])[:24], unit=unit,
                actor_id=actor, group_by=dimension, move_name=move, drive_band=drive, sa_band=sa,
                metric=metric, value=len(yes)/len(known) if known else None,
                numerator=len(yes), denominator=len(known), unknown_count=len(unknown), excluded_count=len(excluded),
                numerator_ids=[c['context_id'] for c in yes], denominator_ids=[c['context_id'] for c in known],
                unknown_ids=[c['context_id'] for c in unknown], excluded_ids=[c['context_id'] for c in excluded]))
    return dict(definition_version=VERSION, contexts=contexts, snapshots=snapshots, groups=groups,
                scope='reviewed_intervals_only', sampling='before_only_within_0.2s',
                limitations=['manually_named_moves', 'gauge_bands_not_burnout_state',
                             'contact_seeded_attempt_start_must_be_reviewed', 'not_resource_consumption'])
