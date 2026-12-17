import csv
import io
import json

import pytest

from sf6_analysis.antiair import read_antiair
from sf6_analysis.antiair_analysis import GROUP_COLUMNS, CONTEXT_COLUMNS, SNAPSHOT_COLUMNS
from test_antiair import record, metric
from test_display_updates import frames
from test_app import server, auth, request


def gauges(path, edits=None):
    data={i:{'p1_drive_stocks':4,'p1_drive_status':'observed','p1_sa_stocks':2,'p1_sa_status':'observed',
             'p2_drive_stocks':1,'p2_drive_status':'observed','p2_sa_stocks':0,'p2_sa_status':'observed'} for i in range(90)}
    for i, row in (edits or {}).items():data[i].update(row)
    return frames(path,[0]*90,data)


def group(report, dimension='move', metric='attempt_success_rate', player='p1'):
    return next(g for g in report['analysis']['groups'] if g['group_by']==dimension and g['metric']==metric and g['actor_id']==player)


def test_unknown_excluded_trade_and_two_attempts_do_not_change_denominators(tmp_path):
    records=[record(outcomes=('clean_success','trade','unknown')),
             record('two',15,25,response='no_response',outcomes=()),
             record('three',28,35,response='unknown',outcomes=()),
             record('four',38,45,eligibility='excluded'),record('five',48,55,eligibility='unknown'),
             record('six',3,12,actor='p2',outcomes=('beaten',))]
    for r in records:
        for a in r['attempts']:a['move_name']='  test move  '
    report=read_antiair(gauges(tmp_path/'f.csv'),records)
    g=group(report)
    assert (g['move_name'],g['value'],g['denominator'],g['unknown_count'],g['excluded_count'])==('test move',.5,2,2,1)
    assert group(report,metric='trade_rate')['value']==.5
    assert group(report,'drive','response_rate')['value']==.5
    assert group(report,player='p2')['value']==0
    for name in ['attempt_success_rate','trade_rate','response_rate']:
        for actor in ['p1','p2']:
            groups=[g for g in report['analysis']['groups'] if g['group_by']=='drive' and g['metric']==name and g['actor_id']==actor]
            overall=metric(report,name,actor)
            for k in ['numerator','denominator','unknown_count','excluded_count']:
                assert sum(g[k] for g in groups)==overall[k]
    contexts={c['context_id'] for c in report['analysis']['contexts']}
    for g in report['analysis']['groups']:
        assert set(g['denominator_ids']+g['unknown_ids']+g['excluded_ids'])<=contexts
        assert set(g['numerator_ids'])<=set(g['denominator_ids'])


def test_gauges_are_before_event_and_opportunities_use_different_anchor(tmp_path):
    edits={i:{'p1_drive_stocks':1,'p1_sa_stocks':0} for i in range(5,90)}
    r=record();r['attempts'][0]['image']=6
    report=read_antiair(gauges(tmp_path/'f.csv',edits),[r])
    op,attempt=report['analysis']['contexts']
    assert (op['drive_before'],op['sa_before'])==(4,2)
    assert (attempt['drive_before'],attempt['sa_before'],attempt['drive_band'],attempt['sa_band'])==(1,0,'low','low')
    assert [s['reference_image'] for s in report['analysis']['snapshots']]==[2,2,5,5]


@pytest.mark.parametrize('value,expected',[(0,'low'),(1.999,'low'),(2,'middle'),(3.999,'middle'),(4,'high'),(6,'high')])
def test_drive_band_boundaries(tmp_path,value,expected):
    r=read_antiair(gauges(tmp_path/'f.csv',{2:{'p1_drive_stocks':value}}),[record()])
    assert r['analysis']['contexts'][0]['drive_band']==expected


def test_missing_can_use_stable_past_but_never_future(tmp_path):
    edits={i:{'p1_drive_stocks':'','p1_drive_status':'missing'} for i in range(6,10)}
    r=read_antiair(gauges(tmp_path/'f.csv',edits),[record(start=10,end=15)])
    s=r['analysis']['snapshots'][0]
    assert (s['reference_image'],s['method'],s['substituted'])==(5,'nearby_stable',True)
    edits={i:{'p1_drive_status':'imputed'} for i in range(10)}
    r=read_antiair(gauges(tmp_path/'f.csv',edits),[record(start=10,end=15)])
    assert r['analysis']['contexts'][0]['drive_before'] is None
    assert group(r,'drive')['drive_band']=='unknown' and group(r,'drive')['value']==1


@pytest.mark.parametrize('case',['window','round','gap','invalid','fence','unstable'])
def test_sampling_stops_at_time_scene_previous_opportunity_or_instability(tmp_path,case):
    edits={i:{'p1_drive_status':'missing'} for i in range(18,21)}
    records=[record(start=21,end=25)]
    if case=='window':edits.update({i:{'p1_drive_status':'missing'} for i in range(8,21)})
    elif case=='round':edits[18]['round_id']='other'
    elif case=='gap':edits[18]['timestamp_s']=''
    elif case=='invalid':edits[18]['frame_quality']='invalid'
    elif case=='fence':records.insert(0,record('previous',14,18,response='no_response',outcomes=()))
    elif case=='unstable':edits[16]={'p1_drive_stocks':1}
    r=read_antiair(gauges(tmp_path/'f.csv',edits),records)
    c=next(c for c in r['analysis']['contexts'] if c['opportunity_id']=='one' and c['unit']=='opportunity')
    assert c['drive_before'] is None


def test_empty_analysis_and_unknown_name_are_not_zero_rate(tmp_path):
    p=gauges(tmp_path/'f.csv');r=read_antiair(p)
    assert r['analysis']['groups']==[] and r['analysis']['snapshots']==[]
    r=read_antiair(p,[record(outcomes=('unknown',))]);g=group(r)
    assert g['move_name']=='' and g['value'] is None and g['unknown_count']==1
    assert r==read_antiair(p,r['records'])


def test_api_recomputes_groups_after_edit_and_exports_provenance(server,tmp_path):
    headers=auth(server);server.app_state.csv=gauges(tmp_path/'f.csv')
    def read():return json.loads(request(server,'GET','/api/antiair',headers=headers)[1])
    initial=read();r=record();r['attempts'][0]['move_name']='test'
    def save(report,item,id=None):
        body=dict(action='save',record=item,opportunity_id=id,source_sha256=report['source_sha256'],revision=report['revision'])
        status,raw=request(server,'POST','/api/antiair',json.dumps(body).encode(),headers)
        assert status==200;return json.loads(raw)
    saved=save(initial,r);assert group(saved)['value']==1
    item=saved['records'][0];item['attempts'][0]['outcome']='unknown'
    changed=save(saved,item,item['opportunity_id']);assert group(changed)['value'] is None
    assert read()==changed
    for key,columns in [('groups',GROUP_COLUMNS),('contexts',CONTEXT_COLUMNS),('snapshots',SNAPSHOT_COLUMNS)]:
        route='/api/antiair-'+key+'.csv'
        assert request(server,'GET',route)[0]==403
        status,raw=request(server,'GET',route,headers=headers);assert status==200 and raw.startswith(b'\xef\xbb\xbf')
        rows=list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))))
        assert list(rows[0])==columns and len(rows)==len(changed['analysis'][key])
    assert json.loads(request(server,'GET','/api/antiair.json',headers=headers)[1])['analysis']==changed['analysis']
