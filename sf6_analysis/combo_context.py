"""Bounded gauge sampling and source-bound manual measurement ranges."""
from .display_updates import decimal

ADOPTED = {'observed', 'estimated', 'derived'}


def sample_gauge(rows, blocks, edge, direction, player, field, status_field, maximum, fences, window=.2):
    result = dict(reference_image=None, reference_time_s=None, age_s=None, value=None,
                  status='missing', reason='no_adjacent_continuous_image', method='missing', substituted=False)
    stamp = float(rows[edge]['timestamp_s'])
    tolerance = .01 if maximum == 1 else .1
    previous_value = None
    previous_pos = None
    for pos in range(edge+direction, len(rows) if direction > 0 else -1, direction):
        row = rows[pos]
        age = abs(float(row['timestamp_s'])-stamp) if row['timestamp_s'] else float('inf')
        if blocks[pos] is None or blocks[pos] != blocks[edge] or age > window:
            break
        # Never borrow from a different candidate when searching beyond the immediate image.
        if pos in fences and pos != edge+direction:
            result['reason'] = 'candidate_boundary'; break
        result['reason'] = 'no_stable_gauge_in_window'
        raw = row[player+'_'+field]
        if not raw or row[player+'_'+status_field] not in ADOPTED:
            if pos in fences:
                result['reason'] = 'candidate_boundary'; break
            previous_pos = None
            continue
        value = float(decimal(raw))
        if not 0 <= value <= maximum:
            previous_pos = None
            continue
        if pos == edge+direction:
            return dict(reference_image=int(row['video_frame_index']), reference_time_s=float(row['timestamp_s']),
                        age_s=age, value=value, status=row[player+'_'+status_field], reason=None,
                        method='adjacent', substituted=False)
        if previous_value is not None and abs(value-previous_value) > tolerance:
            result['reason'] = 'gauge_change_in_window'; break
        if previous_pos == pos-direction:
            ref, adopted = previous_pos, previous_value
            source = rows[ref]
            return dict(reference_image=int(source['video_frame_index']), reference_time_s=float(source['timestamp_s']),
                        age_s=abs(float(source['timestamp_s'])-stamp), value=adopted,
                        status=source[player+'_'+status_field], reason=None, method='nearby_stable', substituted=True)
        previous_value, previous_pos = value, pos
    return result


def measurement_range(item, override, rows, blocks, positions):
    start, end = item['_start'], item['_end']
    if override is None:
        return start, end
    if not isinstance(override, dict) or set(override) != {'start_image', 'end_image'}:
        raise ValueError('開始・終了の画像番号を指定してください。')
    a, b = override['start_image'], override['end_image']
    if type(a) is not int or type(b) is not int or a not in positions or b not in positions or a > b:
        raise ValueError('開始・終了はCSV内の画像番号で、開始≦終了にしてください。')
    a, b = positions[a], positions[b]
    if blocks[a] is None or blocks[a] != blocks[b] or blocks[a] != blocks[start]:
        raise ValueError('ラウンド・映像の境界をまたぐ区間は指定できません。')
    if b < start or a > end:
        raise ValueError('対象の候補と重なる区間を指定してください。')
    return a, b
