from copy import deepcopy
import json

import pytest

from sf6_analysis.move_logs import has_logs, load_rounds


@pytest.fixture
def review():
    return dict(schema="sf6.codex.v1", player="P2", video_sha256="1" * 64, duration_s=12,
                combat=dict(rounds=2, round_checks=[dict(round=1, start_s=1, end_s=5),
                                                     dict(round=2, start_s=6, end_s=11)],
                            damage=[dict(id="d", round=1, start_s=3, end_s=4, side="与", kind="打撃")]))


@pytest.fixture
def log(review):
    guard = dict(id="a", actor="P1", start_s=2, end_s=2.9, move="立ち弱P", phase="地上戦",
                 kind="地上打撃", motion=["前進", "静止"], zone="中央", result="ガード",
                 evidence="ガード硬直", g0=dict(s=1.9, band="近", x=[770, 550], tick=24),
                 g1=dict(s=2.4, band="近"))
    reply = dict(guard, id="b", actor="P2", start_s=3, end_s=3.5, move="しゃがみ弱P",
                 link="打ち返し", prev_id="a", delay_f=0, g0=dict(s=3, band="近"), g1=None,
                 result="ヒット", evidence="ヒット表示", damage_ids=["d"])
    return dict(schema="sf6.moves.trial1", video_sha256=review["video_sha256"], player="P2",
                round=1, scope="ラウンド全体", basis="同一コマの床目盛り",
                checks=[dict(start_s=1, end_s=5, P1=1, P2=1)], moves=[guard, reply], pending=[])


def save(base, data, number=1):
    dest = base / ("1" * 64) / f"moves-r{number}.json"
    dest.parent.mkdir(exist_ok=True)
    dest.write_text(json.dumps(data), encoding="utf-8-sig")
    return dest


def test_separate_file_unchanged_and_distance_is_nullable(tmp_path, review, log):
    original = deepcopy(review)
    assert load_rounds(tmp_path, review) == {"rounds": [], "errors": []}
    path = save(tmp_path, log)
    raw = path.read_bytes()
    assert has_logs(tmp_path, "1" * 64) and not has_logs(tmp_path, "2" * 64)
    result = load_rounds(tmp_path, review)
    block, = result["rounds"]
    assert not result["errors"] and not block["issues"]
    assert block["moves"][0]["v0"] == 9.2
    assert block["moves"][0]["v1"] is None and block["moves"][1]["v0"] is None
    assert block["moves"][1]["delay_f"] == 0
    assert path.read_bytes() == raw and review == original


@pytest.mark.parametrize("change", [
    {"player": "P1"}, {"video_sha256": "2" * 64}, {"round": 2},
    {"checks": [dict(start_s=1, end_s=7, P1=1, P2=1)]},
    {"checks": [dict(start_s=1, end_s=13, P1=1, P2=1)]},
    {"pending": [dict(s=5, actor="P2", reason="境界外")]},
])
def test_wrong_match_or_interval_is_skipped(tmp_path, log, review, change):
    save(tmp_path, log | change)
    result = load_rounds(tmp_path, review)
    assert not result["rounds"] and len(result["errors"]) == 1


@pytest.mark.parametrize("change", [
    {"prev_id": "b"}, {"actor": "P1"}, {"delay_f": -1}, {"damage_ids": ["other"]},
    {"g0": dict(s=3, band="中", x=[100, 1280], tick=24)}, {"g0": dict(s=3, band="近", tick=0)},
    {"g0": dict(s=3, band="近", x=[100, 200], tick=float("nan"))},
    {"result": "発生前潰れ", "damage_ids": [], "g1": dict(s=3, band="近")},
])
def test_invalid_move_does_not_hide_valid_round(tmp_path, log, review, change):
    log["moves"][1].update(change)
    save(tmp_path, log)
    save(tmp_path, dict(log, round=2, moves=[], checks=[dict(start_s=6, end_s=11, P1=0, P2=0)]), 2)
    result = load_rounds(tmp_path, review)
    assert [b["round"] for b in result["rounds"]] == [2]
    assert len(result["errors"]) == 1 and result["errors"][0].startswith("R1 ")


def test_pending_and_unknown_counts_stay_distinct(tmp_path, log, review):
    log["checks"][0].update(P1=None, P2=2)
    log["pending"].append(dict(s=4.9, actor="P1", reason="入力のみ"))
    save(tmp_path, log)
    b, = load_rounds(tmp_path, review)["rounds"]
    assert b["unchecked"] == ["P1"] and len(b["issues"]) == 3
    assert len(b["moves"]) == 2 and len(b["pending"]) == 1


def test_partial_scope_and_legacy_review(tmp_path, review, log):
    log.update(scope="抜粋", moves=log["moves"][:1], checks=[dict(start_s=1, end_s=3, P1=1, P2=0)])
    save(tmp_path, log)
    assert load_rounds(tmp_path, review)["rounds"][0]["issues"] == []
    del review["combat"]
    assert load_rounds(tmp_path, review)["rounds"][0]["scope"] == "抜粋"
    save(tmp_path, log, 2).write_bytes(b"{")
    assert len(load_rounds(tmp_path, review)["errors"]) == 1
