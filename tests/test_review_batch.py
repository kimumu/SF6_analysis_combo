import json
from hashlib import sha256

import av
import numpy as np
import pytest

from sf6_analysis.codex_reviews import ReviewLibrary
from sf6_analysis.review_batch import load_job, pending, prepare, register


def movie(path):
    with av.open(str(path), "w") as out:
        stream = out.add_stream("mpeg4", rate=10)
        stream.width, stream.height = 64, 48
        for index in range(15):
            frame = av.VideoFrame.from_ndarray(np.full((48, 64, 3), index, dtype=np.uint8), format="rgb24")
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
    for change in (dict(role="プロ"), dict(player="P2"), dict(video_name="other.mp4"),
                   dict(video_sha256="a"*64), dict(duration_s=10)):
        result.write_text(json.dumps(dict(doc, **change)))
        with pytest.raises(ValueError):
            register(library, key, result)
    result.write_text(json.dumps(doc))
    clip.write_bytes(b"changed")
    with pytest.raises(ValueError, match="変更"):
        register(library, key, result)
    clip.write_bytes(raw)
    assert register(library, key, result) == digest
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
