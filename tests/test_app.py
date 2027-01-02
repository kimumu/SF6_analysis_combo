import http.client
import json
from pathlib import Path
import re
import threading

import pytest

from sf6_analysis.app import make_server, media_range
from sf6_analysis.cli import build_parser

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def server(tmp_path):
    with make_server(ROOT, tmp_path / "app", move_logs=tmp_path / "move_logs") as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join(timeout=5)


def request(server, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
    try:
        conn.request(method, path, body, headers or {})
        response = conn.getresponse()
        return response.status, response.read()
    finally:
        conn.close()


def auth(server):
    status, page = request(server, "GET", "/")
    assert status == 200
    token = re.search(rb'name="sf6-token" content="([^"]+)"', page)
    return {"X-SF6-Token": token[1].decode()}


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


def test_codex_review_import_and_media(server, tmp_path, monkeypatch):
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
    token = headers["X-SF6-Token"]
    assert request(server, "GET", movie + "&token=" + token) == (200, raw)
    assert request(server, "GET", movie, headers=headers | {"Range": "bytes=-3"}) == (206, raw[-3:])
    assert request(server, "GET", movie, headers=headers | {"Range": "bytes=200-"})[0] == 416
    assert request(server, "GET", "/api/reviews?token=" + token)[0] == 403


def test_moves_remain_local_and_separate_from_match_export(server, tmp_path):
    headers = auth(server)
    key = "1" * 64
    doc = dict(schema="sf6.codex.v1", title="対空", role="プロ", character="舞", player="P2",
               opponent="豪鬼", summary="テスト", video_name="example.mp4", video_sha256=key, duration_s=2,
               events=[dict(round=1, category="対空", rating="注目", title="前飛び", start_s=0, end_s=1,
                            observation="ガード", advice="上を見る")])
    assert request(server, "POST", "/api/reviews", json.dumps(doc).encode(), headers)[0] == 200
    directory = tmp_path / "move_logs" / key
    directory.mkdir(parents=True)
    log = dict(schema="sf6.moves.trial1", video_sha256=key, player="P2", round=1, scope="抜粋",
               basis="同じコマの床", checks=[dict(start_s=0, end_s=1, P1=None, P2=0)],
               pending=[dict(s=.4, actor="P1", reason="入力のみ")], moves=[])
    path = directory / "moves-r1.json"
    path.write_text(json.dumps(log), encoding="utf-8")
    item = "/api/reviews/item?id=" + key
    assert request(server, "GET", item)[0] == 403
    assert json.loads(request(server, "GET", "/api/reviews", headers=headers)[1])["items"][0]["has_moves"]
    data = json.loads(request(server, "GET", item, headers=headers)[1])
    assert data["review"] == doc
    assert data["move_logs"]["rounds"][0]["pending"] == log["pending"]
    assert "move_logs" not in json.loads(request(server, "GET", item + "&summary=1", headers=headers)[1])
    path.write_bytes(b"{")
    data = json.loads(request(server, "GET", item, headers=headers)[1])
    assert data["review"] == doc and data["move_logs"]["errors"]


def test_review_page_and_assets(server):
    status, page = request(server, "GET", "/")
    assert status == 200
    html = page.decode()
    assert "Codex解析" in html and 'id="rvBatchOpen"' in html and 'id="quit"' in html
    assert "フレーム解析" not in html and "frameMode" not in html and "framePanel" not in html
    assert "__TOKEN__" not in html
    for name in ("app_ui.js", "app_reviews.js", "app_reviews.css", "app_combat.js", "app_compare.js",
                 "app_setplay.js", "app_moves.js"):
        status, asset = request(server, "GET", "/" + name)
        assert status == 200
        assert b"frameMode" not in asset and b"/api/status" not in asset


def test_frame_endpoints_removed(server):
    headers = auth(server)
    for url in ("/api/plots", "/api/csv", "/api/status", "/api/combo-candidates", "/api/antiair",
                "/api/video?job=1", "/app_plot.js", "/app_combos.js", "/app_antiair.js"):
        assert request(server, "GET", url, headers=headers)[0] == 404
    for url in ("/api/upload?kind=csv", "/api/upload?kind=video", "/api/cancel", "/api/jumps"):
        assert request(server, "POST", url, b"{}", headers)[0] == 404


def test_quit_requires_local_origin_and_token(server):
    headers = auth(server)
    assert request(server, "POST", "/api/quit")[0] == 403
    foreign = headers | {"Origin": "https://example.com"}
    assert request(server, "POST", "/api/quit", headers=foreign)[0] == 403
    assert request(server, "POST", "/api/quit", headers=headers)[0] == 200


def test_cli_keeps_viewer_and_recording_tools():
    parser = build_parser()
    assert parser.parse_args(["app", "--no-browser"]).no_browser
    assert parser.parse_args(["capture", "check", "--output", "check.json"]).capture_action == "check"
    for old in ("analyze", "batch", "report", "combo-candidates", "display-updates", "dataset", "evaluate"):
        assert old not in parser.format_help()


@pytest.mark.parametrize('header,expected',[(None,(0,9)),('bytes=2-5',(2,5)),
    ('bytes=6-',(6,9)),('bytes=-3',(7,9)),('bytes=-20',(0,9)),('bytes=2-99',(2,9))])
def test_browser_media_ranges(header,expected):
    assert media_range(header,10)==expected


@pytest.mark.parametrize('header',['bytes=10-','bytes=4-2','bytes=-0','bytes=-','bytes=0-1,4-5','bad'])
def test_invalid_media_ranges(header):
    with pytest.raises(ValueError):media_range(header,10)
