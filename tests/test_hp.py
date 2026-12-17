import csv
import json
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import av
import numpy as np
import pytest

from sf6_analysis.config import load_config, ConfigError
from sf6_analysis.io.export import RunWriter
from sf6_analysis.io.video_source import Timeline
from sf6_analysis.models import Observation, FRAME_COLUMNS
from sf6_analysis.normalizer import complete_observations, hp_observations, number_observation
from sf6_analysis.pipeline import run_analysis
from sf6_analysis.profiles import load_profile
from sf6_analysis.recognizers.hp import HpRecognizer
from sf6_analysis.template_digits import DigitTemplateSet, TemplateDigitRecognizer, DigitMatch, NumberObservation


@pytest.fixture
def hp_profile(tmp_path):
    fields = {}
    for side, left, direction, hsv in [('p1', 4, 'right_to_left', [[0, 150, 100, 10, 255, 255]]),
                                      ('p2', 152, 'left_to_right', [[110, 150, 100, 130, 255, 255]])]:
        fields[side+'_hp'] = {'rect': [left, 16, left+100, 29], 'direction': direction, 'hp_model': {
            'version': 'scanline_v1', 'scanlines': [[y, left, left+100] for y in (20, 21, 22)],
            'border_rects': [[left, 16, left+100, 18], [left, 27, left+100, 29]],
            'current_hsv': hsv, 'depleted_hsv': [[20, 100, 70, 40, 255, 255], [0, 0, 0, 179, 255, 50]],
            'border_hsv': [[0, 0, 200, 179, 40, 255]], 'min_border_fraction': .97,
            'max_unknown_fraction': .02, 'max_misfit_fraction': .01, 'max_boundary_uncertainty': .01,
            'max_row_spread': .02}}
    path = tmp_path/'profile.json'
    path.write_text(json.dumps({'schema_version':'1.0','profile_id':'synthetic','profile_version':'1',
                               'base_resolution':[256,64], 'fields':fields}),encoding='utf-8')
    return load_profile(path)


def bars(p1, p2):
    image = np.zeros((64,256,3), dtype=np.uint8)
    for left, fraction, direction, color in [(4,p1,'rtl',(0,0,220)),(152,p2,'ltr',(220,0,0))]:
        image[16:18,left:left+100] = 255
        image[27:29,left:left+100] = 255
        image[20:23,left:left+100] = (0,150,150)  # depleted/delayed portion, not current HP
        amount = round(fraction*100)
        if direction == 'ltr': image[20:23,left:left+amount] = color
        else: image[20:23,left+100-amount:left+100] = color
    return image


@pytest.mark.parametrize('p1,p2', [(1,1),(0,0),(.25,.75),(.01,.99)])
def test_hp_directions_zero_full_and_depleted_color(hp_profile,p1,p2):
    recognizer = HpRecognizer(hp_profile)
    image = bars(p1,p2)
    for side, expected in [('p1',p1),('p2',p2)]:
        measured = recognizer.recognize(image,side)
        assert measured.ratio == expected and measured.visible is True and measured.reason is None
        assert all(r['depleted_fraction'] == pytest.approx(1-expected) for r in measured.evidence['rows'])


def test_hp_border_missing_is_unknown_not_zero(hp_profile):
    r = HpRecognizer(hp_profile)
    missing = r.recognize(np.zeros((64,256,3),dtype=np.uint8),'p1')
    assert missing.ratio is None and missing.visible is None and missing.reason == 'border_unconfirmed'
    assert r.recognize(bars(0,0),'p1').ratio == 0
    assert r.recognize(bars(1,1),'p1',corrupt=True).reason == 'decode_error'
    assert r.recognize(bars(1,1),'p1',phase='menu').reason == 'phase_excluded'
    assert r.recognize(bars(1,1)[:32],'p1').reason == 'profile_mismatch'


@pytest.mark.parametrize('condition', ['occlusion','fragmentation','row_disagreement'])
def test_hp_rejects_uncertain_shape_and_rows(hp_profile,condition):
    image = bars(.5,.5)
    if condition == 'occlusion': image[20:23,40:70] = (0,255,0)
    if condition == 'fragmentation': image[20:23,4:24] = (0,0,220)
    if condition == 'row_disagreement': image[20,54:74] = (0,150,150)
    measured = HpRecognizer(hp_profile).recognize(image,'p1')
    assert measured.ratio is None and measured.reason in ('ambiguous_bar','inconsistent_rows')
    assert measured.visible is True


def test_hp_does_not_carry_values_across_hidden_frames_or_recovery(hp_profile):
    r = HpRecognizer(hp_profile)
    values = [r.recognize(image,'p1').ratio for image in [bars(.4,.4),np.zeros((64,256,3),dtype=np.uint8),bars(1,1)]]
    assert values == [.4,None,1]


@pytest.mark.parametrize('current,delayed',[(1,0),(.5,0),(.25,.25),(0,.4),(0,0)])
def test_replay_moving_outline_and_zero_require_display_evidence(hp_profile,current,delayed):
    image = np.full((64,256,3),80,dtype=np.uint8)
    for player,left,color in [('p1',4,(0,0,220)),('p2',152,(220,0,0))]:
        model=hp_profile.data['fields'][player+'_hp']['hp_model']
        model.update(border_mode='displayed_extent',displayed_hsv=[*model['current_hsv'],[20,100,70,40,255,255]],
                     depleted_hsv=[[20,100,70,40,255,255],[0,0,0,179,60,180]])
        amount=round(current*100); extent=round((current+delayed)*100)
        strip=np.full((3,100,3),80,dtype=np.uint8)
        strip[:,:extent]=(0,150,150); strip[:,:amount]=color
        border=np.full((2,100,3),80,dtype=np.uint8); border[:,:extent]=255
        if player=='p1': strip=strip[:,::-1]; border=border[:,::-1]
        image[20:23,left:left+100]=strip
        image[16:18,left:left+100]=border; image[27:29,left:left+100]=border
    r=HpRecognizer(hp_profile)
    for player in ('p1','p2'):
        measurement=r.recognize(image,player)
        assert measurement.ratio == (current if current+delayed else None)
        if current+delayed:
            assert min(measurement.evidence['border_scores'])==1
        else:
            assert measurement.reason=='displayed_extent_unconfirmed'


@pytest.mark.parametrize('bad', ['outside','duplicate_row','loose_threshold','missing_color','scaling','overlapping_borders','unrelated_border'])
def test_invalid_hp_model_fails_before_run(hp_profile,bad):
    model = hp_profile.data['fields']['p1_hp']['hp_model']
    if bad == 'outside': model['scanlines'][0]=[20,0,104]
    if bad == 'duplicate_row': model['scanlines'][1]=model['scanlines'][0]
    if bad == 'loose_threshold': model['max_unknown_fraction']=.9
    if bad == 'missing_color': model['current_hsv']=[]
    if bad == 'scaling': hp_profile.data['allow_uniform_scaling']=True
    if bad == 'overlapping_borders': model['border_rects'][1]=model['border_rects'][0]
    if bad == 'unrelated_border': model['border_rects'][1]=[152,16,252,18]
    with pytest.raises(ValueError): HpRecognizer(hp_profile)


def test_maximum_hp_is_only_used_with_character_version_and_source(hp_profile):
    measurement = HpRecognizer(hp_profile).recognize(bars(.25,1),'p1')
    incomplete = {'hp_max':12000,'character':'synthetic'}
    obs,_ = hp_observations(0,'p1',measurement,incomplete,None)
    values = complete_observations(0,obs)
    assert values['p1','hp_ratio'].value == .25
    assert values['p1','hp_max'].value is None and values['p1','hp_estimate'].value is None
    verified = {**incomplete,'hp_max_source':'synthetic fixture, not SF6 character data'}
    obs,evidence = hp_observations(0,'p1',measurement,verified,'fixture_v1')
    values = complete_observations(0,obs)
    assert values['p1','hp_estimate'].value == 3000 and values['p1','hp_estimate'].status == 'estimated'
    assert values['p1','hp_exact'].value is None
    assert evidence['evidence']['maximum_hp']['adopted'] is True


@pytest.mark.parametrize('value', [-.1,1.1,True,float('nan')])
def test_normalizer_rejects_bad_adopted_ratios(value):
    with pytest.raises(ValueError):
        complete_observations(0,[Observation(0,'p1','hp_ratio',value=value,status='estimated',reason=None)])


def test_normalizer_rejects_duplicate_keys_wrong_index_and_inconsistent_hp():
    obs=Observation(0,'p1','hp_ratio',value=.5,status='estimated',reason=None)
    for values in ([obs,obs],[replace(obs,video_frame_index=1)],
                   [obs,Observation(0,'p1','hp_estimate',value=100,status='estimated',reason=None)]):
        with pytest.raises(ValueError): complete_observations(0,values)


@pytest.mark.parametrize('digits,raw,value', [([1,2,None,4],'12?4',None),([None,None],'??',None),([0],'0',0),([1,2,4],'124',124)])
def test_digit_sequence_never_drops_unknown_positions(monkeypatch,digits,raw,value):
    import sf6_analysis.template_digits as module
    recognizer=TemplateDigitRecognizer(DigitTemplateSet({'damage':{0:[np.zeros((8,8),dtype=np.uint8)]}}))
    monkeypatch.setattr(module,'extract_digit_mask',lambda _: SimpleNamespace(visible=True,binary=np.ones((8,8),dtype=np.uint8)))
    monkeypatch.setattr(module,'segment_digits',lambda _: [SimpleNamespace(image=None) for _ in digits])
    matches=iter([DigitMatch(d,.9 if d is not None else .4,None,0,'accepted' if d is not None else 'low_confidence') for d in digits])
    monkeypatch.setattr(recognizer,'recognize_digit',lambda *_: next(matches))
    result=recognizer.recognize_number(np.zeros((8,8,3),dtype=np.uint8),SimpleNamespace(group='damage'))
    assert result.raw_text == raw and result.value == value
    normalized,_=number_observation(0,'p1','damage_display',result)
    assert normalized.value == value


def test_adapter_rejects_legacy_partial_text_and_preserves_raw_score():
    obs,evidence=number_observation(0,'p1','damage_display',NumberObservation(124,'12?4',-.2,True,'accepted'))
    assert obs.value is None and obs.raw_value=='12?4' and obs.quality_score==0
    assert evidence['raw_score']==-.2


@pytest.fixture
def hp_run(hp_profile,tmp_path):
    video=tmp_path/'hp.mkv'
    frames=[bars(1,1),bars(.5,.75),bars(0,.25),np.zeros((64,256,3),dtype=np.uint8),bars(1,1)]
    with av.open(str(video),'w') as container:
        stream=container.add_stream('ffv1',rate=60)
        stream.width,stream.height,stream.pix_fmt=256,64,'bgr0'
        for i,image in enumerate(frames):
            frame=av.VideoFrame.from_ndarray(image,format='bgr24'); frame.pts=i
            container.mux(stream.encode(frame))
        container.mux(stream.encode())
    config={'config_version':'2.0','match_id':'hp_test','input':{'video':str(video)},
            'analysis':{'stage':'hud','recognizers':['hp']},'hud_profile':str(hp_profile.path),
            'output':{'root':str(tmp_path/'runs')},'battle_version':'synthetic_v1',
            'players':{'p1':{'character':'synthetic','hp_max':12000,'hp_max_source':'synthetic known maximum'},'p2':{}}}
    path=tmp_path/'config.json'; path.write_text(json.dumps(config),encoding='utf-8')
    return path,config


def csv_file(run,name):
    metadata=json.loads((run/'metadata.json').read_text())
    with (run/metadata['files'][name]['path']).open(newline='',encoding='utf-8') as handle:
        return list(csv.DictReader(handle))


def test_hp_run_exports_observations_evidence_missing_counts_and_partial(hp_run,tmp_path):
    result=run_analysis(load_config(hp_run[0],tmp_path))
    assert result['run_status']=='complete'
    run=Path(result['run_dir'])
    rows=csv_file(run,'frames')
    assert list(rows[0])==FRAME_COLUMNS
    assert [r['p1_hp_ratio'] for r in rows]==['1.0','0.5','0.0','','1.0']
    assert [r['p1_hp_estimate'] for r in rows]==['12000','6000','0','','12000']
    assert all(r['p2_hp_estimate']==r['p1_hp_exact']==r['p2_drive_stocks']=='' for r in rows)
    evidence=csv_file(run,'recognition_evidence')
    assert len(evidence)==10 and json.loads(evidence[6]['evidence_json'])['reason']=='border_unconfirmed'
    quality=json.loads((run/'quality.json').read_text())
    assert quality['field_missing_counts']['p1_hp_ratio']==1 and quality['field_missing_rates']['p1_hp_ratio']==.2
    partial=run_analysis(load_config(hp_run[0],tmp_path),max_frames=2)
    assert partial['run_status']=='partial' and len(csv_file(Path(partial['run_dir']),'recognition_evidence'))==4
    assert run.exists() and run!=Path(partial['run_dir'])


def test_hud_requires_explicit_supported_recognizer_and_calibration(hp_run,tmp_path):
    path,config=hp_run
    config['analysis']['recognizers']=['hp','damage']
    path.write_text(json.dumps(config))
    with pytest.raises(ConfigError): load_config(path,tmp_path)
    config['analysis']['recognizers']=['hp']; config['hud_profile']=None
    path.write_text(json.dumps(config))
    with pytest.raises(ConfigError): load_config(path,tmp_path)


def test_hp_evidence_write_failure_rolls_back_entire_frame(hp_profile,tmp_path,monkeypatch):
    writer=RunWriter(tmp_path,'rollback',{'pipeline_stage':'hud'})
    timeline=Timeline()
    m=HpRecognizer(hp_profile).recognize(bars(.5,.5),'p1')
    first,evidence=hp_observations(0,'p1',m,{},None)
    writer.write_frame(timeline.observe(0,0,Fraction(1,60)),first,[evidence])
    original=writer._write
    def fail(name,row):
        original(name,row)
        if name=='recognition_evidence': raise OSError('simulated disk failure')
    monkeypatch.setattr(writer,'_write',fail)
    second,evidence=hp_observations(1,'p1',m,{},None)
    with pytest.raises(OSError): writer.write_frame(timeline.observe(1,1,Fraction(1,60)),second,[evidence])
    monkeypatch.setattr(writer,'_write',original)
    result=writer.finish('partial','simulated_failure',None,{})
    assert result['frames']==1
    assert len(csv_file(Path(result['run_dir']),'recognition_evidence'))==1


def test_known_synthetic_video_scores_end_to_end(hp_run,tmp_path):
    from sf6_analysis.evaluation.dataset import Dataset, extract_labels, LABEL_COLUMNS
    from sf6_analysis.evaluation.scoring import evaluate
    from sf6_analysis.provenance import file_hash
    video=Path(hp_run[1]['input']['video'])
    manifest=tmp_path/'manifest.json'
    manifest.write_text(json.dumps({'schema_version':'1.0','dataset_id':'synthetic_hp',
        'samples':[{'sample_id':'hp_fixture','video':str(video),'sha256':file_hash(video),
                    'source_group':'synthetic','split':'development'}]}),encoding='utf-8')
    dataset=Dataset(manifest)
    package=tmp_path/'labels'
    extract_labels(dataset,'hp_fixture',package,list(range(5)),['hp_ratio'])
    with (package/'labels.csv').open(newline='') as f: labels=list(csv.DictReader(f))
    truth={'p1':[1,.5,0,None,1],'p2':[1,.75,.25,None,1]}
    for row in labels:
        value=truth[row['player_id']][int(row['video_frame_index'])]
        row.update(reviewed='true',visible='false' if value is None else 'true',
                   readable='false' if value is None else 'true',value='' if value is None else str(value),
                   condition='hidden' if value is None else 'synthetic_known_boundary',note='Synthetic ground truth from generation parameters')
    with (package/'labels.csv').open('w',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=LABEL_COLUMNS); writer.writeheader(); writer.writerows(labels)
    result=run_analysis(load_config(hp_run[0],tmp_path))
    scored=evaluate(dataset,'hp_fixture',package/'labels.csv',Path(result['run_dir']),tmp_path/'evaluation.json')
    for m in scored['metrics']:
        if m['condition']=='all':
            assert m['coverage']==1 and m['accuracy_on_adopted']==1 and m['mae']==0
            assert m['hidden_adoption_rate']==0
