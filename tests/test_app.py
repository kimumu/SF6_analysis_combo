import csv
import http.client
import json
from pathlib import Path
import re
import threading

import av
import numpy as np
import pytest

from sf6_analysis.app import AppState, METRICS, make_server, read_plot, media_range, read_media_timing,read_video_timeline
from sf6_analysis.models import FRAME_COLUMNS

ROOT=Path(__file__).resolve().parents[1]


def test_video_timeline_preserves_duplicate_pts_without_changing_graph_or_csv(tmp_path):
    path=write_csv(tmp_path/'frames.csv',times=(0,.016633333,.016633333,.05))
    before=path.read_bytes()
    timeline=read_video_timeline(path)
    assert timeline['available'] is True and timeline['duplicate_images']==1
    assert timeline['frames']==[[0,0],[.016633333,1],[.016633333,2],[.05,3]]
    assert read_plot(path,'hp_ratio')['time_based'] is False
    assert path.read_bytes()==before


@pytest.mark.parametrize('times',[(0,'',.1,.2),(0,.2,.1,.3),(0,'nan',.2,.3),(0,-.1,.2,.3)])
def test_video_timeline_rejects_missing_reversed_and_invalid_times(tmp_path,times):
    timeline=read_video_timeline(write_csv(tmp_path/'frames.csv',times=times))
    assert not timeline['available'] and timeline['frames']==[]


def write_csv(path, times=(0,.1,.2,.3), values=(0,'',.5,1), indices=None):
    with path.open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=FRAME_COLUMNS);writer.writeheader()
        for i,(stamp,value) in enumerate(zip(times,values)):
            row={'video_frame_index':indices[i] if indices else i,'timestamp_s':stamp}
            for p in ('p1','p2'):
                for field in METRICS:row[p+'_'+field]=value
            writer.writerow(row)
    return path


def test_plot_preserves_zero_missing_and_scale(tmp_path):
    data=read_plot(write_csv(tmp_path/'frames.csv'),'hp_ratio')
    assert [p[1] for p in data['points']]==[0,None,50,100]
    assert data['adopted']==[3,3] and '秒' in data['x_label']
    assert data['time_based'] is True
    assert read_plot(tmp_path/'frames.csv','drive_stocks')['points'][2][1]==.5


@pytest.mark.parametrize('times',[(0,'',.2,.3),(0,0,.2,.3),(0,.2,.1,.3)])
def test_unknown_or_reversed_time_uses_image_index(tmp_path,times):
    data=read_plot(write_csv(tmp_path/'f.csv',times=times),'hp_ratio')
    assert [p[0] for p in data['points']]==[0,1,2,3]
    assert '画像番号' in data['x_label']
    assert data['time_based'] is False


def test_missing_images_break_lines_without_mixing_units(tmp_path):
    data=read_plot(write_csv(tmp_path/'f.csv',indices=[10,11,20,21]),'hp_ratio')
    assert data['points'][2][1:3]==[None,None]
    assert [p[0] for p in data['points']]==[0,.1,.2,.2,.3]


@pytest.mark.parametrize('container_start,pts,timestamp,offset',[
    (0,.039033333,0,.039033333),
    (1_000_000,1.04,0,.04),
    (-500_000,-.46,0,.04),
    (0,5.039,5,.039),
])
def test_media_timing_preserves_csv_and_container_origins(tmp_path,monkeypatch,container_start,pts,timestamp,offset):
    path=tmp_path/'timing.csv'
    path.write_text(f'pts_s,timestamp_s\n{pts},{timestamp}\n',encoding='utf-8')
    class Container:
        start_time=container_start
        def __enter__(self):return self
        def __exit__(self,*args):pass
    monkeypatch.setattr(av,'open',lambda *args:Container())
    result=read_media_timing(path,tmp_path/'source.mp4')
    assert result['offset_s']==pytest.approx(offset)
    assert read_media_timing(path,None)['offset_s'] is None


@pytest.mark.parametrize('pts,timestamp',[('',0),('nan',0),(1,''),(1,'inf')])
def test_unknown_media_timing_is_not_assumed_zero(tmp_path,pts,timestamp):
    path=tmp_path/'timing.csv'
    path.write_text(f'pts_s,timestamp_s\n{pts},{timestamp}\n',encoding='utf-8')
    assert read_media_timing(path,tmp_path/'unopened.mp4')['offset_s'] is None


@pytest.mark.parametrize('case',['wrong_header','empty','nonfinite','reversed'])
def test_invalid_csv_rejected(tmp_path,case):
    p=write_csv(tmp_path/'f.csv')
    if case=='wrong_header':p.write_text('other\n1\n')
    if case=='empty':write_csv(p,times=[],values=[])
    if case=='nonfinite':write_csv(p,values=[1,'NaN',2,3])
    if case=='reversed':write_csv(p,indices=[2,1,3,4])
    with pytest.raises(ValueError):read_plot(p,'hp_ratio')


@pytest.fixture
def server(tmp_path):
    server=make_server(ROOT,tmp_path/'app')
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    yield server
    server.app_state.stop()
    if server.app_state.worker:server.app_state.worker.join(timeout=10)
    server.shutdown();server.server_close();thread.join(timeout=5)


def request(server,method,path,body=None,headers=None):
    conn=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=10)
    conn.request(method,path,body,headers or {})
    response=conn.getresponse();status=response.status;data=response.read();conn.close()
    return status,data


def auth(server):
    status,page=request(server,'GET','/')
    assert status==200
    return {'X-SF6-Token':re.search(rb"const TOKEN='([^']+)'",page)[1].decode()}


def test_review_folder_requires_auth_and_skips_non_sf6(server, tmp_path, monkeypatch):
    from sf6_analysis import review_batch
    monkeypatch.setattr(review_batch, "choose_folder", lambda: str(tmp_path))
    pick = "/api/reviews/folder"
    scan = "/api/reviews/prepare"
    headers = auth(server)
    assert request(server, "POST", pick, b"{}")[0] == 403
    assert request(server, "POST", scan, b"{}")[0] == 403
    assert json.loads(request(server, "POST", pick, b"{}", headers)[1])["folder"] == str(tmp_path)
    assert request(server, "POST", scan, b"[]", headers)[0] == 400
    (tmp_path / "other.mp4").touch()
    data = dict(folder=str(tmp_path), role="自分", player="自動", character="舞", sf6_only=True)
    status, result = request(server, "POST", scan, json.dumps(data).encode(), headers)
    assert status == 200 and json.loads(result)["items"] == []
    saved = tmp_path / "SF6"
    monkeypatch.setattr(review_batch, "AUTO_REPLAYS", saved)
    data["auto_replays"] = True
    assert request(server, "POST", scan, json.dumps(data).encode(), headers)[0] == 400
    saved.mkdir()
    (saved / "_recording").mkdir()
    (saved / "_recording" / "SF6 incomplete.mp4").touch()
    status, response = request(server, "POST", scan, json.dumps(data).encode(), headers)
    assert status == 200 and json.loads(response)["folder"] == str(saved)
    assert json.loads(response)["items"] == []


def test_series_api_private_and_resumable(server, tmp_path, monkeypatch):
    from sf6_analysis import review_batch
    api = "/api/reviews/series"
    assert request(server, "POST", api, b"{}")[0] == 403
    headers = auth(server)

    def post(path, body):
        code, raw = request(server, "POST", path, json.dumps(body).encode(), headers)
        return code, json.loads(raw)

    assert post(api, {}) == (200, {"batch": None})
    assert post(api, {"batch": "../test"})[0] == 400
    monkeypatch.setattr(review_batch, "GAME_REPLAYS", tmp_path)
    monkeypatch.setattr(review_batch, "inspect_clip", lambda path: ("1" * 64, 165))
    (tmp_path / "Street Fighter 6 2026.12.21 - 20.30.55.01.mp4").touch()
    code, scan = post("/api/reviews/prepare", dict(game_replays=True, recorded_on="2026-12-21",
                      role="自分", player="自動", character="舞", sf6_only=True))
    assert code == 200 and scan["pending"] == 1
    code, selected = post(api, {"batch": scan["batch"], "numbers": [1]})
    assert code == 200 and selected["pending"] == 1 and selected["done"] == 0
    assert post(api, {}) == (200, selected)
    assert post(api, {"batch": scan["batch"], "numbers": [2]})[0] == 400


def test_codex_review_import_media_and_no_frame_job(server, tmp_path, monkeypatch):
    from hashlib import sha256
    from sf6_analysis.codex_reviews import ReviewLibrary

    # Redirect the server's trusted video location to an isolated source directory.
    resolve = ReviewLibrary.video
    def isolated_video(library, doc):
        library.video_dirs = (tmp_path,)
        return resolve(library, doc)
    monkeypatch.setattr(ReviewLibrary, "video", isolated_video)
    headers = auth(server)
    raw = b"sample-video"
    key = sha256(raw).hexdigest()
    doc = dict(schema="sf6.codex.v1", title="対空", role="プロ", character="舞", player="P2",
               opponent="豪鬼", summary="テスト", video_name="clip.mp4", video_sha256=key, duration_s=2,
               events=[dict(round=1, category="対空", rating="注目", title="前飛び", start_s=0, end_s=1,
                            observation="ガード", advice="上を見る")])
    body = json.dumps(doc).encode()
    for resource in ("/app_reviews.js", "/app_reviews.css", "/app_combat.js"):
        assert request(server, "GET", resource)[0] == 200
    assert request(server, "GET", "/api/reviews")[0] == 403
    assert request(server, "POST", "/api/reviews", body)[0] == 403
    assert request(server, "POST", "/api/reviews", b"{}", headers)[0] == 400
    status, result = request(server, "POST", "/api/reviews", body, headers)
    assert status == 200 and json.loads(result) == {"id": key}
    assert json.loads(request(server, "GET", "/api/reviews", headers=headers)[1])["items"][0]["count"] == 1
    item = "/api/reviews/item?id=" + key
    assert json.loads(request(server, "GET", item, headers=headers)[1]) == {"available": False, "review": doc}
    movie = "/api/video?review=" + key
    assert request(server, "GET", movie, headers=headers)[0] == 404
    (tmp_path / "clip.mp4").write_bytes(raw)
    assert json.loads(request(server, "GET", item, headers=headers)[1])["available"]
    assert request(server, "GET", movie)[0] == 403
    assert request(server, "HEAD", movie, headers=headers) == (200, b"")
    assert request(server, "GET", movie, headers=headers | {"Range": "bytes=2-5"}) == (206, raw[2:6])
    assert server.app_state.worker is None


def test_csv_upload_plot_download_and_wrong_token(server,tmp_path):
    headers=auth(server);headers['X-Filename']='result.csv'
    contents=write_csv(tmp_path/'f.csv').read_bytes()
    assert request(server,'POST','/api/upload?kind=csv',contents,headers)[0]==200
    status,data=request(server,'GET','/api/plot?metric=hp_ratio',headers=headers)
    assert status==200 and json.loads(data)['points'][0][1]==0
    assert request(server,'GET','/api/csv',headers=headers)==(200,contents)
    assert request(server,'POST','/api/cancel',headers={})[0]==403
    assert request(server,'POST','/api/cancel',headers={**headers,'Origin':'https://example.com'})[0]==403
    assert request(server,'GET','/',headers={'Host':'example.com'})[0]==403


def test_invalid_video_errors_and_next_csv_still_works(server,tmp_path):
    headers=auth(server)
    assert request(server,'POST','/api/upload?kind=video',b'not a video',headers)[0]==200
    server.app_state.worker.join(timeout=10)
    assert server.app_state.snapshot()['status']=='failed'
    assert request(server,'POST','/api/upload?kind=csv',write_csv(tmp_path/'f.csv').read_bytes(),headers)[0]==200
    assert server.app_state.snapshot()['has_csv']
    assert not server.app_state.snapshot()['has_video']
    assert server.app_state.video is None


def test_combined_plots_keep_units_and_missing_values(server,tmp_path):
    headers=auth(server)
    contents=write_csv(tmp_path/'f.csv').read_bytes()
    assert request(server,'POST','/api/upload?kind=csv',contents,headers)[0]==200
    status,body=request(server,'GET','/api/plots',headers=headers)
    plots=json.loads(body)['plots']
    assert status==200 and [p['metric'] for p in plots]==list(METRICS)
    assert all(p['points'][1][1] is None for p in plots)
    assert plots[0]['points'][2][1]==50
    assert plots[1]['points'][2][1]==.5
    assert all(p['time_based'] for p in plots)


def test_display_updates_api_csv_and_authorization(server,tmp_path):
    from test_display_updates import frames
    headers=auth(server)
    assert request(server,'GET','/api/display-updates',headers=headers)[0]==400
    contents=frames(tmp_path/'f.csv',[0]*3+[100]*3).read_bytes()
    assert request(server,'POST','/api/upload?kind=csv',contents,headers)[0]==200
    status,body=request(server,'GET','/api/display-updates',headers=headers)
    assert status==200 and json.loads(body)['candidate_count']==1
    status,body=request(server,'GET','/api/display-updates.csv',headers=headers)
    assert status==200 and 'first_new_image' in body.decode('utf-8-sig')
    assert request(server,'GET','/api/display-updates')[0]==403
    assert request(server,'GET','/api/display-updates.csv')[0]==403


@pytest.mark.parametrize('header,expected',[(None,(0,9)),('bytes=2-5',(2,5)),
    ('bytes=6-',(6,9)),('bytes=-3',(7,9)),('bytes=-20',(0,9)),('bytes=2-99',(2,9))])
def test_browser_media_ranges(header,expected):
    assert media_range(header,10)==expected


@pytest.mark.parametrize('header',['bytes=10-','bytes=4-2','bytes=-0','bytes=-','bytes=0-1,4-5','bad'])
def test_invalid_media_ranges(header):
    with pytest.raises(ValueError):media_range(header,10)


def test_media_streaming_seek_head_and_job_isolation(server,tmp_path):
    headers=auth(server);state=server.app_state
    job=state.begin('sample.mp4');state.video=tmp_path/'source.video'
    state.video.write_bytes(b'0123456789');state.update(status='complete',has_video=True)
    url=f'/api/video?job={job}&token={headers["X-SF6-Token"]}'
    assert request(server,'GET',url)==(200,b'0123456789')
    assert request(server,'GET',url,headers={'Range':'bytes=3-6'})==(206,b'3456')
    assert request(server,'GET',url,headers={'Range':'bytes=-2'})==(206,b'89')
    assert request(server,'GET',url,headers={'Range':'bytes=7-'})==(206,b'789')
    conn=http.client.HTTPConnection('127.0.0.1',server.server_port)
    conn.request('HEAD',url,headers={'Range':'bytes=3-6'})
    response=conn.getresponse()
    assert response.status==206 and response.read()==b''
    assert response.getheader('Content-Length')=='4'
    assert response.getheader('Content-Range')=='bytes 3-6/10'
    assert response.getheader('Accept-Ranges')=='bytes'
    assert response.getheader('Content-Type')=='video/mp4'
    conn.close()
    assert request(server,'GET',url,headers={'Range':'bytes=99-'})[0]==416
    assert request(server,'GET',f'/api/video?job={job}')[0]==403
    assert request(server,'GET','/api/status?token='+headers['X-SF6-Token'])[0]==403
    assert request(server,'GET',url,headers={'Origin':'https://example.com'})[0]==403
    state.begin('different.csv')
    assert request(server,'GET',url)[0]==404


def test_browser_modules_are_served_locally(server):
    for name in ('app_ui.js','app_plot.js','app_combos.js','app_antiair.js','app_jumps.js','app_contacts.js','app_antiair_analysis.js','app_auto_antiair.js'):
        status,body=request(server,'GET','/'+name)
        assert status==200 and body
        assert request(server,'GET','/'+name,headers={'Host':'example.com'})[0]==403


def test_combo_candidates_api_and_snapshots(server,tmp_path):
    from test_combo_candidates import combo_frames
    headers=auth(server)
    data=combo_frames(tmp_path/'f.csv',[0]*3+[100]*3+[0]*3).read_bytes()
    assert request(server,'GET','/api/combo-candidates',headers=headers)[0]==400
    assert request(server,'POST','/api/upload?kind=csv',data,headers)[0]==200
    status,body=request(server,'GET','/api/combo-candidates',headers=headers)
    assert status==200 and json.loads(body)['candidate_count']==1
    assert len(json.loads(body)['snapshots'])==12
    for url in ('/api/combo-candidates.csv','/api/candidate-snapshots.csv','/api/candidate-groups.csv'):
        assert request(server,'GET',url,headers=headers)[0]==200
        assert request(server,'GET',url)[0]==403


def test_manual_combo_ranges_persist_by_source_and_reject_stale_or_invalid_edits(server,tmp_path):
    from test_combo_candidates import combo_frames
    headers=auth(server)
    data=combo_frames(tmp_path/'f.csv',[0]*6+[100]*6+[0]*6,{4:{'p1_drive_stocks':5},11:{'p1_drive_stocks':2}}).read_bytes()
    assert request(server,'POST','/api/upload?kind=csv',data,headers)[0]==200
    report=json.loads(request(server,'GET','/api/combo-candidates',headers=headers)[1])
    body={'source_sha256':report['source_sha256'],'definition_version':report['definition_version'],'candidate_id':report['candidates'][0]['candidate_id'],'start_image':5,'end_image':10}
    assert request(server,'POST','/api/combo-range',json.dumps(body).encode())[0]==403
    status,response=request(server,'POST','/api/combo-range',json.dumps(body).encode(),headers)
    assert status==200 and json.loads(response)['candidates'][0]['drive_net_change']==-3
    for bad in ({**body,'source_sha256':'stale'}, {**body,'definition_version':'combo_display_episodes_v3'}, {**body,'start_image':12}, {**body,'candidate_id':[]}):
        assert request(server,'POST','/api/combo-range',json.dumps(bad).encode(),headers)[0]==400
    # Reopening the same CSV creates a new job but retains its hash-bound manual ranges.
    assert request(server,'POST','/api/upload?kind=csv',data,headers)[0]==200
    report=json.loads(request(server,'GET','/api/combo-candidates',headers=headers)[1])
    assert report['candidates'][0]['measurement_source']=='manual'
    status,csv_bytes=request(server,'GET','/api/combo-candidates.csv',headers=headers)
    assert status==200 and b'manual' in csv_bytes
    assert request(server,'POST','/api/combo-range',json.dumps({**body,'reset':True}).encode(),headers)[0]==200
    report=json.loads(request(server,'GET','/api/combo-candidates',headers=headers)[1])
    assert report['candidates'][0]['measurement_source']=='automatic' and report['manual_ranges']=={}


def test_busy_rejects_second_upload_and_cancel_is_cooperative(server):
    headers=auth(server);server.app_state.begin('first')
    assert request(server,'POST','/api/upload?kind=csv',b'abc',headers)[0]==400
    assert server.app_state.snapshot()['filename']=='first'
    assert request(server,'POST','/api/cancel',headers=headers)[0]==200
    assert server.app_state.cancel.is_set()


def test_antiair_review_create_update_remove_restore_export_and_persist(server,tmp_path):
    from test_antiair import record
    from test_display_updates import frames
    headers=auth(server)
    assert request(server,'GET','/api/antiair',headers=headers)[0]==400
    data=frames(tmp_path/'f.csv',[0]*30).read_bytes()
    assert request(server,'POST','/api/upload?kind=csv',data,headers)[0]==200
    def read():return json.loads(request(server,'GET','/api/antiair',headers=headers)[1])
    def mutate(report,**kwargs):
        body={'source_sha256':report['source_sha256'],'revision':report['revision'],**kwargs}
        return request(server,'POST','/api/antiair',json.dumps(body).encode(),headers)
    initial=read()
    assert request(server,'POST','/api/antiair',b'{}')[0]==403
    status,body=mutate(initial,action='save',record=record())
    assert status==200
    saved=json.loads(body);item=saved['records'][0];id=item['opportunity_id']
    assert len(saved['attempts'])==1 and saved['opportunities'][0]['source']=='manual_video_review'
    assert mutate(initial,action='save',record=record())[0]==400  # Stale revision.
    changed={**item,'attempts':[{'image':4,'outcome':'trade','move_name':'test'}]}
    assert mutate(saved,action='save',opportunity_id=id,record=changed)[0]==200
    assert request(server,'POST','/api/upload?kind=csv',data,headers)[0]==200
    saved=read();assert saved['attempts'][0]['outcome']=='trade'
    for route in ('antiair-opportunities.csv','antiair-attempts.csv','antiair-metrics.csv','antiair.json'):
        assert request(server,'GET','/api/'+route,headers=headers)[0]==200
        assert request(server,'GET','/api/'+route)[0]==403
    assert mutate(saved,action='remove',opportunity_id=id)[0]==200
    deleted=read();assert deleted['opportunities']==[]
    assert mutate(deleted,action='restore',opportunity_id=id,record=changed)[0]==200
    assert read()['records'][0]['opportunity_id']==id
    assert list((server.app_state.output/'antiair_reviews/history').rglob('*.json'))


def test_jump_job_api_auth_cancel_isolation_and_upload_exclusion(server,tmp_path,monkeypatch):
    import sf6_analysis.jump_jobs as jobs
    from test_display_updates import frames
    from sf6_analysis.provenance import file_hash
    started=threading.Event();release=threading.Event()
    def analyze(video,path,settings,**kwargs):
        started.set();assert release.wait(10)
        return dict(definition_version=jobs.VERSION,source_sha256=file_hash(path),tracks=[],candidates=[],
                    stop_reason='cancelled' if kwargs['cancelled']() else 'range_end',processed_images=0)
    monkeypatch.setattr(jobs,'analyze_jumps',analyze)
    headers=auth(server);state=server.app_state
    assert request(server,'POST','/api/jumps',b'{}',headers)[0]==400
    state.csv=frames(tmp_path/'f.csv',[0]*10);state.video=tmp_path/'video.mp4';state.video.write_bytes(b'test')
    body=json.dumps({'source_sha256':file_hash(state.csv)}).encode()
    assert request(server,'POST','/api/jumps',body)[0]==403
    assert request(server,'POST','/api/jumps',body,headers)[0]==200
    assert started.wait(10)
    try:
        assert request(server,'POST','/api/jumps',body,headers)[0]==400
        assert request(server,'POST','/api/upload?kind=csv',state.csv.read_bytes(),headers)[0]==400
        assert json.loads(request(server,'GET','/api/jumps',headers=headers)[1])['status']=='running'
        assert request(server,'POST','/api/jumps/cancel',b'',headers)[0]==200
    finally:release.set();state.jump_jobs.join()
    assert json.loads(request(server,'GET','/api/jumps',headers=headers)[1])['status']=='cancelled'
    for route in ('jumps.csv','jump-tracking.csv','jumps.json'):
        assert request(server,'GET','/api/'+route,headers=headers)[0]==200
        assert request(server,'GET','/api/'+route)[0]==403
    state.csv=frames(tmp_path/'other.csv',[0]*11)
    assert json.loads(request(server,'GET','/api/jumps',headers=headers)[1])['result'] is None


def video_fixture(path,width=1920,height=1080):
    with av.open(str(path),'w') as c:
        stream=c.add_stream('ffv1',rate=60);stream.width=width;stream.height=height;stream.pix_fmt='bgr0'
        for i in range(3):
            frame=av.VideoFrame.from_ndarray(np.full((height,width,3),i,np.uint8),format='bgr24')
            for packet in stream.encode(frame):c.mux(packet)
        for packet in stream.encode():c.mux(packet)
    return path


def test_video_to_real_pipeline_and_csv_plot(tmp_path):
    video=video_fixture(tmp_path/'video.mkv')
    state=AppState(ROOT,tmp_path/'out');state.begin('video.mkv')
    job=tmp_path/'job';job.mkdir()
    state.analyze(video,'match',job)
    assert state.snapshot()['status']=='complete' and state.snapshot()['frames']==3
    assert state.csv and read_plot(state.csv,'damage_display')['adopted']==[0,0]
    assert (job/'config.json').is_file()


def test_cancellation_preserves_partial_csv(tmp_path,monkeypatch):
    import sf6_analysis.app as module
    original=module.run_analysis
    video=video_fixture(tmp_path/'video.mkv')
    state=AppState(ROOT,tmp_path/'out');state.begin('video.mkv')
    def cancel_after_first(config,**kwargs):
        kwargs['progress']=lambda *args:state.stop()
        return original(config,**kwargs)
    monkeypatch.setattr(module,'run_analysis',cancel_after_first)
    job=tmp_path/'job';job.mkdir();state.analyze(video,'match',job)
    assert state.snapshot()['status']=='partial' and state.snapshot()['frames']==1
    assert state.csv.name=='frames.csv.partial'


def test_wrong_resolution_is_explained_before_analysis(tmp_path):
    video=video_fixture(tmp_path/'small.mkv',16,16)
    state=AppState(ROOT,tmp_path/'out');state.begin('small.mkv')
    job=tmp_path/'job';job.mkdir();state.analyze(video,'match',job)
    assert '1920' in state.snapshot()['message'] and state.snapshot()['status']=='failed'
    assert not (job/'config.json').exists()
