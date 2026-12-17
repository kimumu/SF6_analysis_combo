import numpy as np
import pytest
import json

from sf6_analysis.auto_antiair import analyze_auto_antiair, infer_candidates
from sf6_analysis.auto_antiair_jobs import AutoAntiairJobs
from sf6_analysis.jump_candidates import MotionTracker
from test_auto_antiair import paired_video, observations


@pytest.mark.parametrize('camera',[False,True])
def test_real_optical_flow_recovers_after_brief_occlusion_without_filling_gap(tmp_path,camera):
    video,path,settings=paired_video(tmp_path,occlusions=range(20,23),camera=camera)
    report=analyze_auto_antiair(video,path,settings)
    assert report['shared_end_image']==89
    gap=report['tracking_gaps'][0]
    assert gap['start_image']==20 and gap['resume_image']==24 and gap['outcome']=='recovered'
    assert report['tracking_coverage']['tracked_images']==86
    assert all(t['image'] not in range(20,24) for t in report['tracks'])
    assert all(t['pose_motion']==0 and t['motion_model']=='reacquired'
               for t in report['tracks'] if t['image']==24)
    assert all(c['outcome']=='unknown' for c in report['candidates'])
    assert max(abs(t['lift']) for t in report['tracks'] if t['player_id']=='p1')<.03


@pytest.mark.parametrize('case',['long_occlusion','replacement','scene_change'])
def test_recovery_rejects_unverified_identity_and_scene_changes(tmp_path,case):
    video,path,settings=paired_video(tmp_path,occlusions=range(20,50) if case!='replacement' else range(20,23),
                                   replacement=case=='replacement',cut=23 if case=='scene_change' else None)
    report=analyze_auto_antiair(video,path,settings)
    assert report['shared_end_image']==19
    assert report['tracking_coverage']['tracked_images']==20
    gap=report['tracking_gaps'][0]
    assert gap['resume_image'] is None
    assert gap['outcome']==('scene_change' if case=='scene_change' else 'reacquisition_timeout')
    assert all(c['outcome']=='unknown' for c in report['candidates'])


def test_a_single_recovery_image_is_insufficient(tmp_path):
    video,path,settings=paired_video(tmp_path,occlusions=[20,21,*range(23,50)])
    report=analyze_auto_antiair(video,path,settings)
    assert report['shared_end_image']==19
    assert report['tracking_gaps'][0]['outcome']=='reacquisition_timeout'


def test_multiple_gaps_are_separate_and_recovery_is_saved_in_csv(tmp_path):
    video,path,settings=paired_video(tmp_path,occlusions=[20,21,75,76])
    jobs=AutoAntiairJobs(tmp_path/'out');jobs.start(video,path,settings);jobs.join()
    state=jobs.snapshot(path)
    assert state['status']=='complete'
    report=state['result']
    assert [(g['start_image'],g['resume_image']) for g in report['tracking_gaps']]==[(20,23),(75,78)]
    assert report['tracking_coverage']['tracked_images']==84
    assert all(i['reacquired_images']==2 for i in report['player_intervals'])
    assert AutoAntiairJobs(tmp_path/'out').snapshot(path)['result']==report
    text=next((tmp_path/'out').rglob('tracking.csv')).read_text(encoding='utf-8-sig')
    assert text.count('reacquired')==4


def test_legacy_saved_report_is_read_without_rewriting(tmp_path):
    from sf6_analysis.provenance import file_hash
    path=tmp_path/'source.csv';path.write_text('legacy')
    digest=file_hash(path);folder=tmp_path/'out'/'auto_antiair'/digest;folder.mkdir(parents=True)
    legacy=dict(source_sha256=digest,definition_version='paired_motion_antiair_v1',
                stop_reason='range_end',processed_images=2)
    saved=folder/'latest.json';saved.write_text(json.dumps(legacy));before=saved.read_bytes()
    assert AutoAntiairJobs(tmp_path/'out').snapshot(path)['result']==legacy
    assert saved.read_bytes()==before


def test_recovery_at_end_of_interval_is_unconfirmed(tmp_path):
    video,path,settings=paired_video(tmp_path,occlusions=range(20,23))
    settings['duration_s']=.767
    report=analyze_auto_antiair(video,path,settings)
    assert report['shared_end_image']==19
    assert report['tracking_gaps'][0]['outcome']=='reacquisition_incomplete'
    assert report['tracking_coverage']['untracked_images']==4


def test_cancellation_during_search_keeps_unconfirmed_positions_out(tmp_path):
    video,path,settings=paired_video(tmp_path,occlusions=range(20,50))
    checks=[0]
    def cancel():
        checks[0]+=1
        return checks[0]>=25
    report=analyze_auto_antiair(video,path,settings,cancelled=cancel)
    assert report['stop_reason']=='cancelled'
    assert report['shared_end_image']==19
    assert report['tracking_gaps'][0]['outcome']=='cancelled'


@pytest.mark.parametrize('case',['too_few','concentrated','outlier','large_move'])
def test_recovery_requires_distributed_existing_support(monkeypatch,case):
    rng=np.random.default_rng(2)
    image=rng.integers(0,255,(360,640,3),dtype=np.uint8)
    tracker=MotionTracker(image,[.3,.3,.2,.5],allow_deformation=True)
    if case=='concentrated':tracker.points=tracker.points[:20]*0+[230,180]
    if case=='outlier':
        tracker.points=tracker.points[:20]*0+[230,180]
        tracker.points[0]=[280,270]
    points=tracker.points[:6] if case=='too_few' else tracker.points.copy()
    shift=np.array([50.,0.]) if case=='large_move' else np.zeros(2)
    monkeypatch.setattr(tracker,'player_flow',lambda gray:((points+shift,shift),'rigid'))
    monkeypatch.setattr(tracker,'features',lambda *a:pytest.fail('Recovery must not add unverified corners'))
    old_box=tracker.box.copy();old_gray=tracker.gray.copy();old_points=tracker.points.copy()
    value,reason=tracker.update(image,camera_shift=np.zeros(2),reacquiring=True)
    assert value is None and reason=='reacquisition_unconfirmed'
    assert np.array_equal(old_box,tracker.box) and np.array_equal(old_gray,tracker.gray)
    assert np.array_equal(old_points,tracker.points)


def test_failed_out_of_view_update_does_not_mutate_anchor(monkeypatch):
    rng=np.random.default_rng(2);image=rng.integers(0,255,(360,640,3),dtype=np.uint8)
    tracker=MotionTracker(image,[.79,.3,.2,.5]);before=tracker.box.copy()
    monkeypatch.setattr(tracker,'player_flow',lambda gray:((tracker.points,np.array([20.,0.])),'rigid'))
    value,reason=tracker.update(image,camera_shift=np.zeros(2))
    assert value is None and reason=='out_of_view'
    assert np.array_equal(before,tracker.box)


def test_recovery_midair_does_not_create_an_invented_jump_onset():
    tracks,evidence,valid=observations()
    tracks=[t for t in tracks if t['image'] not in (19,20)]
    candidates=infer_candidates(tracks,evidence,valid,16/9)
    assert len(candidates)==1
    assert candidates[0]['right_truncated'] and candidates[0]['end_image']==18
    assert candidates[0]['outcome']=='unknown'


def test_new_jump_after_confirmed_ground_is_detected_without_pre_gap_action():
    tracks,evidence,valid=observations()
    for t in tracks:
        t['lift']=.4 if t['player_id']=='p2' and 26<=t['image']<46 else 0
        t['pose_motion']=.3 if t['player_id']=='p1' and t['image'] in (18,19) else 0
    tracks=[t for t in tracks if t['image'] not in (20,21)]
    for e in evidence:e.update(image=30,time_s=.5)
    candidates=infer_candidates(tracks,evidence,valid,16/9)
    assert len(candidates)==1 and candidates[0]['jump_start_image']==26
    assert candidates[0]['attempt_image'] is None and candidates[0]['outcome']=='unknown'
    for t in tracks:
        if t['player_id']=='p1' and t['image'] in (28,29):t['pose_motion']=.3
    candidates=infer_candidates(tracks,evidence,valid,16/9)
    assert candidates[0]['outcome']=='success_candidate' and candidates[0]['attempt_image']==28
