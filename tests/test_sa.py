import csv
import json
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import av
import cv2
import numpy as np
import pytest

from sf6_analysis.config import load_config
from sf6_analysis.io.video_source import Timeline
from sf6_analysis.models import Observation
from sf6_analysis.normalizer import complete_observations, sa_observations
from sf6_analysis.pipeline import run_analysis
from sf6_analysis.profiles import load_profile
from sf6_analysis.recognizers.sa import SaRecognizer, SaContinuity


def glyph(level):
    image=np.zeros((32,24),dtype=np.uint8)
    cv2.putText(image,str(level),(3,26),cv2.FONT_HERSHEY_SIMPLEX,.8,255,2,cv2.LINE_8)
    return image


@pytest.fixture
def profile(tmp_path):
    fields={}
    for player,offset in [('p1',0),('p2',160)]:
        templates={}
        for level in range(4):
            path=tmp_path/f'{player}_{level}.png';cv2.imwrite(str(path),glyph(level));templates[str(level)]=[path.name]
        fields[player+'_sa']={'rect':[offset+4,4,offset+144,75], 'direction':'left_to_right' if player=='p1' else 'right_to_left',
            'sa_model':{'version':'digit_bar_v1','level_rect':[offset+8,8,offset+32,40],
                'digit_hsv':[[0,0,210,179,70,255]], 'level_templates':templates,
                'min_level_score':.92,'min_level_margin':.06,'bar_model':{
                    'version':'scanline_v1','scanlines':[[y,offset+40,offset+140] for y in [52,53,54]],
                    'border_rects':[[offset+40,48,offset+140,50],[offset+40,60,offset+140,62]],
                    'current_hsv':[[145,100,100,179,255,255]] if player=='p1' else [[90,100,100,130,255,255]],
                    'depleted_hsv':[[0,0,0,179,255,50]],'border_hsv':[[0,0,220,179,40,255]],
                    'min_border_fraction':.97,'max_unknown_fraction':.02,'max_misfit_fraction':.01,
                    'max_boundary_uncertainty':.01,'max_row_spread':.02}}}
    path=tmp_path/'profile.json';path.write_text(json.dumps({'schema_version':'1.0','profile_id':'synthetic_sa',
        'profile_version':'1','base_resolution':[320,80],'fields':fields}),encoding='utf-8')
    return load_profile(path)


def picture(level,ratio):
    image=np.zeros((80,320,3),dtype=np.uint8)
    for player,offset,color in [('p1',0,(110,0,220)),('p2',160,(220,110,0))]:
        if level is not None: image[8:40,offset+8:offset+32]=glyph(level)[:,:,None]
        if ratio is not None:
            image[48:50,offset+40:offset+140]=255;image[60:62,offset+40:offset+140]=255
            count=round(ratio*100);left=offset+40 if player=='p1' else offset+140-count
            image[52:55,left:left+count]=color
    return image


@pytest.mark.parametrize('level,ratio',[(0,0),(0,.01),(1,.5),(2,.99),(3,1)])
def test_components_and_maximum_both_players(profile,level,ratio):
    r=SaRecognizer(profile)
    for player in ('p1','p2'):
        m=r.recognize(picture(level,ratio),player)
        assert m.level==level and m.partial==(0 if level==3 else ratio)
        obs,_=sa_observations(0,player,m);values=complete_observations(0,obs)
        assert values[player,'sa_stocks'].value==(3 if level==3 else level+ratio)
        assert values[player,'sa_level'].status=='observed'


@pytest.mark.parametrize('level,ratio',[(None,.5),(1,None),(3,None),(None,None)])
def test_one_component_missing_does_not_erase_other(profile,level,ratio):
    m=SaRecognizer(profile).recognize(picture(level,ratio),'p1')
    assert m.level==level and m.partial==(0 if level==3 else ratio)
    obs,_=sa_observations(0,'p1',m);values=complete_observations(0,obs)
    assert values['p1','sa_stocks'].value==(3 if level==3 else None)


@pytest.mark.parametrize('level,ratio',[(0,1),(1,1),(2,1),(3,.5),(3,0)])
def test_rollover_or_contradictory_components_preserve_evidence(profile,level,ratio):
    m=SaRecognizer(profile).recognize(picture(level,ratio),'p1')
    obs,_=sa_observations(0,'p1',m);values=complete_observations(0,obs)
    assert values['p1','sa_level'].value==level and values['p1','sa_stocks'].value is None
    assert m.evidence['bar_raw_ratio']==ratio
    assert m.total_reason in ('sa_rollover_unresolved','sa_components_conflict')


@pytest.mark.parametrize('damage',['cut_digit','obscure_bar','missing_border','fragmented_bar','row_disagreement','white_screen'])
def test_obscured_or_invalid_shape_not_adopted(profile,damage):
    image=picture(2,.5)
    if damage=='cut_digit':image[8:25,8:32]=0
    if damage=='obscure_bar':image[52:55,60:80]=(0,255,0)
    if damage=='missing_border':image[48:50]=0
    if damage=='fragmented_bar':image[52:55,120:140]=(110,0,220)
    if damage=='row_disagreement':image[52,90:110]=(110,0,220)
    if damage=='white_screen':image[:]=255
    m=SaRecognizer(profile).recognize(image,'p1')
    if damage in ('cut_digit','white_screen'):assert m.level is None
    else:assert m.level==2 and m.partial is None


def test_close_digit_candidates_are_rejected(profile):
    model=profile.data['fields']['p1_sa']['sa_model']
    model['level_templates']['1']=model['level_templates']['2']
    m=SaRecognizer(profile).recognize(picture(2,.5),'p1')
    assert m.level is None and m.partial==.5 and m.evidence['level_margin']==0


def test_unusable_source_keeps_all_components_missing(profile):
    r=SaRecognizer(profile)
    for image,kwargs,reason in [(None,{},'profile_mismatch'),(picture(1,.5),{'corrupt':True},'decode_error'),
                                (picture(1,.5),{'phase':'intro'},'phase_excluded')]:
        m=r.recognize(image,'p1',**kwargs)
        assert m.level is None and m.partial is None and m.level_reason==reason


@pytest.mark.parametrize('bad',['blank','wrong_size','nonbinary','clipped'])
def test_template_image_validation(profile,bad):
    path=profile.path.parent/'p1_0.png';mask=glyph(0)
    if bad=='blank':mask[:]=0
    if bad=='wrong_size':mask=mask[:20]
    if bad=='nonbinary':mask[10,10]=127
    if bad=='clipped':mask[0,10]=255
    cv2.imwrite(str(path),mask)
    with pytest.raises(ValueError):SaRecognizer(profile)


@pytest.mark.parametrize('bad',['missing_level','missing_asset','loose_score','loose_margin','bad_hsv','outside','bar','scaling'])
def test_invalid_profile_fails_before_run(profile,bad):
    m=profile.data['fields']['p1_sa']['sa_model']
    if bad=='missing_level':del m['level_templates']['0']
    if bad=='missing_asset':m['level_templates']['0']=['absent.png']
    if bad=='loose_score':m['min_level_score']=.2
    if bad=='loose_margin':m['min_level_margin']=0
    if bad=='bad_hsv':m['digit_hsv']=[[0,0,0,180,255,255]]
    if bad=='outside':m['level_rect']=[0,0,24,32]
    if bad=='bar':m['bar_model']['scanlines'][0]=[52,0,140]
    if bad=='scaling':profile.data['allow_uniform_scaling']=True
    with pytest.raises((ValueError,OSError)):SaRecognizer(profile)


@pytest.mark.parametrize('level,partial,total',[(None,.5,1.5),(1,None,1),(2,.5,2.6),(3,.5,None),(3,None,3),(1,1,2)])
def test_normalizer_rejects_inconsistent_arithmetic(level,partial,total):
    obs=[Observation(0,'p1',f,value=v,status='derived',reason=None) for f,v in
         [('sa_level',level),('sa_partial_ratio',partial),('sa_stocks',total)] if v is not None]
    with pytest.raises(ValueError):complete_observations(0,obs)


def test_continuity_does_not_impute_and_recovers_after_spend(profile):
    r=SaRecognizer(profile);guard=SaContinuity();timeline=Timeline();totals=[];levels=[]
    for i,(level,ratio) in enumerate([(2,.5),(2,.6),(0,.1),(0,.2),(None,.3),(0,.4),(0,.5),(3,1),(3,1)]):
        m=r.recognize(picture(level,ratio),'p1');m=guard.update(timeline.observe(i,i,Fraction(1,60)),'p1',m)
        obs,_=sa_observations(i,'p1',m);v=complete_observations(i,obs)
        totals.append(v['p1','sa_stocks'].value);levels.append(v['p1','sa_level'].value)
    assert totals==[None,2.6,None,.2,None,None,.5,None,3]
    assert levels==[2,2,0,0,None,0,0,3,3]


@pytest.mark.parametrize('boundary',['segment','round','gap','flags','scene','index'])
def test_continuity_resets_at_boundaries(profile,boundary):
    r=SaRecognizer(profile);guard=SaContinuity();timeline=Timeline();m=r.recognize(picture(1,.5),'p1')
    guard.update(timeline.observe(0,0,Fraction(1,60)),'p1',m)
    frame=timeline.observe(1,1,Fraction(1,60))
    if boundary=='segment':frame=replace(frame,segment_id=2)
    if boundary=='round':frame=replace(frame,round_id=2)
    if boundary=='gap':frame=replace(frame,delta_pts_s=Fraction(1,2))
    if boundary=='flags':frame=replace(frame,timing_flags=('nonincreasing_pts',))
    if boundary=='scene':frame=replace(frame,scene_flags=('scene_change_candidate',))
    if boundary=='index':frame=replace(frame,video_frame_index=3)
    assert guard.update(frame,'p1',m).total_reason=='sa_level_continuity_pending'


@pytest.mark.parametrize('excluded',['corrupt','timing','menu','round_end'])
def test_invalid_previous_image_cannot_confirm_current_total(profile,excluded):
    r=SaRecognizer(profile);guard=SaContinuity();timeline=Timeline();m=r.recognize(picture(1,.5),'p1')
    f=timeline.observe(0,0,Fraction(1,60))
    if excluded=='corrupt':f=replace(f,is_corrupt=True)
    elif excluded=='timing':f=replace(f,timing_flags=('missing_pts',))
    else:f=replace(f,phase=excluded)
    guard.update(f,'p1',m)
    assert guard.update(timeline.observe(1,1,Fraction(1,60)),'p1',m).total_reason=='sa_level_continuity_pending'


def test_decode_to_csv_components_totals_and_asset_hashes(profile,tmp_path):
    video=tmp_path/'sa.mkv';truth=[(1,.5),(1,.5),(0,0),(0,0),(3,1),(3,1),(None,.5)]
    with av.open(str(video),'w') as c:
        s=c.add_stream('ffv1',rate=60);s.width=320;s.height=80;s.pix_fmt='bgr0'
        for level,ratio in truth:
            for packet in s.encode(av.VideoFrame.from_ndarray(picture(level,ratio),format='bgr24')):c.mux(packet)
        for packet in s.encode():c.mux(packet)
    cfg={'config_version':'2.0','match_id':'sa_fixture','input':{'video':str(video)},'output':{'root':str(tmp_path/'runs')},
         'hud_profile':str(profile.path),'analysis':{'stage':'hud','recognizers':['sa']}}
    path=tmp_path/'config.json';path.write_text(json.dumps(cfg),encoding='utf-8')
    result=run_analysis(load_config(path,tmp_path));assert result['run_status']=='complete'
    out=Path(result['run_dir'])
    with (out/'frames.csv').open(newline='') as f:rows=list(csv.DictReader(f))
    assert len(rows)==7
    assert [r['p1_sa_stocks'] for r in rows]==['','1.5','','0.0','','3.0','']
    assert rows[-1]['p1_sa_partial_ratio']=='0.5' and rows[1]['frame_quality']=='ok'
    assert rows[1]['p1_drive_stocks']=='' and rows[1]['p1_hp_ratio']==''
    metadata=json.loads((out/'metadata.json').read_text())
    assert len(metadata['sa_recognizer']['templates'])==8
    assert all(t['sha256'] for t in metadata['sa_recognizer']['templates'])
    assert metadata['files']['recognition_evidence']['rows']==14
    from sf6_analysis.evaluation.dataset import Dataset, extract_labels, LABEL_COLUMNS
    from sf6_analysis.evaluation.scoring import evaluate
    from sf6_analysis.provenance import file_hash
    manifest=tmp_path/'manifest.json'
    manifest.write_text(json.dumps({'schema_version':'1.0','dataset_id':'synthetic_sa',
        'samples':[{'sample_id':'sa_fixture','video':str(video),'sha256':file_hash(video),
                    'source_group':'synthetic','split':'development'}]}),encoding='utf-8')
    dataset=Dataset(manifest);package=tmp_path/'labels'
    extract_labels(dataset,'sa_fixture',package,list(range(7)),['sa_level','sa_partial_ratio','sa_stocks'])
    with (package/'labels.csv').open(newline='') as f:labels=list(csv.DictReader(f))
    for row in labels:
        level,ratio=truth[int(row['video_frame_index'])];part=0 if level==3 else ratio
        value={'sa_level':level,'sa_partial_ratio':part,'sa_stocks':None if level is None else level+part}[row['field']]
        row.update(reviewed='true',readable='false' if value is None else 'true',visible='false' if value is None else 'true',
                   value='' if value is None else str(value),condition='synthetic_known_components',
                   note='Ground truth from generation parameters, not predictions')
    with (package/'labels.csv').open('w',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=LABEL_COLUMNS);writer.writeheader();writer.writerows(labels)
    scored=evaluate(dataset,'sa_fixture',package/'labels.csv',out,tmp_path/'evaluation.json')
    for metric in scored['metrics']:
        if metric['condition']=='all':
            assert metric['accuracy_on_adopted']==1
            assert metric['coverage']==(.5 if metric['field']=='sa_stocks' else 1)
    partial=run_analysis(load_config(path,tmp_path),max_frames=2)
    assert partial['run_status']=='partial'
