from copy import deepcopy
from hashlib import sha256
import json

import pytest

from sf6_analysis.codex_reviews import MAX_BYTES, ReviewLibrary, decode_review, validate_review


def sample():
    return {
        "schema": "sf6.codex.v1", "role": "自分", "player": "P1", "character": "舞",
        "opponent": "豪鬼", "title": "検証", "summary": "コンボ確認",
        "video_name": "sample.mp4", "video_sha256": sha256(b"test").hexdigest(),
        "duration_s": 5.5, "events": [
            {"start_s": 1, "end_s": 3, "round": 1, "category": "コンボ",
             "rating": "好判断", "title": "反撃", "observation": "弱忍蜂", "advice": "確認",
             "moves": ["弱P", "弱忍蜂"], "damage": 1000, "damage_side": "与", "advantage_f": 27,
             "gauge": {"sa": [0, 1], "drive": [3.5, None], "flame": [None, 5]},
             "comparison": "弱忍蜂後"}
        ]
    }


def detailed():
    doc = sample()
    damage = dict(id="d1", round=1, start_s=1, end_s=3, note="反撃", side="与", damage=3570,
                  hp_loss=3310, kind="コンボ", phase="起き攻め", starter="確定反撃", hit="PC",
                  moves=["しゃがみ中P", "立ち強P"], punished="OD昇龍拳", spent=dict(drive=2, sa=0, flame=2))
    wake = dict(round=1, start_s=0.6, end_s=3, note="リバーサル表示", role="攻め", knockdown="SA1",
                attack="様子見", attack_timing="対象外", defense="無敵技", defense_timing="最速",
                result="ガードして反撃", links=["d1"])
    doc["combat"] = dict(damage=[damage], wakeups=[wake], coverage="テスト")
    return doc


def with_setplay():
    doc = detailed()
    c = doc["combat"]
    c["setplay_coverage"] = "全件"
    c["damage"].insert(0, dict(c["damage"][0], id="d0", phase="立ち回り", start_s=0.01,
                               end_s=0.6, moves=["強龍炎舞", "強飛翔龍炎陣"]))
    c["wakeups"][0].update(
        knockdown="強飛翔龍炎陣", advantage_f=30, zone="相手が端",
        setplay=dict(source_id="d0", entry="技空振り", choice="屈中P空振り → ガード",
                     remaining_f=4, recovery="後方", frame_basis="表示確認", execution="対象外",
                     assessment="適切", reason="無敵技を警戒して端を維持", alternative="ガードが続けば再度投げ"))
    doc["events"][0]["category"] = "セットプレイ選択"
    return doc


def test_setplay_save_and_legacy(tmp_path):
    lib = ReviewLibrary(tmp_path, [])
    doc = with_setplay()
    assert lib.read(lib.save(doc)) == doc
    row = doc["combat"]["wakeups"][0]
    del row["advantage_f"]
    row["setplay"].update(source_id=None, frame_basis="不明", assessment="判断保留")
    assert validate_review(doc) == doc
    assert validate_review(detailed()) == detailed()


@pytest.mark.parametrize("change", [
    {"assessment": "ヒット"}, {"remaining_f": True}, {"frame_basis": "不明"},
    {"execution": "重ね成立"}, {"reason": ""}, {"alternative": ""},
    {"source_id": "d1"}, {"source_id": []}, {"source_id": "missing"}, {"choice": "長"*121},
])
def test_setplay_rejects_bad_choices(change):
    doc = with_setplay()
    doc["combat"]["wakeups"][0]["setplay"].update(change)
    with pytest.raises(ValueError):
        validate_review(doc)


@pytest.mark.parametrize("case", ["duplicate", "defense", "taken", "later", "missing", "coverage"])
def test_setplay_requires_one_attacking_wakeup_per_origin(case):
    doc = with_setplay()
    c = doc["combat"]
    row = c["wakeups"][0]
    if case == "duplicate":
        c["wakeups"].append(dict(row, links=[]))
    if case == "defense":
        row.update(role="守り", links=[])
    if case == "taken":
        c["damage"][0]["side"] = "被"
    if case == "later":
        c["damage"][0].update(start_s=3, end_s=4)
    if case == "missing":
        del row["setplay"]
    if case == "coverage":
        del c["setplay_coverage"]
    with pytest.raises(ValueError):
        validate_review(doc)


def test_combat_compatible_roundtrip_and_trade(tmp_path):
    doc = detailed()
    data = doc["combat"]
    data["damage"].append(dict(data["damage"][0], id="d2", side="被", damage=None, hp_loss=123))
    data["wakeups"][0]["links"].append("d2")
    lib = ReviewLibrary(tmp_path, [])
    assert lib.read(lib.save(doc)) == doc
    assert validate_review(sample()) == sample()


@pytest.mark.parametrize("part,changes", [
    ("damage", {"side": "プロ"}), ("damage", {"hp_loss": 3600}), ("damage", {"damage": -1}),
    ("damage", {"spent": {"drive": -1, "sa": 0, "flame": 0}}), ("damage", {"spent": {"drive": 1}}),
    ("damage", {"punished": ""}), ("damage", {"hit": "PCH"}), ("damage", {"start_s": 10}),
    ("damage", {"setup_drive": True}), ("damage", {"moves": [""]}),
    ("wakeups", {"role": "守り"}), ("wakeups", {"links": ["d1", "d1"]}),
    ("wakeups", {"links": ["absent"]}), ("wakeups", {"round": 2}), ("wakeups", {"end_s": 0.8}),
    ("wakeups", {"attack_timing": "即座"}), ("wakeups", {"defense": {}}),
])
def test_combat_rejects_invalid_rows(part, changes):
    doc = detailed()
    doc["combat"][part][0].update(changes)
    with pytest.raises(ValueError):
        validate_review(doc)


def test_combat_prevents_reuse_and_ambiguous_punish():
    for key in ("damage", "wakeups"):
        doc = detailed()
        doc["combat"][key] *= 2
        with pytest.raises(ValueError):
            validate_review(doc)
    doc = detailed()
    del doc["combat"]["damage"][0]["punished"]
    with pytest.raises(ValueError):
        validate_review(doc)


def with_drive():
    doc = detailed()
    data = doc["combat"]
    data["damage"].append(dict(data["damage"][0], id="d2", side="被", damage=400, hp_loss=310))
    data["drive"] = [dict(round=1, start_s=0.7, end_s=2, action="キャンセルドライブラッシュ",
                          move="中足", before=1.7, after=0, cost=3, note="使い切り")]
    data["burnouts"] = [dict(round=1, start_s=1, end_s=4, before=1.7, cause="ラッシュ",
                             finish="ラウンド終了", stun=True, stun_s=2, links=["d2"], note="画面端")]
    return doc


def test_drive_preserves_unknowns_and_separates_burnout_from_wakeup(tmp_path):
    doc = with_drive()
    data = doc["combat"]
    data["wakeups"][0]["links"].append("d2")
    data["drive"].append(dict(data["drive"][0], start_s=4.2, end_s=5, action="パリィ",
                              round=2, before=None, after=5.7, cost=None))
    data["burnouts"].append(dict(round=2, start_s=4.8, end_s=5, before=None, cause="ガード",
                                 finish="映像終了", stun=None, links=[], note="映像終了"))
    lib = ReviewLibrary(tmp_path, [])
    assert lib.read(lib.save(doc)) == doc
    data["burnouts"] = []
    assert validate_review(doc) == doc


@pytest.mark.parametrize("part,update", [
    ("drive", {"before": -0.5}), ("drive", {"after": 6.1}), ("drive", {"cost": True}),
    ("drive", {"cost": 0}), ("drive", {"action": "技"}), ("drive", {"move": ""}),
    ("burnouts", {"links": ["d2", "d2"]}), ("burnouts", {"links": ["d1"]}),
    ("burnouts", {"links": ["missing"]}), ("burnouts", {"round": 2}),
    ("burnouts", {"stun": False}), ("burnouts", {"stun_s": 4}), ("burnouts", {"stun": 1}),
    ("burnouts", {"before": "1"}), ("burnouts", {"finish": "KO"}), ("burnouts", {"links": {}}),
])
def test_reject_bad_drive_and_burnout_data(part, update):
    doc = with_drive()
    doc["combat"][part][0].update(update)
    with pytest.raises(ValueError):
        validate_review(doc)


def test_nonoverlapping_burnouts_cannot_share_damage():
    doc = with_drive()
    bo = doc["combat"]["burnouts"]
    bo.append(dict(bo[0], start_s=2.2, end_s=5, stun_s=2.6))
    with pytest.raises(ValueError):
        validate_review(doc)
    bo[0].update(end_s=2.2)
    with pytest.raises(ValueError):
        validate_review(doc)


def test_library_round_trip_match_replace_archive_and_isolate_invalid(tmp_path):
    captures = tmp_path / "videos"
    captures.mkdir()
    library = ReviewLibrary(tmp_path, [tmp_path / "missing", captures])
    original = sample()
    key = library.save(original)
    assert library.read(key) == original and library.video(original) is None
    source = captures / "sample.mp4"
    source.write_bytes(b"test")
    assert library.video(original) == source
    source.write_bytes(b"different")
    assert library.video(original) is None
    assert library.save(original) == key and not (library.folder / "history").exists()
    updated = dict(original, title="更新")
    assert library.save(updated) == key
    assert library.read(key) == updated
    assert decode_review(next((library.folder / "history").glob("*.json")).read_bytes()) == original
    (library.folder / "bad.json").write_bytes(b"{}")
    assert library.catalog()["invalid"] == ["bad.json"]
    assert library.catalog()["items"][0]["pairs"] == ["弱忍蜂後"]
    with pytest.raises(ValueError):
        library.read("../escape")


@pytest.mark.parametrize("bad", [
    {"start_s": -1}, {"end_s": float("inf")}, {"start_s": 3}, {"end_s": 5.6},
    {"end_s": float("nan")}, {"rating": "勝ち"}, {"round": True}, {"moves": []},
    {"gauge": {"drive": [None, None]}}, {"gauge": {"sa": [1, 4]}},
    {"gauge": {"flame": [1, 1.5]}}, {"gauge": {"drive": [6.1, 1]}},
    {"damage": -1000}, {"damage_side": "相手"}, {"advantage_f": 2.1}, {"extra": 1}
])
def test_review_event_validation(bad):
    doc = sample()
    doc["events"][0].update(bad)
    with pytest.raises(ValueError):
        validate_review(doc)


@pytest.mark.parametrize("name", ["../secret.mp4", "X:/secret.mp4", "sample.csv", r"..\sample.mp4", "data:sample.mp4"])
def test_only_video_basenames(name):
    with pytest.raises(ValueError):
        validate_review(dict(sample(), video_name=name))


def test_reject_ambiguous_timeline_and_malformed_upload():
    doc = sample()
    assert decode_review(json.dumps(doc).encode("utf-8-sig")) == doc
    doc["events"].append(deepcopy(doc["events"][0]))
    with pytest.raises(ValueError, match="時刻"):
        validate_review(doc)
    doc["events"][1].update(start_s=3, end_s=4)
    with pytest.raises(ValueError, match="比較"):
        validate_review(doc)
    for body in (b"\xff", b"null", b"[" * 2000, b" " * (MAX_BYTES + 1)):
        with pytest.raises(ValueError):
            decode_review(body)


def comparison_sample():
    doc = detailed()
    row = dict(round=1, start_s=1, end_s=2, zone="相手が端", note="確認", move="前跳び")
    doc["events"][0]["zone"] = "中央"
    doc["combat"].update(rounds=2, antiairs=[dict(row, outcome="見送り")],
                         contacts=[dict(row, outcome="ガード", impact=True)],
                         drive=[dict(row, outcome="ジャスパ", action="パリィ", cost=.5, before=5, after=5)],
                         rate_note="全ラウンド")
    return doc


def test_comparison_rounds_and_positions():
    doc = comparison_sample()
    assert decode_review(json.dumps(doc).encode()) == doc
    doc["combat"]["rounds"] = 1
    doc["events"][0]["round"] = 2
    with pytest.raises(ValueError):
        validate_review(doc)
    doc["combat"]["rounds"] = True
    doc["events"][0]["round"] = 1
    with pytest.raises(ValueError):
        validate_review(doc)


@pytest.mark.parametrize("part,changes", [
    ("damage", {"zone": 1}), ("events", {"zone": "右"}), ("wakeups", {"round": 3}),
    ("contacts", {"impact": 1}), ("contacts", {"outcome": "失敗"}), ("contacts", {"end_s": 10}),
    ("antiairs", {"impact": True}), ("antiairs", {"outcome": "ヒット"}), ("antiairs", {"zone": []}),
    ("drive", {"action": "インパクト"}), ("drive", {"action": "OD技"}), ("drive", {"outcome": "スタン"}),
])
def test_comparison_rejects_invalid_observations(part, changes):
    doc = comparison_sample()
    (doc if part == "events" else doc["combat"])[part][0].update(changes)
    with pytest.raises(ValueError):
        validate_review(doc)


@pytest.mark.parametrize("outcome", ["空振り", "回避", "インパクト返し", "潰し"])
def test_only_impact_trials_can_record_no_contact(outcome):
    doc = comparison_sample()
    contact = doc["combat"]["contacts"][0]
    contact["outcome"] = outcome
    assert validate_review(doc) == doc
    contact.pop("impact")
    with pytest.raises(ValueError):
        validate_review(doc)


@pytest.mark.parametrize("effect", ["スタン", "壁やられ"])
def test_impact_guard_consequence_is_separate_from_direct_hit(effect):
    doc = comparison_sample()
    contact = doc["combat"]["contacts"][0]
    contact["impact_effect"] = effect
    assert decode_review(json.dumps(doc).encode()) == doc
    for invalid in ({"impact": False}, {"outcome": "被弾"}, {"outcome": "パリィ"}, {"impact_effect": "ヒット"}):
        copy = deepcopy(doc)
        copy["combat"]["contacts"][0].update(invalid)
        with pytest.raises(ValueError):
            validate_review(copy)


def test_poison_after_display_needs_measured_interval_and_exact_sum():
    doc = sample()
    doc["opponent"] = "A.K.I."
    hit = dict(id="p", round=1, start_s=1, end_s=4.5, note="表示が消えてからも毒で減少。",
               side="被", damage=2588, hp_loss=2756, kind="コンボ", phase="守勢", starter="インパクト",
               hit="NH", moves=["立ち強K", "紫泡撤"], spent=dict(drive=0, sa=0, flame=0))
    doc["combat"] = dict(coverage="検証", damage=[hit], wakeups=[])
    with pytest.raises(ValueError):
        validate_review(doc)
    hit["post_poison"] = dict(start_s=1.7, end_s=4.5, hp_loss=168)
    assert validate_review(doc) == doc
    for change in (dict(hp_loss=169), dict(hp_loss=True), dict(start_s=0), dict(end_s=4.6),
                   dict(start_s=4.5), dict(end_s=None)):
        bad = deepcopy(doc)
        bad["combat"]["damage"][0]["post_poison"].update(change)
        with pytest.raises(ValueError):
            validate_review(bad)
    for change in (dict(side="与"), dict(note="確認"), dict(hp_loss=None), dict(damage=None)):
        bad = deepcopy(doc)
        bad["combat"]["damage"][0].update(change)
        with pytest.raises(ValueError):
            validate_review(bad)
