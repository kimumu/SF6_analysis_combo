import csv
import io
import json
from urllib.parse import urlencode

import pytest

from sf6_analysis.contact_candidates import read_contact_candidates, COLUMNS, EVIDENCE_COLUMNS
from sf6_analysis.provenance import file_hash
from test_display_updates import frames
from test_app import server, auth, request


def health(path, p2, p1=None, edits=None, damage=None):
    rows={i:{'p1_hp_ratio':(p1 or [1]*len(p2))[i], 'p2_hp_ratio':v,
             'p1_hp_status':'observed','p2_hp_status':'observed'} for i,v in enumerate(p2)}
    for i,edit in (edits or {}).items():rows[i].update(edit)
    return frames(path,damage or [0]*len(p2),rows)


def test_stable_loss_provenance_and_unknown_outcome(tmp_path):
    path=health(tmp_path/'f.csv',[1]*3+[.9]*6)
    before=path.read_bytes();r=read_contact_candidates(path,'p1',0,8)
    c=r['candidates'][0];e=r['evidence'][0]
    assert (c['image'],c['confirmed_image'],c['evidence_kind'],c['outcome'])==(3,5,'target_hp_decreased','unknown')
    assert c['p1_hp_loss_ratio'] is None and c['p2_hp_loss_ratio']==pytest.approx(.1)
    assert (e['before_image'],e['previous_value'],e['value'])==(2,1,.9)
    assert r['hp_coverage']['p2']=={'accepted_images':9,'selected_images':9}
    assert read_contact_candidates(path,'p1',0,8)==r and path.read_bytes()==before
    assert read_contact_candidates(path,'p2',0,8)['candidates'][0]['evidence_kind']=='actor_hp_decreased'


def test_nearby_both_losses_and_display_are_evidence_not_trade(tmp_path):
    r=read_contact_candidates(health(tmp_path/'f.csv',[1]*3+[.8]*9,
        [1]*5+[.9]*7,damage=[0]*4+[100]*8),'p1',0,11)
    assert len(r['candidates'])==1 and len(r['evidence'])==3
    assert r['candidates'][0]['evidence_kind']=='both_hp_decreased'
    assert r['automatic_outcome'] is False and r['candidates'][0]['outcome']=='unknown'


@pytest.mark.parametrize('values',[[1]*3+[.9]*2+[1]*3,[1]*2+[.9]*6,[1]*3+[.999]*5,[1]*3+[1.1]*5])
def test_unstable_small_or_invalid_health_is_not_loss(tmp_path,values):
    assert not read_contact_candidates(health(tmp_path/'f.csv',values),'p1',0,len(values)-1)['candidates']


@pytest.mark.parametrize('edit',[{'p2_hp_status':'imputed'},{'p2_hp_status':'missing'}, {'p2_hp_ratio':''}])
def test_missing_baseline_never_bridged(tmp_path,edit):
    r=read_contact_candidates(health(tmp_path/'f.csv',[1]*3+[.9]*5,edits={3:edit}),'p1',0,7)
    assert not r['candidates'] and r['hp_coverage']['p2']['accepted_images']==7


def test_display_only_and_positive_reset_not_zero(tmp_path):
    r=read_contact_candidates(frames(tmp_path/'f.csv',[100]*3+[50]*3+[0]*3),'p1',0,8)
    assert len(r['candidates'])==1 and r['candidates'][0]['evidence_kind']=='display_changed_only'
    assert r['hp_coverage']['p1']['accepted_images']==0
    assert r['evidence'][0]['change']==-50


def test_anchored_window_does_not_chain_entire_combo(tmp_path):
    r=read_contact_candidates(health(tmp_path/'f.csv',[1]*3+[.9]*6+[.8]*6+[.7]*3),'p1',0,17)
    assert len(r['candidates'])==2
    assert [len(c['evidence_ids']) for c in r['candidates']]==[2,1]


def test_selected_interval_uses_outside_baseline_and_confirmation(tmp_path):
    r=read_contact_candidates(health(tmp_path/'f.csv',[1]*3+[.9]*6),'p1',3,3)
    assert r['candidates'][0]['confirmed_image']==5
    assert r['hp_coverage']['p2']['selected_images']==1


@pytest.mark.parametrize('edit',[{'round_id':'2'}, {'phase':'menu'}, {'frame_quality':'invalid'}, {'timestamp_s':'1'}])
def test_selection_cannot_cross_boundaries(tmp_path,edit):
    with pytest.raises(ValueError):
        read_contact_candidates(health(tmp_path/'f.csv',[1]*3+[.9]*6,edits={3:edit}),'p1',0,8)


def test_source_range_and_actor_validation(tmp_path):
    path=health(tmp_path/'f.csv',[1]*9)
    for actor,start,end,sha in [('p3',0,8,None),('p1',9,10,None),('p1',8,0,None),('p1',0,8,'changed')]:
        with pytest.raises(ValueError):read_contact_candidates(path,actor,start,end,sha)
    r=read_contact_candidates(path,'p1',0,8)
    assert not r['candidates'] and r['hp_coverage']['p2']['accepted_images']==9


def test_api_exports_and_persisted_reference_can_adjust_attack_start(server,tmp_path):
    headers=auth(server)
    assert request(server,'GET','/api/contacts')[0]==403
    assert request(server,'GET','/api/contacts',headers=headers)[0]==400
    path=health(tmp_path/'f.csv',[1]*3+[.9]*6);server.app_state.csv=path
    query='?'+urlencode(dict(source_sha256=file_hash(path),actor_id='p1',start_image=0,end_image=8))
    status,data=request(server,'GET','/api/contacts'+query,headers=headers);assert status==200
    r=json.loads(data);c=r['candidates'][0]
    assert (server.app_state.output/'contact_evidence'/r['source_sha256']/(r['report_id']+'.json')).is_file()
    for route,columns in [('contacts.csv',COLUMNS),('contact-evidence.csv',EVIDENCE_COLUMNS)]:
        status,data=request(server,'GET','/api/'+route+query,headers=headers)
        assert status==200 and data.startswith(b'\xef\xbb\xbf')
        rows=csv.DictReader(io.StringIO(data.decode('utf-8-sig')))
        assert list(next(rows))==columns
    assert json.loads(request(server,'GET','/api/contacts.json'+query,headers=headers)[1])==r
    initial=json.loads(request(server,'GET','/api/antiair',headers=headers)[1])
    trial=dict(image=2,outcome='unknown',contact_candidate_id=c['candidate_id'],contact_report_id=r['report_id'],contact_image=3)
    record=dict(actor_id='p1',start_image=0,end_image=8,eligibility='included',response='attempted',attempts=[trial])
    def save(item):
        return request(server,'POST','/api/antiair',json.dumps(dict(action='save',source_sha256=initial['source_sha256'],revision=initial['revision'],record=item)).encode(),headers)
    for bad in [dict(contact_candidate_id='invented'),dict(contact_report_id='invented'),dict(contact_report_id='../x'),dict(contact_image=4),dict(contact_report_id=None)]:
        assert save({**record,'attempts':[{**trial,**bad}]})[0]==400
    assert save({**record,'actor_id':'p2'})[0]==400
    status,data=save(record);assert status==200
    saved=json.loads(data)
    assert saved['attempts'][0]['image']==2 and saved['attempts'][0]['contact_image']==3
    metric=next(m for m in saved['metrics'] if m['actor_id']=='p1' and m['metric']=='attempt_success_rate')
    assert metric['denominator']==0 and metric['unknown_count']==1
    assert json.loads(request(server,'GET','/api/antiair',headers=headers)[1])==saved
    status,data=request(server,'GET','/api/antiair-attempts.csv',headers=headers)
    assert status==200 and c['candidate_id'].encode() in data
