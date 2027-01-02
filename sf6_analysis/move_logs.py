"""Read-only round logs. Keep match JSON and move observations independent."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

from .codex_reviews import DIGEST, MAX_BYTES

# Structural rules for sf6.moves.trial1, compatible with the offline move audit.
SIDES = ("P1", "P2")
RESULTS = "ヒット ガード パリィ 空振り 発生前潰れ 相打ち アーマー 相殺 投げ抜け 中断 不明".split()
PHASES = "地上戦 攻め継続 守り 起き攻め 被起き攻め ダウン中の調整 コンボ 対空 飛び込み その他 不明".split()
KINDS = "地上打撃 空中打撃 飛び道具 投げ インパクト その他 不明".split()
MOTION = "前進 後退 静止 ラッシュ 空中 ダウン 硬直 その他 不明".split()
BANDS = "密着 近 中 遠 不明".split()
ZONES = "中央 自分が端 相手が端 不明".split()


def require(ok, problem):
    if not ok:
        raise ValueError(problem)


def number(n):
    return type(n) in (int, float) and math.isfinite(n)


def label(s):
    return isinstance(s, str) and bool(s.strip())


def gap(g):
    """Return floor tick intervals, or None for ordinal/unknown distance."""
    if g is None or "tick" not in g:
        return None
    return abs(g["x"][0] - g["x"][1]) / g["tick"]


def check_gap(g, start, end, name):
    require(isinstance(g, dict) and g.get("band") in BANDS, f"{name} 距離帯")
    require(number(g.get("s")) and start <= g["s"] <= end, f"{name} 測定時刻")
    if "tick" in g or "x" in g:
        x = g.get("x")
        require(isinstance(x, list) and len(x) == 2 and all(number(v) and 0 <= v < 1280 for v in x)
                and number(g.get("tick")) and g["tick"] > 0, f"{name} 座標と目盛り")


def _structure(d, review=None):
    require(d["schema"] == "sf6.moves.trial1" and d["player"] in SIDES, "形式・対象選手")
    require(isinstance(d["video_sha256"], str) and re.fullmatch("[a-f0-9]{64}", d["video_sha256"]),
            "元動画の識別子")
    require(type(d["round"]) is int and 1 <= d["round"] <= 99, "ラウンド")
    require(d["scope"] in ("ラウンド全体", "抜粋") and label(d["basis"]), "範囲・距離帯の基準")
    blocks, moves, pending = d["checks"], d["moves"], d["pending"]
    require(isinstance(blocks, list) and blocks and isinstance(moves, list)
            and isinstance(pending, list), "区間、技、保留の配列")
    last = None
    for block in blocks:
        a, b = block["start_s"], block["end_s"]
        require(number(a) and number(b) and 0 <= a < b and (last is None or a == last),
                "確認区間が不連続、重複または逆順")
        last = b
    lo, hi = blocks[0]["start_s"], blocks[-1]["end_s"]
    if review is not None:
        require(review["schema"] == "sf6.codex.v1" and
                all(review[k] == d[k] for k in ("video_sha256", "player"))
                and hi <= review["duration_s"] and d["round"] <= review["combat"].get("rounds", 99),
                "既存解析と動画・選手・時刻・Rが不一致")
        damage = {x["id"]: x for x in review["combat"]["damage"]}
    for p in pending:
        require(number(p["s"]) and lo <= p["s"] < hi and p["actor"] in (*SIDES, "不明")
                and label(p["reason"]), "保留時刻・側・理由")
    seen, onsets, replies = {}, set(), set()
    last = lo
    for m in moves:
        key, side, t, end = m["id"], m["actor"], m["start_s"], m["end_s"]
        require(label(key) and key not in seen and side in SIDES, f"{key} ID重複または選手")
        require(number(t) and number(end) and last <= t < end <= hi, f"{key} 時刻・並び順")
        require((side, t) not in onsets, f"{key} 同一選手の同時始動を再確認")
        require(label(m["move"]) and not re.search(r"[×x]\s*\d+|→", m["move"])
                and m["phase"] in PHASES and m["kind"] in KINDS
                and m["zone"] in ZONES and m["result"] in RESULTS and label(m["evidence"]),
                f"{key} 技・局面・位置・結果・根拠")
        require(type(m.get("mixed", False)) is bool, f"{key} 多段の結果混在")
        require(isinstance(m["motion"], list) and len(m["motion"]) == 2
                and all(v in MOTION for v in m["motion"]), f"{key} 移動")
        check_gap(m["g0"], lo, t, key + ".g0")
        if m.get("g1") is not None:
            check_gap(m["g1"], t, end, key + ".g1")
            require(m["result"] != "発生前潰れ", f"{key} 発生前の潰れに持続距離あり")
        if m.get("read") is not None:
            require(m["read"] in ("置き候補", "差し候補", "差し返し候補")
                    and m["phase"] == "地上戦" and m["kind"] == "地上打撃"
                    and label(m.get("why")), f"{key} 解釈の対象・根拠")
        if "link" in m or "prev_id" in m:
            prev = seen.get(m.get("prev_id"))
            require(prev is not None and prev["start_s"] < t, f"{key} 参照先・順序")
            relation = m.get("link")
            require(relation in ("打ち返し", "ガード後継続", "相手空振り後"), f"{key} 関係")
            expected = "空振り" if relation == "相手空振り後" else "ガード"
            require(prev["result"] == expected and
                    (prev["actor"] == side) == (relation == "ガード後継続"), f"{key} 参照先の結果・側")
            if prev.get("g1") is not None:
                require(prev["g1"]["s"] <= t, f"{key} 参照先の接触・持続より早い")
            if relation in ("打ち返し", "ガード後継続"):
                pair = (prev["id"], relation)
                require(pair not in replies, f"{key} 同じガードに対する初手が重複")
                replies.add(pair)
        if m.get("delay_f") is not None:
            require(m.get("link") == "打ち返し" and type(m["delay_f"]) is int and m["delay_f"] >= 0,
                    f"{key} ガード硬直解除からの待ちF")
        ids = m.get("damage_ids", [])
        require(isinstance(ids, list) and all(label(i) for i in ids) and len(ids) == len(set(ids)),
                f"{key} ダメージID")
        if ids:
            require(m["result"] in ("ヒット", "相打ち", "ガード", "アーマー", "不明")
                    or m.get("mixed") is True, f"{key} 攻撃結果とダメージID")
        if review is not None:
            for i in ids:
                h = damage.get(i)
                require(h and h["round"] == d["round"] and h["side"] == ("与" if side == d["player"] else "被")
                        and h["start_s"] < end and t < h["end_s"], f"{key} {i} ダメージ参照先・側・時間")
                if m["result"] == "ガード" and not m.get("mixed"):
                    require(h["kind"] == "削り", f"{key} ガードは削りのみ")
        seen[key], last = m, t
        onsets.add((side, t))
    warnings = []
    for b in blocks:
        for s in SIDES:
            n = b[s]
            observed = sum(m["actor"] == s and b["start_s"] <= m["start_s"] < b["end_s"] for m in moves)
            require(n is None or (type(n) is int and n >= 0), "独立件数")
            if n is None:
                warnings.append(f'{b["start_s"]}秒〜 {s} 件数未確認')
            elif observed != n:
                warnings.append(f'{b["start_s"]}秒〜 {s} 別カウント {n} / 明細 {observed}')
    if pending:
        warnings.append(f"発動の有無が未解決 {len(pending)}件")
    return warnings


def check(data, review=None):
    """Shared validation for the viewer, command line audit and standalone report."""
    require(set(data) == {"schema", "round", "video_sha256", "player", "scope", "basis",
                          "checks", "pending", "moves"}, "技振りの記録項目")
    round_no = data["round"]
    combat = (review or {}).get("combat", {"damage": []})
    issues = _structure(data, {**review, "combat": combat} if review is not None else None)
    start = data["checks"][0]["start_s"]
    end = data["checks"][-1]["end_s"]
    if combat.get("round_checks"):
        matches = [b["round"] for b in combat["round_checks"]
                   if start < b["end_s"] and b["start_s"] < end]
        require(matches == [round_no], "通常解析とラウンド区間が不一致")
    refs = set()
    allowed = {"id", "actor", "start_s", "end_s", "move", "kind", "phase", "zone",
               "motion", "result", "g0", "g1", "read", "why", "evidence", "mixed",
               "link", "prev_id", "delay_f", "damage_ids"}
    for b in data["checks"]:
        require(b.keys() == {"start_s", "end_s", "P1", "P2"}, "区間の記録項目")
    for p in data["pending"]:
        require(p.keys() == {"s", "actor", "reason"}, "保留の記録項目")
    for m in data["moves"]:
        require(m.keys() <= allowed, "技の記録項目")
        for tag in ("g0", "g1"):
            point = m.get(tag)
            if point is not None:
                require(point.keys() <= {"s", "band", "x", "tick"}, "間合いの記録項目")
                value = gap(point)
                require(value is None or math.isfinite(value), "間合いの計測値")
        refs.update(m.get("damage_ids", []))
        if m["result"] == "不明" or (review is not None and m["result"] in ("ヒット", "相打ち")
                                  and not m.get("damage_ids")):
            issues.append(f'{m["id"]} 結果とダメージの対応を確認')
    if data["scope"] == "ラウンド全体":
        for damage in combat["damage"]:
            if damage["round"] == round_no and damage["id"] not in refs:
                issues.append(f'{damage["id"]} 対応する発動を確認')
    return issues


def _files(base: Path, key: str):
    require(DIGEST.fullmatch(key), "動画ID")
    folder = base / key
    if not folder.is_dir():
        return []
    require(not folder.is_symlink() and folder.resolve() == base.resolve() / key, "技振りの保存先")
    return sorted((int(match[1]), path) for path in folder.iterdir()
                  if (match := re.fullmatch(r"moves-r([1-9][0-9]?)\.json", path.name)))


def has_logs(base, key):
    try:
        return bool(_files(base, key))
    except (OSError, ValueError, RuntimeError):
        return False


def _read_round(path, number, review):
    require(path.is_file() and not path.is_symlink(), "ファイルを確認してください")
    with path.open("rb") as f:
        raw = f.read(MAX_BYTES + 1)
    require(len(raw) <= MAX_BYTES, "ラウンド別JSONは2MB以内です")
    data = json.loads(raw.decode("utf-8-sig"))
    require(data["round"] == number, "ファイル名とラウンドが不一致")
    issues = check(data, review)
    start, end = data["checks"][0]["start_s"], data["checks"][-1]["end_s"]
    for m in data["moves"]:
        for tag in ("g0", "g1"):
            value = gap(m.get(tag))
            m["v" + tag[-1]] = None if value is None else round(value, 1)
    unchecked = [s for s in SIDES if any(b[s] is None for b in data["checks"])]
    result = dict(round=number, scope=data["scope"], basis=data["basis"], start_s=start, end_s=end,
                  unchecked=unchecked,
                  issues=issues, moves=data["moves"], pending=[
                      dict(s=p["s"], actor=p["actor"], reason=p["reason"]) for p in data["pending"]])
    # A non-finite measurement or an unpaired surrogate must not break the match response.
    json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8")
    return result


def load_rounds(base, review):
    rounds, errors = [], []
    try:
        files = _files(base, review["video_sha256"])
    except (OSError, ValueError, RuntimeError):
        return {"rounds": [], "errors": ["技振りの保存先を確認してください。"]}
    for number, path in files:
        try:
            current = _read_round(path, number, review)
            require(not rounds or rounds[-1]["end_s"] <= current["start_s"], "別のRと重複または順序が逆です")
            rounds.append(current)
        except (ValueError, KeyError, TypeError, OSError, IndexError, AttributeError, OverflowError, RecursionError) as exc:
            reason = str(exc) if type(exc) is ValueError else "ファイルまたは記録形式を確認してください"
            errors.append(f"R{number} 読み込み対象外（{reason[:100]}）".encode("utf-8", "replace").decode())
    return {"rounds": rounds, "errors": errors}
