import copy
import pytest

from test_display_updates import frames
from sf6_analysis.antiair import read_antiair


def record(id='one', start=3, end=12, actor='p1', eligibility='included', response='attempted', outcomes=('clean_success',)):
    return dict(opportunity_id=id, actor_id=actor, start_image=start, end_image=end,
                eligibility=eligibility, exclusion_reason='distant_jump' if eligibility=='excluded' else '',
                response=response, note='', attempts=[dict(image=start+i, outcome=o, move_name='') for i,o in enumerate(outcomes)])


def metric(report, name, actor='p1'):
    return next(m for m in report['metrics'] if m['metric']==name and m['actor_id']==actor)


def test_empty_review_does_not_report_zero_percent(tmp_path):
    report=read_antiair(frames(tmp_path/'f.csv',[0]*30))
    assert all(m['value'] is None and m['denominator']==0 for m in report['metrics'])
    assert not report['automatic_detection'] and report['scope']=='reviewed_intervals_only'


def test_opportunity_and_attempt_denominators_are_separate(tmp_path):
    items=[record(outcomes=('clean_success','trade','unknown')),
           record('two',15,25,response='no_response',outcomes=()),
           record('three',28,35,response='unknown',outcomes=()),
           record('four',38,45,eligibility='excluded',outcomes=('clean_success',)),
           record('five',48,55,eligibility='unknown',outcomes=('clean_success',)),
           record('six',3,12,actor='p2',outcomes=('beaten',))]
    report=read_antiair(frames(tmp_path/'f.csv',[0]*60),items)
    response=metric(report,'response_rate');success=metric(report,'attempt_success_rate');trade=metric(report,'trade_rate')
    assert (response['value'],response['numerator'],response['denominator'],response['unknown_count'],response['excluded_count'])==(.5,1,2,2,1)
    assert (success['value'],success['denominator'],success['unknown_count'],success['excluded_count'])==(.5,2,2,1)
    assert trade['value']==.5
    assert success['numerator_ids']==['one_at_3'] and response['denominator_ids']==['one','two']
    assert metric(report,'attempt_success_rate','p2')['value']==0
    assert report['opportunities'][0]['target_id']=='p2'
    assert report['attempts'][0]['time_s']==pytest.approx(3/60)
    assert report['attempts'][0]['jump_id']==report['opportunities'][0]['jump_id']


@pytest.mark.parametrize('change',[
    {'start_image':-1}, {'start_image':True}, {'end_image':200}, {'end_image':1},
    {'actor_id':'left'}, {'eligibility':'yes'}, {'eligibility':'excluded'},
    {'exclusion_reason':'other'}, {'response':'no_response'}, {'response':'attempted','attempts':[]},
    {'attempts':[{'image':20,'outcome':'clean_success'}]},
    {'attempts':[{'image':3,'outcome':[]}]}, {'note':'x'*1001},
    {'attempts':[{'image':3,'outcome':'trade'},{'image':3,'outcome':'unknown'}]},
])
def test_invalid_records_rejected(tmp_path,change):
    with pytest.raises(ValueError):
        read_antiair(frames(tmp_path/'f.csv',[0]*30),[{**record(),**change}])


@pytest.mark.parametrize('edits',[
    {i:{'round_id':'2'} for i in range(8,30)},
    {8:{'frame_quality':'invalid'}}, {8:{'phase':'menu'}}, {8:{'timestamp_s':''}},
    {i:{'timestamp_s':i/60+1} for i in range(8,30)},
])
def test_interval_cannot_cross_scene_or_time_boundaries(tmp_path,edits):
    with pytest.raises(ValueError):
        read_antiair(frames(tmp_path/'f.csv',[0]*30,edits),[record()])


def test_overlapping_jumps_for_same_defender_are_rejected(tmp_path):
    with pytest.raises(ValueError,match='重複'):
        read_antiair(frames(tmp_path/'f.csv',[0]*30),[record(),record('two',10,20)])


def test_normalization_does_not_mutate_input_and_revision_is_reproducible(tmp_path):
    item=record(outcomes=('clean_success','whiff'));item['attempts'].reverse();original=copy.deepcopy(item)
    path=frames(tmp_path/'f.csv',[0]*30);before=path.read_bytes()
    a=read_antiair(path,[item]);b=read_antiair(path,a['records'])
    assert a['revision']==b['revision'] and item==original and path.read_bytes()==before


def test_jump_candidate_reference_keeps_review_unknown_until_user_judges(tmp_path):
    item=record(response='unknown',outcomes=(),eligibility='unknown')
    item['jump_candidate_id']='jt_test_jump_candidate_00001'
    report=read_antiair(frames(tmp_path/'f.csv',[0]*30),[item])
    assert report['opportunities'][0]['jump_candidate_id']==item['jump_candidate_id']
    assert metric(report,'response_rate')['value'] is None
    assert report['automatic_detection'] is False
