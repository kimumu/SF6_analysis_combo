"""Video-reviewed anti-air opportunities, attempts and auditable metrics.

This module does not infer airborne state or attack outcomes from HUD numbers.
"""
import csv
import re

from .display_updates import read_display_updates
from .provenance import file_hash, json_hash

VERSION = 'antiair_review_v1'
OUTCOMES = {'clean_success', 'trade', 'beaten', 'whiff', 'guarded', 'avoided', 'unknown'}
EXCLUSIONS = {'distant_jump', 'defender_busy', 'already_in_combo', 'air_to_air', 'tracking_lost', 'other'}
OPPORTUNITY_COLUMNS = ['opportunity_id', 'jump_id', 'actor_id', 'target_id', 'round_id',
    'start_image', 'end_image', 'start_time_s', 'end_time_s', 'eligibility', 'exclusion_reason',
    'response', 'attempt_count', 'note', 'source', 'definition_version', 'jump_candidate_id']
ATTEMPT_COLUMNS = ['attempt_id', 'opportunity_id', 'jump_id', 'actor_id', 'target_id', 'image',
                   'time_s', 'outcome', 'move_name', 'source', 'definition_version',
                   'contact_candidate_id', 'contact_report_id', 'contact_image']
METRIC_COLUMNS = ['actor_id', 'metric', 'value', 'numerator', 'denominator', 'unknown_count',
                  'excluded_count', 'numerator_ids', 'denominator_ids', 'unknown_ids', 'excluded_ids']


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,80}', value):
        raise ValueError('対空記録のIDが不正です。')
    return value


def text_field(value, limit):
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError('技名またはメモの文字数が上限を超えています。')
    return value.strip()


def metrics(opportunities, attempts):
    result = []
    for actor in ('p1', 'p2'):
        ops = [o for o in opportunities if o['actor_id'] == actor]
        eligible = [o for o in ops if o['eligibility'] == 'included']
        eligible_ids = {o['opportunity_id'] for o in eligible}
        excluded = [o['opportunity_id'] for o in ops if o['eligibility'] == 'excluded']
        unknown = [o['opportunity_id'] for o in ops if o['eligibility'] == 'unknown' or
                   (o['eligibility'] == 'included' and o['response'] == 'unknown')]
        denominator = [o['opportunity_id'] for o in eligible if o['response'] != 'unknown']
        numerator = [o['opportunity_id'] for o in eligible if o['response'] == 'attempted']

        def add(name, yes, known, missing, omitted):
            result.append(dict(actor_id=actor, metric=name, value=len(yes)/len(known) if known else None,
                               numerator=len(yes), denominator=len(known), unknown_count=len(missing),
                               excluded_count=len(omitted), numerator_ids=yes, denominator_ids=known,
                               unknown_ids=missing, excluded_ids=omitted))

        add('response_rate', numerator, denominator, unknown, excluded)
        relevant = [a for a in attempts if a['actor_id'] == actor]
        judged = [a for a in relevant if a['opportunity_id'] in eligible_ids and a['outcome'] != 'unknown']
        pending_ops = {o['opportunity_id'] for o in ops if o['eligibility'] == 'unknown'}
        missing = [a['attempt_id'] for a in relevant if a['opportunity_id'] in pending_ops or
                   (a['opportunity_id'] in eligible_ids and a['outcome'] == 'unknown')]
        omitted = [a['attempt_id'] for a in relevant if a['opportunity_id'] in excluded]
        for name, outcome in [('attempt_success_rate', 'clean_success'), ('trade_rate', 'trade')]:
            add(name, [a['attempt_id'] for a in judged if a['outcome'] == outcome],
                [a['attempt_id'] for a in judged], missing, omitted)
    return result


def read_antiair(path, records=None):
    source = read_display_updates(path)  # Reuse frame schema, identity and numerical validation.
    with path.open(encoding='utf-8-sig', newline='') as handle:
        rows = list(csv.DictReader(handle))
    points = {}; block = 0; previous = None
    for row in rows:
        index = int(row['video_frame_index'])
        stamp = float(row['timestamp_s']) if row['timestamp_s'] else None
        valid = stamp is not None and stamp >= 0 and row['frame_quality'] != 'invalid' and row['phase'] not in ('intro', 'menu', 'round_end')
        if not (valid and previous and previous[3] and index == previous[0]+1 and
                0 < stamp-previous[1] <= .100000001 and row['round_id'] == previous[2]):
            block += 1
        points[index] = (stamp, block if valid else None, row['round_id'] or None)
        previous = (index, stamp, row['round_id'], valid)

    def point(index):
        if type(index) is not int or index not in points or points[index][1] is None:
            raise ValueError('CSV内の有効な画像番号を指定してください。')
        return points[index]

    if records is None:
        records = []
    if not isinstance(records, list) or len(records) > 2000:
        raise ValueError('対空記録は2000件以内の一覧で指定してください。')
    opportunities, attempts, normalized = [], [], []
    ids = set(); intervals = {p: [] for p in ('p1', 'p2')}
    for item in records:
        if not isinstance(item, dict):
            raise ValueError('対空記録の形式が不正です。')
        record_id = identifier(item.get('opportunity_id'))
        if record_id in ids:
            raise ValueError('対空記録のIDが重複しています。')
        ids.add(record_id)
        actor = item.get('actor_id')
        if actor not in ('p1', 'p2'):
            raise ValueError('対空する側をP1またはP2で指定してください。')
        target = 'p2' if actor == 'p1' else 'p1'
        start, end = item.get('start_image'), item.get('end_image')
        a, b = point(start), point(end)
        if start > end or a[1] != b[1]:
            raise ValueError('開始≦終了とし、ラウンド・映像の境界をまたがない区間にしてください。')
        if any(start <= last and end >= first for first, last in intervals[actor]):
            raise ValueError('同じ対空側のジャンプ区間が重複しています。同じジャンプの試行は1件にまとめてください。')
        intervals[actor].append((start, end))
        eligibility, response = item.get('eligibility'), item.get('response')
        if eligibility not in ('included', 'excluded', 'unknown') or response not in ('attempted', 'no_response', 'unknown'):
            raise ValueError('対象判定または対応の選択が不正です。')
        reason = item.get('exclusion_reason', '')
        if not isinstance(reason, str) or (eligibility == 'excluded' and reason not in EXCLUSIONS) or (eligibility != 'excluded' and reason):
            raise ValueError('除外の場合だけ、除外理由を指定してください。')
        trials = item.get('attempts', [])
        if not isinstance(trials, list) or len(trials) > 30 or (response == 'attempted') != bool(trials):
            raise ValueError('試行ありなら1〜30件の試行を登録し、それ以外は試行を空にしてください。')
        clean_trials = []; trial_images = set()
        for trial in trials:
            if not isinstance(trial, dict):
                raise ValueError('試行の形式が不正です。')
            image, outcome = trial.get('image'), trial.get('outcome')
            stamp, _, _ = point(image)
            if not start <= image <= end or image in trial_images or not isinstance(outcome, str) or outcome not in OUTCOMES:
                raise ValueError('試行位置は区間内の重複しない画像番号とし、結果を選択してください。')
            trial_images.add(image)
            contact_id=trial.get('contact_candidate_id');contact_report=trial.get('contact_report_id');contact_image=trial.get('contact_image')
            if any(v is not None for v in (contact_id,contact_report,contact_image)):
                identifier(contact_id);identifier(contact_report);point(contact_image)
                if not start<=contact_image<=end:
                    raise ValueError('接触候補の参照画像が区間外です。区間または試行を修正してください。')
            clean_trials.append(dict(image=image, outcome=outcome, move_name=text_field(trial.get('move_name', ''), 120),
                                     contact_candidate_id=contact_id,contact_report_id=contact_report,contact_image=contact_image))
        clean_trials.sort(key=lambda t: t['image'])
        clean = dict(opportunity_id=record_id, actor_id=actor, start_image=start, end_image=end,
                     eligibility=eligibility, exclusion_reason=reason, response=response,
                     note=text_field(item.get('note', ''), 1000), attempts=clean_trials)
        candidate_id=item.get('jump_candidate_id')
        clean['jump_candidate_id']=identifier(candidate_id) if candidate_id is not None else None
        normalized.append(clean)
        jump_id = 'jump_'+record_id
        opportunities.append({k: v for k, v in clean.items() if k != 'attempts'} | dict(
            jump_id=jump_id, target_id=target, round_id=a[2], start_time_s=a[0], end_time_s=b[0],
            attempt_count=len(clean_trials), source='manual_video_review', definition_version=VERSION))
        for trial in clean_trials:
            attempts.append(dict(attempt_id=f'{record_id}_at_{trial["image"]}', opportunity_id=record_id,
                jump_id=jump_id, actor_id=actor, target_id=target, time_s=points[trial['image']][0],
                source='manual_video_review', definition_version=VERSION, **trial))
    normalized.sort(key=lambda o: (o['start_image'], o['actor_id']))
    opportunities.sort(key=lambda o: (o['start_image'], o['actor_id']))
    attempts.sort(key=lambda a: (a['image'], a['actor_id']))
    from .antiair_analysis import analyze
    analysis = analyze(opportunities, attempts, rows, points)
    if file_hash(path) != source['source_sha256']:
        raise ValueError('CSVが更新されました。再読み込みしてください。')
    return dict(definition_version=VERSION, source_sha256=source['source_sha256'], revision=json_hash(normalized),
                time_based=source['time_based'], records=normalized, opportunities=opportunities,
                attempts=attempts, metrics=metrics(opportunities, attempts), analysis=analysis,
                scope='reviewed_intervals_only', automatic_detection=False,
                limitations=['unreviewed_jumps_not_counted', 'not_whole_match_rates', 'moves_not_recognized'])
