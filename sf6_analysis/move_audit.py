"""スト6の技振り記録の検査・集計・目視正解との照合。Python 3.10 以上。"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
from statistics import median

from .move_logs import MAX_BYTES, SIDES, check, gap, number, require
from .review_quality import read_draft


def ratio(a, b):
    return f"{a}/{b} ({a/b:.1%})" if b else "— (0件)"


def distance_text(g):
    if g is None:
        return "—"
    ticks = gap(g)
    return g["band"] + (f"({ticks:.1f}目盛)" if ticks is not None else "")


def summary(d, details=False):
    print(f'R{d["round"]} {d["scope"]}  開始距離の基準  {d["basis"]}')
    if details:
        for m in d["moves"]:
            rel = f' ← {m["prev_id"]} {m["link"]}' if "prev_id" in m else ""
            if m.get("delay_f") is not None:
                rel += f' 待ち{m["delay_f"]}F'
            print(f'{m["start_s"]:8.3f}  {m["actor"]} {m["id"]} {m["move"]}  '
                  f'{distance_text(m["g0"])} → {distance_text(m.get("g1"))}  '
                  f'{m["result"]} {m["phase"]} {m.get("read") or ""}{rel}')
        for p in d["pending"]:
            print(f'保留 {p["s"]}秒 {p["actor"]} {p["reason"]}')
    for s in SIDES:
        rows = [m for m in d["moves"] if m["actor"] == s]
        print(f'{s}  発動 {len(rows)}件  技名不明 {sum(m["move"]=="不明" for m in rows)}件'
              f'  距離帯判明 {ratio(sum(m["g0"]["band"]!="不明" for m in rows), len(rows))}'
              f'  目盛計測 {ratio(sum(gap(m["g0"]) is not None for m in rows), len(rows))}')
        groups = defaultdict(Counter)
        for m in rows:
            k = (m["phase"], m["kind"], m["g0"]["band"], m["move"], m.get("link", "単独・関係未記録"))
            groups[k][m["result"]] += 1
        for k, c in sorted(groups.items()):
            print("  ", " / ".join(k), "  ", " ".join(f"{v}×{n}" for v,n in c.items()))
        ground = [m for m in rows if m["phase"] == "地上戦" and m["kind"] == "地上打撃"]
        known = [m for m in ground if m["result"] in
                 ("ヒット", "相打ち", "ガード", "パリィ", "アーマー", "空振り", "相殺")]
        print("  地上戦の打撃の空振り率", ratio(sum(m["result"] == "空振り" for m in known), len(known)),
              f"  分母外 {len(ground)-len(known)}件")


def align(gold, pred, tolerance):
    """One-to-one, order preserving. Maximize pairs, then minimize total time error."""
    n, m = len(gold), len(pred)
    prev = [(0, 0.0)] * (m+1)
    path = [bytearray(m+1) for _ in range(n+1)]
    for i, g in enumerate(gold, 1):
        cur = [(0, 0.0)]
        for j, p in enumerate(pred, 1):
            diff = abs(g["start_s"] - p["start_s"])
            candidates = [(prev[j], 1), (cur[j-1], 2)]
            if diff <= tolerance + 1e-9:
                count, score = prev[j-1]
                candidates.append(((count+1, score-diff), 3))
            best, path[i][j] = max(candidates)
            cur.append(best)
        prev = cur
    i, j = n, m
    while i and j:
        step = path[i][j]
        if step == 3:
            yield gold[i-1], pred[j-1]
        i -= step != 2
        j -= step != 1


def compare(d, ref, tol):
    require(all(d[k] == ref[k] for k in ("video_sha256", "player", "round", "basis"))
            and d["checks"][0]["start_s"] == ref["checks"][0]["start_s"]
            and d["checks"][-1]["end_s"] == ref["checks"][-1]["end_s"], "正解と対象区間・距離基準が不一致")
    print(f"正解との照合  開始時刻 ±{tol:g}秒")
    for s in SIDES:
        gold, pred = ([m for m in x["moves"] if m["actor"] == s] for x in (ref, d))
        pairs = list(align(gold, pred, tol))
        print(s, "検出の適合率", ratio(len(pairs),len(pred)), "再現率", ratio(len(pairs),len(gold)))
        for r in ("空振り", "ガード", "発生前潰れ"):
            tp = sum(g["result"] == p["result"] == r for g,p in pairs)
            ambiguous = sum(g["result"] == "不明" and p["result"] == r for g,p in pairs)
            print(" ", r, "適合率", ratio(tp,sum(p["result"] == r for p in pred) - ambiguous),
                  "再現率", ratio(tp,sum(g["result"] == r for g in gold)))
        for f in ("move", "result", "band"):
            def value(x):
                return x["g0"]["band"] if f == "band" else x[f]
            valid = [(g,p) for g,p in pairs if value(g) != "不明"]
            print(" ", f, "検出対応分の一致率", ratio(sum(value(g) == value(p) for g,p in valid),len(valid)))
        errors = [abs(gap(g["g0"]) - gap(p["g0"])) for g,p in pairs
                  if gap(g["g0"]) is not None and gap(p["g0"]) is not None]
        print("  開始距離の絶対誤差中央値", f"{median(errors):.2f}目盛 ({len(errors)}件)" if errors else "— (0件)")
        for g,p in reversed(pairs):
            if any(g[k] != "不明" and g[k] != p[k] for k in ("move","result")) or (
                    g["g0"]["band"] != "不明" and g["g0"]["band"] != p["g0"]["band"]):
                print("  不一致",g["start_s"],"正解",g["move"],g["result"],g["g0"]["band"],
                      "記録",p["move"],p["result"],p["g0"]["band"])
        for rows, keys, title in ((gold, {g["id"] for g,p in pairs}, "漏れ"),
                                  (pred, {p["id"] for g,p in pairs}, "余分")):
            for m in rows:
                if m["id"] not in keys:
                    print(" ", title, m["start_s"], m["move"], m["result"])


def read(path):
    with Path(path).open("rb") as f:
        content = f.read(MAX_BYTES + 1)
    require(len(content) <= MAX_BYTES, "ラウンド別JSONは2MB以内です")
    raw = content.decode("utf-8-sig")
    if Path(path).suffix.lower() == ".md":
        blocks = re.findall(r"^`{3}json\s*\n(.*?)^`{3}\s*$", raw, re.M | re.S)
        require(len(blocks) == 1, "MarkdownにはJSON例が1つ必要")
        raw = blocks[0]
    return json.loads(raw)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("log")
    ap.add_argument("--details", action="store_true", help="各技の時刻・間合い・関係を出力")
    ap.add_argument("--review", help="試合JSONまたは通常解析の下書きフォルダ")
    ap.add_argument("--gold", help="同区間の目視正解ログ")
    ap.add_argument("--tol", type=float, default=0.08, help="照合許容秒")
    args = ap.parse_args()
    try:
        require(number(args.tol) and args.tol >= 0, "照合許容秒")
        d = read(args.log)
        review = read_draft(Path(args.review)) if args.review else None
        issues = check(d, review)
        for issue in issues:
            print("要再確認", issue)
        summary(d, args.details)
        if args.gold:
            ref = read(args.gold)
            require(not check(ref, review), "正解ログに未解決の発動または件数差あり")
            compare(d, ref, args.tol)
        return int(bool(issues))
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError, RecursionError) as exc:
        print("入力エラー", exc)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
