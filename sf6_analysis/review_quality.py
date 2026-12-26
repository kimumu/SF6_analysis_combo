"""Completeness checks for newly analysed matches. No video I/O or changes to the library."""
from __future__ import annotations

import json
import re

from .codex_reviews import MAX_BYTES, _number, _text, decode_review, validate_review

TABLES = ("damage", "wakeups", "contacts", "antiairs", "drive", "burnouts")
# Match an entire placeholder, never a substring of a specific move (e.g. 風鎌蹴り).
VAGUE = re.compile(
    r"(?:相手の|端|地上|空中|低い|長い|強い|連続|前進|ラッシュ|しゃがみ|ジャンプ|強|中|弱|OD|金色の)*"
    r"(?:打撃|小技|蹴り|追撃|下段|中段|パンチ|キック|攻撃|連打|連続技|連係|必殺技|打ち上げ|通常技|技|不明|未特定|その他)"
    r"(?:の削り|[×x]\d+)?"
)
PARTIAL = re.compile(r"抜粋|一部のみ|一部しか|未集計|未記録の技は集計外|全試行の成功率ではない")


def _vague_move(move):
    return any(VAGUE.fullmatch(part.strip(" 。")) for part in re.split(r"[→＞>～〜~・、]", move))


def read_draft(path):
    """One sf6.codex.v1 document or independently saved round files from the same video."""
    if not path.is_dir():
        with path.open("rb") as f:
            return decode_review(f.read(MAX_BYTES + 1))

    remaining = MAX_BYTES

    def part(name):
        nonlocal remaining
        with (path / name).open("rb") as f:
            data = f.read(remaining + 1)
        remaining -= len(data)
        if remaining < 0:
            raise ValueError("下書きの合計は2MB以内にしてください。")
        try:
            obj = json.loads(data.decode("utf-8-sig"))
        except (ValueError, RecursionError) as exc:
            raise ValueError(f"{name} のUTF-8 JSONを確認してください。") from exc
        if not isinstance(obj, dict):
            raise ValueError(f"{name} はオブジェクトで指定してください。")
        return obj

    doc = part("match.json")
    combat = doc.get("combat")
    if (not isinstance(combat, dict) or type(combat.get("rounds")) is not int
            or not 1 <= combat["rounds"] <= 99 or "events" in doc
            or set(combat).intersection((*TABLES, "round_checks"))):
        raise ValueError("match.json には試合情報と combat の総R・記録範囲だけを指定してください。")
    expected = {f"r{i}.json" for i in range(1, combat["rounds"] + 1)}
    actual = {p.name for p in path.glob("r*.json") if re.fullmatch(r"r\d+\.json", p.name)}
    if actual != expected:
        raise ValueError("ラウンドファイルの不足・余分を確認してください。 " + ", ".join(sorted(actual ^ expected)))
    doc["events"] = []
    combat.update({k: [] for k in (*TABLES, "round_checks")})
    for i in range(1, combat["rounds"] + 1):
        row = part(f"r{i}.json")
        if (set(row) != {"video_sha256", "check", "events", *TABLES}
                or row["video_sha256"] != doc.get("video_sha256")
                or not isinstance(row["check"], dict) or row["check"].get("round") != i):
            raise ValueError(f"r{i}.json の項目・動画識別子・ラウンドが一致しません。")
        combat["round_checks"].append(row["check"])
        for k in ("events", *TABLES):
            if not isinstance(row[k], list) or any(not isinstance(x, dict) or x.get("round") != i for x in row[k]):
                raise ValueError(f"r{i}.json の {k} に別のラウンドまたは不正な行があります。")
            (doc if k == "events" else combat)[k].extend(row[k])
    return validate_review(doc)


def _counts(rows):
    hits, wakes = rows["damage"], rows["wakeups"]
    return {
        "given": sum(h["side"] == "与" for h in hits),
        "taken": sum(h["side"] == "被" for h in hits),
        "attack": sum(w["role"] == "攻め" for w in wakes),
        "defense": sum(w["role"] == "守り" for w in wakes),
        "impacts": sum(c.get("impact", False) for c in rows["contacts"]),
        **{k: len(rows[k]) for k in ("contacts", "antiairs", "drive", "burnouts")},
    }


def _overlap(a, b):
    return a["start_s"] < b["end_s"] and b["start_s"] < a["end_s"]


def _round_balance(check, rows, add):
    """Use actual health loss in each direction, not combo display totals or assumed 10,000 HP."""
    counts = _counts(rows)
    observed = check.get("counts")
    if not isinstance(observed, dict) or observed.keys() != counts.keys():
        add("独立して数えた counts が必要です。 " + ", ".join(counts))
    else:
        for k, n in counts.items():
            if type(observed[k]) is not int or observed[k] != n:
                add(f"{k} の件数不一致。再確認の件数は{observed[k]}、明細は{n}件です。")
    if not _text(check.get("evidence"), 600):
        add("開始・決着・体力照合の根拠を記録してください。")
    terminal = set()
    for side, name in (("与", "opponent_hp"), ("被", "player_hp")):
        hp = check.get(name)
        if not (isinstance(hp, list) and len(hp) == 2 and all(type(x) is int for x in hp)
                and 0 <= hp[1] <= hp[0] <= 20000 and hp[0] > 0):
            add(f"{name} は [開始体力, 終了体力] の整数で指定してください。")
            continue
        hits = [h for h in rows["damage"] if h["side"] == side]
        total = sum(h["hp_loss"] or 0 for h in hits)
        delta = hp[0] - hp[1] - total
        if delta:
            add(f"{side}ダメージの実減少は{total}、体力差は{hp[0] - hp[1]}。差分{delta:+d}。")
        if hp[1] == 0:
            if not hits:
                add(f"{side}のKO明細がありません。")
            else:
                terminal.add(hits[-1]["id"])
        for h in hits:
            if h["damage"] is None and h["id"] not in terminal:
                add(f"{h['id']} KO以外の合計表示を再確認してください。")
    result = check.get("result")
    required = {"KO": 1, "ダブルKO": 2, "時間切れ": 0}
    if not isinstance(result, str) or required.get(result) != len(terminal):
        add("決着と残体力が一致しません。途中終了は保留してください。")
    ko_ids = check.get("ko_ids")
    if not (isinstance(ko_ids, list) and all(_text(x, 50) for x in ko_ids)
            and len(ko_ids) == len(terminal) and set(ko_ids) == terminal):
        add("ko_ids が体力ゼロ側の最後のダメージIDと一致しません。")
    return terminal


def _details(rows, terminal, add, *, mai):
    by_id = {h["id"]: h for h in rows["damage"]}
    shown, contacted, linked = set(), set(), set()
    for group in ("contacts", "antiairs", "drive"):
        for row in rows[group]:
            if _vague_move(row["move"]):
                add(f"{group} {row['start_s']}秒 「{row['move']}」の具体的な技名を確認してください。")
    for e in rows["events"]:
        for move in e.get("moves", []):
            if _vague_move(move):
                add(f"{e['start_s']}秒 解説の「{move}」を具体的な技名で記録してください。")
        ids = e.get("damage_ids", [])
        matches = [by_id[k] for k in ids if k in by_id and _overlap(e, by_id[k])]
        if len(ids) != len(matches):
            add(f"{e['start_s']}秒 解説のdamage_idsとラウンド・区間が一致しません。")
        shown.update(h["id"] for h in matches)
        if "damage" in e and not any(h["side"] == e["damage_side"] and e["damage"] in
                                     (h["damage"], h["hp_loss"]) for h in matches):
            add(f"{e['start_s']}秒 解説のダメージと明細の方向・数値を確認してください。")
    for k in sorted(terminal - shown):
        add(f"KOの明細 {k} を該当する解説のdamage_idsに紐付けてください。")

    for c in rows["contacts"]:
        k = c.get("damage_id")
        if k is None and c["outcome"] != "被弾":
            continue
        h = by_id.get(k)
        if (not h or k in contacted or h["side"] != "被" or not _overlap(h, c)
                or c["outcome"] != ("ガード" if h["kind"] == "削り" else "被弾")):
            add(f"{c['start_s']}秒 接触と被ダメージの対応を再確認してください。")
        else:
            contacted.add(k)
    for w in rows["wakeups"]:
        if _vague_move(w["knockdown"]):
            add(f"{w['start_s']}秒 ダウンを取った技を再確認してください。")
        linked.update(w["links"])
        if mai and w["role"] == "攻め" and not w.get("setplay", {}).get("source_id"):
            add(f"{w['start_s']}秒 セットプレイのダウン元を確認してください。")
    for h in by_id.values():
        label = f"{h['id']}（{h['start_s']}秒）"
        if h["hp_loss"] is None:
            add(label + "実減少が不明です。")
        if h["side"] == "被" and h["id"] not in contacted:
            add(label + "接触に対応するdamage_idがありません。")
        if h["phase"] in ("起き攻め", "被起き攻め") and h["id"] not in linked:
            add(label + "起き攻め・被起き攻めのlinksがありません。")
        if h["hit"] == "不明" or any(v is None for v in h["spent"].values()):
            add(label + "初段判定とD・SA・焔の消費を再確認してください。")
        if h["kind"] == "コンボ" and len(h["moves"]) < 2:
            add(label + "コンボの技順を分けてください。")
        for move in [*h["moves"], h.get("punished", "")]:
            if _vague_move(move):
                add(label + f"「{move}」の具体的な技名・強度を入力履歴で確認してください。")
    spent = sum(h["spent"]["drive"] or 0 for h in by_id.values() if h["side"] == "与")
    if spent > sum(d["cost"] or 0 for d in rows["drive"]):
        add("与ダメージのD消費に対してdriveの記録が不足しています。")
    for d in rows["drive"]:
        if None in (d["before"], d["after"], d["cost"]):
            add(f"{d['start_s']}秒 Dの使用前後・コストを確認してください。")
        if d["action"] in ("パリィ", "インパクト") and d.get("outcome", "不明") == "不明":
            add(f"{d['start_s']}秒 {d['action']}の結果を確認してください。")
    for b in rows["burnouts"]:
        if b["finish"] in ("映像終了", "不明") or b["stun"] is None:
            add(f"{b['start_s']}秒 バーンアウトの終了とスタンを確認してください。")
        for h in by_id.values():
            if h["side"] == "被" and b["start_s"] <= h["start_s"] < b["end_s"] and h["id"] not in b["links"]:
                add(f"{h['id']} バーンアウト中の被ダメージを確認してください。")


def quality_issues(doc):
    """Return actionable findings for a structurally validated draft. No writes."""
    combat = doc.get("combat", {})
    problems = []
    missing = [key for key in (*TABLES, "rounds", "drive_note", "rate_note") if key not in combat]
    if missing:
        problems.append("全ラウンドの明細が必要です。欠落 " + ", ".join(missing))
    mai = doc["character"].strip().casefold() in ("舞", "不知火舞", "mai", "mai shiranui")
    if mai and combat.get("setplay_coverage") != "全件":
        problems.append("セットプレイは全機会を調べ、0件も含めて全件確認してください。")
    if any(PARTIAL.search(combat.get(k, "")) for k in ("coverage", "rate_note", "drive_note")):
        problems.append("抜粋の記録です。試合全体を確認してください。")
    checks = combat.get("round_checks")
    if not isinstance(checks, list) or not checks or len(checks) != combat.get("rounds"):
        problems.append("各ラウンドの体力・決着と独立した件数照合（round_checks）が必要です。")
        checks = []
    last_end = 0
    initial = {}
    for r in range(1, combat.get("rounds", 0) + 1):
        def add(message):
            problems.append(f"R{r} {message}")

        rows = {k: [x for x in combat.get(k, []) if x["round"] == r] for k in TABLES}
        rows["events"] = [x for x in doc["events"] if x["round"] == r]
        check = checks[r - 1] if checks else None
        terminal = set()
        if isinstance(check, dict) and type(check.get("round")) is int and check["round"] == r:
            start, end = check.get("start_s"), check.get("end_s")
            if not (_number(start) and _number(end) and last_end <= start < end <= doc["duration_s"]):
                add("ラウンド区間の順序・長さを確認してください。")
            else:
                last_end = end
                for k, group in rows.items():
                    for x in group:
                        if x["start_s"] < start or x["end_s"] > end:
                            add(f"{k} {x['start_s']}秒がラウンド区間外です。")
            terminal = _round_balance(check, rows, add)
            for k in ("player_hp", "opponent_hp"):
                hp = check.get(k)
                if isinstance(hp, list) and hp and initial.setdefault(k, hp[0]) != hp[0]:
                    add(f"{k} の開始体力が他のラウンドと異なります。")
        elif checks:
            add("round_checksのラウンド番号・順序を確認してください。")
        for k, group in rows.items():
            if any("zone" not in x for x in group):
                add(f"{k} の画面位置が未記録です。")
        if not rows["events"]:
            add("解説がありません。")
        _details(rows, terminal, add, mai=mai)
    return problems


def require_quality(doc):
    errors = quality_issues(doc)
    if errors:
        raise ValueError(f"要再確認（{len(errors)}件） " + " / ".join(errors[:3]) +
                         " 詳細は review_batch check で確認してください。")
