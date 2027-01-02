"""End-to-end tests use generated clips and fictional observations only."""
import csv
import hashlib
import json
from pathlib import Path
import sys

import av
import numpy as np
import pytest

from sf6_analysis import move_audit, move_frames, move_review, review_batch
from sf6_analysis.locations import locations
from sf6_analysis.move_logs import load_rounds


def run(monkeypatch, mod, *args):
    monkeypatch.setattr(sys, "argv", [mod.__name__, *map(str, args)])
    return mod.main()


def test_default_paths_and_explicit_overrides(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    assert locations(tmp_path) == (tmp_path.resolve(), (tmp_path / "move_logs").resolve())
    (tmp_path / "sf6.local.json").write_text(json.dumps({"data_root": "data", "move_logs": "extra"}))
    assert locations(tmp_path) == (data.resolve(), (tmp_path / "extra").resolve())
    assert locations(tmp_path, project_root=data)[1] == (data / "move_logs").resolve()
    assert locations(tmp_path, move_logs=data)[1] == data.resolve()


@pytest.mark.parametrize("config", [{"data_root": "absent"}, {"move_logs": 1}, {"unexpected": "x"}, []])
def test_no_silent_fallback_for_invalid_locations(tmp_path, config):
    (tmp_path / "sf6.local.json").write_text(json.dumps(config))
    with pytest.raises(ValueError):
        locations(tmp_path)


def test_repository_instructions_and_storage_are_not_confused(tmp_path, monkeypatch, capsys):
    data = tmp_path / "archive"
    data.mkdir()
    moves = tmp_path / "moves"
    (tmp_path / "sf6.local.json").write_text(json.dumps({"data_root": "archive", "move_logs": "moves"}))
    monkeypatch.setattr(review_batch, "ROOT", tmp_path)
    run(monkeypatch, review_batch, "paths")
    result = json.loads(capsys.readouterr().out)
    assert Path(result["reviews"]) == data / "analysis/app_runs/codex_reviews"
    assert Path(result["move_logs"]) == moves
    for prompt in (review_batch.request_text(tmp_path, "x", moves), review_batch.single_request("x", 2, moves)):
        assert str(tmp_path) in prompt and str(moves) in prompt
        assert "skills/sf6-replay-review/SKILL.md" in prompt and "docs/moves.md" in prompt
        assert str(data) not in prompt
    assert not moves.exists() and not list(data.iterdir())


def test_prepare_resume_and_export_legacy_review(tmp_path, monkeypatch, capsys):
    clip = tmp_path / "sample.mp4"
    clip.write_bytes(b"placeholder")
    key = hashlib.sha256(clip.read_bytes()).hexdigest()
    monkeypatch.setattr(move_review, "locations", lambda: (tmp_path, tmp_path / "logs"))
    args = ("prepare", clip, "--round", 1, "--start", 0, "--end", 11, "--player", "P1", "--basis", "床")
    assert run(monkeypatch, move_review, *args) == 0
    path = tmp_path / "logs" / key / "moves-r1.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert [c["start_s"] for c in doc["checks"]] == [0, 10]
    assert all(c["P1"] is c["P2"] is None for c in doc["checks"])
    doc["checks"] = [dict(start_s=0, end_s=11, P1=1, P2=0)]
    doc["pending"] = [dict(s=10.1, actor="P2", reason="入力のみ")]
    doc["moves"] = [dict(id="a", actor="P1", move="立ち中K", kind="地上打撃", start_s=1, end_s=2,
                         motion=["前進", "静止"], phase="地上戦", result="空振り", zone="中央",
                         g0=dict(s=1, band="中", x=[500, 800], tick=25), evidence="=1+1</script>")]
    path.write_text(json.dumps(doc))
    raw = path.read_bytes()
    assert run(monkeypatch, move_review, *args) == 0
    assert "入力のみ" in capsys.readouterr().out
    assert run(monkeypatch, move_review, *args[:-1], "別の基準") == 2
    assert path.read_bytes() == raw
    review = dict(schema="sf6.codex.v1", title="対空", role="プロ", character="舞", player="P1",
                  opponent="豪鬼", summary="テスト", video_name="sample.mp4", video_sha256=key, duration_s=11,
                  events=[dict(round=1, category="対空", rating="注目", title="前飛び", start_s=0, end_s=1,
                               observation="ガード", advice="上を見る")])
    ref = tmp_path / "review.json"
    ref.write_text(json.dumps(review))
    assert run(monkeypatch, move_audit, path, "--review", ref) == 1
    assert run(monkeypatch, move_review, "report", path, "--review", ref) == 1
    html = path.parent / "reports/moves-r1.html"
    page = html.read_text(encoding="utf-8")
    assert "__MOVE_DATA__" not in page and "入力のみ" in page and "=1+1</script>" not in page
    with html.with_suffix(".csv").open(encoding="utf-8-sig", newline="") as stream:
        row, = list(csv.DictReader(stream))
        assert row["始動目盛"] == "12.0" and row["観察メモ"].startswith("'=")
    assert run(monkeypatch, move_review, "report", path, "--review", ref) == 2
    assert html.read_text(encoding="utf-8") == page and path.read_bytes() == raw
    block, = load_rounds(tmp_path / "logs", review)["rounds"]
    assert block["issues"] == ["発動の有無が未解決 1件"]


def test_guide_example_and_shared_rules(monkeypatch):
    path = Path(__file__).resolve().parents[1] / "docs/moves.md"
    assert run(monkeypatch, move_audit, path, "--details", "--gold", path) == 0
    doc = move_audit.read(path)
    doc["moves"][0]["g0"]["x"][0] = 1280
    with pytest.raises(ValueError, match="座標"):
        move_audit.check(doc)


def test_scan_and_measure_generated_clip(tmp_path, monkeypatch):
    video = tmp_path / "synthetic.mp4"
    with av.open(str(video), "w") as output:
        stream = output.add_stream("mpeg4", rate=10)
        stream.width, stream.height = 160, 90
        for _ in range(8):
            frame = av.VideoFrame.from_ndarray(np.zeros((90, 160, 3), dtype="uint8"), format="bgr24")
            output.mux(stream.encode(frame))
        output.mux(stream.encode())
    red = tmp_path / "red.csv"
    assert run(monkeypatch, move_frames, "scan", video, 0, .8, red, "--round", 1) == 0
    data = dict(video_sha256=hashlib.sha256(video.read_bytes()).hexdigest(), round=1, moves=[],
                checks=[dict(start_s=0, end_s=.8)])
    assert move_review.compare_red(data, red)["total"] == 0
    with pytest.raises(ValueError, match="不一致"):
        move_review.compare_red(dict(data, round=2), red)
    points = tmp_path / "points.csv"
    points.write_text("ID,点,秒,P1x,P2x\na,g0,0.1,500,760\n", encoding="utf-8")
    result = tmp_path / "distance.csv"
    assert run(monkeypatch, move_frames, "measure", video, points, result) == 1
    assert "目盛不足" in result.read_text(encoding="utf-8-sig")
    assert run(monkeypatch, move_frames, "measure", video, points, result) == 2
