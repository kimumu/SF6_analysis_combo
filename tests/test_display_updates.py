import csv
import io
import json

import pytest

from sf6_analysis.cli import main
from sf6_analysis.display_updates import read_display_updates, export_display_updates, updates_csv, COLUMNS
from sf6_analysis.models import FRAME_COLUMNS


def frames(path, values, edits=None):
    with path.open('w',encoding='utf-8',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=FRAME_COLUMNS);writer.writeheader()
        for i,value in enumerate(values):
            row={'schema_version':'2.0','match_id':'test','run_id':'run','video_frame_index':i,
                 'timestamp_s':f'{i/60:.9f}','round_id':'1','phase':'playing','frame_quality':'ok'}
            for p in ('p1','p2'):
                for field,status in [('damage_display','damage_status'),('combo_damage_display','combo_damage_status')]:
                    row[p+'_'+field]=0;row[p+'_'+status]='observed'
            row['p1_damage_display']='' if value is None else value
            row['p1_damage_status']='missing' if value is None else 'observed'
            row.update((edits or {}).get(i,{}));writer.writerow(row)
    return path


def test_constant_damage_is_not_recounted_and_first_reading_is_not_a_hit(tmp_path):
    report=read_display_updates(frames(tmp_path/'f.csv',[100]*30))
    assert report['candidates']==[] and report['fields'][0]['usable_images']==30
    assert report['acceptance_status']=='not_assessed'


def test_changes_have_before_first_and_confirmation_provenance(tmp_path):
    report=read_display_updates(frames(tmp_path/'f.csv',[0]*3+[100]*4+[50]*3+[0]*3))
    changes=report['candidates']
    assert [(r['previous_value'],r['display_value']) for r in changes]==[(0,100),(100,50),(50,0)]
    assert [r['direction'] for r in changes]==['increase','decrease','reset_to_zero']
    assert (changes[0]['last_previous_image'],changes[0]['first_new_image'],changes[0]['confirmed_image'])==(2,3,5)
    assert changes[0]['first_new_time_s']==.05
    assert len({r['candidate_id'] for r in changes})==3


@pytest.mark.parametrize('values',[[0]*3+[999]+[0]*3,[0]*3+[100]*2,[0]*2+[100]*4,
                                   [0]*3+[None]+[100]*4,[0]*3+[100]*2+[None]+[100]*4])
def test_short_glitches_and_missing_values_do_not_create_changes(tmp_path,values):
    assert not read_display_updates(frames(tmp_path/'f.csv',values))['candidates']


@pytest.mark.parametrize('edit',[
    {'p1_damage_status':'imputed'}, {'p1_damage_status':''}, {'frame_quality':'invalid'},
    {'phase':'menu'}, {'phase':'intro'}, {'phase':'round_end'}, {'timestamp_s':''},
])
def test_unusable_frame_breaks_continuity(tmp_path,edit):
    assert not read_display_updates(frames(tmp_path/'f.csv',[0]*3+[100]*4,{3:edit}))['candidates']


def test_fields_and_players_are_independent(tmp_path):
    edits={i:{'p2_combo_damage_display':800} for i in range(3,6)}
    report=read_display_updates(frames(tmp_path/'f.csv',[None]*6,edits))
    assert len(report['candidates'])==1
    item=report['candidates'][0]
    assert (item['player_id'],item['field'],item['display_value'])==('p2','combo_damage_display',800)
    assert report['fields'][0]['status']=='no_usable_observations'


@pytest.mark.parametrize('kind',['round','gap','time_gap','reverse'])
def test_known_boundaries_are_not_changes(tmp_path,kind):
    edits={}
    for i in range(3,6):
        edits[i]={'round_id':'2'} if kind=='round' else {'video_frame_index':i+10} if kind=='gap' else {'timestamp_s':10+i/60} if kind=='time_gap' else {'timestamp_s':(i-3)/60}
    report=read_display_updates(frames(tmp_path/'f.csv',[0]*3+[100]*3,edits))
    assert report['candidate_count']==0 and report['reset_counts']
    assert report['time_based']==(kind!='reverse')


@pytest.mark.parametrize('value',['NaN','Infinity','-1','1.5'])
def test_invalid_accepted_values_rejected(tmp_path,value):
    with pytest.raises(ValueError):read_display_updates(frames(tmp_path/'f.csv',[0]*3+[value]*3))


@pytest.mark.parametrize('count',[0,1,61,2.5,True])
def test_confirmation_count_validation(tmp_path,count):
    with pytest.raises(ValueError):read_display_updates(frames(tmp_path/'f.csv',[0]*3),count)


def test_repeated_hits_with_unchanged_damage_do_not_invent_events(tmp_path):
    edits={i:{'p1_combo_damage_display':100 if i<6 else 200} for i in range(3,9)}
    report=read_display_updates(frames(tmp_path/'f.csv',[100]*9,edits))
    assert all(r['field']=='combo_damage_display' for r in report['candidates'])
    assert len(report['candidates'])==2


def test_export_keeps_source_and_refuses_overwrite(tmp_path):
    path=frames(tmp_path/'f.csv',[0]*3+[100]*3);before=path.read_bytes()
    output=tmp_path/'out';report=export_display_updates(path,output)
    rows=list(csv.DictReader(io.StringIO(updates_csv(report).decode('utf-8-sig'))))
    assert list(rows[0])==COLUMNS and rows[0]['display_value']=='100'
    assert json.loads((output/'display_updates.json').read_text())['source_sha256']==report['source_sha256']
    assert path.read_bytes()==before
    with pytest.raises(ValueError):export_display_updates(path,output)


def test_cli_and_partial_filename(tmp_path,capsys):
    path=frames(tmp_path/'frames.csv.partial',[0]*3+[100]*3)
    assert main(['display-updates','--csv',str(path),'--output',str(tmp_path/'cli')])==0
    assert json.loads(capsys.readouterr().out)['candidate_count']==1


def test_mixed_run_or_reverse_indices_rejected(tmp_path):
    for edit in ({'run_id':'other'},{'video_frame_index':0}):
        with pytest.raises(ValueError):read_display_updates(frames(tmp_path/'f.csv',[0]*6,{3:edit}))
