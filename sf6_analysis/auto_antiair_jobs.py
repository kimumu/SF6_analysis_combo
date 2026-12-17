"""Cancellable automatic recognition, stored separately from reviewed anti-air records."""
import json
import threading
from uuid import uuid4

from .auto_antiair import analyze_auto_antiair, summarize, VERSION, COLUMNS, METRIC_COLUMNS
from .combo_candidates import table_csv
from .contact_candidates import EVIDENCE_COLUMNS
from .io.export import write_json_atomic
from .jump_candidates import TRACK_COLUMNS
from .provenance import file_hash


class AutoAntiairJobs:
    def __init__(self,output):
        self.output=output/'auto_antiair';self.lock=threading.Lock();self.cancel=threading.Event();self.thread=None
        self.state=dict(status='idle',processed_images=0,source_sha256=None,result=None)

    @property
    def active(self):
        with self.lock:return self.state['status']=='running'

    def snapshot(self,path):
        digest=file_hash(path) if path else None
        with self.lock:
            if digest==self.state['source_sha256']:return dict(self.state)
        saved=self.output/str(digest)/'latest.json'
        if digest and saved.exists():
            report=json.loads(saved.read_text(encoding='utf-8'))
            if report.get('source_sha256')!=digest or report.get('definition_version') not in (VERSION,'paired_motion_antiair_v1'):
                raise ValueError('自動対空結果の元CSVまたは定義版が一致しません。')
            return dict(status='cancelled' if report['stop_reason']=='cancelled' else 'complete',
                        processed_images=report['processed_images'],source_sha256=digest,result=report)
        return dict(status='idle',processed_images=0,source_sha256=digest,result=None)

    def start(self,video,path,settings):
        if video is None or path is None:raise ValueError('動画を選択して解析した結果から実行してください。')
        if not isinstance(settings,dict):raise ValueError('設定の形式が不正です。')
        digest=file_hash(path)
        if settings.get('source_sha256')!=digest:raise ValueError('CSVが変わりました。再読み込みしてください。')
        with self.lock:
            if self.state['status']=='running':raise ValueError('自動対空解析は実行中です。')
            self.cancel.clear();self.state=dict(status='running',processed_images=0,source_sha256=digest,result=None)
            self.thread=threading.Thread(target=self.run,args=(video,path,settings),daemon=False);self.thread.start()
            return dict(self.state)

    def run(self,video,path,settings):
        def progress(n):
            with self.lock:self.state['processed_images']=n
        try:
            report=analyze_auto_antiair(video,path,settings,cancelled=self.cancel.is_set,progress=progress)
            run_id='aat_'+uuid4().hex;report['run_id']=run_id
            for c in report['candidates']:c['candidate_id']=run_id+'_'+c['candidate_id']
            report['metrics']=summarize(report['candidates'])
            directory=self.output/report['source_sha256'];folder=directory/run_id;folder.mkdir(parents=True,exist_ok=False)
            for name,key,columns in [('candidates','candidates',COLUMNS),('metrics','metrics',METRIC_COLUMNS),
                                     ('tracking','tracks',TRACK_COLUMNS),('evidence','evidence',EVIDENCE_COLUMNS)]:
                (folder/(name+'.csv')).write_bytes(table_csv(report[key],columns))
            write_json_atomic(folder/'report.json',report);write_json_atomic(directory/'latest.json',report)
            with self.lock:self.state.update(status='cancelled' if report['stop_reason']=='cancelled' else 'complete',result=report)
        except Exception as exc:
            with self.lock:self.state.update(status='failed',error=str(exc))

    def stop(self):self.cancel.set()

    def join(self):
        if self.thread:self.thread.join()
