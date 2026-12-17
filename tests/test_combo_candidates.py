import csv
import json
from pathlib import Path

import pytest

from test_display_updates import frames
from sf6_analysis.combo_candidates import read_combo_candidates, export_combo_candidates, band
from sf6_analysis.cli import main


def test_recorded_2024_combo_is_one_unit_with_all_three_display_updates(tmp_path):
    path=Path(__file__).parent/'fixtures/combo_2024_frames.csv'
    if not path.exists():
        pytest.skip("Local replay CSV is not distributed")
    before=path.read_bytes()
    report=export_combo_candidates(path,tmp_path/'out')
    assert report['candidate_count']==1
    item=report['candidates'][0]
    assert (item['start_image'],item['end_image'],item['boundary_image'])==(383,536,537)
    assert item['sequence_type']=='combo' and item['final_display_damage']==2024
    assert item['merged_fragment_count']==4 and item['boundary_status']=='gap_inferred'
    assert [u['first_new_image'] for u in item['display_updates']]==[418,454,537]
    assert [sum(e['damage'] for e in g['damage_changes']) for g in item['gap_evidence']]==[136,574,136]
    assert len(report['snapshots'])==12
    assert all(s['reference_image'] is None or s['reference_image']<383 or s['reference_image']>536 for s in report['snapshots'])
    assert item['sa_before'] is None and item['sa_net_change'] is None
    assert not item['left_truncated'] and not item['right_truncated']
    assert path.read_bytes()==before
    with (tmp_path/'out/combo_candidates.csv').open(encoding='utf-8-sig',newline='') as f:
        exported=list(csv.DictReader(f))
    assert len(exported)==1 and exported[0]['final_display_damage']=='2024'


def supported_gap(path, edits=None):
    values=[0]*3+[600]*5+[None]*16+[736]*6+[0]*3
    changes={i:{'p1_damage_display':0 if i<3 or i>=30 else 600 if i<21 else 136} for i in range(len(values))}
    for i,updates in (edits or {}).items():changes[i].update(updates)
    return combo_frames(path,values,changes)


def test_independent_damage_support_joins_gap_but_does_not_claim_verified_total(tmp_path):
    report=read_combo_candidates(supported_gap(tmp_path/'f.csv'))
    item,=report['candidates']
    assert item['merged_fragment_count']==2 and item['final_display_damage']==736
    assert item['total_damage'] is None and item['hit_count'] is None


@pytest.mark.parametrize('case',['wrong_damage','missing_damage','transient_zero','transient_decrease','round','too_long','next_standalone'])
def test_gap_join_requires_support_and_never_crosses_reset_or_boundary(tmp_path,case):
    changes={}
    if case=='wrong_damage':changes={i:{'p1_damage_display':100} for i in range(21,30)}
    if case=='missing_damage':changes={i:{'p1_damage_status':'missing'} for i in range(8,30)}
    if case=='transient_zero':changes={15:{'p1_combo_damage_display':0,'p1_combo_damage_status':'observed'}}
    if case=='transient_decrease':changes={15:{'p1_combo_damage_display':100,'p1_combo_damage_status':'observed'}}
    if case=='round':changes={i:{'round_id':'2'} for i in range(16,33)}
    if case=='too_long':changes={i:{'timestamp_s':i*.05} for i in range(33)}
    if case=='next_standalone':changes={i:{'p1_damage_display':736} for i in range(21,30)}
    items=read_combo_candidates(supported_gap(tmp_path/'f.csv',changes))['candidates']
    assert len(items)==2 and all(c['merged_fragment_count']==1 for c in items)


def test_first_onset_survives_short_missing_but_requires_consecutive_confirmation(tmp_path):
    item,=read_combo_candidates(combo_frames(tmp_path/'f.csv',[0]*3+[600]*2+[None]+[600]*3+[0]*3))['candidates']
    assert item['start_image']==3
    assert read_combo_candidates(combo_frames(tmp_path/'short.csv',[0]*3+[600]*2+[None]+[600]*2))['candidates']==[]


def combo_frames(path,values,edits=None):
    changes={}
    for i,value in enumerate(values):
        row={}
        for p in ('p1','p2'):
            row.update({p+'_hp_ratio':1,p+'_hp_status':'observed',p+'_drive_stocks':6,p+'_drive_status':'observed',
                        p+'_sa_stocks':3,p+'_sa_status':'derived'})
        row.update(p1_combo_damage_display='' if value is None else value,
                   p1_combo_damage_status='missing' if value is None else 'observed')
        row.update((edits or {}).get(i,{}));changes[i]=row
    return frames(path,[0]*len(values),changes)


def test_positive_episode_combines_increases_and_keeps_total_and_hits_unknown(tmp_path):
    path=combo_frames(tmp_path/'f.csv',[0]*3+[100]*3+[200]*3+[0]*3,{9:{'p1_drive_stocks':3,'p1_sa_stocks':1}})
    report=read_combo_candidates(path)
    assert report['candidate_count']==1
    item=report['candidates'][0]
    assert (item['start_image'],item['end_image'],item['max_display_damage'])==(3,8,200)
    assert item['display_increase_count']==1 and item['total_damage'] is None and item['hit_count'] is None
    assert not item['left_truncated'] and not item['right_truncated']
    assert item['boundary_status']=='unresolved' and item['end_reason']=='display_reset'
    assert item['drive_before']==6 and item['drive_after']==3 and item['drive_net_change']==-3
    assert item['sa_net_change']==-2
    assert len(report['snapshots'])==12
    assert {s['reference_image'] for s in report['snapshots']}=={2,9}
    assert report['groups'][0]['mean_max_display_damage']==200


def test_display_decrease_starts_another_candidate_without_hit_attribution(tmp_path):
    report=read_combo_candidates(combo_frames(tmp_path/'f.csv',[0]*3+[1000]*3+[200]*3+[400]*3+[0]*3))
    assert [c['max_display_damage'] for c in report['candidates']]==[1000,400]
    assert report['candidates'][1]['start_reason']=='display_decrease'
    assert report['candidates'][0]['end_image'] < report['candidates'][1]['start_image']


def test_stale_positive_display_at_edges_is_kept_as_truncated_not_a_verified_combo(tmp_path):
    item=read_combo_candidates(combo_frames(tmp_path/'f.csv',[700]*40))['candidates'][0]
    assert item['left_truncated'] and item['right_truncated']
    assert item['drive_before'] is None and item['drive_after'] is None
    assert item['start_drive_band']=='unknown' and item['display_increase_count']==0
    assert item['total_damage'] is None


def test_long_missing_observation_splits_candidates(tmp_path):
    report=read_combo_candidates(combo_frames(tmp_path/'f.csv',[0]*3+[100]*3+[None]*15+[200]*3+[0]*3))
    a,b=report['candidates']
    assert a['end_reason']=='missing_observation' and a['right_truncated']
    assert b['left_truncated'] and (a['end_image'],b['start_image'])==(5,21)


@pytest.mark.parametrize('kind',['round','time_gap','image_gap','invalid','menu','missing_time'])
def test_context_never_crosses_known_boundaries(tmp_path,kind):
    changes={}
    for i in range(6,12):
        if kind=='round':changes[i]={'round_id':'2'}
        elif kind=='time_gap':changes[i]={'timestamp_s':i/60+1}
        elif kind=='image_gap':changes[i]={'video_frame_index':i+10}
    if kind in ('invalid','menu','missing_time'):
        changes[6]={'frame_quality':'invalid'} if kind=='invalid' else {'phase':'menu'} if kind=='menu' else {'timestamp_s':''}
    report=read_combo_candidates(combo_frames(tmp_path/'f.csv',[0]*3+[100]*9,changes))
    assert len(report['candidates'])==2
    assert report['candidates'][0]['drive_after'] is None
    assert report['candidates'][1]['drive_before'] is None
    assert all(c['right_truncated'] for c in report['candidates'])


def test_nearby_stable_gauges_replace_missing_and_imputed_but_preserve_zero(tmp_path):
    report=read_combo_candidates(combo_frames(tmp_path/'f.csv',[0]*3+[100]*3+[0]*3,
        {2:{'p1_drive_stocks':'','p1_drive_status':'missing','p1_sa_status':'imputed'},6:{'p1_drive_stocks':0}}))
    item=report['candidates'][0]
    assert item['drive_before']==6 and item['drive_after']==0
    assert item['drive_net_change']==-6 and item['sa_before']==3
    assert item['start_drive_band']=='high'
    snap=next(s for s in report['snapshots'] if s['snapshot_kind']=='before_display' and s['player_id']=='p1' and s['field']=='drive_stocks')
    assert snap['substituted'] and snap['method']=='nearby_stable' and snap['reference_image']==1


def test_short_flashes_are_not_candidates_and_equal_hits_are_not_counted(tmp_path):
    assert read_combo_candidates(combo_frames(tmp_path/'short.csv',[0]*3+[100]*2+[0]*3))['candidates']==[]
    item=read_combo_candidates(combo_frames(tmp_path/'equal.csv',[0]*3+[100]*30+[0]*3))['candidates'][0]
    assert item['display_increase_count']==0 and item['hit_count'] is None


def test_players_and_gauge_groups_are_independent(tmp_path):
    edits={i:{'p2_combo_damage_display':500 if 3<=i<6 else 0} for i in range(9)}
    edits[2].update(p1_drive_stocks=0,p1_sa_stocks=0,p2_drive_stocks=2,p2_sa_stocks=1)
    report=read_combo_candidates(combo_frames(tmp_path/'f.csv',[0]*3+[100]*3+[0]*3,edits))
    assert [(g['actor_id'],g['start_drive_band'],g['start_sa_band']) for g in report['groups']]==[('p1','low','low'),('p2','middle','middle')]
    assert band(4,2)=='high' and band(2,1)=='high' and band(None,2)=='unknown'


def test_exports_and_cli_preserve_source_and_unknowns(tmp_path,capsys):
    path=combo_frames(tmp_path/'frames.csv.partial',[0]*3+[100]*3+[0]*3);before=path.read_bytes()
    assert main(['combo-candidates','--csv',str(path),'--output',str(tmp_path/'out')])==0
    assert json.loads(capsys.readouterr().out)['candidate_count']==1
    with (tmp_path/'out/combo_candidates.csv').open(encoding='utf-8-sig',newline='') as f:
        item=next(csv.DictReader(f))
    assert item['total_damage']=='' and item['hit_count']=='' and item['max_display_damage']=='100'
    assert path.read_bytes()==before
    with (tmp_path/'out/candidate_groups.csv').open(encoding='utf-8-sig',newline='') as f:
        group=next(csv.DictReader(f))
    assert json.loads(group['candidate_ids'])==[item['candidate_id']]
    with pytest.raises(ValueError):export_combo_candidates(path,tmp_path/'out')


def test_unconfirmed_tail_is_truncated(tmp_path):
    item=read_combo_candidates(combo_frames(tmp_path/'f.csv',[0]*3+[100]*3+[0]*2))['candidates'][0]
    assert item['right_truncated'] and item['end_reason']=='unconfirmed_change_at_end'
    assert item['end_image']==5


def test_single_attack_then_combo_uses_final_pair_and_decrease_start(tmp_path):
    values = [0]*3+[1000]*3+[200]*3+[500]*3+[0]*3
    damage = [0]*3+[1000]*3+[200]*3+[300]*3+[0]*3
    edits = {i: {'p1_damage_display': value} for i, value in enumerate(damage)}
    report = read_combo_candidates(combo_frames(tmp_path/'f.csv', values, edits))
    first, second = report['candidates']
    assert first['sequence_type'] == 'single_attack'
    assert second['sequence_type'] == 'combo'
    assert second['start_image'] == 6 and second['start_reason'] == 'display_decrease'
    assert second['classification_image'] == 11 and second['classification_damage_display'] == 300
    assert second['hit_count'] is None


@pytest.mark.parametrize('edits,reason', [
    ({5: {'p1_damage_status': 'missing'}}, 'unconfirmed_damage_pair'),
    ({5: {'p1_damage_status': 'imputed'}}, 'unconfirmed_damage_pair'),
    ({5: {'p1_damage_display': 50}}, 'unconfirmed_damage_pair'),
    ({i: {'p1_damage_display': 0} for i in range(3,6)}, 'inconsistent_damage_pair'),
    ({i: {'p1_damage_display': 200} for i in range(3,6)}, 'inconsistent_damage_pair'),
])
def test_classification_needs_consistent_positive_pair(tmp_path, edits, reason):
    changes = {i: {'p1_damage_display': 100} for i in range(3,6)}
    for i, values in edits.items():
        changes[i].update(values)
    item = read_combo_candidates(combo_frames(tmp_path/'f.csv', [0]*3+[100]*3+[0]*3, changes))['candidates'][0]
    assert item['sequence_type'] == 'unknown' and item['classification_reason'] == reason


def test_single_attack_classification_export_and_independent_players(tmp_path):
    changes = {i: {'p1_damage_display': 100, 'p2_damage_display': 40,
                   'p2_combo_damage_display': 100} for i in range(3,6)}
    report = export_combo_candidates(combo_frames(tmp_path/'f.csv', [0]*3+[100]*3+[0]*3, changes), tmp_path/'out')
    assert [(c['actor_id'],c['sequence_type']) for c in report['candidates']] == [('p1','single_attack'),('p2','combo')]
    with (tmp_path/'out/combo_candidates.csv').open(encoding='utf-8-sig', newline='') as f:
        assert next(csv.DictReader(f))['sequence_type'] == 'single_attack'


@pytest.mark.parametrize('recovered,expected', [(100,1),(200,1),(50,2),(0,1)])
def test_short_gap_waits_for_recovery_and_respects_decrease(tmp_path,recovered,expected):
    report=read_combo_candidates(combo_frames(tmp_path/'f.csv',[0]*3+[100]*3+[None]*2+[recovered]*3+[0]*3))
    assert len(report['candidates'])==expected
    assert report['candidates'][0]['bridged_missing_images']==2
    if expected==2:
        assert report['candidates'][1]['start_reason']=='display_decrease'
        assert report['candidates'][1]['start_image']==8


def test_unconfirmed_gap_recovery_does_not_extend_candidate(tmp_path):
    item=read_combo_candidates(combo_frames(tmp_path/'f.csv',[0]*3+[100]*3+[None]*2+[100]*2))['candidates'][0]
    assert item['end_image']==5 and item['right_truncated'] and item['bridged_missing_images']==0


def test_gauge_search_stops_at_window_and_abrupt_change(tmp_path):
    values=[0]*20+[100]*3+[0]*3
    edits={i:{'p1_drive_status':'missing'} for i in range(8,20)}
    item=read_combo_candidates(combo_frames(tmp_path/'far.csv',values,edits))['candidates'][0]
    assert item['drive_before'] is None
    edits={19:{'p1_drive_status':'missing'},18:{'p1_drive_stocks':3},17:{'p1_drive_stocks':6}}
    report=read_combo_candidates(combo_frames(tmp_path/'jump.csv',values,edits))
    snap=next(s for s in report['snapshots'] if s['snapshot_kind']=='before_display' and s['field']=='drive_stocks' and s['player_id']=='p1')
    assert snap['value'] is None and snap['reason']=='gauge_change_in_window'


def test_manual_measurement_preserves_candidate_and_recalculates_context(tmp_path):
    path=combo_frames(tmp_path/'f.csv',[0]*6+[100]*6+[0]*6,{4:{'p1_drive_stocks':5},11:{'p1_drive_stocks':2}})
    ranges={'combo_candidate_000001':{'start_image':5,'end_image':10}}
    report=read_combo_candidates(path,overrides=ranges)
    item=report['candidates'][0]
    assert (item['start_image'],item['end_image'])==(6,11)
    assert (item['measurement_start_image'],item['measurement_end_image'])==(5,10)
    assert item['measurement_source']=='manual' and item['drive_net_change']==-3
    assert report['groups'][0]['start_drive_band']=='high'
    assert report['manual_ranges']==ranges


@pytest.mark.parametrize('interval', [(10,5),(-1,10),(5.5,10),(True,10),(0,2),(5,100)])
def test_bad_manual_ranges_rejected(tmp_path,interval):
    path=combo_frames(tmp_path/'f.csv',[0]*6+[100]*6+[0]*6)
    with pytest.raises(ValueError):
        read_combo_candidates(path,overrides={'combo_candidate_000001':dict(zip(('start_image','end_image'),interval))})


def test_manual_range_cannot_cross_round(tmp_path):
    path=combo_frames(tmp_path/'f.csv',[0]*3+[100]*3+[0]*6,{i:{'round_id':'2'} for i in range(6,12)})
    with pytest.raises(ValueError):
        read_combo_candidates(path,overrides={'combo_candidate_000001':{'start_image':2,'end_image':7}})


def test_forward_gauge_search_and_other_candidate_boundary(tmp_path):
    edits={6:{'p1_drive_status':'missing'}}
    report=read_combo_candidates(combo_frames(tmp_path/'forward.csv',[0]*3+[100]*3+[0]*6,edits))
    snap=next(s for s in report['snapshots'] if s['snapshot_kind']=='after_display' and s['field']=='drive_stocks' and s['player_id']=='p1')
    assert snap['reference_image']==7 and snap['method']=='nearby_stable'
    # An immediately following new candidate must not supply fallback samples.
    report=read_combo_candidates(combo_frames(tmp_path/'boundary.csv',[0]*3+[100]*3+[50]*3+[0]*3,edits))
    assert report['candidates'][0]['drive_after'] is None


def test_single_unstable_sample_does_not_fill_a_gauge_gap(tmp_path):
    edits={i:{'p1_drive_status':'missing'} for i in (6,8,9,10,11)}
    report=read_combo_candidates(combo_frames(tmp_path/'f.csv',[0]*3+[100]*3+[0]*6,edits))
    assert report['candidates'][0]['drive_after'] is None
