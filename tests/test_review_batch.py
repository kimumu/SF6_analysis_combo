import json
from pathlib import Path
from hashlib import sha256

import av
import numpy as np
import pytest

from sf6_analysis.codex_reviews import ReviewLibrary
from sf6_analysis.review_batch import hold, load_job, next_clip, pending, prepare, progress, queue, register
from sf6_analysis.review_media import make_proxy


def audited(doc):
    """Synthetic, one-round KO with a nonstandard starting HP and overkill."""
    hit = dict(id="d1", round=1, start_s=.2, end_s=.9, zone="中央", side="被", kind="コンボ",
               starter="打撃", phase="立ち回り", hit="NH", moves=["立ち中P", "奮迅脚～昇龍拳"],
               damage=1100, hp_loss=1000, note="テスト用のKO。", spent=dict(drive=0, sa=0, flame=0))
    contact = dict(round=1, start_s=.2, end_s=.4, zone="中央", move="立ち中P", note="初段",
                   outcome="被弾", damage_id="d1")
    check = dict(round=1, start_s=0, end_s=1.5, result="KO", ko_ids=["d1"], player_hp=[1000, 0],
                 opponent_hp=[1200, 1200], evidence="体力設定と入力履歴、決着を照合",
                 counts=dict(given=0, taken=1, attack=0, defense=0, contacts=1, impacts=0,
                             antiairs=0, drive=0, burnouts=0))
    doc["opponent"] = "ケン"
    doc["events"][0].update(start_s=0, end_s=1, zone="中央", damage_ids=["d1"], damage=1100, damage_side="被",
                            moves=list(hit["moves"]), observation="立ち中Pから奮迅脚～昇龍拳")
    doc["combat"] = dict(rounds=1, round_checks=[check], coverage="開幕からKOまで", setplay_coverage="全件",
                         damage=[hit], wakeups=[], contacts=[contact], drive=[], burnouts=[], antiairs=[],
                         drive_note="入力とゲージを照合", rate_note="全接触を確認")
    return doc


def movie(path, offset=0):
    with av.open(str(path), "w") as out:
        stream = out.add_stream("mpeg4", rate=10)
        stream.width, stream.height = 64, 48
        for index in range(15):
            frame = av.VideoFrame.from_ndarray(np.full((48, 64, 3), index + offset, dtype=np.uint8), format="rgb24")
            out.mux(stream.encode(frame))
        out.mux(stream.encode())


def test_folder_batch_registration_and_resume(tmp_path):
    folder = tmp_path / "自分の対戦"
    folder.mkdir()
    clip = folder / "Street Fighter 6 001.mp4"
    movie(clip)
    raw = clip.read_bytes()
    (folder / "Street Fighter 6 002.MP4").write_bytes(raw)
    (folder / "SF6空.mp4").write_bytes(b"")
    (folder / "SF6-OBS.mkv").touch()
    (folder / "その他.mp4").write_bytes(raw)
    library = ReviewLibrary(tmp_path / "app", [])
    scan = prepare(library, str(folder), player="P1")
    key = scan["batch"]
    assert scan["pending"] == 1
    assert {x["status"] for x in scan["items"]} == {"重複", "未解析", "録画中・読み込み不可", "MP4に再多重化が必要"}
    assert len(prepare(library, str(folder), sf6_only=False)["items"]) == 5
    assert pending(library, key, [2])["clips"] == []
    item, = pending(library, key, [1])["clips"]
    digest = sha256(raw).hexdigest()
    assert item["video_sha256"] == digest
    assert item["duration_s"] == pytest.approx(1.5)
    assert not library.folder.exists()

    result = tmp_path / "review.json"
    doc = dict(schema="sf6.codex.v1", title="テスト", role="自分", player="P1", character="舞", opponent="豪鬼",
               video_name=clip.name, duration_s=1.5, video_sha256=digest, summary="概要",
               events=[dict(round=1, start_s=0, end_s=1, title="場面", category="対空", rating="注目",
                            observation="打撃", advice="確認")])
    for change in (dict(character="ケン"), dict(role="プロ"), dict(player="P2"), dict(video_name="other.mp4"),
                   dict(video_sha256="a"*64), dict(duration_s=10)):
        result.write_text(json.dumps(dict(doc, **change)))
        with pytest.raises(ValueError):
            register(library, key, result)
    result.write_text(json.dumps(doc))
    clip.write_bytes(b"changed")
    with pytest.raises(ValueError, match="変更"):
        register(library, key, result)
    clip.write_bytes(raw)
    series = queue(library, key, [1])
    assert next_clip(library, series)["path"] == str(clip)
    with pytest.raises(ValueError, match="要再確認"):
        register(library, series, result)
    assert not library.folder.exists()
    assert progress(library)["pending"] == 1
    result.write_text(json.dumps(audited(doc)))
    assert register(library, series, result) == digest
    assert progress(library)["done"] == 1
    assert next_clip(library, series)["clip"] is None
    assert progress(library)["prompt"] == ""
    restarted = ReviewLibrary(tmp_path / "app", [])
    assert restarted.video(restarted.read(digest)) == clip
    assert pending(restarted, key)["clips"] == []
    assert prepare(restarted, str(folder))["pending"] == 0
    with pytest.raises(ValueError, match="登録済み"):
        register(restarted, key, result)
    clip.write_bytes(b"changed")
    assert restarted.video(doc) is None
    (tmp_path / "app" / "review_batches" / (key + ".json")).write_text("{}")
    with pytest.raises(ValueError, match="一覧"):
        load_job(restarted, key)


def test_series_persists_selection_order_and_holds(tmp_path):
    directory = tmp_path / "Street Fighter 6"
    directory.mkdir()
    library = ReviewLibrary(tmp_path / "analysis", [])
    assert progress(library) == {"batch": None}
    for number in range(1, 5):
        movie(directory / f"Street Fighter 6 2026.12.21 - 21.00.0{number}.mp4", number)
    movie(directory / "Street Fighter 6 2026-12-20 22-10.mp4", 16)
    batch = prepare(library, str(directory), recorded_on="2026-12-21")
    assert len(batch["items"]) == 4
    assert all(c["short"] for c in batch["items"])
    for invalid in ([], [1, 1], [True], [0], [5], "2", None):
        with pytest.raises(ValueError):
            queue(library, batch["batch"], invalid)
    key = queue(library, batch["batch"], [4, 2])
    assert key != batch["batch"]
    assert progress(library)["pending"] == 2
    assert [c["number"] for c in pending(library, key)["clips"]] == [1, 2]
    assert next_clip(library, key)["path"].endswith("02.mp4")
    hold(library, key, 1, "対象選手が不明")
    restarted = ReviewLibrary(tmp_path / "analysis", [])
    assert next_clip(restarted, key)["path"].endswith("04.mp4")
    assert progress(restarted)["held"] == 1
    assert len(pending(restarted, key)["clips"]) == 1
    assert pending(restarted, key, [1])["clips"] == []
    hold(restarted, key, 2, "録画が途中で終了")
    assert next_clip(restarted, key)["clip"] is None
    assert progress(restarted)["prompt"] == ""
    hold(restarted, key, 1, "")
    p = Path(next_clip(restarted, key)["path"])
    p.write_bytes(b"changed")
    assert next_clip(restarted, key)["path"] is None
    assert "変更" in next_clip(restarted, key)["error"]
    with pytest.raises(ValueError):
        hold(library, key, 3, "未選択")
    for invalid in ("yesterday", "2025-02-29", True):
        with pytest.raises(ValueError):
            prepare(library, str(directory), recorded_on=invalid)


def test_light_review_copy_keeps_timestamps_and_original(tmp_path):
    library = ReviewLibrary(tmp_path / "analysis", [])
    source = tmp_path / "SF6 original.mp4"
    movie(source)
    raw = source.read_bytes()
    job = prepare(library, str(tmp_path))
    clip, = pending(library, job["batch"])["clips"]
    proxy = make_proxy(source, tmp_path / "light", clip)
    assert proxy != source
    with av.open(str(proxy)) as media:
        assert not media.streams.audio
        assert [f.time for f in media.decode(video=0)] == pytest.approx([i / 10 for i in range(15)])
    assert source.read_bytes() == raw
    assert library.video(clip) == source
    assert progress(library, job["batch"])["done"] == 0
    stamp = proxy.stat().st_mtime_ns
    assert make_proxy(source, tmp_path / "light", clip).stat().st_mtime_ns == stamp


def test_one_request_produces_separate_match_results(tmp_path):
    library = ReviewLibrary(tmp_path / "analysis", [])
    for i in range(3):
        movie(tmp_path / f"SF6-{i}.mp4", offset=i * 22)
    scan = prepare(library, str(tmp_path))
    key = queue(library, scan["batch"], [1, 2, 3])
    assert key in progress(library)["prompt"]
    assert "単独解析" in progress(library)["prompt"]
    scoped = next_clip(library, key, [3])
    assert scoped["clip"]["number"] == 3
    assert "--only 3" in scoped["task"]
    chosen = next_clip(library, key, [3], move_logs=tmp_path / "other")
    assert Path(chosen["move_dir"]) == tmp_path / "other" / chosen["clip"]["video_sha256"]
    assert "docs/moves.md" in chosen["task"] and str(tmp_path / "other") in chosen["task"]
    assert "docs/moves.md" in progress(library, key)["prompt"]
    assert Path(scoped["draft_dir"]).parts[-2:] == (key, "3")
    with pytest.raises(ValueError):
        next_clip(library, key, [0])
    hold(library, key, 2, "表示が途中から")
    results = []
    while (item := next_clip(library, key)["clip"]) is not None:
        result = tmp_path / f'{item["number"]}.json'
        doc = dict(schema="sf6.codex.v1", title="試合" + str(item["number"]), role="自分",
                   player="P1", character="舞", opponent="豪鬼", summary="個別の解析",
                   video_name=item["video_name"], video_sha256=item["video_sha256"],
                   duration_s=item["duration_s"], events=[dict(round=1, start_s=0, end_s=1,
                   title="場面", category="対空", rating="注目", observation="打撃", advice="確認")])
        result.write_text(json.dumps(audited(doc)))
        results.append(register(library, key, result))
        assert len(results) <= 2
    assert len(set(results)) == len(library.catalog()["items"]) == 2
    assert [library.video(library.read(d)).name for d in results] == ["SF6-0.mp4", "SF6-2.mp4"]
    assert [c["status"] for c in progress(library)["clips"]] == ["登録済み", "保留", "登録済み"]
    hold(library, key, 2, "")
    assert next_clip(library, key)["clip"]["number"] == 2


def test_bad_scan_requests(tmp_path):
    library = ReviewLibrary(tmp_path, [])
    for kwargs in ({"role": "P1"}, {"player": "3"}, {"character": ""}, {"sf6_only": 1}):
        with pytest.raises(ValueError):
            prepare(library, str(tmp_path), **kwargs)
    for path in ("", "../videos", "//server/share", str(tmp_path / "missing")):
        with pytest.raises(ValueError):
            prepare(library, path)
    with pytest.raises(ValueError):
        pending(library, "../other")
