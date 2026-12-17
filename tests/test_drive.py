import csv
import json
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import av
import cv2
import numpy as np
import pytest

from sf6_analysis.config import load_config, ConfigError
from sf6_analysis.io.export import RunWriter
from sf6_analysis.io.video_source import Timeline
from sf6_analysis.models import Observation, FRAME_COLUMNS
from sf6_analysis.normalizer import complete_observations, drive_observations
from sf6_analysis.pipeline import run_analysis
from sf6_analysis.profiles import load_profile
from sf6_analysis.recognizers.drive import DriveRecognizer, DriveMeasurement
from sf6_analysis.recognizers.drive_state import DriveStateTracker


@pytest.fixture(params=['cells_v1', 'cells_v2'])
def profile(tmp_path, request):
    fields = {}
    for player, left, direction in [('p1', 10, 'right_to_left'), ('p2', 210, 'left_to_right')]:
        cells = [[left+i*24, left+i*24+20] for i in range(6)]
        fields[player+'_drive'] = {'rect':[left,10,left+140,34], 'direction':direction,
            'drive_model':{'version':'cells_v1', 'normal_rows':[[y,cells] for y in (20,21,22)],
                'burnout_rows':[[y,[[left,left+140]]] for y in (20,21,22)], 'burnout_border_rows':[18,25],
                'filled_hsv':[[30,150,100,65,255,255]], 'empty_hsv':[[0,0,0,179,255,90]],
                'recovery_hsv':[[0,0,120,179,50,210]], 'burnout_empty_hsv':[[0,0,0,179,255,90]],
                'silver_border_hsv':[[0,0,220,179,40,255]],'min_border':.9,'min_recovery':.06,'max_gap_active':.8,
                'max_gap_brightness_ratio':.9,
                'max_unknown':.02,'max_misfit':.01,'max_uncertainty':.01,'max_row_spread':.02}}
        if request.param == 'cells_v2':
            model = fields[player+'_drive']['drive_model']
            model.update(version='cells_v2', boundary_noise_px=3, max_stock_uncertainty=.16)
            model['filled_hsv'] = [[10,170,75,65,255,255]]
            model['empty_hsv'] = [[0,0,0,179,255,55],[0,0,56,179,150,145]]
    path = tmp_path/'drive_profile.json'
    path.write_text(json.dumps({'schema_version':'1.0','profile_id':'synthetic_drive','profile_version':'1',
                               'base_resolution':[360,64], 'fields':fields}),encoding='utf-8')
    return load_profile(path)


def picture(stocks=6, recovery=None):
    image = np.zeros((64,360,3),dtype=np.uint8)
    for player,left in [('p1',10),('p2',210)]:
        if recovery is None:
            for i in range(6):
                cell = 5-i if player=='p1' else i
                count = round(min(1,max(0,stocks-i))*20)
                start = left+cell*24+(20-count if player=='p1' else 0)
                image[20:23,start:start+count] = (0,220,110)
        else:
            count = round(recovery*140)
            start = left+140-count if player=='p1' else left
            image[20:23,start:start+count] = 160
            image[18,start:start+count] = 255
            image[25,start:start+count] = 255
    return image


@pytest.mark.parametrize('stocks',[6,3,2.5,.5,5.95])
def test_six_cells_fractional_quantity_both_directions(profile,stocks):
    r = DriveRecognizer(profile)
    for player in ('p1','p2'):
        measured = r.recognize(picture(stocks),player)
        assert measured.state=='normal' and measured.stocks==pytest.approx(stocks)
        assert measured.recovery is None


@pytest.mark.parametrize('recovery',[.2,.5,1])
def test_burnout_recovery_is_never_available_stocks(profile,recovery):
    for player in ('p1','p2'):
        measured = DriveRecognizer(profile).recognize(picture(recovery=recovery),player)
        assert measured.state=='burnout' and measured.stocks==0 and measured.recovery==pytest.approx(recovery)
        obs,_ = drive_observations(0,player,measured)
        values=complete_observations(0,obs)
        assert values[player,'drive_stocks'].status=='derived'


@pytest.mark.parametrize('condition',['black','occlusion','fragmented','row_disagreement','no_gaps','missing_border','tiny_recovery'])
def test_ambiguous_images_do_not_become_normal_zero_or_burnout(profile,condition):
    image=picture(3)
    if condition=='black': image[:]=0
    if condition=='occlusion': image[20:23,110:120]=(255,0,0)
    if condition=='fragmented': image[20:23,10:30]=(0,220,110)
    if condition=='row_disagreement': image[20,82:102]=0
    if condition=='no_gaps': image[20:23,10:150]=(0,220,110)
    if condition=='missing_border': image=picture(recovery=.5);image[25]=0
    if condition=='tiny_recovery': image=picture(recovery=.02)
    measured=DriveRecognizer(profile).recognize(image,'p1')
    assert measured.state is None and measured.stocks is None and measured.recovery is None
    assert measured.evidence['normal_rows']


def test_profile_mismatch_corrupt_and_excluded_phase(profile):
    r=DriveRecognizer(profile)
    assert r.recognize(picture()[:32],'p1').reason=='profile_mismatch'
    assert r.recognize(picture(),'p1',corrupt=True).reason=='decode_error'
    assert r.recognize(picture(),'p1',phase='menu').reason=='phase_excluded'


def test_colored_bloom_gap_requires_brightness_contrast(profile):
    image=picture()
    for left in (10,210):
        for i in range(5): image[20:23,left+i*24+20:left+i*24+24]=(0,180,90)
    assert DriveRecognizer(profile).recognize(image,'p1').stocks==6
    image[20:23,10:150]=(0,220,110)
    assert DriveRecognizer(profile).recognize(image,'p1').stocks is None


def test_local_two_pixel_boundary_retains_quantity_without_imputation(profile):
    image=picture(2.5)
    image[20:23,91:93]=(200,0,200)
    image[20:23,267:269]=(200,0,200)
    for player in ('p1','p2'):
        measured=DriveRecognizer(profile).recognize(image,player)
        if profile.data['fields'][player+'_drive']['drive_model']['version']=='cells_v1':
            assert measured.stocks is None
        else:
            assert measured.stocks==pytest.approx(2.5)
            obs,_=drive_observations(0,player,measured)
            assert all(o.method=='drive_cells_v2' for o in obs)


@pytest.mark.parametrize('condition',['interior_unknown','wide_boundary','multiple_boundaries'])
def test_uncertainty_tolerance_does_not_accept_occlusion(profile,condition):
    image=picture(2.5)
    if condition=='interior_unknown': image[20:23,139:141]=(200,0,200)
    if condition=='wide_boundary': image[20:23,90:94]=(200,0,200)
    if condition=='multiple_boundaries':
        image[20:23,91:93]=(200,0,200)
        image[20:23,124:126]=(200,0,200)
    assert DriveRecognizer(profile).recognize(image,'p1').stocks is None


def test_one_bloomed_separator_needs_four_other_supported_separators(profile):
    image=picture(6)
    image[20:23,30:34]=(0,220,110)
    measured=DriveRecognizer(profile).recognize(image,'p1')
    if profile.data['fields']['p1_drive']['drive_model']['version']=='cells_v2':
        assert measured.stocks==6
    else:
        assert measured.stocks is None
    image[20:23,54:58]=(0,220,110)
    assert DriveRecognizer(profile).recognize(image,'p1').stocks is None


def test_small_interior_noise_preserves_strict_cell_acceptance(profile):
    model=profile.data['fields']['p1_drive']['drive_model']
    model.update(max_unknown=.05,max_uncertainty=.04)
    image=picture(3)
    image[20:23,139]=(200,0,200)
    assert DriveRecognizer(profile).recognize(image,'p1').stocks==3
    # More interior noise must not use the relaxed boundary allowance.
    image[20:23,140]=(200,0,200)
    assert DriveRecognizer(profile).recognize(image,'p1').stocks is None


@pytest.mark.parametrize('hue,value',[(22,210),(18,88)])
def test_orange_normal_gauge_is_not_burnout(profile,hue,value):
    image=picture(3.5)
    orange=cv2.cvtColor(np.uint8([[[hue,240,value]]]),cv2.COLOR_HSV2BGR)[0,0]
    image[image[:,:,1]>0]=orange
    for player in ('p1','p2'):
        measured=DriveRecognizer(profile).recognize(image,player)
        if profile.data['fields'][player+'_drive']['drive_model']['version']=='cells_v2':
            assert measured.stocks==pytest.approx(3.5) and measured.state=='normal'
        else:
            assert measured.stocks is None


@pytest.mark.parametrize('key,value',[('boundary_noise_px',4),('boundary_noise_px',True),
                                     ('max_stock_uncertainty',.3),('max_stock_uncertainty',0)])
def test_v2_rejects_unbounded_tolerance(profile,key,value):
    m=profile.data['fields']['p1_drive']['drive_model']
    m.update(version='cells_v2',boundary_noise_px=3,max_stock_uncertainty=.16)
    m[key]=value
    with pytest.raises(ValueError): DriveRecognizer(profile)


def test_real_hud_boundary_orange_bloom_and_occlusion_regressions():
    root=Path(__file__).resolve().parents[1]
    fixtures=root/'tests/fixtures/drive_v2'
    if not fixtures.exists():
        pytest.skip("Local HUD captures are not distributed")
    labels=json.loads((fixtures/'labels.json').read_text())
    recognizer=DriveRecognizer(load_profile(root/'profiles/replay_match_hud_1080p60.json'))
    left,top,right,bottom=labels['crop']
    for label in labels['labels']:
        image=np.zeros((1080,1920,3),dtype=np.uint8)
        image[top:bottom,left:right]=cv2.imread(str(fixtures/f"{label['image']}.png"))
        measured=recognizer.recognize(image,label['player'])
        if label.get('reject'):
            assert measured.stocks is None, label
        else:
            lo,hi=label['range']
            assert measured.stocks is not None and lo<=measured.stocks<=hi, label
            assert measured.state=='normal' and measured.recovery is None


@pytest.mark.parametrize('bad',['cells','duplicate_row','overlap','outside','colors','threshold','border','scaling'])
def test_rejects_invalid_calibration(profile,bad):
    m=profile.data['fields']['p1_drive']['drive_model']
    if bad=='cells': m['normal_rows'][0][1]=m['normal_rows'][0][1][:5]
    if bad=='duplicate_row': m['normal_rows'][1]=m['normal_rows'][0]
    if bad=='overlap': m['normal_rows'][0][1][1]=m['normal_rows'][0][1][0]
    if bad=='outside': m['burnout_rows'][0]=[20,[[0,150]]]
    if bad=='colors': m['filled_hsv']=[[0,0,0,200,255,255]]
    if bad=='threshold': m['max_misfit']=.5
    if bad=='border': m['burnout_border_rows']=[20,25]
    if bad=='scaling': profile.data['allow_uniform_scaling']=True
    with pytest.raises(ValueError): DriveRecognizer(profile)


def measurement(state):
    return DriveMeasurement(3 if state=='normal' else 0 if state else None,state,.3 if state=='burnout' else None,
                            1,True,None if state else 'hidden',{})


def test_temporal_confirmation_gaps_and_transition_intervals():
    tracker=DriveStateTracker(); timeline=Timeline(); values=[]; events=[]
    for i,state in enumerate(['normal']*3+[None]*2+['burnout']*3+['normal']*3):
        frame=timeline.observe(i,i,Fraction(1,60))
        m,event=tracker.update(frame,'p1',measurement(state));values.append(m.state)
        if event:events.append((event,m.evidence))
    assert values==[None,None,'normal',None,None,None,None,'burnout',None,None,'normal']
    assert [e[0]['event_type'] for e in events]==['burnout_start','burnout_end']
    assert events[0][0]['start_video_frame_index']==5 and events[0][0]['end_video_frame_index']==7
    assert events[0][0]['boundary_status']=='unresolved'
    assert events[0][1]['state_confirmation']['last_previous_state_index']==2
    assert events[0][1]['state_confirmation']['missing_between_states'] is True


def test_single_image_burnout_flash_does_not_change_state():
    tracker=DriveStateTracker();timeline=Timeline();events=[];states=[]
    for i,state in enumerate(['normal']*3+['burnout']+['normal']*3):
        m,event=tracker.update(timeline.observe(i,i,Fraction(1,60)),'p1',measurement(state))
        states.append(m.state);events.append(event)
    assert states==[None,None,'normal',None,None,None,'normal']
    assert not any(events)


@pytest.mark.parametrize('boundary',['segment','round','pts_gap','timing','scene','corrupt','menu','skipped_index'])
def test_never_emits_transition_across_boundaries(boundary):
    tracker=DriveStateTracker();timeline=Timeline()
    for i in range(3): tracker.update(timeline.observe(i,i,Fraction(1,60)),'p1',measurement('normal'))
    for i in range(3,6):
        frame=timeline.observe(i,i,Fraction(1,60))
        if boundary=='segment':frame=replace(frame,segment_id=2)
        if boundary=='round':frame=replace(frame,round_id=2)
        if i==3:
            if boundary=='pts_gap':frame=replace(frame,delta_pts_s=Fraction(1,2))
            if boundary=='timing':frame=replace(frame,timing_flags=('nonincreasing_pts',))
            if boundary=='scene':frame=replace(frame,scene_flags=('scene_change_candidate',))
            if boundary=='corrupt':frame=replace(frame,is_corrupt=True)
            if boundary=='menu':frame=replace(frame,phase='menu')
            if boundary=='skipped_index':frame=replace(frame,video_frame_index=10)
        _,event=tracker.update(frame,'p1',measurement('burnout'))
        assert event is None


@pytest.mark.parametrize('state,stocks,recovery',[(None,3,None),('normal',2,.5),('burnout',2,.5),('burnout',None,.5)])
def test_normalizer_rejects_inconsistent_drive_values(state,stocks,recovery):
    obs=[Observation(0,'p1',f,value=v,status='estimated',reason=None) for f,v in
         [('drive_state',state),('drive_stocks',stocks),('burnout_recovery_ratio',recovery)] if v is not None]
    with pytest.raises(ValueError):complete_observations(0,obs)


def read_csv(directory,name):
    with (directory/(name+'.csv')).open(encoding='utf-8',newline='') as f:return list(csv.DictReader(f))


def test_lossless_video_pipeline_events_and_csv_contract(profile,tmp_path):
    video=tmp_path/'drive.mkv'
    pictures=[picture(6)]*4+[picture(recovery=.5)]*4+[picture(3.5)]*4
    with av.open(str(video),'w') as container:
        stream=container.add_stream('ffv1',rate=60);stream.width=360;stream.height=64;stream.pix_fmt='bgr0'
        for image in pictures:
            frame=av.VideoFrame.from_ndarray(image,format='bgr24')
            for packet in stream.encode(frame):container.mux(packet)
        for packet in stream.encode():container.mux(packet)
    cfg={'config_version':'2.0','match_id':'drive_synthetic','input':{'video':str(video)},
         'output':{'root':str(tmp_path/'runs')},'hud_profile':str(profile.path),
         'analysis':{'stage':'hud','recognizers':['drive']}}
    path=tmp_path/'config.json';path.write_text(json.dumps(cfg),encoding='utf-8')
    result=run_analysis(load_config(path,tmp_path));assert result['run_status']=='complete'
    out=Path(result['run_dir']);frames=read_csv(out,'frames');events=read_csv(out,'events')
    assert len(frames)==12 and list(frames[0])==FRAME_COLUMNS
    assert frames[2]['p1_drive_stocks']=='6.0' and frames[2]['frame_quality']=='ok'
    assert frames[6]['p1_drive_stocks']=='0.0' and frames[6]['p1_burnout_recovery_ratio']=='0.5'
    assert frames[10]['p1_drive_stocks']=='3.5' and frames[10]['p1_hp_ratio']==''
    assert len(events)==4 and [e['event_type'] for e in events]==['burnout_start']*2+['burnout_end']*2
    assert all(e['boundary_status']=='unresolved' and not e['start_game_frame_index'] for e in events)
    metadata=json.loads((out/'metadata.json').read_text())
    assert metadata['files']['events']['rows']==4 and metadata['files']['events']['sha256']
    assert len(read_csv(out,'recognition_evidence'))==24
    # Score every image against generation parameters, including confirmation latency.
    from sf6_analysis.evaluation.dataset import Dataset, extract_labels, LABEL_COLUMNS
    from sf6_analysis.evaluation.scoring import evaluate
    from sf6_analysis.provenance import file_hash
    manifest=tmp_path/'manifest.json'
    manifest.write_text(json.dumps({'schema_version':'1.0','dataset_id':'synthetic_drive',
        'samples':[{'sample_id':'drive_fixture','video':str(video),'sha256':file_hash(video),
                    'source_group':'synthetic','split':'development'}]}),encoding='utf-8')
    dataset=Dataset(manifest);package=tmp_path/'labels'
    extract_labels(dataset,'drive_fixture',package,list(range(12)),['drive_stocks','drive_state'])
    with (package/'labels.csv').open(newline='') as f: labels=list(csv.DictReader(f))
    for row in labels:
        index=int(row['video_frame_index']); state='burnout' if 4<=index<8 else 'normal'
        quantity=6 if index<4 else 0 if index<8 else 3.5
        row.update(reviewed='true',visible='true',readable='true',
                   value=state if row['field']=='drive_state' else str(quantity),
                   condition='synthetic_known_state',note='Ground truth from generation parameters, not predictions')
    with (package/'labels.csv').open('w',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=LABEL_COLUMNS);writer.writeheader();writer.writerows(labels)
    scored=evaluate(dataset,'drive_fixture',package/'labels.csv',out,tmp_path/'evaluation.json')
    for metric in scored['metrics']:
        if metric['condition']=='all':
            assert metric['coverage']==.5 and metric['accuracy_on_adopted']==1
    cfg['input'].update(start_video_frame_index=4,end_video_frame_index=7)
    path.write_text(json.dumps(cfg),encoding='utf-8')
    subset=run_analysis(load_config(path,tmp_path))
    assert subset['run_status']=='complete' and read_csv(Path(subset['run_dir']),'events')==[]
    partial=run_analysis(load_config(path,tmp_path),max_frames=2)
    assert partial['run_status']=='partial' and (Path(partial['run_dir'])/'events.csv.partial').exists()


def test_event_write_failure_rolls_back_all_tables(tmp_path,monkeypatch):
    writer=RunWriter(tmp_path,'rollback',{'pipeline_stage':'hud','capabilities':{'events':'burnout_transitions_only'}})
    tracker=DriveStateTracker();timeline=Timeline()
    for i in range(5):
        f=timeline.observe(i,i,Fraction(1,60));m,event=tracker.update(f,'p1',measurement('normal' if i<3 else 'burnout'))
        obs,proof=drive_observations(i,'p1',m);writer.write_frame(f,obs,[proof])
    original=writer._write
    def fail(table,row):
        original(table,row)
        if table=='events':raise OSError('disk failure')
    monkeypatch.setattr(writer,'_write',fail)
    f=timeline.observe(5,5,Fraction(1,60));m,event=tracker.update(f,'p1',measurement('burnout'))
    obs,proof=drive_observations(5,'p1',m)
    with pytest.raises(OSError):writer.write_frame(f,obs,[proof],[event])
    monkeypatch.setattr(writer,'_write',original)
    result=writer.finish('partial','disk_failure',None,{})
    assert result['run_status']=='partial' and result['frames']==5 and writer.counts['events']==0


@pytest.mark.parametrize('recognizers',[[],['drive','drive'],['damage'],['hp',{}],'drive'])
def test_invalid_recognizer_selections_rejected(profile,tmp_path,recognizers):
    cfg={'config_version':'2.0','match_id':'bad','input':{'video':str(profile.path)},
         'analysis':{'stage':'hud','recognizers':recognizers},'hud_profile':str(profile.path)}
    path=tmp_path/'config.json';path.write_text(json.dumps(cfg),encoding='utf-8')
    with pytest.raises(ConfigError):load_config(path,tmp_path)
