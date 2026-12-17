import copy
import csv
import json
import threading

import av
import cv2
import numpy as np
import pytest

from sf6_analysis.auto_antiair import infer_candidates, summarize, analyze_auto_antiair
from sf6_analysis.auto_antiair_jobs import AutoAntiairJobs
from sf6_analysis.provenance import file_hash
from test_display_updates import frames
from test_app import server, auth, request


def observations():
    tracks=[]
    for i in range(60):
        for p in ('p1','p2'):
            tracks.append(dict(image=i,time_s=i/60,player_id=p,status='tracked',reason=None,
                x=.25 if p=='p1' else .4,y=.4,width=.1,height=.4,
                lift=.4 if p=='p2' and 10<=i<46 else 0.,pose_motion=.3 if p=='p1' and 15<=i<=17 else 0.))
    valid={p:{i:True for i in range(60)} for p in ('p1','p2')}
    def e(id,p,field,i):return dict(evidence_id=id,player_id=p,field=field,image=i,time_s=i/60)
    evidence=[e('hp','p2','hp_ratio',20),e('damage','p1','damage_display',21)]
    return tracks,evidence,valid


def test_success_trade_beaten_and_ambiguous_contact_rules():
    tracks,evidence,valid=observations()
    c=infer_candidates(tracks,evidence,valid,16/9)[0]
    assert c['outcome']=='success_candidate' and c['attempt_image']==15 and c['actor_id']=='p1'
    assert c['evidence_ids']==['hp','damage']
    actor_hp=dict(evidence_id='actor',player_id='p1',field='hp_ratio',image=22,time_s=22/60)
    assert infer_candidates(tracks,[*evidence,actor_hp],valid,16/9)[0]['outcome']=='trade_candidate'
    assert infer_candidates(tracks,[actor_hp],valid,16/9)[0]['outcome']=='beaten_candidate'
    for ev in [evidence[:1],evidence[1:],[]]:
        assert infer_candidates(tracks,ev,valid,16/9)[0]['outcome']=='unknown'
    actor_hp['time_s']=.7
    assert infer_candidates(tracks,[*evidence,actor_hp],valid,16/9)[0]['outcome']=='unknown'


@pytest.mark.parametrize('case',['missing_hp','imprecise_action','no_action','partial','lost','outside_window'])
def test_insufficient_evidence_never_becomes_clean_success(case):
    tracks,evidence,valid=observations()
    if case=='missing_hp':valid['p1']={i:False for i in range(60)}
    if case in ('imprecise_action','no_action'):
        for t in tracks:
            if t['player_id']=='p1' and (case=='no_action' or t['image']!=15):t['pose_motion']=0
    if case=='partial':tracks=[t for t in tracks if t['image']<40]
    if case=='lost':next(t for t in tracks if t['player_id']=='p1' and t['image']==19)['status']='lost'
    if case=='outside_window':
        for e in evidence:e['time_s']=.99
    c=infer_candidates(tracks,evidence,valid,16/9)[0]
    assert c['outcome']=='unknown' and c['response']!='no_response'


def test_far_jump_and_p2_identity_and_metrics():
    tracks,evidence,valid=observations()
    for t in tracks:
        if t['player_id']=='p1':t['x']=-.4
    far=infer_candidates(tracks,evidence,valid,16/9)[0]
    assert far['outcome']=='excluded_candidate'
    tracks,evidence,valid=observations()
    for item in tracks+evidence:item['player_id']='p2' if item['player_id']=='p1' else 'p1'
    c=infer_candidates(tracks,evidence,valid,16/9)[0]
    assert c['actor_id']=='p2' and c['outcome']=='success_candidate'
    metrics=summarize([c]);assert metrics[0]['provisional_success_fraction'] is None
    assert metrics[1]['provisional_success_fraction']==1
    unknown={**c,'candidate_id':'unknown','outcome':'unknown'}
    r=summarize([c,unknown])[1]
    assert r['classified_fraction']==.5 and r['unknown_count']==1 and r['classified_ids']==[c['candidate_id']]


def test_grounded_rising_response_can_begin_before_jump_threshold():
    tracks,evidence,valid=observations()
    for t in tracks:
        if t['player_id']=='p1':
            t['pose_motion']=.3 if t['image'] in (8,9) else 0
            t['lift']=.25 if 9<=t['image']<=23 else 0
    c=next(c for c in infer_candidates(tracks,evidence,valid,16/9) if c['actor_id']=='p1')
    assert c['outcome']=='success_candidate'
    assert c['start_image']==c['attempt_image']==8 and c['jump_start_image']==10
    for e in evidence:e.update(image=9,time_s=9/60)
    c=next(c for c in infer_candidates(tracks,evidence,valid,16/9) if c['actor_id']=='p1')
    assert c['outcome']=='unknown'  # A grounded hit before the jump is not anti-air evidence.


def paired_video(tmp_path,cut=None,animated=True,camera=False,occlusions=(),replacement=False):
    rng=np.random.default_rng(12)
    background=rng.integers(60,150,(360,640,3),dtype=np.uint8)
    patches={p:rng.integers(0,255,(150,80,3),dtype=np.uint8) for p in ('p1','p2')}
    replacement_patch=rng.integers(0,255,(150,80,3),dtype=np.uint8)
    video=tmp_path/'pair.mkv'
    with av.open(str(video),'w') as output:
        stream=output.add_stream('ffv1',rate=30);stream.width=640;stream.height=360;stream.pix_fmt='bgr0'
        for i in range(90):
            image=background.copy();patch=patches['p1'].copy()
            if animated and 30<=i<=33:patch[20:110,8:24]=255 if i%2 else 0
            image[160:310,200:280]=patch
            if i in occlusions:image[160:310,200:280]=70
            if replacement and i>=23:image[160:310,200:280]=replacement_patch
            lift=round(70*np.sin(np.pi*(i-10)/60)) if 10<i<70 else 0
            image[160-lift:310-lift,350:430]=patches['p2']
            if camera:image=cv2.warpAffine(image,np.float32([[1,0,round(i*.3)],[0,1,round(i*.1)]]),(640,360))
            if cut is not None and i>=cut:image[:]=255
            for packet in stream.encode(av.VideoFrame.from_ndarray(image,format='bgr24')):output.mux(packet)
        for packet in stream.encode():output.mux(packet)
    path=frames(tmp_path/'frames.csv',[0]*35+[100]*55,{i:{'timestamp_s':round(i/30,3),
        'p1_hp_ratio':1,'p1_hp_status':'observed','p2_hp_ratio':1 if i<35 else .9,'p2_hp_status':'observed'} for i in range(90)})
    settings=dict(source_sha256=file_hash(path),seed_image=0,duration_s=3,both_grounded=True,
        boxes={'p1':[200/640,160/360,80/640,150/360],'p2':[350/640,160/360,80/640,150/360]})
    return video,path,settings


def test_video_to_automatic_success_and_export_jobs(tmp_path):
    video,path,settings=paired_video(tmp_path);before=path.read_bytes()
    report=analyze_auto_antiair(video,path,settings)
    assert report['automatic_outcome'] is True and report['review_status']=='unreviewed'
    assert report['shared_end_image']==89 and report['processed_images']==180
    assert report['tracking_coverage']['tracked_images']==90
    assert report['tracking_coverage']['untracked_images']==0
    assert report['tracking_coverage']['tracked_fraction']==1
    assert len(report['candidates'])==1
    c=report['candidates'][0]
    assert c['outcome']=='success_candidate',c
    assert 30<=c['attempt_image']<=32
    assert path.read_bytes()==before
    jobs=AutoAntiairJobs(tmp_path/'out');jobs.start(video,path,settings);jobs.join()
    saved=jobs.snapshot(path)['result'];assert saved['candidates'][0]['candidate_id'].startswith(saved['run_id'])
    assert saved['metrics'][0]['classified_ids']==[saved['candidates'][0]['candidate_id']]
    assert AutoAntiairJobs(tmp_path/'out').snapshot(path)['result']==saved
    assert len(list((tmp_path/'out').rglob('*.csv')))==4


def test_video_without_actor_action_and_cut_remain_unknown(tmp_path):
    video,path,settings=paired_video(tmp_path,animated=False)
    assert analyze_auto_antiair(video,path,settings)['candidates'][0]['outcome']=='unknown'
    video,path,settings=paired_video(tmp_path,cut=40)
    report=analyze_auto_antiair(video,path,settings)
    assert report['stop_reason']=='paired_tracking_lost_or_overlap'
    assert report['candidates'][0]['right_truncated'] and report['candidates'][0]['outcome']=='unknown'


def test_cancel_during_paired_tracking_never_infers_result(tmp_path):
    video,path,settings=paired_video(tmp_path);n=[0]
    r=analyze_auto_antiair(video,path,settings,cancelled=lambda:n[0]>=20,progress=lambda c:n.__setitem__(0,c))
    assert r['stop_reason']=='cancelled' and not r['candidates']
    assert r['tracking_coverage']['tracked_images']==10
    assert r['tracking_coverage']['untracked_images']==80


def test_cancel_before_seed_reports_zero_coverage_without_fake_locations(tmp_path):
    video,path,settings=paired_video(tmp_path)
    r=analyze_auto_antiair(video,path,settings,cancelled=lambda:True)
    assert r['stop_reason']=='cancelled' and not r['candidates']
    assert r['tracking_coverage']['tracked_fraction']==0
    assert r['tracking_coverage']['untracked_images']==90
    assert all(i['first_image'] is None and i['last_time_s'] is None for i in r['player_intervals'])


def test_one_player_loss_recovers_both_after_confirmation_and_preserves_gap(tmp_path,monkeypatch):
    from sf6_analysis.paired_tracking import MotionTracker
    video,path,settings=paired_video(tmp_path)
    original=MotionTracker.update;calls=[0]
    def update(self,*args,**kwargs):
        if self.box[0]<300:
            calls[0]+=1
            if calls[0]==20:return None,'player_tracking_lost'
        return original(self,*args,**kwargs)
    monkeypatch.setattr(MotionTracker,'update',update)
    report=analyze_auto_antiair(video,path,settings)
    assert report['shared_end_image']==89 and report['processed_images']==176
    assert report['player_stop_reasons']==['range_end','range_end']
    assert all(t['image'] not in (20,21) for t in report['tracks'])
    assert all(c['outcome']=='unknown' for c in report['candidates'])
    assert report['tracking_coverage']['tracked_images']==88
    assert report['tracking_coverage']['untracked_images']==2
    assert report['tracking_coverage']['tracked_fraction']==pytest.approx(88/90)
    gap=report['tracking_gaps'][0]
    assert gap['start_image']==20 and gap['resume_image']==22 and gap['end_image']==21
    assert gap['reasons']=={'p1':'player_tracking_lost','p2':'other_player_lost'}
    assert gap['outcome']=='recovered'
    assert [r['reacquired_images'] for r in report['player_intervals']]==[1,1]
    assert report['player_intervals'][0]['first_image']==0


def test_overlap_stops_paired_recognition_before_identity_ambiguity(tmp_path,monkeypatch):
    import sf6_analysis.auto_antiair as module
    video,path,settings=paired_video(tmp_path)
    tracks,_,_=observations()
    for t in tracks:
        if t['player_id']=='p2' and t['image']>=25:t['x']=.27
    def fake(video,path,config,**kwargs):
        return [dict(source_sha256=file_hash(path),video_sha256=file_hash(video),settings={'player_id':p},
            tracks=[t for t in tracks if t['player_id']==p],aspect_ratio=16/9,
            processed_images=60,requested_end_image=59,stop_reason='range_end',time_based=True) for p in ('p1','p2')]
    monkeypatch.setattr(module,'track_pair',fake)
    report=analyze_auto_antiair(video,path,settings)
    assert report['shared_end_image']==24 and report['stop_reason']=='paired_tracking_lost_or_overlap'
    assert all(t['image']<=24 for t in report['tracks'])
    assert report['candidates'][0]['outcome']=='unknown' and report['candidates'][0]['right_truncated']


def test_shared_camera_preserves_grounded_actor_and_one_decode(tmp_path,monkeypatch):
    import sf6_analysis.paired_tracking as module
    video,path,settings=paired_video(tmp_path,camera=True)
    original=module.VideoSource;opened=[]
    class CountedSource(original):
        def __init__(self,*args,**kwargs):opened.append(1);super().__init__(*args,**kwargs)
    monkeypatch.setattr(module,'VideoSource',CountedSource)
    report=analyze_auto_antiair(video,path,settings)
    assert len(opened)==1 and report['shared_end_image']==89
    p1=[t for t in report['tracks'] if t['player_id']=='p1']
    p2=[t for t in report['tracks'] if t['player_id']=='p2']
    assert max(abs(t['lift']) for t in p1)<.03
    assert [(t['camera_dx'],t['camera_dy']) for t in p1]==[(t['camera_dx'],t['camera_dy']) for t in p2]
    assert report['candidates'][0]['outcome']=='success_candidate'


@pytest.mark.parametrize('change',[{'both_grounded':False},{'duration_s':61},{'duration_s':True},
    {'boxes':{}},{'source_sha256':'other'},{'seed_image':True}])
def test_bad_settings_rejected(tmp_path,change):
    video,path,settings=paired_video(tmp_path)
    with pytest.raises(ValueError):analyze_auto_antiair(video,path,{**settings,**change})


def test_api_auth_isolation_cancel_and_exclusion(server,tmp_path,monkeypatch):
    import sf6_analysis.auto_antiair_jobs as module
    video,path,settings=paired_video(tmp_path);state=server.app_state;state.csv=path;state.video=video
    started=threading.Event();release=threading.Event();original=module.analyze_auto_antiair
    def blocked(*args,**kwargs):
        started.set();assert release.wait(10);return original(*args,**kwargs)
    monkeypatch.setattr(module,'analyze_auto_antiair',blocked)
    headers=auth(server);body=json.dumps(settings).encode()
    assert request(server,'POST','/api/auto-antiair',body)[0]==403
    assert request(server,'POST','/api/auto-antiair',body,headers)[0]==200
    assert started.wait(10)
    try:
        assert request(server,'POST','/api/auto-antiair',body,headers)[0]==400
        assert request(server,'POST','/api/jumps',body,headers)[0]==400
        assert request(server,'POST','/api/upload?kind=csv',path.read_bytes(),headers)[0]==400
        assert request(server,'POST','/api/auto-antiair/cancel',b'',headers)[0]==200
    finally:release.set();state.auto_antiair_jobs.join()
    r=json.loads(request(server,'GET','/api/auto-antiair',headers=headers)[1])
    assert r['status']=='cancelled'
    for name in ['candidates','metrics','tracking','evidence']:
        route='/api/auto-antiair-'+name+'.csv'
        assert request(server,'GET',route)[0]==403
        status,raw=request(server,'GET',route,headers=headers)
        assert status==200 and raw.startswith(b'\xef\xbb\xbf')
    assert request(server,'GET','/api/auto-antiair.json',headers=headers)[0]==200
    state.csv=frames(tmp_path/'other.csv',[0]*10)
    assert json.loads(request(server,'GET','/api/auto-antiair',headers=headers)[1])['result'] is None
