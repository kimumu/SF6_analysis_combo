import json
import threading
from pathlib import Path

import av
import cv2
import numpy as np
import pytest

from sf6_analysis.jump_candidates import analyze_jumps, group_candidates
from sf6_analysis.jump_jobs import JumpJobs
from sf6_analysis.provenance import file_hash
from test_display_updates import frames


def fixture_video(tmp_path, jump=True, camera=False, cut=None):
    rng=np.random.default_rng(7)
    background=rng.integers(60,150,(360,640,3),dtype=np.uint8)
    patch=rng.integers(0,255,(150,80,3),dtype=np.uint8)
    video=tmp_path/'motion.mkv'
    with av.open(str(video),'w') as output:
        stream=output.add_stream('ffv1',rate=30);stream.width=640;stream.height=360;stream.pix_fmt='bgr0'
        for i in range(90):
            dx=round(i*.3) if camera else 0;dy=round(i*.1) if camera else 0
            image=cv2.warpAffine(background,np.float32([[1,0,dx],[0,1,dy]]),(640,360))
            lift=round(70*np.sin(np.pi*(i-10)/60)) if jump and 10<i<70 else 0
            x,y=180+dx,160+dy-lift
            image[y:y+150,x:x+80]=patch
            if cut is not None and i>=cut:
                image[:]=255
            for packet in stream.encode(av.VideoFrame.from_ndarray(image,format='bgr24')):output.mux(packet)
        for packet in stream.encode():output.mux(packet)
    # Millisecond time base used by Matroska.
    path=frames(tmp_path/'frames.csv',[0]*90,{i:{'timestamp_s':round(i/30,3)} for i in range(90)})
    settings=dict(source_sha256=file_hash(path),seed_image=0,duration_s=3,player_id='p2',box=[180/640,160/360,80/640,150/360])
    return video,path,settings


def test_seeded_jump_detection_preserves_player_and_camera_compensation(tmp_path):
    video,path,settings=fixture_video(tmp_path,camera=True)
    before=path.read_bytes();report=analyze_jumps(video,path,settings)
    assert report['processed_images']==90 and len(report['candidates'])==1
    item=report['candidates'][0]
    assert item['jumper_id']=='p2' and item['suggested_actor_id']=='p1'
    assert .3<item['peak_lift']<.6 and not item['right_truncated']
    assert report['automatic_outcome'] is False and path.read_bytes()==before


def test_camera_motion_alone_is_not_a_jump(tmp_path):
    video,path,settings=fixture_video(tmp_path,jump=False,camera=True)
    report=analyze_jumps(video,path,settings)
    assert report['processed_images']==90 and report['candidates']==[]


def test_loss_stops_without_reacquiring_a_different_player(tmp_path):
    video,path,settings=fixture_video(tmp_path,cut=40)
    report=analyze_jumps(video,path,settings)
    assert report['processed_images']==41 and report['tracks'][-1]['status']=='lost'
    assert report['candidates'][0]['right_truncated']


def test_cancel_produces_partial_report(tmp_path):
    video,path,settings=fixture_video(tmp_path)
    count=[0]
    report=analyze_jumps(video,path,settings,cancelled=lambda:count[0]>=30,progress=lambda n:count.__setitem__(0,n))
    assert report['processed_images']==30 and report['stop_reason']=='cancelled'


@pytest.mark.parametrize('change',[
    {'seed_image':True}, {'duration_s':100}, {'box':[0,0,1,1]}, {'box':[float('nan'),0,.2,.3]},
    {'player_id':'left'}, {'source_sha256':'wrong'}, {'seed_image':1000}])
def test_bad_tracking_settings_are_rejected(tmp_path,change):
    video,path,settings=fixture_video(tmp_path)
    with pytest.raises(ValueError):analyze_jumps(video,path,{**settings,**change})


def test_csv_time_mismatch_and_round_boundaries(tmp_path):
    video,path,settings=fixture_video(tmp_path)
    frames(path,[0]*90,{i:{'timestamp_s':round(i/30,3),'round_id':'2' if i>=30 else '1'} for i in range(90)})
    settings['source_sha256']=file_hash(path)
    assert analyze_jumps(video,path,settings)['requested_end_image']==29
    frames(path,[0]*90,{i:{'timestamp_s':i/30+.5} for i in range(90)})
    settings['source_sha256']=file_hash(path)
    with pytest.raises(ValueError,match='一致'):analyze_jumps(video,path,settings)


def test_jobs_persist_exports_and_reject_parallel_runs(tmp_path,monkeypatch):
    import sf6_analysis.jump_jobs as module
    video,path,settings=fixture_video(tmp_path)
    started=threading.Event();release=threading.Event()
    original=module.analyze_jumps
    def blocked(*args,**kwargs):
        started.set();assert release.wait(10)
        return original(*args,**kwargs)
    monkeypatch.setattr(module,'analyze_jumps',blocked)
    jobs=JumpJobs(tmp_path/'out');jobs.start(video,path,settings);assert started.wait(10)
    try:
        assert jobs.snapshot(path)['status']=='running'
        with pytest.raises(ValueError):jobs.start(video,path,settings)
    finally:release.set();jobs.join()
    result=jobs.snapshot(path)['result']
    assert result['candidates'][0]['candidate_id'].startswith(result['run_id'])
    assert list((tmp_path/'out').rglob('tracking.csv'))
    assert JumpJobs(tmp_path/'out').snapshot(path)['result']==result
