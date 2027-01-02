"""SF6の攻撃候補を拾い、床小目盛りを計測する。入力と動画は読み取り専用。
Python 3.10+, av, numpy, opencv-python。HUD付きの16:9トレーニングステージ用。
measure は解析済みの moves-rN.json、または ID,点,秒,P1x,P2x のCSVを使用。
P1x/P2xは幅1280換算、点はg0かg1。人物・技・接触の認識は含まない。
"""
import argparse
import csv
import json
import math
from pathlib import Path
import sys

import av
import cv2
import numpy as np

from .move_logs import check
from .provenance import file_hash


def grid(gray):
    # 横線の両端を同じ画像から探す。両側の目盛りを実測できないときは棄却。
    a = gray[608:697,100:1180].astype(np.float32)
    brightness=a.mean(1)
    cand=np.arange(32,78)
    pairs=brightness[cand]+brightness[cand-8]
    line=int(cand[np.argmin(pairs)])
    if brightness[line]>120 or brightness[line-8]>120 or line>=77 or line<=32:return None
    if brightness[line+2:line+6].mean()<brightness[line]+15:return None
    def tick(offsets):
        ticks=[]
        for off in offsets:
            r=a[line+off]
            mask=np.minimum(np.roll(r,5),np.roll(r,-5))-r>15
            es=np.where(np.diff(np.r_[0,mask,0]))[0].reshape(-1,2)
            d=np.diff(es.mean(1))
            v=(d>=23)&(d<=30)
            if len(d)>=3 and (v[:-2]&v[1:-1]&v[2:]).any(): ticks+=list(d[v])
        if len(ticks)<6:return None
        return np.median(ticks)
    u=tick([-10,-9,-8,-7]);v=tick([4,5,6,7])
    if u is None or v is None or not (-.4<=v-u<=2.5):return None
    return round(float(u+(v-u)*4.5/14),2)

def points(path, video):
    if path.suffix.lower() == ".json":
        log = json.loads(path.read_text(encoding="utf-8-sig"))
        if log["schema"] != "sf6.moves.trial1" or log["video_sha256"] != file_hash(video):
            raise ValueError("元動画または記録形式が違います。")
        check(log)
        for move in log["moves"]:
            for tag in ("g0","g1"):
                g = move.get(tag)
                if g and "x" in g:
                    yield move["id"], tag, g["s"], *g["x"], g.get("tick")
    elif path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig",newline="") as f:
            for r in csv.DictReader(f):
                yield r["ID"], r["点"], float(r["秒"]), float(r["P1x"]), float(r["P2x"]), None
    else:
        raise ValueError("JSONか座標CSVを指定してください。")


def sample(video, requests):
    # 連続デコードし、録画上のPTSで最も近いフレームを選ぶ。fps換算はしない。
    todo = sorted(set(requests))
    prev, k = None, 0
    out = {}
    with av.open(str(video)) as src:
        stream = src.streams.video[0]
        if stream.width*9 != stream.height*16:
            raise ValueError("16:9の映像専用です。")
        if todo[0] > 3:
            src.seek(int((todo[0]-2) / float(stream.time_base)),stream=stream,backward=True)
        for frame in src.decode(stream):
            if frame.time is None:
                continue
            while k < len(todo) and todo[k] <= frame.time:
                s = todo[k]
                f = min((a for a in (prev,frame) if a is not None),key=lambda a:abs(a.time-s))
                if abs(f.time-s) <= .020:
                    im = cv2.resize(f.to_ndarray(format="bgr24"),(1280,720),interpolation=cv2.INTER_AREA)
                    out[s] = (f.time,grid(cv2.cvtColor(im,cv2.COLOR_BGR2GRAY)))
                k += 1
            if k == len(todo):
                break
            prev = frame
    return out


def measure(video, log, output):
    entries = list(points(log,video))
    if not entries:
        raise ValueError("対象座標がありません。")
    used = set()
    for key,tag,s,x,y,old in entries:
        if not str(key).strip() or (key,tag) in used or tag not in ("g0","g1"):
            raise ValueError("ID・点の重複または形式不正")
        if not (all(math.isfinite(n) for n in (s,x,y)) and s>=0 and 0<=x<1280 and 0<=y<1280):
            raise ValueError("時刻または座標が範囲外")
        used.add((key,tag))
    if output.exists():
        raise ValueError("出力先は新しいファイル名を指定してください。")
    if output.suffix.lower() != ".csv":
        raise ValueError("出力はCSVで指定してください。")
    frames = sample(video,[e[2] for e in entries])
    ok = diff = 0
    with output.open("x",encoding="utf-8-sig",newline="") as f:
        w = csv.writer(f)
        w.writerow(["ID","点","秒","実測PTS","P1x","P2x","1目盛px","距離目盛","旧1目盛px","状態"])
        for key,tag,s,x,y,old in entries:
            pts,tick = frames.get(s,(None,None))
            distance = round(abs(x-y)/tick,1) if tick else None
            status = "時刻不一致" if pts is None else "目盛不足" if not tick else "計測"
            if tick:
                ok += 1
                if old is not None:
                    status = "一致" if abs(tick-old) < .005 else "要照合"
                    diff += status == "要照合"
            safe_id = str(key)
            if safe_id.lstrip().startswith(("=","+","-","@")):
                safe_id = "'" + safe_id
            w.writerow([safe_id,tag,s,None if pts is None else round(pts,5),x,y,tick,distance,old,status])
    print(f"計測 {ok}/{len(entries)}点、旧値と不一致 {diff}点")
    return int(ok < len(entries) or diff>0)


def detect(data, pts):
    # 片側80マス。圧縮ノイズ、フェードした前周、数字の白色を許容する。
    blue,green,red = data[:,:,:,2:9,2:8,:].astype("int16").transpose(5,0,1,2,3,4)
    pct = ((red>128) & (green<78) & (red>1.28*blue) & (blue>40)).mean(axis=(-1,-2))
    active = pct >= .32
    events = []
    for side in (0,1):
        track = active[:,side,:]
        first = (track & ~np.roll(track,1,axis=1)
                 & ~np.roll(track,1,axis=0) & ~np.roll(track,2,axis=0))
        last = -1
        for k in np.nonzero(first.any(axis=1))[0]:
            if k<2 or first[k].sum()>4 or pts[k]-last<.10:
                continue
            events.append((float(pts[k]),side))
            last = pts[k]
    return sorted(events)


def scan(video, start, end, output, round_number=None):
    """HUDの赤い持続表示の候補を出す。発動の確定や技名の推定はしない。"""
    if not (0<=start<end and math.isfinite(end)):
        raise ValueError("区間は元動画の開始秒と終了秒で指定してください。")
    if round_number is not None and not 1 <= round_number <= 99:
        raise ValueError("Rは1〜99で指定してください。")
    if output.exists() or output.suffix.lower()!=".csv":
        raise ValueError("新しいCSVファイル名を指定してください。")
    times, frames = [], []
    with av.open(str(video)) as src:
        stream=src.streams.video[0]
        if stream.width*9!=stream.height*16:
            raise ValueError("16:9の映像専用です。")
        if start>3:
            src.seek(int((start-2)/float(stream.time_base)),stream=stream,backward=True)
        for f in src.decode(stream):
            if f.time is None or f.time < start-.2:
                continue
            if f.time>=end:
                break
            im=cv2.resize(f.to_ndarray(format="bgr24"),(1280,720),interpolation=cv2.INTER_AREA)
            boxes=np.stack([im[y:y+12,239:1039].reshape(12,80,10,3).transpose(1,0,2,3)
                            for y in (537,565)])
            times.append(f.time)
            frames.append(boxes)
    if len(times)<3 or times[-1]<start:
        raise ValueError("指定区間に十分な動画フレームがありません。")
    if times[-1] < end-.15:
        raise ValueError("指定区間の末尾までフレームがありません。")
    events=[(s,k) for s,k in detect(np.stack(frames),times) if start<=s<end]
    # Keep single-purpose, four-column scans usable without a round number.
    meta = [file_hash(video), round_number, start, end] if round_number is not None else []
    with output.open("x",encoding="utf-8-sig",newline="") as f:
        w=csv.writer(f)
        header = ["候補秒","側","見直し開始秒","見直し終了秒"]
        if meta:
            header.extend(["動画SHA256","R","範囲開始秒","範囲終了秒"])
        w.writerow(header)
        if meta and not events:
            w.writerow(["","","","",*meta])
        for s,side in events:
            sec = round(s,4)
            w.writerow([sec if start<=sec<end else s,"P"+str(side+1),
                        round(max(start,s-.55),4),round(min(end,s+.45),4),*meta])
    print(f"赤表示の候補 {len(events)}件。複数段や表示の変化による重複、検出漏れは映像と入力で確認してください。")
    return 0


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    actions=parser.add_subparsers(dest="action",required=True)
    scan_args=actions.add_parser("scan",help="対戦中の赤表示の候補をCSV出力")
    scan_args.add_argument("video",type=Path)
    scan_args.add_argument("start",type=float)
    scan_args.add_argument("end",type=float)
    scan_args.add_argument("output",type=Path)
    scan_args.add_argument("--round", dest="round_number", type=int, help="照合用の動画SHA-256とラウンド番号を記録")
    distance_args=actions.add_parser("measure",help="人物座標と床から間合いを再計測")
    distance_args.add_argument("video",type=Path)
    distance_args.add_argument("log",type=Path)
    distance_args.add_argument("output",type=Path)
    args=parser.parse_args()
    cv2.setNumThreads(2)
    try:
        if args.action=="scan":
            return scan(args.video,args.start,args.end,args.output,args.round_number)
        return measure(args.video,args.log,args.output)
    except (ValueError, TypeError, KeyError, OSError, IndexError, OverflowError, AttributeError, RecursionError) as exc:
        print(f"入力エラー {exc}", file=sys.stderr)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
