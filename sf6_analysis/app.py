"""Small loopback-only application for selecting a video and plotting its frame CSV."""
from __future__ import annotations

import csv
import json
import math
import mimetypes
import os
from pathlib import Path
import secrets
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit, unquote
from uuid import uuid4
import webbrowser

import av

from .config import load_config
from .codex_reviews import MAX_BYTES, ReviewLibrary, decode_review
from . import review_batch
from .io.export import write_json_atomic
from .io.video_source import VideoSource
from .pipeline import run_analysis

PROFILES = {"match": "replay_match_hud_1080p60.json", "training": "replay_hud_1080p60.json"}
METRICS = {
    "hp_ratio": ("体力", "%", 100, 100),
    "drive_stocks": ("ドライブゲージ", "本", 1, 6),
    "sa_stocks": ("SAゲージ", "本", 1, 3),
    "damage_display": ("ダメージ表示", "ダメージ", 1, None),
    "combo_damage_display": ("コンボダメージ表示", "ダメージ", 1, None),
}


def read_plot(path: Path, metric: str) -> dict:
    if metric not in METRICS:
        raise ValueError("表示項目が不正です。")
    label, unit, scale, maximum = METRICS[metric]
    points, timed, previous_time, previous_index = [], True, None, -1
    columns = [f"{p}_{metric}" for p in ("p1", "p2")]
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not {"video_frame_index", "timestamp_s", *columns}.issubset(reader.fieldnames or []):
            raise ValueError("このアプリの frames.csv を選択してください。必要な列がありません。")
        for row in reader:
            if None in row or any(row.get(key) is None for key in ("video_frame_index", "timestamp_s", *columns)):
                raise ValueError("CSVの行が途中で切れているか、列数が一致していません。")
            index = int(row["video_frame_index"])
            if index <= previous_index:
                raise ValueError("CSVの動画画像番号が重複または逆行しています。")
            stamp = float(row["timestamp_s"]) if row["timestamp_s"] else None
            if stamp is None or not math.isfinite(stamp) or (previous_time is not None and stamp <= previous_time):
                timed = False
            values = []
            for col in columns:
                value = float(row[col]) * scale if row[col] else None
                if value is not None and not math.isfinite(value):
                    raise ValueError("CSVに不正な数値が含まれています。")
                values.append(value)
            # Preserve discontinuities in image index as gaps in the plot.
            if previous_index >= 0 and index != previous_index + 1:
                points.append([index - .5, None, None, None])
            points.append([index, stamp, *values])
            previous_time, previous_index = stamp, index
    if not points:
        raise ValueError("CSVに表示できる画像がありません。")
    data = [[p[1] if timed and p[1] is not None else p[0], p[2], p[3], p[0]] for p in points]
    if timed:
        # A synthetic gap takes the following time, so time and image units never mix.
        for i,p in enumerate(points):
            if p[1] is None:
                data[i][0] = data[i+1][0]
    return {"metric": metric, "label": label, "unit": unit, "y_max": maximum, "time_based": timed,
            "x_label": "動画の時刻（秒）" if timed else "動画画像番号（時刻が不明・不連続のため）",
            "points": data, "adopted": [sum(p[j] is not None for p in data) for j in (1,2)]}


def read_video_timeline(path: Path) -> dict:
    """Video selection can tolerate duplicate PTS without pretending they are unique.

    Keep the graph's strict time-axis contract separate. Reversed/missing times
    cannot safely map the media position and still disable video selection.
    """
    frames=[];previous=None;previous_index=-1;duplicates=0
    with path.open(encoding='utf-8-sig',newline='') as handle:
        for row in csv.DictReader(handle):
            try:stamp=float(row['timestamp_s']);index=int(row['video_frame_index'])
            except (ValueError,TypeError,KeyError):
                return dict(available=False,frames=[],reason='missing_time')
            if not math.isfinite(stamp) or stamp<0 or index<=previous_index:
                return dict(available=False,frames=[],reason='invalid_time_or_index')
            if previous is not None:
                if stamp<previous:return dict(available=False,frames=[],reason='reversed_time')
                if stamp==previous:duplicates+=1
            frames.append([stamp,index]);previous=stamp;previous_index=index
    return dict(available=bool(frames),frames=frames,duplicate_images=duplicates,
                reason=None if frames else 'empty')


def read_media_timing(path: Path, video: Path | None) -> dict:
    """Map CSV's first-video-PTS origin to the browser's container time origin."""
    unknown = dict(offset_s=None)
    if video is None:
        return unknown
    with path.open(encoding='utf-8-sig', newline='') as handle:
        first = next(csv.DictReader(handle), None)
    if not first:
        return unknown
    try:
        origin = float(first['pts_s']) - float(first['timestamp_s'])
        if not math.isfinite(origin):
            return unknown
        with av.open(str(video)) as container:
            if container.start_time is None:
                return unknown
            container_origin = container.start_time / av.time_base
        return dict(offset_s=origin-container_origin, csv_pts_origin_s=origin,
                    container_start_s=container_origin)
    except (ValueError, TypeError, KeyError, OSError):
        return unknown


def media_range(header: str | None, size: int) -> tuple[int, int]:
    """Resolve a single HTTP byte range, including browser suffix/open-ended requests."""
    if size <= 0:
        raise ValueError("Empty media")
    if header is None:
        return 0, size - 1
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", header)
    if not match or not any(match.groups()):
        raise ValueError("Invalid range")
    first, last = match.groups()
    if not first:
        length = int(last)
        if length <= 0:
            raise ValueError("Invalid suffix range")
        return max(0, size - length), size - 1
    start, end = int(first), min(int(last), size - 1) if last else size - 1
    if start >= size or end < start:
        raise ValueError("Range outside media")
    return start, end


class AppState:
    def __init__(self, root: Path, output: Path):
        self.root, self.output = root.resolve(), output.resolve()
        self.lock = threading.Lock()
        self.cancel = threading.Event()
        self.worker = None
        from .jump_jobs import JumpJobs
        self.jump_jobs = JumpJobs(self.output)
        from .auto_antiair_jobs import AutoAntiairJobs
        self.auto_antiair_jobs = AutoAntiairJobs(self.output)
        self.csv = None
        self.video = None
        self.video_type = "video/mp4"
        self.state = {"status": "idle", "message": "動画を選ぶと解析を開始します。", "frames": 0, "has_csv": False}

    def update(self, **values):
        with self.lock:
            self.state.update(values)

    def snapshot(self):
        with self.lock:
            return dict(self.state)

    def begin(self, filename):
        with self.lock:
            if self.state["status"] in ("uploading", "running", "stopping") or self.jump_jobs.active or self.auto_antiair_jobs.active:
                raise ValueError("解析中です。完了するまでお待ちください。")
            self.cancel.clear()
            self.csv = None
            self.video = None
            self.state = {"status": "uploading", "message": "ファイルを読み込み中…", "filename": filename,
                          "frames": 0, "has_csv": False, "has_video": False, "job_id": uuid4().hex}
            return self.state["job_id"]

    def analyze(self, video, profile, job_dir):
        try:
            self.update(status="running", message="動画と画面サイズを確認中…")
            with av.open(str(video)) as container:
                stream = next(iter(container.streams.video), None)
                if stream is None:
                    raise ValueError("動画トラックがありません。")
                if (stream.width, stream.height) != (1920,1080):
                    raise ValueError("現在は1920×1080の動画に対応しています。録画の解像度を確認してください。")
                stream_index = stream.index
            config = {"config_version": "2.0", "match_id": "replay",
                      "input": {"video": str(video), "video_stream_index": stream_index},
                      "hud_profile": str(self.root / "profiles" / PROFILES[profile]),
                      "analysis": {"stage": "hud", "recognizers": ["hp", "drive", "sa", "numbers"]},
                      "output": {"root": str(job_dir / "results")}}
            config_path = job_dir / "config.json"
            write_json_atomic(config_path, config)
            cancel = self.cancel
            class CancelableSource(VideoSource):
                def frames(self, *args, **kwargs):
                    for frame in super().frames(*args, **kwargs):
                        if cancel.is_set():
                            raise KeyboardInterrupt
                        yield frame
            result = run_analysis(load_config(config_path, self.root), source_factory=CancelableSource,
                                  progress=lambda count, index: self.update(frames=count, message=f"{count:,} 画像を解析済み…"))
            run = Path(result["run_dir"])
            metadata = json.loads((run / "metadata.json").read_text(encoding="utf-8"))
            csv_path = run / metadata["files"]["frames"]["path"]
            self.csv = csv_path if result["frames"] else None
            self.update(status=result["run_status"], frames=result["frames"], has_csv=self.csv is not None,
                        run_dir=str(run), message=("解析が完了しました。" if result["run_status"] == "complete" else
                        "解析は途中で終了しました。保存できた範囲を表示します。"),
                        error=metadata.get("error"), quality_status=result["quality_status"])
        except BaseException as exc:
            self.update(status="failed", message=f"解析できませんでした：{exc}", error=None)

    def stop(self):
        self.jump_jobs.stop()
        self.auto_antiair_jobs.stop()
        if self.snapshot()["status"] in ("uploading", "running", "stopping"):
            self.cancel.set()
            self.update(status="stopping", message="中止しています。結果の保存までお待ちください…")


def make_server(root: Path, output: Path, port=0):
    state, token = AppState(root, output), secrets.token_urlsafe(32)
    reviews = ReviewLibrary(state.output, [state.root / "videos", review_batch.DEFAULT, review_batch.AUTO_REPLAYS])
    folder_lock = threading.Lock()
    range_lock = threading.Lock()
    antiair_lock = threading.Lock()
    contact_lock = threading.Lock()

    def validate_contact_references(report):
        for record in report['records']:
            for trial in record['attempts']:
                if trial['contact_candidate_id'] is None:
                    continue
                saved=state.output/'contact_evidence'/report['source_sha256']/(trial['contact_report_id']+'.json')
                if not saved.exists():
                    raise ValueError('参照する接触候補がありません。候補を抽出し直してください。')
                evidence=json.loads(saved.read_text(encoding='utf-8'))
                candidate=next((c for c in evidence['candidates'] if c['candidate_id']==trial['contact_candidate_id']),None)
                if evidence['source_sha256']!=report['source_sha256'] or evidence['actor_id']!=record['actor_id'] or candidate is None or candidate['image']!=trial['contact_image']:
                    raise ValueError('接触候補の元CSV・対空側・画像が一致しません。試行を外して候補を抽出し直してください。')

    def antiair_report(path):
        from .antiair import read_antiair, VERSION
        from .provenance import file_hash
        digest = file_hash(path)
        saved = state.output/'antiair_reviews'/f'{digest}.json'
        records = []
        if saved.exists():
            document = json.loads(saved.read_text(encoding='utf-8'))
            if document.get('source_sha256') != digest or document.get('definition_version') != VERSION:
                raise ValueError('対空記録の元CSVまたは定義版が一致しません。')
            records = document.get('records')
            if not isinstance(records, list):
                raise ValueError('対空記録の形式が不正です。')
        report = read_antiair(path, records)
        if report['source_sha256'] != digest:
            raise ValueError('CSVが更新されました。再読み込みしてください。')
        return report, saved

    def combo_report(path):
        from .combo_candidates import read_combo_candidates, VERSION
        from .provenance import file_hash
        digest = file_hash(path)
        saved = state.output/'combo_ranges'/f'{digest}.{VERSION}.json'
        legacy = state.output/'combo_ranges'/f'{digest}.json'
        ranges = {}
        if saved.exists():
            document = json.loads(saved.read_text(encoding='utf-8'))
            if document.get('source_sha256') != digest or document.get('definition_version') != VERSION:
                raise ValueError('保存した手動区間の元CSVまたは定義版が一致しません。')
            ranges = document.get('ranges')
            if not isinstance(ranges, dict):
                raise ValueError('保存した手動区間の形式が不正です。')
        report = read_combo_candidates(path, overrides=ranges)
        if legacy.exists():
            report['manual_ranges_notice']='旧方式の計測区間は保存されています。コンボの区切りが変わったため、新しい一覧で計測区間を確認してください。'
        if report['source_sha256'] != digest:
            raise ValueError('CSVが更新されました。再読み込みしてください。')
        return report, saved

    page = (Path(__file__).with_name("app_ui.html").read_text(encoding="utf-8")
            .replace("__REVIEWS__", Path(__file__).with_name("app_reviews.html").read_text(encoding="utf-8"))
            .replace("__TOKEN__", token).encode("utf-8"))
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, data, content_type="application/json; charset=utf-8", status=200, filename=None):
            if status >= 400:
                self.discard_small_body()
            body = json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8") if isinstance(data,dict) else data
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; media-src 'self' blob:; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; object-src 'none'")
            if filename:
                self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.end_headers()
            self.wfile.write(body)

        def read_body(self, size):
            chunk = self.rfile.read(size)
            self.body_read = getattr(self, 'body_read', 0) + len(chunk)
            return chunk

        def discard_small_body(self):
            # Closing with unread POST data can reset the TCP connection on Windows,
            # losing the error response. Never drain an unbounded upload or chunked body.
            if self.command != 'POST' or self.headers.get('Transfer-Encoding'):
                return
            try:
                remaining = int(self.headers.get('Content-Length', '0')) - getattr(self, 'body_read', 0)
            except ValueError:
                return
            if not 0 < remaining <= 65536:
                return
            timeout = self.connection.gettimeout()
            try:
                self.connection.settimeout(.25)
                self.read_body(remaining)
            except OSError:
                pass
            finally:
                self.connection.settimeout(timeout)

        def allowed(self, api=True):
            host = f"127.0.0.1:{self.server.server_port}"
            if self.headers.get("Host") != host or self.headers.get("Origin") not in (None, f"http://{host}"):
                self.send({"error":"接続元を確認できません。アプリの画面から操作してください。"},status=403)
                return False
            supplied = self.headers.get("X-SF6-Token", "")
            if urlsplit(self.path).path == "/api/video":
                supplied = parse_qs(urlsplit(self.path).query).get("token", [supplied])[0]
            if api and not secrets.compare_digest(supplied, token):
                self.send({"error":"アプリを開き直してください。"},status=403)
                return False
            return True

        def media(self, head=False):
            options = parse_qs(urlsplit(self.path).query)
            if "review" in options:
                try:
                    path = reviews.video(reviews.read(options["review"][0]))
                except (OSError, ValueError):
                    path = None
                content_type = "video/webm" if path and path.suffix.lower() == ".webm" else "video/mp4"
            else:
                with state.lock:
                    path, content_type, job = state.video, state.video_type, state.state.get("job_id")
                if options.get("job", [None])[0] != job:
                    path = None
            if path is None:
                self.send({"error":"この解析の動画がありません。"},status=404)
                return
            size = path.stat().st_size
            try:
                start, end = media_range(self.headers.get("Range"), size)
            except ValueError:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(206 if self.headers.get("Range") else 200)
            self.send_header("Content-Type", content_type)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end-start+1))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            if self.headers.get("Range"):
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            if not head:
                try:
                    with path.open("rb") as handle:
                        handle.seek(start)
                        remaining = end-start+1
                        while remaining:
                            chunk = handle.read(min(256*1024,remaining))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            remaining -= len(chunk)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass  # Seeking cancels a previous browser media request normally.

        def do_HEAD(self):
            if not self.allowed():
                return
            if urlsplit(self.path).path == "/api/video":
                self.media(head=True)
            else:
                self.send_response(404); self.send_header("Content-Length","0"); self.end_headers()

        def do_GET(self):
            parsed = urlsplit(self.path)
            if not self.allowed(api=parsed.path not in ("/", "/app_reviews.js", "/app_combat.js", "/app_setplay.js", "/app_compare.js", "/app_reviews.css", "/app_ui.js", "/app_plot.js", "/app_combos.js", "/app_antiair.js", "/app_jumps.js", "/app_contacts.js", "/app_antiair_analysis.js", "/app_auto_antiair.js")):
                return
            try:
                if parsed.path == "/":
                    self.send(page,"text/html; charset=utf-8")
                elif parsed.path in ("/app_reviews.js", "/app_combat.js", "/app_setplay.js", "/app_compare.js", "/app_reviews.css"):
                    mime = "text/css" if parsed.path.endswith(".css") else "text/javascript"
                    self.send(Path(__file__).with_name(parsed.path[1:]).read_bytes(), mime + "; charset=utf-8")
                elif parsed.path == "/api/reviews":
                    self.send(reviews.catalog())
                elif parsed.path == "/api/reviews/item":
                    doc = reviews.read(parse_qs(parsed.query).get("id", [""])[0])
                    self.send({"review": doc, "available": parse_qs(parsed.query).get("summary") != ["1"]
                               and reviews.video(doc) is not None})
                elif parsed.path == "/app_ui.js":
                    self.send(Path(__file__).with_name("app_ui.js").read_bytes(),"text/javascript; charset=utf-8")
                elif parsed.path == "/app_plot.js":
                    self.send(Path(__file__).with_name("app_plot.js").read_bytes(),"text/javascript; charset=utf-8")
                elif parsed.path == "/app_combos.js":
                    self.send(Path(__file__).with_name("app_combos.js").read_bytes(),"text/javascript; charset=utf-8")
                elif parsed.path == '/app_antiair.js':
                    self.send(Path(__file__).with_name('app_antiair.js').read_bytes(), 'text/javascript; charset=utf-8')
                elif parsed.path == '/app_jumps.js':
                    self.send(Path(__file__).with_name('app_jumps.js').read_bytes(), 'text/javascript; charset=utf-8')
                elif parsed.path == '/app_antiair_analysis.js':
                    self.send(Path(__file__).with_name('app_antiair_analysis.js').read_bytes(), 'text/javascript; charset=utf-8')
                elif parsed.path == '/app_auto_antiair.js':
                    self.send(Path(__file__).with_name('app_auto_antiair.js').read_bytes(), 'text/javascript; charset=utf-8')
                elif parsed.path == '/app_contacts.js':
                    self.send(Path(__file__).with_name('app_contacts.js').read_bytes(), 'text/javascript; charset=utf-8')
                elif parsed.path == "/api/video":
                    self.media()
                elif parsed.path == "/api/status":
                    self.send(state.snapshot())
                elif parsed.path == "/api/plot":
                    path = state.csv
                    if path is None:
                        raise ValueError("表示するCSVがありません。")
                    metric = parse_qs(parsed.query).get("metric", ["hp_ratio"])[0]
                    self.send(read_plot(path,metric))
                elif parsed.path == "/api/plots":
                    path = state.csv
                    if path is None:
                        raise ValueError("表示するCSVがありません。")
                    self.send({"plots":[read_plot(path,key) for key in METRICS],
                               "video_timing":read_media_timing(path,state.video),
                               "video_timeline":read_video_timeline(path)})
                elif parsed.path in ("/api/display-updates", "/api/display-updates.csv"):
                    from .display_updates import read_display_updates, updates_csv
                    path = state.csv
                    if path is None:
                        raise ValueError("表示するCSVがありません。")
                    report = read_display_updates(path)
                    if parsed.path.endswith(".csv"):
                        self.send(updates_csv(report), "text/csv; charset=utf-8", filename="display_updates.csv")
                    else:
                        self.send(report)
                elif parsed.path in ("/api/combo-candidates", "/api/combo-candidates.csv", "/api/candidate-snapshots.csv", "/api/candidate-groups.csv"):
                    from .combo_candidates import read_combo_candidates, table_csv, COLUMNS, SNAPSHOT_COLUMNS, GROUP_COLUMNS
                    path = state.csv
                    if path is None:
                        raise ValueError("表示するCSVがありません。")
                    with range_lock:
                        report, _ = combo_report(path)
                    if parsed.path == "/api/combo-candidates.csv":
                        self.send(table_csv(report['candidates'], COLUMNS), "text/csv; charset=utf-8", filename="combo_candidates.csv")
                    elif parsed.path == "/api/candidate-snapshots.csv":
                        self.send(table_csv(report['snapshots'], SNAPSHOT_COLUMNS), "text/csv; charset=utf-8", filename="candidate_snapshots.csv")
                    elif parsed.path == "/api/candidate-groups.csv":
                        self.send(table_csv(report['groups'], GROUP_COLUMNS), "text/csv; charset=utf-8", filename="candidate_groups.csv")
                    else:
                        self.send(report)
                elif parsed.path in ('/api/antiair', '/api/antiair.json', '/api/antiair-opportunities.csv', '/api/antiair-attempts.csv', '/api/antiair-metrics.csv', '/api/antiair-groups.csv', '/api/antiair-contexts.csv', '/api/antiair-snapshots.csv'):
                    from .antiair import OPPORTUNITY_COLUMNS, ATTEMPT_COLUMNS, METRIC_COLUMNS
                    from .combo_candidates import table_csv
                    path = state.csv
                    if path is None:
                        raise ValueError('解析CSVを開いてください。')
                    with antiair_lock:
                        report, _ = antiair_report(path)
                    if parsed.path.endswith('.csv'):
                        key = parsed.path.rsplit('-', 1)[1][:-4]
                        from .antiair_analysis import GROUP_COLUMNS, CONTEXT_COLUMNS, SNAPSHOT_COLUMNS
                        columns = {'opportunities':OPPORTUNITY_COLUMNS, 'attempts':ATTEMPT_COLUMNS, 'metrics':METRIC_COLUMNS,
                                   'groups':GROUP_COLUMNS, 'contexts':CONTEXT_COLUMNS, 'snapshots':SNAPSHOT_COLUMNS}[key]
                        table = report['analysis'][key] if key in ('groups', 'contexts', 'snapshots') else report[key]
                        self.send(table_csv(table, columns), 'text/csv; charset=utf-8', filename=parsed.path.split('/')[-1])
                    elif parsed.path.endswith('.json'):
                        self.send(report, filename='antiair.json')
                    else:
                        self.send(report)
                elif parsed.path in ('/api/jumps', '/api/jumps.csv', '/api/jump-tracking.csv', '/api/jumps.json'):
                    from .jump_candidates import TRACK_COLUMNS, CANDIDATE_COLUMNS
                    from .combo_candidates import table_csv
                    result=state.jump_jobs.snapshot(state.csv)
                    if parsed.path in ('/api/jumps','/api/auto-antiair'):
                        self.send(result)
                    elif result['result'] is None:
                        raise ValueError('保存できるジャンプ追跡結果がありません。')
                    elif parsed.path=='/api/jumps.json':
                        self.send(result['result'],filename='jump_report.json')
                    else:
                        tracking=parsed.path=='/api/jump-tracking.csv'
                        self.send(table_csv(result['result']['tracks' if tracking else 'candidates'],TRACK_COLUMNS if tracking else CANDIDATE_COLUMNS),
                                  'text/csv; charset=utf-8',filename='jump_tracking.csv' if tracking else 'jump_candidates.csv')
                elif parsed.path in ('/api/auto-antiair','/api/auto-antiair.json','/api/auto-antiair-candidates.csv','/api/auto-antiair-metrics.csv','/api/auto-antiair-tracking.csv','/api/auto-antiair-evidence.csv'):
                    from .auto_antiair import COLUMNS, METRIC_COLUMNS
                    from .jump_candidates import TRACK_COLUMNS
                    from .contact_candidates import EVIDENCE_COLUMNS
                    from .combo_candidates import table_csv
                    snapshot=state.auto_antiair_jobs.snapshot(state.csv)
                    if parsed.path=='/api/auto-antiair':
                        self.send(snapshot)
                    elif snapshot['result'] is None:
                        raise ValueError('自動対空の結果がありません。')
                    elif parsed.path.endswith('.json'):
                        self.send(snapshot['result'],filename='auto-antiair.json')
                    else:
                        suffix=parsed.path.rsplit('-',1)[1][:-4]
                        key,columns={'candidates':('candidates',COLUMNS),'metrics':('metrics',METRIC_COLUMNS),
                                     'tracking':('tracks',TRACK_COLUMNS),'evidence':('evidence',EVIDENCE_COLUMNS)}[suffix]
                        self.send(table_csv(snapshot['result'][key],columns),'text/csv; charset=utf-8',filename=parsed.path.split('/')[-1])
                elif parsed.path in ('/api/contacts','/api/contacts.csv','/api/contact-evidence.csv','/api/contacts.json'):
                    from .contact_candidates import read_contact_candidates, COLUMNS, EVIDENCE_COLUMNS
                    from .combo_candidates import table_csv
                    options=parse_qs(parsed.query)
                    path=state.csv
                    if path is None:
                        raise ValueError('解析CSVを開いてください。')
                    report=read_contact_candidates(path,options.get('actor_id',[''])[0],
                        int(options.get('start_image',[''])[0]),int(options.get('end_image',[''])[0]),
                        options.get('source_sha256',[''])[0])
                    folder=state.output/'contact_evidence'/report['source_sha256']
                    with contact_lock:
                        folder.mkdir(parents=True,exist_ok=True)
                        write_json_atomic(folder/(report['report_id']+'.json'),report)
                    if parsed.path.endswith('.csv'):
                        raw=parsed.path=='/api/contact-evidence.csv'
                        self.send(table_csv(report['evidence' if raw else 'candidates'],EVIDENCE_COLUMNS if raw else COLUMNS),
                                  'text/csv; charset=utf-8',filename='contact_evidence.csv' if raw else 'contact_candidates.csv')
                    elif parsed.path.endswith('.json'):
                        self.send(report,filename='contact_report.json')
                    else:
                        self.send(report)
                elif parsed.path == "/api/csv":
                    path = state.csv
                    if path is None:
                        raise ValueError("保存するCSVがありません。")
                    self.send(path.read_bytes(), "text/csv; charset=utf-8", filename=path.name)
                else:
                    self.send({"error":"Not found"},status=404)
            except (ValueError,OSError,KeyError) as exc:
                self.send({"error":str(exc)},status=400)

        def do_POST(self):
            self.body_read = 0
            self.close_connection = True
            if not self.allowed():
                return
            parsed = urlsplit(self.path)
            began = False
            try:
                if parsed.path in ("/api/reviews/folder", "/api/reviews/prepare", "/api/reviews/series"):
                    size = int(self.headers.get("Content-Length", "0"))
                    if self.headers.get("Transfer-Encoding") or not 0 < size <= 8192:
                        raise ValueError("フォルダ指定を確認してください。")
                    self.connection.settimeout(30)
                    data = json.loads(self.read_body(size))
                    if not isinstance(data, dict):
                        raise ValueError("フォルダ指定が正しくありません。")
                    if not folder_lock.acquire(blocking=False):
                        raise ValueError("別のフォルダを確認中です。完了後にお試しください。")
                    try:
                        if parsed.path.endswith("/folder"):
                            self.send({"folder": review_batch.choose_folder()})
                        elif parsed.path.endswith("/series"):
                            key = data.get("batch")
                            if "numbers" in data:
                                key = review_batch.queue(reviews, key, data["numbers"])
                            elif "retry" in data:
                                review_batch.hold(reviews, key, data["retry"], "")
                            self.send(review_batch.progress(reviews, key))
                        else:
                            folder = data.get("folder") or str(review_batch.DEFAULT)
                            if data.get("game_replays") is True:
                                if not review_batch.GAME_REPLAYS.is_dir():
                                    raise ValueError("ビデオ内に Street Fighter 6 がありません。録画フォルダを選んでください。")
                                folder = str(review_batch.GAME_REPLAYS)
                            elif data.get("auto_replays") is True:
                                if not review_batch.AUTO_REPLAYS.is_dir():
                                    raise ValueError("自動録画がありません。先に「SF6 直近1試合を録画.cmd」を実行してください。")
                                folder = str(review_batch.AUTO_REPLAYS)
                            result = review_batch.prepare(
                                reviews, folder,
                                role=data.get("role"), player=data.get("player"),
                                character=data.get("character"), sf6_only=data.get("sf6_only"),
                                recorded_on=data.get("recorded_on"))
                            if result["batch"]:
                                result["prompt"] = review_batch.request_text(state.root, result["batch"])
                            self.send(result)
                    finally:
                        folder_lock.release()
                    return
                if parsed.path == "/api/reviews":
                    size = int(self.headers.get("Content-Length", "0"))
                    if self.headers.get("Transfer-Encoding") or not 0 < size <= MAX_BYTES:
                        raise ValueError("解析JSONは2MB以内です。")
                    self.connection.settimeout(30)
                    raw = self.read_body(size)
                    if len(raw) != size:
                        raise ValueError("JSONの読み込みが中断されました。")
                    self.send({"id": reviews.save(decode_review(raw))})
                    return
                if parsed.path=='/api/auto-antiair/cancel':
                    state.auto_antiair_jobs.stop();self.send({'message':'中止を要求しました。'});return
                if parsed.path=='/api/jumps/cancel':
                    state.jump_jobs.stop();self.send({'message':'中止を要求しました。'});return
                if parsed.path in ('/api/jumps','/api/auto-antiair'):
                    size=int(self.headers.get('Content-Length','0'))
                    if self.headers.get('Transfer-Encoding') or not 0<size<=8192:
                        raise ValueError('追跡設定の送信サイズが不正です。')
                    self.connection.settimeout(30)
                    data=json.loads(self.read_body(size))
                    if not isinstance(data,dict):
                        raise ValueError('追跡設定が不正です。')
                    with state.lock:
                        if state.state['status'] in ('running','uploading','stopping') or state.jump_jobs.active or state.auto_antiair_jobs.active:
                            raise ValueError('動画解析が完了するまでお待ちください。')
                        jobs=state.jump_jobs if parsed.path=='/api/jumps' else state.auto_antiair_jobs
                        result=jobs.start(state.video,state.csv,data)
                    self.send(result);return
                if parsed.path == '/api/antiair':
                    from .antiair import read_antiair
                    size = int(self.headers.get('Content-Length', '0'))
                    if self.headers.get('Transfer-Encoding') or not 0 < size <= 65536:
                        raise ValueError('対空記録の送信サイズが不正です。')
                    self.connection.settimeout(30)
                    data = json.loads(self.read_body(size))
                    if not isinstance(data, dict) or data.get('action') not in ('save', 'remove', 'restore'):
                        raise ValueError('対空記録の操作が不正です。')
                    with antiair_lock, state.lock:
                        path = state.csv
                        if path is None:
                            raise ValueError('解析CSVを開いてください。')
                        report, saved = antiair_report(path)
                        if data.get('source_sha256') != report['source_sha256'] or data.get('revision') != report['revision']:
                            raise ValueError('CSVまたは記録が更新されています。対空欄を再読み込みしてください。')
                        records = report['records']
                        record_id = data.get('opportunity_id')
                        existing = next((r for r in records if r['opportunity_id'] == record_id), None)
                        if data['action'] in ('remove', 'restore') and not isinstance(record_id, str):
                            raise ValueError('記録IDが不正です。')
                        if data['action'] == 'remove':
                            if existing is None:
                                raise ValueError('対象の記録が見つかりません。')
                            records = [r for r in records if r['opportunity_id'] != record_id]
                        else:
                            item = data.get('record')
                            if not isinstance(item, dict):
                                raise ValueError('対空記録の形式が不正です。')
                            if data['action'] == 'restore':
                                if existing is not None:
                                    raise ValueError('対象IDは既に使われています。')
                            elif record_id is not None and existing is None:
                                raise ValueError('対象の記録が見つかりません。')
                            record_id = record_id or 'aa_'+uuid4().hex
                            records = [r for r in records if r['opportunity_id'] != record_id] + [{**item, 'opportunity_id':record_id}]
                        updated = read_antiair(path, records)
                        validate_contact_references(updated)
                        if updated['source_sha256'] != data['source_sha256']:
                            raise ValueError('CSVが更新されました。再読み込みしてください。')
                        write = {'definition_version':updated['definition_version'], 'source_sha256':updated['source_sha256'], 'records':updated['records']}
                        # Keep a recovery copy of each previous revision before replacing the live file.
                        if saved.exists():
                            history = saved.parent/'history'/saved.stem
                            history.mkdir(parents=True, exist_ok=True)
                            snapshot = history/(report['revision']+'.json')
                            if not snapshot.exists():
                                write_json_atomic(snapshot, json.loads(saved.read_text(encoding='utf-8')))
                        saved.parent.mkdir(parents=True, exist_ok=True)
                        write_json_atomic(saved, write)
                    self.send(updated); return
                if parsed.path == '/api/combo-range':
                    size = int(self.headers.get('Content-Length', '0'))
                    if self.headers.get('Transfer-Encoding') or not 0 < size <= 16384:
                        raise ValueError('手動区間の送信サイズが不正です。')
                    self.connection.settimeout(30)
                    data = json.loads(self.read_body(size))
                    if not isinstance(data, dict):
                        raise ValueError('手動区間の形式が不正です。')
                    from .combo_candidates import read_combo_candidates
                    with range_lock, state.lock:
                        path = state.csv
                        if path is None:
                            raise ValueError('解析CSVを開いてください。')
                        report, saved = combo_report(path)
                        if data.get('source_sha256') != report['source_sha256']:
                            raise ValueError('表示中のCSVが変わりました。再読み込みしてください。')
                        if data.get('definition_version') != report['definition_version']:
                            raise ValueError('コンボの区切り方が更新されました。ページを再読み込みしてください。')
                        candidate_id = data.get('candidate_id')
                        if not isinstance(candidate_id, str) or candidate_id not in {c['candidate_id'] for c in report['candidates']}:
                            raise ValueError('候補IDが不正です。')
                        ranges = dict(report['manual_ranges'])
                        if data.get('reset') is True:
                            ranges.pop(candidate_id, None)
                        else:
                            ranges[candidate_id] = {'start_image':data.get('start_image'), 'end_image':data.get('end_image')}
                        report = read_combo_candidates(path, overrides=ranges)
                        if report['source_sha256'] != data['source_sha256']:
                            raise ValueError('CSVが更新されました。再読み込みしてください。')
                        saved.parent.mkdir(parents=True, exist_ok=True)
                        write_json_atomic(saved, {'source_sha256':report['source_sha256'],
                                                'definition_version':report['definition_version'], 'ranges':ranges})
                    self.send(report); return
                if parsed.path == "/api/cancel":
                    state.stop(); self.send(state.snapshot()); return
                if parsed.path == "/api/folder":
                    if state.csv is None:
                        raise ValueError("結果フォルダーがありません。")
                    if os.name == "nt":
                        os.startfile(str(state.csv.parent))
                    self.send({"path":str(state.csv.parent)}); return
                if parsed.path == "/api/quit":
                    state.stop()
                    self.send({"message":"アプリを終了します。"})
                    threading.Thread(target=self.server.shutdown,daemon=True).start(); return
                if parsed.path != "/api/upload":
                    self.send({"error":"Not found"},status=404); return
                options = parse_qs(parsed.query)
                kind, profile = options.get("kind",["video"])[0], options.get("profile",["match"])[0]
                if kind not in ("video","csv") or profile not in PROFILES:
                    raise ValueError("ファイルの種類または画面設定が不正です。")
                size = int(self.headers.get("Content-Length", "0"))
                if self.headers.get("Transfer-Encoding") or not 0 < size <= (128*1024**2 if kind == "csv" else 16*1024**3):
                    raise ValueError("空のファイル、または容量の上限を超えています（動画16GB・CSV128MB）。")
                filename = unquote(self.headers.get("X-Filename", "video"))[:250]
                job_id = state.begin(filename); began=True
                directory = state.output / job_id
                directory.mkdir(parents=True, exist_ok=False)
                write_json_atomic(directory / "selection.json", {"filename":filename,"kind":kind,"profile":profile})
                destination = directory / ("frames.csv" if kind == "csv" else "source.video")
                self.connection.settimeout(30)
                remaining = size
                with destination.open("xb") as handle:
                    while remaining:
                        if state.cancel.is_set():
                            raise ValueError("読み込みを中止しました。")
                        chunk = self.read_body(min(1024**2,remaining))
                        if not chunk:
                            raise ValueError("ファイルの読み込みが途中で終了しました。")
                        handle.write(chunk); remaining-=len(chunk)
                if state.cancel.is_set():
                    raise ValueError("読み込みを中止しました。")
                if kind == "csv":
                    for metric in METRICS:
                        read_plot(destination,metric)
                    state.csv=destination
                    state.update(status="loaded",message="CSVを開きました。",has_csv=True,run_dir=str(directory))
                else:
                    with state.lock:
                        state.video = destination
                        state.video_type = mimetypes.guess_type(filename)[0] or "video/mp4"
                        state.state["has_video"] = True
                    state.update(status="running",message="解析を準備しています…")
                    state.worker = threading.Thread(target=state.analyze,args=(destination,profile,directory),daemon=False)
                    state.worker.start()
                self.send(state.snapshot())
            except (ValueError,OSError,KeyError) as exc:
                if began:
                    state.update(status="failed",message=str(exc),has_csv=False)
                try:
                    self.send({"error":str(exc)},status=400)
                except OSError:
                    pass
    server=ThreadingHTTPServer(("127.0.0.1",port),Handler)
    server.app_state=state
    return server


def serve(root: Path, output: Path, port=0, open_browser=True):
    server=make_server(root,output,port)
    address=f"http://127.0.0.1:{server.server_port}/"
    print(f"SF6解析アプリ: {address}\n終了するときは画面の「アプリを終了」を押してください。",flush=True)
    if open_browser:
        webbrowser.open(address)
    try:
        server.serve_forever(poll_interval=.2)
    except KeyboardInterrupt:
        pass
    finally:
        server.app_state.stop()
        if server.app_state.worker:
            server.app_state.worker.join()
        server.app_state.jump_jobs.join()
        server.app_state.auto_antiair_jobs.join()
        server.server_close()
