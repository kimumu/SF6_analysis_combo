"""HUD-based contact evidence for video review, never automatic hit/guard outcomes."""
import csv

from .antiair import read_antiair
from .display_updates import decimal, read_display_updates
from .provenance import file_hash, json_hash

VERSION = 'contact_evidence_v1'
ADOPTED = {'observed', 'estimated', 'derived'}
EVIDENCE_COLUMNS = ['evidence_id', 'report_id', 'player_id', 'field', 'before_image', 'image', 'confirmed_image',
                    'time_s', 'confirmed_time_s', 'previous_value', 'value', 'change', 'method']
COLUMNS = ['candidate_id', 'report_id', 'actor_id', 'target_id', 'image', 'end_image', 'confirmed_image',
           'time_s', 'end_time_s', 'confirmed_time_s', 'evidence_kind', 'p1_hp_loss_ratio',
           'p2_hp_loss_ratio', 'evidence_ids', 'outcome', 'definition_version']


class HpChange:
    """Three stable images on both sides; missing/imputed values reset the baseline."""
    def __init__(self):
        self.baseline = None
        self.last = None
        self.pending = []

    def update(self, value, index, time):
        if self.baseline is not None and abs(value-self.baseline) <= decimal('0.001'):
            self.last = (index, time); self.pending = []
            return None
        if self.pending and abs(value-self.pending[0][0]) > decimal('0.001'):
            self.pending = []
        self.pending.append((value,index,time))
        if len(self.pending) < 3:
            return None
        stable = sorted(x[0] for x in self.pending)[1]
        change = None
        if self.baseline is not None and self.baseline-stable >= decimal('0.002'):
            change = dict(before_image=self.last[0], image=self.pending[0][1], confirmed_image=index,
                          time_s=self.pending[0][2], confirmed_time_s=time,
                          previous_value=float(self.baseline), value=float(stable), change=float(stable-self.baseline))
        self.baseline = stable; self.last = (index,time); self.pending = []
        return change


def read_contact_candidates(path, actor_id, start_image, end_image, expected_hash=None):
    # The same boundary rules apply to a review interval and a saved anti-air record.
    review = read_antiair(path, [dict(opportunity_id='contact_range',actor_id=actor_id,
        start_image=start_image,end_image=end_image,eligibility='unknown',response='unknown',attempts=[])])
    digest = review['source_sha256']
    report_id='cr_'+json_hash([digest,VERSION,actor_id,start_image,end_image])[:24]
    if expected_hash is not None and digest != expected_hash:
        raise ValueError('表示中のCSVが変わりました。対空欄を再読み込みしてください。')
    updates = read_display_updates(path)
    if updates['source_sha256'] != digest:
        raise ValueError('接触候補の抽出中にCSVが更新されました。')
    with path.open(encoding='utf-8-sig',newline='') as handle:
        rows = list(csv.DictReader(handle))
    evidence=[]; hp={p:HpChange() for p in ('p1','p2')}; previous=None
    accepted={p:0 for p in hp}; selected_count=0
    for row in rows:
        index=int(row['video_frame_index'])
        stamp=decimal(row['timestamp_s']) if row['timestamp_s'] else None
        valid=stamp is not None and stamp>=0 and row['frame_quality']!='invalid' and row['phase'] not in ('intro','menu','round_end')
        continuous=valid and previous and previous[3] and index==previous[0]+1 and row['round_id']==previous[2] and 0<stamp-previous[1]<=decimal('0.1')
        if not continuous:
            hp={p:HpChange() for p in hp}
        previous=(index,stamp,row['round_id'],valid)
        if start_image<=index<=end_image:
            selected_count+=1
        for player in hp:
            raw=row[player+'_hp_ratio']
            if not valid or row[player+'_hp_status'] not in ADOPTED or not raw:
                hp[player]=HpChange();continue
            value=decimal(raw)
            if not 0<=value<=1:
                hp[player]=HpChange();continue
            if start_image<=index<=end_image:
                accepted[player]+=1
            change=hp[player].update(value,index,float(stamp))
            if change:
                evidence.append(dict(player_id=player,field='hp_ratio',method='stable_hp_decrease',**change))
    for update in updates['candidates']:
        if update['display_value']<=0:
            continue
        evidence.append(dict(player_id=update['player_id'],field=update['field'],method='stable_display_change',
            before_image=update['last_previous_image'],image=update['first_new_image'],confirmed_image=update['confirmed_image'],
            time_s=update['first_new_time_s'],confirmed_time_s=update['confirmed_time_s'],
            previous_value=update['previous_value'],value=update['display_value'],change=update['display_value']-update['previous_value']))
    evidence=[e for e in evidence if start_image<=e['image']<=end_image]
    evidence.sort(key=lambda e:(e['image'],e['player_id'],e['field']))
    for e in evidence:
        e['evidence_id']='ce_'+json_hash(e)[:24]
        e['report_id']=report_id
    groups=[]
    for e in evidence:
        # Anchored window avoids joining a whole chain of successive hits into one exchange.
        if not groups or e['time_s']-groups[-1][0]['time_s']>.120000001:
            groups.append([])
        groups[-1].append(e)
    candidates=[]
    target='p2' if actor_id=='p1' else 'p1'
    for group in groups:
        losses={p:[-e['change'] for e in group if e['player_id']==p and e['field']=='hp_ratio'] for p in hp}
        # Sum is a display change over this small window, not damage attributed to a hit.
        amounts={p:sum(values) if values else None for p,values in losses.items()}
        kind='both_hp_decreased' if all(v is not None for v in amounts.values()) else (
             'target_hp_decreased' if amounts[target] is not None else 'actor_hp_decreased' if amounts[actor_id] is not None else 'display_changed_only')
        candidates.append(dict(candidate_id='contact_'+json_hash([e['evidence_id'] for e in group])[:24],
            report_id=report_id,actor_id=actor_id,target_id=target,image=group[0]['image'],end_image=max(e['image'] for e in group),
            confirmed_image=max(e['confirmed_image'] for e in group),time_s=group[0]['time_s'],
            end_time_s=max(e['time_s'] for e in group),confirmed_time_s=max(e['confirmed_time_s'] for e in group),
            evidence_kind=kind,p1_hp_loss_ratio=amounts['p1'],p2_hp_loss_ratio=amounts['p2'],
            evidence_ids=[e['evidence_id'] for e in group],outcome='unknown',definition_version=VERSION))
    if file_hash(path)!=digest:
        raise ValueError('接触候補の抽出中にCSVが更新されました。')
    return dict(definition_version=VERSION,report_id=report_id,source_sha256=digest,actor_id=actor_id,
        start_image=start_image,end_image=end_image,time_based=review['time_based'],candidates=candidates,evidence=evidence,
        hp_coverage={p:dict(accepted_images=accepted[p],selected_images=selected_count) for p in hp},
        confirmation_images=3,group_window_s=.12,automatic_outcome=False,
        limitations=['hp_loss_may_be_chip_or_other_damage','nearby_losses_do_not_prove_trade',
                     'display_change_is_not_a_hit','same_value_hits_may_be_missed',
                     'no_event_is_not_evidence_of_whiff_or_guard','contact_time_is_not_attack_start',
                     'confirmation_can_extend_past_selected_interval'])
