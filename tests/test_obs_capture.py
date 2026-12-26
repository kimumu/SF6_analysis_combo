import base64
import hashlib
import json
from pathlib import Path

from fractions import Fraction

import av
import numpy as np
import pytest

from sf6_analysis.capture.obs_controller import ObsClient, ObsError, RecordingOwner
from sf6_analysis.capture.record import capture_obs, counter_deltas, finalized_file, COUNTERS, REQUESTS
from sf6_analysis.cli import main
from sf6_analysis.provenance import file_hash



class Clock:
    def __init__(self): self.value=0
    def now(self): return self.value
    def sleep(self,seconds): self.value+=seconds


class Wire:
    def __init__(self, directory):
        self.directory=directory;self.calls=[];self.sent=[];self.events=[];self.active=False;self.duration=0;self.closed=False
        self.fail=None;self.inject=[];self.requests=set(REQUESTS)|{'GetStats'};self.file_bytes=b'example recording'
        self.scene='SF6 Analysis';self.kind='window_capture';self.fps=60;self.format='mkv';self.emit_start=True
        self.messages=[{'op':0,'d':{'rpcVersion':1,'authentication':{'salt':'salt','challenge':'challenge'}}}]
    def settimeout(self,value): pass
    def close(self): self.closed=True
    def event(self,state,path=None):
        return {'op':5,'d':{'eventType':'RecordStateChanged','eventData':{'outputState':'OBS_WEBSOCKET_OUTPUT_'+state,'outputPath':str(path) if path else None}}}
    def send(self,raw):
        request=json.loads(raw);self.sent.append(request)
        if request['op']==1:
            self.messages.append({'op':2,'d':{'negotiatedRpcVersion':1}});return
        body=request['d'];name=body['requestType'];self.calls.append(name);data={}
        self.messages.extend(self.inject);self.inject=[]
        if name==self.fail:
            self.messages.append(TimeoutError('SECRET server detail'));return
        if name=='GetVersion':data={'obsVersion':'32.0.0','obsWebSocketVersion':'5.6.0','availableRequests':list(self.requests)}
        if name=='GetVideoSettings':data={'baseWidth':1920,'baseHeight':1080,'outputWidth':1920,'outputHeight':1080,'fpsNumerator':self.fps,'fpsDenominator':1}
        if name=='GetProfileParameter':data={'parameterValue':{'Mode':'Simple','RecFormat2':self.format}[body['requestData']['parameterName']]}
        if name=='GetCurrentProgramScene':data={'currentProgramSceneName':self.scene}
        if name=='GetInputList':data={'inputs':[{'inputName':'capture','inputKind':self.kind}]}
        if name=='GetSceneItemList':data={'sceneItems':[{'sourceName':'capture','isGroup':False,'sceneItemEnabled':True}]}
        if name=='GetRecordDirectory':data={'recordDirectory':str(self.directory)}
        if name=='GetRecordStatus':
            if self.active:self.duration+=100
            data={'outputActive':self.active,'outputPaused':False,'outputDuration':self.duration}
        if name=='GetStats':data={key:0 for key in COUNTERS}
        if name=='StartRecord':
            self.active=True
            if self.emit_start:self.messages.extend([self.event('STARTING'),self.event('STARTED')])
        if name=='StopRecord':
            self.active=False
            path=self.directory/'recording.mkv';path.write_bytes(self.file_bytes)
            data={'outputPath':str(path)}
            self.messages.extend([self.event('STOPPING'),self.event('STOPPED',path)])
        self.messages.append({'op':7,'d':{'requestType':name,'requestId':body['requestId'],'requestStatus':{'result':True,'code':100},'responseData':data}})
    def recv(self):
        item=self.messages.pop(0)
        if isinstance(item,Exception):raise item
        return json.dumps(item)


@pytest.fixture
def wire(tmp_path):
    directory=tmp_path/'recordings';directory.mkdir()
    return Wire(directory)


def client(wire): return ObsClient('SECRET',connector=lambda:wire)


def capture(wire,tmp_path,**kwargs):
    clock=Clock()
    return capture_obs(tmp_path/'session','SECRET','SF6 Analysis',wire.directory,min_free_gib=0,
                       client_factory=lambda *a,**k:client(wire),sleep=clock.sleep,monotonic=clock.now,
                       register=kwargs.pop('register',lambda *a: {'status':'complete','quality_status':'review'}),**kwargs)


def test_auth_handshake_and_event_demultiplexing(wire):
    c=client(wire)
    identify=wire.sent[0]
    assert identify['d']['eventSubscriptions']==64
    secret=base64.b64encode(hashlib.sha256(b'SECRETsalt').digest())
    expected=base64.b64encode(hashlib.sha256(secret+b'challenge').digest()).decode()
    assert identify['d']['authentication']==expected
    owner=RecordingOwner(c);owner.start();owner.check()
    assert owner.started
    assert owner.stop()==str(wire.directory/'recording.mkv')
    assert wire.calls.count('StopRecord')==1
    with pytest.raises(ObsError):owner.stop()


@pytest.mark.parametrize('case',['no_auth','wrong_rpc','bad_json','disconnect'])
def test_invalid_handshake_closes_and_redacts(wire,case):
    if case=='no_auth':wire.messages=[{'op':0,'d':{'rpcVersion':1}}]
    if case=='wrong_rpc':wire.messages[0]['d']['rpcVersion']=0
    if case=='bad_json':wire.messages=[['SECRET']]
    if case=='disconnect':wire.messages=[OSError('SECRET')]
    with pytest.raises(ObsError) as exc:client(wire)
    assert 'SECRET' not in str(exc.value) and wire.closed


@pytest.mark.parametrize('port',[0,65536,True])
def test_invalid_connection_arguments_do_not_connect(wire,port):
    with pytest.raises(ValueError):ObsClient('SECRET',port=port,connector=lambda:wire)
    assert not wire.sent


def test_live_check_never_mutates_or_leaks_password(wire,tmp_path):
    result=capture(wire,tmp_path)
    assert result['status']=='complete' and result['mode']=='check'
    assert 'StartRecord' not in wire.calls and 'StopRecord' not in wire.calls
    assert 'SECRET' not in (tmp_path/'session/obs_session.json').read_text()
    assert all(value is None for value in result['statistics_delta'].values())


def test_record_registers_finalized_new_file_and_statistics(wire,tmp_path):
    called=[]
    def register(path,out,profile):
        called.append((path,out));return {'status':'complete','quality_status':'review'}
    result=capture(wire,tmp_path,seconds=2,register=register)
    assert result['status']=='complete' and result['quality_status']=='review'
    assert result['recording']['sha256']==hashlib.sha256(wire.file_bytes).hexdigest()
    assert not result['manual_recording_check_required'] and len(called)==1
    assert len(result['statistics'])==4 and result['statistics_delta']['outputSkippedFrames']==0


@pytest.mark.parametrize('case',['busy','game_capture','wrong_scene','wrong_fps','wrong_format','missing_request'])
def test_preflight_refusal_never_starts_or_stops(wire,tmp_path,case):
    if case=='busy':wire.active=True
    if case=='game_capture':wire.kind='game_capture'
    if case=='wrong_scene':wire.scene='Other'
    if case=='wrong_fps':wire.fps=30
    if case=='wrong_format':wire.format='mp4'
    if case=='missing_request':wire.requests.remove('StopRecord')
    result=capture(wire,tmp_path,seconds=1)
    assert result['status']=='failed'
    assert 'StartRecord' not in wire.calls and 'StopRecord' not in wire.calls


@pytest.mark.parametrize('request_name',['StartRecord','StopRecord','GetStats'])
def test_failed_requests_are_not_retried_and_details_are_redacted(wire,tmp_path,request_name):
    wire.fail=request_name
    result=capture(wire,tmp_path,seconds=1)
    assert result['status'] in ('failed','partial')
    assert wire.calls.count(request_name)==1
    assert 'SECRET' not in json.dumps(result)
    if request_name=='StartRecord':assert 'StopRecord' not in wire.calls
    if request_name=='StopRecord':assert result['manual_recording_check_required']


@pytest.mark.parametrize('event',['STOPPED','STARTED','PAUSED','file_changed'])
def test_external_transitions_disable_stop(wire,event):
    c=client(wire);owner=RecordingOwner(c);owner.start();owner.check()
    wire.inject=[wire.event(event)] if event!='file_changed' else [{'op':5,'d':{'eventType':'RecordFileChanged','eventData':{}}}]
    with pytest.raises(ObsError):owner.stop()
    assert 'StopRecord' not in wire.calls and not owner.owned


def test_missing_start_event_does_not_stop_uncertain_recording(wire,tmp_path):
    wire.emit_start=False
    result=capture(wire,tmp_path,seconds=1)
    assert result['status']=='partial' and result['manual_recording_check_required']
    assert 'StopRecord' not in wire.calls


def test_preexisting_file_is_not_registered(wire,tmp_path):
    (wire.directory/'recording.mkv').write_bytes(b'old file')
    result=capture(wire,tmp_path,seconds=1)
    assert result['status']=='partial' and result['recording'] is None


def test_absent_stats_are_missing_not_zero(wire,tmp_path):
    wire.requests.remove('GetStats')
    result=capture(wire,tmp_path,seconds=1)
    assert result['status']=='complete'
    assert all(value is None for value in result['statistics_delta'].values())


def test_counter_reset_and_missing_sample_never_make_zero():
    rows=[{'counters':{key:value for key in COUNTERS}} for value in [100,1,110]]
    assert all(value is None for value in counter_deltas(rows).values())
    rows[1]['counters']={key:None for key in COUNTERS}
    assert all(value is None for value in counter_deltas(rows).values())


@pytest.fixture
def recording(tmp_path):
    """Known VFR times with a nonzero origin and identical images (no dedup)."""
    video = tmp_path / "sample.mkv"
    pts = [1000, 1017, 1035, 1068, 1100]
    with av.open(str(video), "w") as output:
        stream = output.add_stream("ffv1", rate=60)
        stream.width, stream.height, stream.pix_fmt = 16, 16, "yuv420p"
        stream.time_base = Fraction(1, 1000)
        stream.codec_context.time_base = Fraction(1, 1000)
        for time in pts:
            frame = av.VideoFrame.from_ndarray(np.zeros((16, 16, 3), dtype=np.uint8), format="rgb24")
            frame.pts, frame.time_base = time, Fraction(1, 1000)
            output.mux(stream.encode(frame))
        output.mux(stream.encode())
    return video


def test_recording_connects_to_real_video_registration(wire, tmp_path, recording):
    from sf6_analysis.capture.register import register_video
    wire.file_bytes=recording.read_bytes()
    result=capture(wire,tmp_path,seconds=1,register=register_video)
    assert result['recording']['sha256']==file_hash(recording)
    assert (tmp_path/'session/registered/capture_metadata.json').is_file()
    assert (tmp_path/'session/registered/preview.png').is_file()
    assert result['quality_status']=='fail'  # fixture is 16x16 VFR, not acceptable 1080p60


def test_cli_no_plain_password_option_and_env_not_saved(wire,tmp_path,monkeypatch):
    from sf6_analysis.cli import build_parser
    with pytest.raises(SystemExit):build_parser().parse_args(['capture','record','--password','SECRET'])
    monkeypatch.setenv('SF6_OBS_PASSWORD','SECRET')
    monkeypatch.setattr('sf6_analysis.capture.record.ObsClient',lambda *a,**k:client(wire))
    # capture_obs default was bound at definition; use a wrapper to inject the fake connection.
    import sf6_analysis.capture.record as module
    original=module.capture_obs
    monkeypatch.setattr(module,'capture_obs',lambda *a,**k:original(*a,**k,client_factory=lambda *a,**k:client(wire)))
    assert main(['capture','live-check','--scene','SF6 Analysis','--recording-dir',str(wire.directory),
                 '--output',str(tmp_path/'cli'),'--min-free-gib','0'])==0
    assert 'SECRET' not in (tmp_path/'cli/obs_session.json').read_text()


def test_ctrl_c_during_recording_stops_owned_record_once(wire,tmp_path):
    clock=Clock();interrupted=False
    def sleep(seconds):
        nonlocal interrupted
        if not interrupted:
            interrupted=True
            raise KeyboardInterrupt
        clock.sleep(seconds)
    result=capture_obs(tmp_path/'session','SECRET','SF6 Analysis',wire.directory,seconds=10,min_free_gib=0,
                       client_factory=lambda *a,**k:client(wire),sleep=sleep,monotonic=clock.now,
                       register=lambda *a:{'status':'complete','quality_status':'review'})
    assert result['status']=='partial' and result['interrupted']
    assert result['recording'] and not result['manual_recording_check_required']
    assert wire.calls.count('StopRecord')==1


def test_response_id_mismatch_closes_connection(wire):
    c=client(wire)
    wire.inject=[{'op':7,'d':{'requestId':'wrong','requestType':'GetRecordStatus','requestStatus':{'result':True}}}]
    with pytest.raises(ObsError):c.request('GetRecordStatus')
    assert not c.healthy


def test_duration_regression_disables_stop(wire):
    c=client(wire);owner=RecordingOwner(c);owner.start();owner.check()
    wire.duration=-100
    with pytest.raises(ObsError):owner.stop()
    assert 'StopRecord' not in wire.calls


@pytest.mark.parametrize('case',['missing_event','wrong_event_path','missing_file','outside_directory'])
def test_finalization_rejects_unconfirmed_output(wire,tmp_path,case):
    c=client(wire);clock=Clock();path=wire.directory/'recording.mkv'
    if case!='missing_file':path.write_bytes(b'video')
    if case=='wrong_event_path':wire.inject=[wire.event('STOPPED',wire.directory/'other.mkv')]
    if case=='missing_file':wire.inject=[wire.event('STOPPED',path)]
    if case=='outside_directory':path=tmp_path/'outside.mkv'
    with pytest.raises(ObsError):finalized_file(c,str(path),wire.directory,set(),clock.sleep,clock.now,timeout=2)
    assert 'StopRecord' not in wire.calls


def test_no_output_overwrite(wire,tmp_path):
    capture(wire,tmp_path)
    before=(tmp_path/'session/obs_session.json').read_bytes()
    with pytest.raises(FileExistsError):capture(wire,tmp_path)
    assert (tmp_path/'session/obs_session.json').read_bytes()==before


def test_observed_skips_fail_quality(wire,tmp_path):
    original=wire.send
    count=0
    def send(raw):
        nonlocal count
        original(raw)
        if json.loads(raw).get('d',{}).get('requestType')=='GetStats':
            wire.messages[-1]['d']['responseData']['outputSkippedFrames']=count
            count+=1
    wire.send=send
    result=capture(wire,tmp_path,seconds=1)
    assert result['status']=='complete' and result['quality_status']=='fail'
    assert result['statistics_delta']['outputSkippedFrames']>0


@pytest.mark.parametrize('seconds',[0,float('nan'),float('inf'),43201,True])
def test_invalid_duration_creates_no_session(wire,tmp_path,seconds):
    with pytest.raises(ValueError):capture(wire,tmp_path,seconds=seconds)
    assert not (tmp_path/'session').exists() and not wire.sent
