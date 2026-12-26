from copy import deepcopy
import json
import sys
from pathlib import Path

import pytest

from sf6_analysis import review_batch
from sf6_analysis.codex_reviews import ReviewLibrary, validate_review
from sf6_analysis.review_quality import TABLES, quality_issues, read_draft
from test_codex_reviews import sample
from test_review_batch import audited, movie


def match():
    return audited(sample())


def check(doc):
    return doc["combat"]["round_checks"][0]


def test_solo_batch_and_legacy(tmp_path):
    library = ReviewLibrary(tmp_path, [])
    old = sample()
    assert library.read(library.save(old)) == old
    with pytest.raises(ValueError, match="要再確認"):
        library.save(old, require_full=True)
    doc = match()
    assert library.read(library.save(doc, require_full=True)) == doc
    before = deepcopy(doc)
    doc["combat"]["damage"][0]["hp_loss"] = 700
    with pytest.raises(ValueError, match="差分\\+300"):
        library.save(doc)
    assert library.read(library.save(before)) == before


@pytest.mark.parametrize("change, expected", [
    (lambda d: check(d).update(player_hp=[10000, 0]), "差分+9000"),
    (lambda d: check(d).update(opponent_hp=[1200, 1000]), "与ダメージ"),
    (lambda d: check(d).update(player_hp=[True, 0]), "player_hp"),
    (lambda d: check(d).update(result="途中終了"), "決着"),
    (lambda d: check(d).update(result="時間切れ"), "決着"),
    (lambda d: check(d).update(ko_ids=[]), "ko_ids"),
    (lambda d: check(d).update(ko_ids=[{}]), "ko_ids"),
    (lambda d: check(d).update(round=2), "ラウンド番号"),
    (lambda d: check(d).update(end_s=.4), "区間外"),
    (lambda d: check(d)["counts"].update(contacts=4), "contacts"),
    (lambda d: check(d)["counts"].update(impacts=1), "impacts"),
    (lambda d: d["combat"].update(setplay_coverage="一部"), "セットプレイ"),
    (lambda d: d["combat"].update(coverage="攻防の抜粋"), "抜粋"),
    (lambda d: d["combat"].pop("antiairs"), "antiairs"),
    (lambda d: d["combat"].update(contacts=[]), "damage_id"),
    (lambda d: d["combat"]["contacts"][0].update(outcome="ガード"), "接触"),
    (lambda d: d["combat"]["contacts"][0].update(damage_id="wrong"), "接触"),
    (lambda d: d["combat"]["damage"][0].update(hp_loss=None), "実減少"),
    (lambda d: d["combat"]["damage"][0].update(hit="不明"), "初段"),
    (lambda d: d["combat"]["damage"][0]["spent"].update(drive=None), "消費"),
    (lambda d: d["combat"]["damage"][0].update(moves=["蹴り", "追撃"]), "具体的"),
    (lambda d: d["combat"]["damage"][0].update(moves=["打撃", "小技"]), "具体的"),
    (lambda d: d["combat"]["damage"][0].update(moves=["昇龍拳"]), "技順"),
    (lambda d: d["events"][0].update(moves=["蹴り→追撃"]), "具体的"),
    (lambda d: d["combat"]["damage"][0].update(moves=["立ち中P", "奮迅脚～蹴り"]), "具体的"),
    (lambda d: d["events"][0].pop("damage_ids"), "KOの明細"),
    (lambda d: d["events"][0].update(damage=1099), "解説のダメージ"),
    (lambda d: d["events"][0].update(damage_side="与"), "解説のダメージ"),
    (lambda d: d["events"][0].update(end_s=.1), "区間"),
])
def test_recheck_incomplete_drafts(change, expected):
    doc = match()
    change(doc)
    assert expected in " ".join(quality_issues(validate_review(doc)))


def test_mai_setplay_is_only_required_for_mai():
    doc = match()
    doc["combat"].pop("setplay_coverage")
    doc["character"] = "Mai"
    assert any("セットプレイ" in x for x in quality_issues(validate_review(doc)))
    doc["character"] = "リュウ"
    assert quality_issues(validate_review(doc)) == []


def test_chips_timeout_and_unknown_ko_display():
    doc = match()
    hit = doc["combat"]["damage"][0]
    hit.update(damage=None)
    doc["events"][0]["damage"] = 1000
    assert quality_issues(validate_review(doc)) == []
    hit.update(kind="削り", damage=150, hp_loss=150, moves=["強波動拳"], hit="対象外")
    doc["combat"]["contacts"][0]["outcome"] = "ガード"
    doc["events"][0]["damage"] = 150
    check(doc).update(ko_ids=[], result="時間切れ", player_hp=[1000, 850])
    assert quality_issues(validate_review(doc)) == []


def test_double_ko_is_counted_separately():
    doc = match()
    c = doc["combat"]
    c["damage"].append(dict(c["damage"][0], side="与", id="d2", damage=1200, hp_loss=1200))
    check(doc).update(result="ダブルKO", opponent_hp=[1200, 0], ko_ids=["d1", "d2"])
    check(doc)["counts"].update(given=1)
    doc["events"][0]["damage_ids"].append("d2")
    assert quality_issues(validate_review(doc)) == []


def test_round_files_register_independently_and_reject_wrong_video(tmp_path):
    movie(tmp_path / "SF6-a.mp4")
    movie(tmp_path / "SF6-b.mp4", 30)
    library = ReviewLibrary(tmp_path / "app", [])
    key = review_batch.prepare(library, str(tmp_path))["batch"]
    task = review_batch.next_clip(library, key)
    draft = Path(task["draft_dir"])
    draft.mkdir(parents=True)
    header = match()
    clip = task["clip"]
    for k in ("video_name", "video_sha256", "duration_s"):
        header[k] = clip[k]
    c = header["combat"]
    part = {k: c.pop(k) for k in TABLES}
    part.update(events=header.pop("events"), check=c.pop("round_checks")[0], video_sha256="b"*64)
    (draft / "match.json").write_text(json.dumps(header))
    with pytest.raises(ValueError, match="不足"):
        read_draft(draft)
    target = draft / "r1.json"
    target.write_text(json.dumps(part))
    with pytest.raises(ValueError, match="動画識別子"):
        read_draft(draft)
    part.update(video_sha256=clip["video_sha256"])
    part["check"]["player_hp"][0] = 3300
    target.write_text(json.dumps(part))
    with pytest.raises(ValueError, match="差分"):
        review_batch.register(library, key, draft)
    assert review_batch.progress(library, key)["pending"] == 2
    part["check"]["player_hp"][0] = 1000
    target.write_text(json.dumps(part))
    wrong_batch = draft.parent.parent / ("a" * 64) / "1"
    wrong_batch.mkdir(parents=True)
    merged = wrong_batch / "result.json"
    merged.write_text(json.dumps(read_draft(draft)))
    with pytest.raises(ValueError, match="受付番号"):
        review_batch.register(library, key, merged)
    wrong = draft.parent / "2"
    wrong.mkdir()
    for name in ("match.json", "r1.json"):
        (wrong / name).write_bytes((draft / name).read_bytes())
    with pytest.raises(ValueError, match="受付番号"):
        review_batch.register(library, key, wrong)
    assert review_batch.register(library, key, draft) == clip["video_sha256"]
    assert review_batch.next_clip(library, key)["clip"]["number"] == 2
    assert review_batch.next_clip(library, key, [1])["clip"] is None


def test_check_command_read_only(tmp_path, monkeypatch, capsys):
    src = tmp_path / "review.json"
    monkeypatch.setattr(sys, "argv", ["review_batch", "check", str(src)])
    monkeypatch.setattr(review_batch, "ROOT", tmp_path)
    src.write_text(json.dumps(match()))
    review_batch.main()
    assert json.loads(capsys.readouterr().out)["ok"]
    src.write_text(json.dumps(sample()))
    with pytest.raises(SystemExit) as exc:
        review_batch.main()
    assert exc.value.code == 1
    assert not json.loads(capsys.readouterr().out)["ok"]
    assert list(tmp_path.iterdir()) == [src]


def test_different_rounds_cannot_balance_each_other_or_reuse_contacts():
    doc = match()
    other = deepcopy(doc)
    event = other["events"][0]
    event.update(round=2, start_s=2, end_s=3, damage_ids=["r2"], comparison="r2")
    doc["events"].append(event)
    log = doc["combat"]
    log["rounds"] = 2
    log["round_checks"].append(dict(check(doc), round=2, start_s=2, end_s=3, ko_ids=["r2"]))
    log["damage"].append(dict(log["damage"][0], id="r2", round=2, start_s=2.2, end_s=2.9))
    log["contacts"].append(dict(log["contacts"][0], round=2, start_s=2.2, end_s=2.4, damage_id="r2"))
    assert quality_issues(validate_review(doc)) == []
    log["contacts"][1]["damage_id"] = "d1"
    log["damage"][0]["hp_loss"] = 900
    log["damage"][1]["hp_loss"] = 1100
    issues = quality_issues(validate_review(doc))
    assert any("R1" in x and "+100" in x for x in issues)
    assert any("R2" in x and "-100" in x for x in issues)
    assert any("R2" in x and "接触" in x for x in issues)


def test_does_not_accept_missing_meter_actions_or_misclassify_a_named_kick():
    doc = match()
    c = doc["combat"]
    c["damage"][0].update(side="与", moves=["風鎌蹴り", "OD花蝶扇"], spent=dict(drive=2, sa=0, flame=0))
    c["contacts"] = []
    doc["events"][0].update(damage_side="与")
    check(doc).update(player_hp=[1200, 1200], opponent_hp=[1000, 0])
    check(doc)["counts"].update(given=1, taken=0, contacts=0)
    assert any("D消費" in x for x in quality_issues(validate_review(doc)))
    c["drive"] = [dict(round=1, start_s=.4, end_s=.6, zone="中央", move="OD花蝶扇", action="OD技",
                       before=6, after=4, cost=2, note="HUD確認")]
    check(doc)["counts"].update(drive=1)
    assert quality_issues(validate_review(doc)) == []
    c["drive"][0]["after"] = None
    assert any("使用前後" in x for x in quality_issues(validate_review(doc)))
