"""Offline review exchange for Codex. Times are seconds on the original media timeline."""
from __future__ import annotations

import json
import math
from pathlib import Path, PureWindowsPath
import re
import threading

from .io.export import write_json_atomic
from .provenance import file_hash, json_hash

SCHEMA = "sf6.codex.v1"
MAX_BYTES = 2 * 1024 * 1024
DIGEST = re.compile(r"[0-9a-f]{64}")
CATEGORIES = ("立ち回り", "対空", "コンボ", "起き攻め", "被起き攻め", "セットプレイ選択", "守り", "ゲージ", "手癖", "リーサル")
RATINGS = ("好判断", "改善", "注目")
FIELDS = {"schema", "title", "role", "player", "character", "opponent", "summary",
          "video_name", "video_sha256", "duration_s", "events"}
REQUIRED = {"round", "start_s", "end_s", "category", "rating", "title", "observation", "advice"}
EXTRA = {"damage", "damage_side", "moves", "advantage_f", "opponent_hp_before", "gauge",
         "comparison", "alternative", "uncertain", "zone", "damage_ids"}
ZONES = ("中央", "自分が端", "相手が端", "不明")


def _check(ok, reason):
    if not ok:
        raise ValueError(reason)


def _text(value, limit=300):
    return (isinstance(value, str) and 0 < len(value) <= limit and value.strip()
            and all(ch >= " " and not 0xD800 <= ord(ch) <= 0xDFFF for ch in value))


def _number(x):
    return type(x) in (int, float) and -1e9 < x < 1e9 and math.isfinite(x)


def validate_review(doc):
    _check(isinstance(doc, dict) and doc.get("schema") == SCHEMA, f"{SCHEMA} 形式のJSONを選んでください。")
    _check(set(doc) - {"combat"} == FIELDS, "解析結果の項目に不足または未対応の項目があります。")
    for key in FIELDS - {"events", "duration_s"}:
        _check(_text(doc[key], 600 if key == "summary" else 160), f"{key} の文字列を確認してください。")
    _check(DIGEST.fullmatch(doc["video_sha256"]), "動画のSHA-256が不正です。")
    name = doc["video_name"]
    _check(PureWindowsPath(name).name == name and not re.search(r'[:/\\*?"<>|]', name)
           and Path(name).suffix.lower() in (".mp4", ".webm"), "動画はパスを含まないMP4またはWebMのファイル名を指定してください。")
    _check(doc["player"] in ("P1", "P2") and doc["role"] in ("自分", "プロ", "その他"), "選手の指定が不正です。")
    duration = doc["duration_s"]
    _check(_number(duration) and 0 < duration <= 86400, "動画の長さが不正です。")
    events = doc["events"]
    _check(isinstance(events, list) and 1 <= len(events) <= 1000, "場面は1〜1,000件で指定してください。")
    previous, pairs = 0, set()
    for index, e in enumerate(events, 1):
        prefix = f"場面 {index} "
        _check(isinstance(e, dict) and REQUIRED <= e.keys() <= REQUIRED | EXTRA, prefix + "項目が不正です。")
        start, end = e["start_s"], e["end_s"]
        _check(_number(start) and _number(end) and previous <= start < end <= duration,
               prefix + "時刻は元動画内で、重ならないよう開始順にしてください。")
        previous = end
        _check(type(e["round"]) is int and 1 <= e["round"] <= 99, prefix + "ラウンドが不正です。")
        _check(e.get("zone", "不明") in ZONES, prefix + "画面位置が不正です。")
        _check(e["category"] in CATEGORIES and e["rating"] in RATINGS, prefix + "種別または評価が不正です。")
        for key in ("title", "observation", "advice", "alternative", "comparison"):
            if key in e:
                _check(_text(e[key], 100 if key in ("title", "comparison") else 600), prefix + key + " が不正です。")
        if "comparison" in e:
            _check(e["comparison"] not in pairs, prefix + "比較キーが重複しています。")
            pairs.add(e["comparison"])
        if "damage_ids" in e:
            ids = e["damage_ids"]
            _check(isinstance(ids, list) and 1 <= len(ids) <= 1000 and all(_text(k, 50) for k in ids)
                   and len(set(ids)) == len(ids), prefix + "ダメージIDを確認してください。")
        if "moves" in e:
            _check(isinstance(e["moves"], list) and 1 <= len(e["moves"]) <= 80
                   and all(_text(m, 80) for m in e["moves"]), prefix + "技の並びが不正です。")
        if "damage" in e or "damage_side" in e:
            _check(e.get("damage_side") in ("与", "被") and type(e.get("damage")) is int
                   and 0 <= e["damage"] <= 20000, prefix + "与・被ダメージが不正です。")
        if "opponent_hp_before" in e:
            _check(type(e["opponent_hp_before"]) is int and 1 <= e["opponent_hp_before"] <= 20000,
                   prefix + "相手の残り体力が不正です。")
        if "advantage_f" in e:
            _check(type(e["advantage_f"]) is int and abs(e["advantage_f"]) <= 999, prefix + "硬直差が不正です。")
        if "uncertain" in e:
            _check(type(e["uncertain"]) is bool, prefix + "確認状態が不正です。")
        if "gauge" in e:
            limits = {"drive": 6, "sa": 3, "flame": 5}
            g = e["gauge"]
            _check(isinstance(g, dict) and g and all(
                k in limits and isinstance(v, list) and len(v) == 2 and v != [None, None]
                and all(x is None or (_number(x) and 0 <= x <= limits[k]
                                      and (k == "drive" or type(x) is int)) for x in v)
                for k, v in g.items()), prefix + "ゲージは [開始前, 終了後] で指定してください。")
    if "combat" in doc:
        _validate_combat(doc["combat"], duration, max(e["round"] for e in events))
        for h in doc["combat"]["damage"]:
            if "post_poison" in h:
                attacker = doc["opponent" if h["side"] == "被" else "character"]
                _check(attacker.strip().casefold().replace(".", "") in ("aki", "アキ"),
                       "表示終了後の毒はA.K.I.の攻撃にのみ記録できます。")
    return doc


PHASES = ("立ち回り", "起き攻め", "被起き攻め", "攻め継続", "守勢", "不明")
STARTERS = ("打撃", "投げ", "飛び", "インパクト", "対空", "けん制", "差し返し", "確定反撃",
            "飛び道具", "切り返し", "その他", "不明")
ATTACKS = ("打撃", "投げ", "シミー", "様子見", "飛び道具", "その他", "不明")
DEFENSES = ("ガード", "バクステ", "ジャンプ", "投げ抜け", "無敵技", "暴れ", "パリィ", "歩き", "その他", "不明")
TIMINGS = ("最速", "遅らせ", "不明", "対象外")
COMMON = {"round", "start_s", "end_s", "note"}
DAMAGE = COMMON | {"id", "side", "damage", "hp_loss", "kind", "phase", "starter", "hit", "moves", "spent"}
WAKE = COMMON | {"role", "knockdown", "attack", "attack_timing", "defense", "defense_timing", "result", "links"}
DRIVE = COMMON | {"action", "move", "cost", "before", "after"}
BURNOUT = COMMON | {"before", "cause", "finish", "stun", "links"}
DRIVE_TYPES = ("ドライブラッシュ", "キャンセルドライブラッシュ", "OD技", "パリィ", "インパクト", "リバーサル", "その他")


DRIVE_OUTCOMES = {
    "パリィ": ("ジャスパ", "通常パリィ", "空振り", "不明"),
    "インパクト": ("ヒット", "壁やられ", "スタン", "ガード", "返された", "空振り", "不明"),
}
TRIAL = COMMON | {"move", "outcome"}
IMPACT_AVOIDED = ("空振り", "回避", "インパクト返し", "潰し")
TRIAL_OUTCOMES = {
    "antiairs": ("成功", "失敗", "相打ち", "見送り", "除外", "不明"),
    "contacts": ("被弾", "ガード", "パリィ", "不明"),
}


def _stock(value):
    return value is None or (_number(value) and 0 <= value <= 6)


SETPLAY = {"source_id", "entry", "choice", "recovery", "frame_basis", "execution",
           "assessment", "reason", "alternative"}


def _validate_setplay(row, by_id, used, label):
    play = row["setplay"]
    _check(row["role"] == "攻め" and isinstance(play, dict)
           and SETPLAY <= play.keys() <= SETPLAY | {"remaining_f"}, label + "項目を確認してください。")
    _check(play["entry"] in ("前ステップ", "ラッシュ", "前歩き", "技空振り", "直出し", "その他", "不明")
           and play["recovery"] in ("その場", "後方", "不明")
           and play["frame_basis"] in ("表示確認", "推定", "既存記録", "不明")
           and play["execution"] in ("重ね成立", "早過ぎ", "遅過ぎ", "間合い外", "対象外", "不明")
           and play["assessment"] in ("適切", "要改善", "判断保留"), label + "分類を確認してください。")
    _check(_text(play["choice"], 120) and _text(play["reason"], 400)
           and _text(play["alternative"], 400), label + "実際の選択・理由・代替案を確認してください。")
    _check(("advantage_f" in row) == (play["frame_basis"] != "不明"),
           label + "有利Fと根拠の組み合わせを確認してください。")
    if "remaining_f" in play:
        _check(type(play["remaining_f"]) is int and abs(play["remaining_f"]) <= 999,
               label + "調整後の硬直差を確認してください。")
    _check(play["execution"] in ("対象外", "不明") or row["attack"] in ("打撃", "飛び道具"),
           label + "重ねの成否は打撃か飛び道具だけに指定してください。")
    key = play["source_id"]
    if key is not None:
        _check(_text(key, 50) and key in by_id and key not in used and key not in row["links"],
               label + "ダウン元IDが不正または重複しています。")
        hit = by_id[key]
        _check(hit["side"] == "与" and hit["round"] == row["round"]
               and hit["start_s"] <= row["start_s"] and hit["end_s"] <= row["end_s"],
               label + "ダウン元は同じラウンドの直前の与ダメージを指定してください。")
        used.add(key)


def _validate_combat(combat, duration, last_round):
    extra = {"drive", "burnouts", "drive_note", "rounds", "antiairs", "contacts", "rate_note", "setplay_coverage", "round_checks"}
    _check(isinstance(combat, dict) and set(combat) - extra == {"damage", "wakeups", "coverage"}
           and _text(combat["coverage"], 600), "詳細集計の項目を確認してください。")
    rounds = combat.get("rounds", 99)
    _check(type(rounds) is int and last_round <= rounds <= 99, "総ラウンド数を確認してください。")
    if "round_checks" in combat:
        checks = combat["round_checks"]
        _check(isinstance(checks, list) and len(checks) <= 99 and all(isinstance(x, dict) for x in checks),
               "round_checks にラウンドごとのオブジェクトを指定してください。")
    if "rate_note" in combat:
        _check(_text(combat["rate_note"], 600), "成功率の集計範囲を確認してください。")
    if "drive_note" in combat:
        _check(_text(combat["drive_note"], 600), "ドライブの集計範囲を確認してください。")
    coverage = combat.get("setplay_coverage", "未記録")
    _check(coverage in ("全件", "一部", "既存記録", "未記録"), "セットプレイ選択の記録範囲を確認してください。")
    by_id, linked, origins = {}, set(), set()
    burned, last_end = set(), 0
    for name, required, optional in [
        ("damage", DAMAGE, {"punished", "setup_drive", "post_poison"}),
        ("wakeups", WAKE, {"advantage_f", "setplay"}),
        ("drive", DRIVE, {"outcome"}),
        ("antiairs", TRIAL, set()),
        ("contacts", TRIAL, {"impact", "impact_effect", "damage_id"}),
        ("burnouts", BURNOUT, {"stun_s"}),
    ]:
        if name not in combat:
            continue
        rows = combat[name]
        _check(isinstance(rows, list) and len(rows) <= 1000, name + " は1,000件以内の配列です。")
        previous = -1
        for i, row in enumerate(rows, 1):
            label = f"{name} {i} 件目の"
            _check(isinstance(row, dict) and required <= row.keys() <= required | optional | {"zone"}, label + "項目を確認してください。")
            start, end = row["start_s"], row["end_s"]
            _check(_number(start) and _number(end) and 0 <= start < end <= duration and start >= previous
                   and type(row["round"]) is int and 1 <= row["round"] <= rounds and _text(row["note"], 600),
                   label + "区間・ラウンド・メモを確認してください。")
            previous = start
            _check(row.get("zone", "不明") in ZONES, label + "画面位置を確認してください。")
            if name in TRIAL_OUTCOMES:
                impact = row.get("impact", False)
                outcomes = TRIAL_OUTCOMES[name] + (IMPACT_AVOIDED if impact is True else ())
                _check(_text(row["move"], 100) and row["outcome"] in outcomes
                       and type(impact) is bool, label + "技・結果を確認してください。")
                if "damage_id" in row:
                    _check(_text(row["damage_id"], 50), label + "被ダメージIDを確認してください。")
                if "impact_effect" in row:
                    _check(impact and row["outcome"] == "ガード" and row["impact_effect"] in ("壁やられ", "スタン"),
                           label + "インパクトのガード後の結果を確認してください。")
                continue
            if name == "damage":
                _validate_damage(row, by_id, label)
                by_id[row["id"]] = row
                continue
            if name == "drive":
                _check(row["action"] in DRIVE_TYPES and _text(row["move"], 100)
                       and _stock(row["before"]) and _stock(row["after"])
                       and (row["cost"] is None or _number(row["cost"]) and 0 < row["cost"] <= 6),
                       label + "用途・技・ゲージを確認してください。")
                if "outcome" in row:
                    _check(row["outcome"] in DRIVE_OUTCOMES.get(row["action"], ()), label + "使用結果を確認してください。")
                continue
            if name == "burnouts":
                _check(start >= last_end and _stock(row["before"]) and _text(row["cause"], 100)
                       and row["finish"] in ("回復", "ラウンド終了", "映像終了", "不明")
                       and (row["stun"] is None or type(row["stun"]) is bool)
                       and isinstance(row["links"], list), label + "バーンアウト区間・原因を確認してください。")
                last_end = end
                if "stun_s" in row:
                    _check(row["stun"] is True and _number(row["stun_s"]) and start <= row["stun_s"] < end,
                           label + "スタン時刻を確認してください。")
                for key in row["links"]:
                    _check(_text(key, 50) and key in by_id and key not in burned
                           and by_id[key]["side"] == "被" and by_id[key]["round"] == row["round"]
                           and by_id[key]["start_s"] < end and by_id[key]["end_s"] > start,
                           label + "バーンアウト中の被ダメージ参照を確認してください。")
                    burned.add(key)
                continue
            _check(row["role"] in ("攻め", "守り") and row["attack"] in ATTACKS and row["defense"] in DEFENSES
                   and row["attack_timing"] in TIMINGS and row["defense_timing"] in TIMINGS
                   and _text(row["knockdown"], 80) and _text(row["result"], 100), label + "起き攻めの分類が不正です。")
            if "advantage_f" in row:
                _check(type(row["advantage_f"]) is int and abs(row["advantage_f"]) <= 999, label + "硬直差が不正です。")
            _check(isinstance(row["links"], list), label + "ダメージ参照が不正です。")
            for key in row["links"]:
                _check(_text(key, 50) and key in by_id and key not in linked
                       and by_id[key]["round"] == row["round"] and by_id[key]["phase"] ==
                       ("起き攻め" if row["role"] == "攻め" else "被起き攻め")
                       and by_id[key]["start_s"] < end and by_id[key]["end_s"] > start,
                       label + "ダメージ参照が重複しているか、局面が一致しません。")
                linked.add(key)
            if "setplay" in row:
                _check(coverage != "未記録", "セットプレイ選択の記録範囲を指定してください。")
                _validate_setplay(row, by_id, origins, label + "セットプレイ選択の")
            elif row["role"] == "攻め" and coverage in ("全件", "既存記録"):
                raise ValueError(label + "セットプレイ選択がありません。")


def _validate_damage(row, by_id, label):
    _check(_text(row["id"], 50) and row["id"] not in by_id, label + "ダメージIDが不正または重複しています。")
    _check(row["side"] in ("与", "被") and row["kind"] in ("コンボ", "単技", "投げ", "削り")
           and row["phase"] in PHASES and row["starter"] in STARTERS
           and row["hit"] in ("NH", "CH", "PC", "対象外", "不明"), label + "ダメージの分類が不正です。")
    if row["starter"] in ("確定反撃", "差し返し") or "punished" in row:
        _check(_text(row.get("punished"), 100), label + "反撃対象の技が必要です。")
    _check(isinstance(row["moves"], list) and 1 <= len(row["moves"]) <= 80 and
           all(_text(move, 80) for move in row["moves"]), label + "技順を確認してください。")
    raw, loss = row["damage"], row["hp_loss"]
    _check(any(n is not None for n in (raw, loss)) and all(
        n is None or type(n) is int and 0 < n <= 20000 for n in (raw, loss)), label + "表示ダメージと実減少量を確認してください。")
    if "post_poison" in row:
        tail = row["post_poison"]
        _check(isinstance(tail, dict) and set(tail) == {"start_s", "end_s", "hp_loss"}
               and _number(tail["start_s"]) and _number(tail["end_s"])
               and row["start_s"] < tail["start_s"] < tail["end_s"] <= row["end_s"]
               and raw is not None and type(tail["hp_loss"]) is int and tail["hp_loss"] > 0
               and loss == raw + tail["hp_loss"] and "毒" in row["note"],
               label + "表示終了後の毒の時間・根拠と実減少量を確認してください。")
    else:
        _check(raw is None or loss is None or raw >= loss, label + "表示ダメージと実減少量を確認してください。")
    spent = row["spent"]
    limits = {"drive": 30, "sa": 3, "flame": 5}
    _check(isinstance(spent, dict) and spent.keys() == limits.keys() and all(
        v is None or (_number(v) and 0 <= v <= limits[k] and (k == "drive" or type(v) is int))
        for k, v in spent.items()), label + "ゲージ消費量が不正です。")
    if "setup_drive" in row:
        _check(_number(row["setup_drive"]) and 0 <= row["setup_drive"] <= 6, label + "始動前のD消費量が不正です。")


def decode_review(raw):
    _check(0 < len(raw) <= MAX_BYTES, "解析JSONは2MB以内です。")
    try:
        return validate_review(json.loads(raw.decode("utf-8-sig")))
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("UTF-8の解析JSONを確認してください。") from exc


class ReviewLibrary:
    def __init__(self, output, video_dirs):
        self.folder = Path(output) / "codex_reviews"
        self.video_dirs = tuple(Path(p) for p in video_dirs)
        self._lock = threading.Lock()
        self._verified = {}

    def _path(self, key):
        _check(isinstance(key, str) and DIGEST.fullmatch(key), "解析IDが不正です。")
        return self.folder / f"{key}.json"

    def read(self, key):
        path = self._path(key)
        _check(path.is_file() and not path.is_symlink(), "指定した解析結果がありません。")
        with path.open("rb") as f:
            doc = decode_review(f.read(MAX_BYTES + 1))
        _check(doc["video_sha256"] == key, "保存した解析IDが一致しません。")
        return doc

    def catalog(self):
        items, errors = [], []
        for path in sorted(self.folder.glob("*.json")):
            try:
                doc = self.read(path.stem)
                items.append({k: doc[k] for k in ("video_sha256", "title", "role", "player", "video_name")} |
                             {"count": len(doc["events"]), "pairs": [e["comparison"] for e in doc["events"]
                                                                     if "comparison" in e]})
            except (ValueError, OSError):
                errors.append(path.name)
        items.sort(key=lambda item: (("自分", "プロ", "その他").index(item["role"]), item["video_name"]))
        return {"items": items, "invalid": errors}

    def save(self, doc, *, require_full=False):
        validate_review(doc)
        # Old manual imports stay readable. New reviews, including reimports, must pass the same checks.
        if require_full or "round_checks" in doc.get("combat", {}):
            from .review_quality import require_quality
            require_quality(doc)
        size = len(json.dumps(doc, ensure_ascii=False, indent=2).replace("\n", "\r\n").encode("utf-8"))
        _check(size + 2 <= MAX_BYTES, "整形後のJSONが2MBを超えます。")
        key = doc["video_sha256"]
        path = self._path(key)
        with self._lock:
            self.folder.mkdir(parents=True, exist_ok=True)
            if path.exists():
                old = self.read(key)
                if old == doc:
                    return key
                archive = self.folder / "history"
                archive.mkdir(exist_ok=True)
                write_json_atomic(archive / (json_hash(old) + ".json"), old)
            write_json_atomic(path, doc)
        return key

    def remember_video(self, key, path):
        # Only the local folder scan and registration may bind a digest to a file.
        self._path(key)
        sources = self.folder.parent / "review_sources"
        with self._lock:
            sources.mkdir(parents=True, exist_ok=True)
            write_json_atomic(sources / (key + ".json"), {"path": str(path)})

    def _video_candidates(self, doc):
        for folder in self.video_dirs:
            yield folder / doc["video_name"], folder
        entry = self.folder.parent / "review_sources" / (doc["video_sha256"] + ".json")
        try:
            data = json.loads(entry.read_text(encoding="utf-8"))
            source = Path(data["path"])
            if (source.is_absolute() and not str(source).startswith(("\\\\", "//"))
                    and source.suffix.lower() in (".mp4", ".webm") and not source.is_symlink()):
                yield source, source.parent
        except (OSError, ValueError, TypeError, KeyError):
            return

    def video(self, doc):
        # Check the digest even when the user renamed or moved a recording.
        key = doc["video_sha256"]
        self._path(key)
        for source, folder in self._video_candidates(doc):
            try:
                if not source.is_file() or source.resolve().parent != folder.resolve():
                    continue
                stat = source.stat()
                stamp = (source, stat.st_size, stat.st_mtime_ns, stat.st_ino)
                with self._lock:
                    if self._verified.get(key) == stamp:
                        return source
                if file_hash(source) == key:
                    with self._lock:
                        self._verified[key] = stamp
                    return source
            except OSError:
                continue
        return None
