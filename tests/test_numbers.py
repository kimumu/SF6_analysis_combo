import csv
import json
from dataclasses import replace
from pathlib import Path

import av
import cv2
import numpy as np
import pytest

from sf6_analysis.config import load_config
from sf6_analysis.models import FRAME_COLUMNS
from sf6_analysis.normalizer import display_number_observation
from sf6_analysis.pipeline import run_analysis
from sf6_analysis.profiles import load_profile
from sf6_analysis.recognizers.numbers import NumbersRecognizer, NumberMeasurement, split_symbols


def glyph(symbol):
    canvas=np.zeros((40,32),dtype=np.uint8)
    cv2.putText(canvas,symbol,(4,29),cv2.FONT_HERSHEY_SIMPLEX,.7,255,2,cv2.LINE_8)
    ys,xs=np.where(canvas>0)
    return canvas[ys.min():ys.max()+1,xs.min():xs.max()+1]


def label(index):
    return np.random.default_rng(index).integers(0,256,(20,20),dtype=np.uint8)


@pytest.fixture
def profile(tmp_path):
    templates={}
    for symbol in '0123456789()%':
        safe={'(':'open',')':'close','%':'percent'}.get(symbol,symbol)
        path=tmp_path/(safe+'.png');cv2.imwrite(str(path),glyph(symbol));templates[symbol]=[path.name]
    mapping=tmp_path/'mapping.json';mapping.write_text(json.dumps({'hud_player_mapping':{'left':'p1','right':'p2'},
        'mapping_observations':['Synthetic rendering parameters: left p1, right p2']}),encoding='utf-8')
    fields={};anchors=[]
    for i,field in enumerate(['damage','combo_damage']):
        top=12+i*53;anchor=tmp_path/(field+'_label.png');cv2.imwrite(str(anchor),label(i))
        anchors.append({'id':field+'_label','rect':[280,top,300,top+20],'template':anchor.name,'min_score':.95})
        for player,left in [('p1',8),('p2',320)]:
            fields[player+'_'+field]={'rect':[left,top,left+250,top+37],'number_model':{
                'owner':player,'suffix':'percent' if field=='damage' else 'number','label_anchor':field+'_label',
                'text_hsv':[[0,0,180,179,70,255]],'min_score':.92,'min_margin':.05,'max_aspect_error':.1,
                'min_height':15,'max_height':26,'max_digits':5,'max_digit_gap':5,'min_paren_gap':6,'max_paren_gap':10}}
    path=tmp_path/'profile.json';path.write_text(json.dumps({'schema_version':'1.0','profile_id':'synthetic_numbers',
        'profile_version':'1','base_resolution':[640,120],'fields':fields,'anchors':anchors,
        'numbers_model':{'version':'row_symbols_v1','symbol_templates':templates,'mapping_evidence':mapping.name}}),encoding='utf-8')
    return load_profile(path)


def put_row(image,player,field,main,suffix):
    left=8 if player=='p1' else 320;top=12 if field=='damage' else 65
    text=main+'('+suffix+')';x=left+5;positions=[]
    for char in text:
        if char=='(':x+=6
        g=glyph(char);h,w=g.shape;y=top+5
        image[y:y+h,x:x+w]=g[:,:,None];positions.append((x,y,w,h));x+=w+2
    return positions


def picture(main='120',combo='360',other='190',other_combo='997'):
    image=np.zeros((120,640,3),dtype=np.uint8)
    for i,field in enumerate(['damage','combo_damage']):
        top=12+i*53;image[top:top+20,280:300]=label(i)[:,:,None]
    for p,damage,total in [('p1',main,combo),('p2',other,other_combo)]:
        put_row(image,p,'damage',damage,'50%');put_row(image,p,'combo_damage',total,'3000')
    return image


@pytest.mark.parametrize('value',['0','1','12','123','1234','12345','190','997'])
def test_main_values_exclude_parenthetical_for_both_players(profile,value):
    r=NumbersRecognizer(profile);image=picture(value,value,value,value)
    for p in ('p1','p2'):
        for f in ('damage','combo_damage'):
            m=r.recognize(image,p,f)
            assert m.value==int(value) and m.raw_text==value and m.reason is None
            assert m.evidence['raw_parenthetical']==('50%' if f=='damage' else '3000')


def test_unknown_middle_digit_survives_as_question_mark(profile):
    image=picture('1234');image[12:49,8:258]=0
    positions=put_row(image,'p1','damage','1234','50%')
    x,y,w,h=positions[2];image[y:y+h,x:x+w]=255
    m=NumbersRecognizer(profile).recognize(image,'p1','damage')
    assert m.value is None and m.raw_text=='12?4' and m.reason=='ambiguous_primary_digit'
    obs,proof=display_number_observation(0,'p1','damage_display',m)
    assert obs.value is None and obs.raw_value=='12?4' and proof['evidence']['raw_main']=='12?4'


def test_fully_missing_middle_digit_does_not_shorten_value(profile):
    image=picture('1234');image[12:49,8:258]=0;positions=put_row(image,'p1','damage','1234','50%')
    x,y,w,h=positions[2];image[y:y+h,x:x+w]=0
    m=NumbersRecognizer(profile).recognize(image,'p1','damage')
    assert m.value is None and m.reason=='numeric_primary_layout_unconfirmed'


def test_parenthetical_unknown_does_not_erase_confirmed_primary(profile):
    image=picture('120');image[65:102,8:258]=0;positions=put_row(image,'p1','combo_damage','360','3000')
    x,y,w,h=positions[5];image[y:y+h,x:x+w]=255
    m=NumbersRecognizer(profile).recognize(image,'p1','combo_damage')
    assert m.value==360 and '?' in m.evidence['raw_parenthetical']


@pytest.mark.parametrize('case',['blank','label_missing','clipped','parenthesis_missing','suffix_wrong','leading_zero','white_screen','extra_fragment'])
def test_ambiguous_rows_are_missing_not_zero(profile,case):
    image=picture();image[12:49,8:258]=0
    positions=put_row(image,'p1','damage','012' if case=='leading_zero' else '120','50' if case=='suffix_wrong' else '50%')
    if case=='blank':image[12:49,8:258]=0
    if case=='label_missing':image[12:32,280:300]=0
    if case=='clipped':image[17:32,8]=255
    if case=='parenthesis_missing':
        x,y,w,h=positions[-1];image[y:y+h,x:x+w]=0
    if case=='white_screen':image[:]=255
    if case=='extra_fragment':image[18:25,10:12]=255
    m=NumbersRecognizer(profile).recognize(image,'p1','damage')
    assert m.value is None and m.reason


def test_low_margin_between_digits_rejects_whole_number(profile):
    shared=profile.data['numbers_model']['symbol_templates'];shared['3']=shared['2']
    m=NumbersRecognizer(profile).recognize(picture('120'),'p1','damage')
    assert m.value is None and m.raw_text=='1?0'


@pytest.mark.parametrize('bad',['missing_symbol','missing_file','blank_template','nonbinary','loose_score','loose_margin','bad_hsv','bad_count','missing_anchor','owner','grammar','mapping','scaling'])
def test_invalid_model_fails_early(profile,bad):
    model=profile.data['fields']['p1_damage']['number_model'];shared=profile.data['numbers_model']
    if bad=='missing_symbol':del shared['symbol_templates']['9']
    if bad=='missing_file':shared['symbol_templates']['9']=['missing.png']
    if bad=='blank_template':cv2.imwrite(str(profile.path.parent/'9.png'),np.zeros((20,12),dtype=np.uint8))
    if bad=='nonbinary':cv2.imwrite(str(profile.path.parent/'9.png'),np.full((20,12),123,dtype=np.uint8))
    if bad=='loose_score':model['min_score']=.3
    if bad=='loose_margin':model['min_margin']=0
    if bad=='bad_hsv':model['text_hsv']=[[0,0,0,180,255,255]]
    if bad=='bad_count':model['max_digits']=10
    if bad=='missing_anchor':model['label_anchor']='missing'
    if bad=='owner':model['owner']='p2'
    if bad=='grammar':model['suffix']='anything'
    if bad=='mapping':shared['mapping_evidence']='missing.json'
    if bad=='scaling':profile.data['allow_uniform_scaling']=True
    with pytest.raises((ValueError,OSError)):NumbersRecognizer(profile)


def test_unsupported_input_and_raw_value_consistency(profile):
    r=NumbersRecognizer(profile)
    assert r.recognize(None,'p1','damage').reason=='profile_mismatch'
    assert r.recognize(picture(),'p1','damage',corrupt=True).reason=='decode_error'
    assert r.recognize(picture(),'p1','damage',phase='intro').reason=='phase_excluded'
    m=NumberMeasurement(124,'12?4',1,True,None,{})
    obs,_=display_number_observation(0,'p1','damage_display',m)
    assert obs.value is None and obs.reason=='numeric_candidate_inconsistent'


def test_lossless_pipeline_repeated_displays_and_independent_evaluation(profile,tmp_path):
    truth=[0,120,120,None,120];video=tmp_path/'numbers.mkv'
    with av.open(str(video),'w') as c:
        s=c.add_stream('ffv1',rate=60);s.width=640;s.height=120;s.pix_fmt='bgr0'
        for value in truth:
            image=np.zeros((120,640,3),dtype=np.uint8) if value is None else picture(str(value),str(value*3))
            for packet in s.encode(av.VideoFrame.from_ndarray(image,format='bgr24')):c.mux(packet)
        for packet in s.encode():c.mux(packet)
    cfg={'config_version':'2.0','match_id':'numbers_fixture','input':{'video':str(video)},'output':{'root':str(tmp_path/'runs')},
         'hud_profile':str(profile.path),'analysis':{'stage':'hud','recognizers':['numbers']}}
    path=tmp_path/'config.json';path.write_text(json.dumps(cfg),encoding='utf-8')
    result=run_analysis(load_config(path,tmp_path));assert result['run_status']=='complete'
    out=Path(result['run_dir'])
    with (out/'frames.csv').open(newline='') as f:rows=list(csv.DictReader(f))
    assert len(rows)==5 and list(rows[0])==FRAME_COLUMNS
    assert [r['p1_damage_display'] for r in rows]==['0','120','120','','120']
    assert [r['p2_damage_display'] for r in rows]==['190','190','190','','190']
    assert rows[0]['frame_quality']=='ok' and rows[3]['frame_quality']=='warning'
    meta=json.loads((out/'metadata.json').read_text())
    assert meta['files']['events']['rows']==0 and meta['files']['recognition_evidence']['rows']==20
    assert meta['numbers_recognizer']['mapping_evidence']['sha256']
    assert all(x['sha256'] for x in meta['numbers_recognizer']['templates'])
    from sf6_analysis.evaluation.dataset import Dataset, extract_labels, LABEL_COLUMNS
    from sf6_analysis.evaluation.scoring import evaluate
    from sf6_analysis.provenance import file_hash
    manifest=tmp_path/'manifest.json';manifest.write_text(json.dumps({'schema_version':'1.0','dataset_id':'synthetic_numbers',
        'samples':[{'sample_id':'numbers_fixture','video':str(video),'sha256':file_hash(video),
                    'source_group':'synthetic','split':'development'}]}),encoding='utf-8')
    dataset=Dataset(manifest);package=tmp_path/'labels'
    extract_labels(dataset,'numbers_fixture',package,list(range(5)),['damage_display','combo_damage_display'])
    with (package/'labels.csv').open(newline='') as f:labels=list(csv.DictReader(f))
    for row in labels:
        value=truth[int(row['video_frame_index'])]
        if value is not None:
            value=(value if row['field']=='damage_display' else value*3) if row['player_id']=='p1' else (190 if row['field']=='damage_display' else 997)
        row.update(reviewed='true',readable='false' if value is None else 'true',visible='false' if value is None else 'true',
                   value='' if value is None else str(value),condition='synthetic_known_display',note='Known rendering parameters, not predictions')
    with (package/'labels.csv').open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=LABEL_COLUMNS);w.writeheader();w.writerows(labels)
    scored=evaluate(dataset,'numbers_fixture',package/'labels.csv',out,tmp_path/'evaluation.json')
    for m in scored['metrics']:
        if m['condition']=='all':assert m['accuracy_on_adopted']==1 and m['coverage']==1 and m['hidden_adoption_rate']==0
    result=run_analysis(load_config(path,tmp_path),max_frames=2)
    assert result['run_status']=='partial' and (Path(result['run_dir'])/'frames.csv.partial').exists()
