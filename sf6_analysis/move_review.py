"""Create a round log, verify it against the existing review, and export offline CSV/HTML."""
from __future__ import annotations

import argparse
from collections import Counter
import csv
import json
import math
from pathlib import Path
import sys

from . import move_logs as audit
from .locations import locations
from .move_audit import read
from .provenance import file_hash
from .review_quality import read_draft

HERE = Path(__file__).resolve().parent


def prepare(args):
    a, b = args.start, args.end
    audit.require(0 <= a < b and math.isfinite(b) and 1 <= args.round <= 99, "対象区間またはR")
    audit.require(audit.label(args.basis), "距離帯の基準")
    identity = file_hash(args.video)
    base = args.out.resolve() if args.out else locations()[1]
    folder = base / identity
    audit.require(not folder.is_symlink() and folder.resolve() == folder, "保存先を確認してください")
    log = folder / f"moves-r{args.round}.json"
    audit.require(not log.is_symlink(), "下書きはリンクを使わず保存してください")
    if log.exists():
        d = read(log)
        issues = audit.check(d)
        audit.require((d["video_sha256"], d["player"], d["round"], d["scope"],
                       d["checks"][0]["start_s"], d["checks"][-1]["end_s"], d["basis"]) ==
                      (identity, args.player, args.round, args.scope, a, b, args.basis),
                      "既存の下書きと条件が異なります。既存の設定を確認してください。")
        print("既存の下書き", log)
        print(f"R{d['round']}　発動 {len(d['moves'])}件　保留 {len(d['pending'])}件")
        for issue in issues:
            print("要確認", issue)
        for p in d["pending"]:
            print(p["actor"], p["s"], p["reason"])
        return 0
    checks = []
    cursor = a
    while cursor < b:
        stop = min(cursor + 10, b)
        audit.require(stop > cursor and len(checks) < 10000, "区間が長すぎます")
        checks.append(dict(start_s=cursor, end_s=stop, P1=None, P2=None))
        cursor = stop
    d = dict(schema="sf6.moves.trial1", video_sha256=identity, round=args.round,
             player=args.player, scope=args.scope, basis=args.basis, checks=checks,
             pending=[], moves=[])
    folder.mkdir(parents=True, exist_ok=True)
    with log.open("x", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print("新規の下書き", log)
    return 0


def compare_red(d, path):
    # Red meter segments show activity, not necessarily the first frame or a new attack.
    if path is None:
        return None
    lo, hi = d["checks"][0]["start_s"], d["checks"][-1]["end_s"]
    rows = [m for m in d["moves"] if m["kind"] in ("地上打撃", "空中打撃", "投げ", "インパクト")
            and m["result"] not in ("発生前潰れ", "中断", "不明")]
    hits = set()
    unmatched, multiple = [], []
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        fields = set(reader.fieldnames or [])
        audit.require({"候補秒", "側"} <= fields, "赤表示のCSVの列名")
        identity = {"動画SHA256", "R", "範囲開始秒", "範囲終了秒"}
        audit.require(identity <= fields, "赤表示の原本とRを確認できません。scan に --round を指定して再出力するか --red を省いてください。")
        total = 0
        empty = False
        for row in reader:
            audit.require((row["動画SHA256"], int(row["R"]), float(row["範囲開始秒"]), float(row["範囲終了秒"])) ==
                          (d["video_sha256"], d["round"], lo, hi), "赤表示の動画・R・区間が不一致")
            audit.require(not empty, "候補なしの行の後にデータがあります")
            if row["候補秒"] == row["側"] == "" and total == 0:
                empty = True
                continue
            sec, actor = float(row["候補秒"]), row["側"]
            audit.require(lo <= sec < hi and actor in audit.SIDES, "候補CSVが対象区間外または側が不正")
            total += 1
            candidates = [m["id"] for m in rows if m["actor"] == actor and m["start_s"] <= sec <= m["end_s"]]
            if len(candidates) == 1:
                hits.add(candidates[0])
            elif not candidates:
                unmatched.append(f"{actor} {sec:g}秒")
            else:
                multiple.append(f"{actor} {sec:g}秒")
        audit.require(total or empty, "赤表示の識別情報がありません")
    return dict(total=total, eligible=len(rows), hit=len(hits), unmatched=unmatched,
                multiple=multiple, missed=[m["id"] for m in rows if m["id"] not in hits])


def mark(name):
    if "不明" in name or "保留" in name:
        return "保留"
    return "候補" if "候補" in name else ""


def gap(g):
    value = audit.gap(g)
    return round(value, 1) if value is not None else None


def safe(v):
    if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + v
    return v


def export_csv(f, d, names):
    w = csv.writer(f)
    w.writerow("ID R 始動秒 側 キャラ 技 結果 局面 種類 始動距離帯 始動目盛 接触・持続距離帯 接触・持続目盛 関係 前の技ID 前の技 待ちF 攻撃側の動き 相手の動き 位置（対象視点） 推定 推定理由 ダメージID 観察メモ 終了秒 始動測定秒 始動P1x 始動P2x 始動目盛幅 接触・持続測定秒 接触・持続P1x 接触・持続P2x 接触・持続目盛幅 結果混在 技名の留保 動画SHA256".split())
    by_id = {m["id"]:m for m in d["moves"]}
    for m in d["moves"]:
        a, b = m["g0"], m.get("g1") or {}
        prev = by_id.get(m.get("prev_id"), {})
        row = [m["id"], d["round"], m["start_s"], m["actor"], names[m["actor"]], m["move"],
               m["result"], m["phase"], m["kind"], a["band"], gap(a), b.get("band"), gap(b or None),
               m.get("link"), m.get("prev_id"), prev.get("move"), m.get("delay_f"), *m["motion"],
               m["zone"], m.get("read"), m.get("why"), " ".join(m.get("damage_ids", [])),
               m["evidence"], m["end_s"]]
        for g in (a,b):
            row.extend([g.get("s"), *g.get("x", [None,None]), g.get("tick")])
        row.extend(["あり" if m.get("mixed") else "", mark(m["move"]), d["video_sha256"]])
        w.writerow([safe(v) for v in row])


def report(args):
    d = read(args.log)
    review = read_draft(args.review)
    issues = audit.check(d, review)
    red = compare_red(d, args.red)
    player = d["player"]
    names = {player: review["character"], ("P2" if player == "P1" else "P1"):review["opponent"]}
    data = dict(round=d["round"], scope=d["scope"], player=player, basis=d["basis"],
                sha=d["video_sha256"], names=names, pending=d["pending"], issues=issues,
                video=Path(review.get("video_name", "")).name, checks=d["checks"],
                damage_count=len({i for m in d["moves"] for i in m.get("damage_ids", [])}),
                red=red, moves=[])
    for m in d["moves"]:
        data["moves"].append(dict(m, v0=gap(m["g0"]), v1=gap(m.get("g1")), name_status=mark(m["move"])))
    # Keep raw log strings out of executable markup.
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False).replace("<","\\u003c").replace(">","\\u003e").replace("&","\\u0026")
    template = (HERE/"move_view.html").read_text(encoding="utf-8-sig")
    audit.require(template.count("__MOVE_DATA__") == 1, "HTMLテンプレート")
    page = template.replace("__MOVE_DATA__", payload)
    out = args.out or args.log.parent / "reports"
    out.mkdir(parents=True, exist_ok=True)
    csvfile, html = [out / ("moves-r" + str(d["round"]) + suffix) for suffix in (".csv", ".html")]
    audit.require(not csvfile.exists() and not html.exists(), "出力済みです。--out に別の出力先を指定してください。")
    with csvfile.open("x",encoding="utf-8-sig",newline="") as f:
        export_csv(f, d, names)
    with html.open("x",encoding="utf-8") as f:
        f.write(page)
    for actor, name in sorted(names.items()):
        rows = [m for m in data["moves"] if m["actor"] == actor]
        print(actor, name, len(rows), "発動", dict(Counter(m["result"] for m in rows)),
              "打ち返し", sum(m.get("link") == "打ち返し" for m in rows),
              "始動数値", sum(m["v0"] is not None for m in rows),
              "接触・持続数値", sum(m["v1"] is not None for m in rows),
              "技名留保", sum(bool(m["name_status"]) for m in rows))
    if red:
        print("赤表示との照合", red)
    for msg in issues:
        print("要確認", msg)
    for p in d["pending"]:
        print(p["actor"], p["s"], p["reason"])
    print(csvfile, html, sep="\n")
    return int(bool(issues))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    init = subs.add_parser("prepare",help="動画別のラウンド下書きを用意")
    init.add_argument("video",type=Path)
    init.add_argument("--round",type=int,required=True)
    init.add_argument("--start",type=float,required=True)
    init.add_argument("--end",type=float,required=True)
    init.add_argument("--player",choices=audit.SIDES,required=True)
    init.add_argument("--basis",required=True)
    init.add_argument("--scope",choices=["ラウンド全体","抜粋"],default="ラウンド全体")
    init.add_argument("--out", type=Path, help="技振りの保存先を指定")
    make = subs.add_parser("report",help="下書きか既存解析と照合し、CSVと閲覧用HTMLを出力")
    make.add_argument("log",type=Path)
    make.add_argument("--review", required=True, type=Path, help="既存の解析JSON、または下書きフォルダ")
    # Older commands can specify a former app path. Always use the bundled validator.
    make.add_argument("--app", type=Path, help=argparse.SUPPRESS)
    make.add_argument("--red",type=Path,help="同じ原本・同じRで scan が生成したCSV")
    make.add_argument("--out",type=Path)
    args = parser.parse_args()
    try:
        return prepare(args) if args.command=="prepare" else report(args)
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, OSError, OverflowError, RecursionError, csv.Error) as exc:
        print("入力エラー", exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
