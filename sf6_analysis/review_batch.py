"""Prepare local replay groups for a Codex review, without running frame recognition."""
from __future__ import annotations

import argparse
from datetime import date, datetime
import json
from pathlib import Path
import re
import subprocess
import sys

import av

from .codex_reviews import DIGEST, ReviewLibrary
from .review_quality import quality_issues, read_draft, require_quality
from .io.export import write_json_atomic
from .provenance import file_hash, json_hash
from .locations import ROOT, locations

DEFAULT = Path.home() / "Videos" / "Captures"
AUTO_REPLAYS = DEFAULT / "SF6"
GAME_REPLAYS = Path.home() / "Videos" / "Street Fighter 6"
SUFFIXES = {".mp4", ".webm"}
RECORDING = re.compile(r"^(?:street[ _-]*fighter[ _-]*6|sf6|ストリートファイター6|スト6)", re.I)


def choose_folder():
    # Use a separate interpreter so that Tk owns its main thread on Windows.
    command = (
        "import tkinter as tk,json; from tkinter import filedialog;"
        "w=tk.Tk();w.withdraw();w.attributes('-topmost',True);"
        "p=filedialog.askdirectory(parent=w,mustexist=True,title='SF6の録画フォルダを選択');"
        "w.destroy();print(json.dumps(p))"
    )
    try:
        result = subprocess.run([sys.executable, "-c", command], check=True, capture_output=True,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return json.loads(result.stdout)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        raise ValueError("フォルダ選択を開けません。入力欄にフルパスを貼り付けてください。") from exc


def local_folder(raw):
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("録画フォルダを指定してください。")
    path = Path(raw.strip().strip('"')).expanduser()
    if not path.is_absolute() or str(path).startswith(("\\\\", "//")):
        raise ValueError("このPCのフォルダをフルパスで指定してください。")
    folder = path.resolve()
    if not folder.is_dir() or folder.parent == folder or str(folder).startswith(("\\\\", "//")):
        raise ValueError("指定した録画フォルダを開けません。")
    return folder


def inspect_clip(path):
    before = path.stat()
    with av.open(str(path), options={"protocol_whitelist": "file",
                                     "format_whitelist": "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm"}) as src:
        if not src.streams.video or not src.duration or src.duration <= 0 or src.duration > 86400 * av.time_base:
            raise ValueError("映像または再生時間を確認できません。")
        duration = src.duration / av.time_base
    digest = file_hash(path)
    after = path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError("録画または書き込み中です。")
    return digest, duration


def _save_job(reviews, job):
    base = reviews.folder.parent / "review_batches"
    key = json_hash(job)
    base.mkdir(parents=True, exist_ok=True)
    path = base / (key + ".json")
    if path.exists():
        load_job(reviews, key)
    else:
        write_json_atomic(path, job)
    return key


def _recorded_day(path):
    # NVIDIA and Game Bar include the start time. A capture can end after midnight.
    match = re.search(r"(?<!\d)(20\d\d)[.-](\d\d)[.-](\d\d)(?!\d)", path.name)
    if match:
        try:
            return date(*map(int, match.groups()))
        except ValueError:
            pass
    return datetime.fromtimestamp(path.stat().st_mtime).date()


def queue(reviews, key, numbers):
    job = load_job(reviews, key)
    if (not isinstance(numbers, list) or not numbers or any(type(n) is not int for n in numbers)
            or len(numbers) != len(set(numbers))):
        raise ValueError("連続解析の対象を1件以上選択してください。")
    selected = set(numbers)
    clips = [c for c in job["clips"] if c["number"] in selected]
    if len(clips) != len(numbers):
        raise ValueError("受付番号を確認してください。")
    # Bind the prompt to the selected clips only. Never expand to an entire folder on resume.
    job["clips"] = [dict(c, number=i) for i, c in enumerate(clips, 1)]
    series = _save_job(reviews, job)
    write_json_atomic(reviews.folder.parent / "last_series.json", {"batch": series})
    return series


def _note(reviews, key, clip):
    return reviews.folder.parent / "review_holds" / key / (clip["video_sha256"] + ".json")


def hold(reviews, key, number, reason):
    job = load_job(reviews, key)
    clip = next((c for c in job["clips"] if type(number) is int and c["number"] == number), None)
    if clip is None or not isinstance(reason, str) or len(reason) > 300 or not reason.isprintable():
        raise ValueError("受付番号と保留理由（300字以内）を確認してください。")
    path = _note(reviews, key, clip)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(path, {"reason": reason.strip()})


def progress(reviews, key=None, *, move_logs=None):
    if key is None:
        last = reviews.folder.parent / "last_series.json"
        if not last.exists():
            return {"batch": None}
        key = json.loads(last.read_text(encoding="utf-8"))["batch"]
    job = load_job(reviews, key)
    done = held = 0
    rows = []
    for clip in job["clips"]:
        digest = clip["video_sha256"]
        note = _note(reviews, key, clip)
        reason = ""
        status = "待機中"
        if (reviews.folder / (digest + ".json")).exists():
            try:
                reviews.read(digest)
                status = "登録済み"
                done += 1
            except (ValueError, OSError):
                reason = "登録済みJSONを読み込めません。確認が必要です。"
        elif note.exists():
            reason = json.loads(note.read_text(encoding="utf-8"))["reason"]
        if reason:
            status = "保留"
            held += 1
        rows.append(dict(clip, status=status, reason=reason))
    return {**job, "batch": key, "clips": rows, "done": done, "held": held,
            "pending": len(rows) - done - held, "duration_s": sum(c["duration_s"] for c in rows),
            "prompt": request_text(ROOT, key, move_logs) if done + held < len(rows) else ""}


def checked_source(job, clip):
    folder = local_folder(job["folder"])
    path = folder / clip["video_name"]
    if (path.is_symlink() or not path.is_file() or path.resolve().parent != folder
            or file_hash(path) != clip["video_sha256"]):
        raise ValueError("受付後に動画が変更されました。")
    return path


def next_clip(reviews, key, numbers=None, *, move_logs=None):
    state = progress(reviews, key, move_logs=move_logs)
    if numbers is not None and (not numbers or any(type(i) is not int or not 1 <= i <= len(state["clips"])
                                                  for i in numbers)):
        raise ValueError("受付番号を確認してください。")
    item = next((c for c in state["clips"] if c["status"] == "待機中"
                 and (numbers is None or c["number"] in numbers)), None)
    path = error = None
    if item:
        try:
            path = str(checked_source(state, item))
        except (OSError, ValueError) as exc:
            error = str(exc)
    return {k: state[k] for k in ("batch", "folder", "player", "role", "character", "done", "held", "pending")} | {
        "clip": item, "path": path, "error": error,
        "draft_dir": str(reviews.folder.parent / "drafts" / key / str(item["number"])) if item else None,
        "move_dir": str((move_logs or ROOT / "move_logs") / item["video_sha256"]) if item and path else None,
        "task": single_request(key, item["number"], move_logs) if item and path else None}


def prepare(reviews, folder, *, role="自分", player="自動", character="舞", sf6_only=True,
            recorded_on=None):
    directory = local_folder(folder)
    day = None
    if recorded_on not in (None, ""):
        try:
            day = date.fromisoformat(recorded_on)
        except (TypeError, ValueError):
            raise ValueError("録画日は年月日で指定してください。") from None
    if (role not in ("自分", "プロ", "その他") or player not in ("自動", "P1", "P2")
            or type(sf6_only) is not bool or not isinstance(character, str)
            or not character.isprintable() or not 1 <= len(character.strip()) <= 40):
        raise ValueError("区分・プレイヤー・キャラクターを確認してください。")
    report, clips, seen = [], [], set()
    for path in sorted(directory.iterdir(), key=lambda p: p.name.casefold()):
        if path.suffix.lower() not in SUFFIXES | {".mkv"} or (sf6_only and not RECORDING.match(path.name)):
            continue
        item = {"name": path.name}
        report.append(item)
        try:
            if path.is_symlink() or not path.is_file() or path.resolve().parent != directory:
                item["status"] = "リンク・対象外"
                continue
            if day and _recorded_day(path) != day:
                report.pop()
                continue
            if path.suffix.lower() == ".mkv":
                item["status"] = "MP4に再多重化が必要"
                continue
            if len(path.name) > 160 or not path.name.isprintable():
                item["status"] = "ファイル名を確認"
                continue
            digest, duration = inspect_clip(path)
            item.update(duration_s=duration, video_sha256=digest, short=duration < 30)
            if digest in seen:
                item["status"] = "重複"
                continue
            seen.add(digest)
            if (reviews.folder / (digest + ".json")).exists():
                try:
                    current = reviews.read(digest)
                except (ValueError, OSError):
                    item["status"] = "既存JSONを確認"
                    continue
                item["status"] = "解析済み（" + current["role"] + "）"
            else:
                item["status"] = "未解析"
                item["number"] = len(clips) + 1
                clips.append({"number": item["number"], "video_name": path.name,
                              "video_sha256": digest, "duration_s": duration})
            reviews.remember_video(digest, path)
        except (OSError, ValueError, av.error.FFmpegError):
            item["status"] = "録画中・読み込み不可"
    key = None
    if clips:
        job = {"schema": "sf6.review-batch.v1", "folder": str(directory), "role": role,
               "player": player, "character": character.strip(), "clips": clips}
        key = _save_job(reviews, job)
    return {"folder": str(directory), "items": report, "pending": len(clips), "batch": key}


def _guide(root, move_logs):
    return (f"$sf6-replay-review で {root} を作業フォルダとし、この中の skills/sf6-replay-review/SKILL.md と "
            "docs/review_batch.md を読み、同梱の手順に従ってください。"
            f"docs/moves.md に従って両者の技振り・始動距離・空振り・打ち返しを {move_logs or root / 'move_logs'} "
            "の下に原本SHA-256別・ラウンド別に保存し、試合JSONに混ぜず保留件数と一緒に報告してください。")


def single_request(key, number, move_logs=None):
    return (_guide(ROOT, move_logs) + f"受付ID {key} の番号 {number} だけを担当。"
            f"python -m sf6_analysis.review_batch next {key} --only {number} で対象を再確認し、docs/review_quality.md に従う。"
            "元動画の各Rを個別に確認して試合の下書きはdraft_dir、技振りは指定の原本別フォルダへ保存。"
            "checkで不一致を再検査する。登録・保留・別の動画の処理はせず、番号・検査結果・未解決の時刻と技振りの結果を返してください。")


def request_text(root, key, move_logs=None):
    return (_guide(Path(root), move_logs) + f"受付ID {key} の待機中の動画を最後まで順に直接解析してください。"
            "docs/review_quality.md の単独解析と同じ基準を適用。履歴を引き継がないサブエージェントを"
            "使える場合は1本ずつ別の担当に依頼し、使えない場合も1本ずつ各Rの下書きを保存してください。"
            "舞は docs/mai_setplay.md に従い、セットプレイ選択を中央・端別に記録してください。"
            "両者の実減少、KO、技順、全接触を照合し、checkを通った試合だけregisterしてください。"
            "動画を結合せず、1本ごとに別のJSONを作成・登録し、私の追加指示を待たずに次の1本へ進んでください。"
            "個別の問題は保留理由を記録して次へ進み、最後に進捗を報告してください。")


def load_job(reviews, key):
    if not isinstance(key, str) or not DIGEST.fullmatch(key):
        raise ValueError("受付IDが正しくありません。")
    path = reviews.folder.parent / "review_batches" / (key + ".json")
    job = json.loads(path.read_text(encoding="utf-8"))
    if json_hash(job) != key:
        raise ValueError("受付後に一覧が変わりました。もう一度フォルダを指定してください。")
    return job


def pending(reviews, key, numbers=None):
    job = load_job(reviews, key)
    waiting = {c["number"] for c in progress(reviews, key)["clips"] if c["status"] == "待機中"}
    job["clips"] = [c for c in job["clips"] if c["number"] in waiting
                    and (numbers is None or c["number"] in numbers)]
    return job


def register(reviews, key, result):
    job = load_job(reviews, key)
    doc = read_draft(result)
    digest = doc["video_sha256"]
    clip = next((c for c in job["clips"] if c["video_sha256"] == digest), None)
    if (not clip or clip["video_name"] != doc["video_name"] or abs(clip["duration_s"] - doc["duration_s"]) > .5
            or doc["role"] != job["role"] or job["player"] not in ("自動", doc["player"])
            or doc["character"].casefold() != job["character"].casefold()):
        raise ValueError("動画名・長さ・ハッシュ・分析対象が受付内容と一致しません。")
    drafts = (reviews.folder.parent / "drafts").resolve()
    draft = result.resolve() if result.is_dir() else result.resolve().parent
    if draft.is_relative_to(drafts):
        if draft != drafts / key / str(clip["number"]):
            raise ValueError("作業フォルダの受付番号と動画が一致しません。")
    path = checked_source(job, clip)
    if (reviews.folder / (digest + ".json")).exists():
        raise ValueError("この試合は登録済みです。更新はアプリのJSON読み込みで行ってください。")
    # Quality failures must not update source bindings, histories or the registered count.
    require_quality(doc)
    reviews.remember_video(digest, path)
    return reviews.save(doc)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="command", required=True)
    commands.add_parser("paths", help="試合と技振りの保存先を確認")
    scan = commands.add_parser("scan")
    scan.add_argument("folder", type=Path, nargs="?", default=DEFAULT)
    scan.add_argument("--role", choices=["自分", "プロ", "その他"], default="自分")
    scan.add_argument("--player", choices=["自動", "P1", "P2"], default="自動")
    scan.add_argument("--character", default="舞")
    scan.add_argument("--all-names", action="store_true")
    scan.add_argument("--date", help="録画開始日 YYYY-MM-DD")
    select = commands.add_parser("queue")
    select.add_argument("id")
    select.add_argument("--only", nargs="+", type=int, required=True)
    commands.add_parser("status").add_argument("id", nargs="?")
    nxt = commands.add_parser("next")
    nxt.add_argument("id")
    nxt.add_argument("--only", nargs="+", type=int)
    check = commands.add_parser("check", help="単独・連続共通の品質検査。JSONまたは各Rの下書きフォルダを指定")
    check.add_argument("result", type=Path)
    media = commands.add_parser("media", help="選択した1本の解析用軽量MP4をローカルで作成")
    media.add_argument("id")
    media.add_argument("number", type=int)
    for name in ("hold", "retry"):
        action = commands.add_parser(name)
        action.add_argument("id")
        action.add_argument("number", type=int)
        if name == "hold":
            action.add_argument("reason")
    remaining = commands.add_parser("pending")
    remaining.add_argument("id")
    remaining.add_argument("--only", nargs="+", type=int)
    save = commands.add_parser("register")
    save.add_argument("id")
    save.add_argument("result", type=Path)
    args = cli.parse_args()
    try:
        data, moves = locations(ROOT)
        reviews = ReviewLibrary(data / "analysis" / "app_runs", [data / "videos", DEFAULT, AUTO_REPLAYS])
        if args.command == "paths":
            result = {"project": str(ROOT), "reviews": str(reviews.folder), "move_logs": str(moves)}
        elif args.command == "scan":
            result = prepare(reviews, str(args.folder.absolute()), role=args.role, player=args.player,
                             character=args.character, sf6_only=not args.all_names, recorded_on=args.date)
            if result["batch"]:
                result["prompt"] = request_text(ROOT, result["batch"], moves)
        elif args.command == "queue":
            result = progress(reviews, queue(reviews, args.id, args.only), move_logs=moves)
        elif args.command == "status":
            result = progress(reviews, args.id, move_logs=moves)
        elif args.command == "media":
            from .review_media import make_proxy
            job = pending(reviews, args.id, [args.number])
            if not job["clips"]:
                raise ValueError("指定した番号は待機中ではありません。")
            clip = job["clips"][0]
            output = make_proxy(checked_source(job, clip), reviews.folder.parent / "review_media", clip)
            result = {"input_for_review": str(output), "original": clip}
        elif args.command == "check":
            doc = read_draft(args.result)
            errors = quality_issues(doc)
            result = {"ok": not errors, "video_sha256": doc["video_sha256"], "issues": errors}
        elif args.command == "next":
            result = next_clip(reviews, args.id, args.only, move_logs=moves)
        elif args.command in ("hold", "retry"):
            if args.command == "hold" and not args.reason.strip():
                raise ValueError("保留理由が必要です。")
            hold(reviews, args.id, args.number, args.reason if args.command == "hold" else "")
            result = next_clip(reviews, args.id, move_logs=moves)
        elif args.command == "pending":
            result = pending(reviews, args.id, args.only)
        else:
            result = {"registered": register(reviews, args.id, args.result)}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if args.command == "check" and not result["ok"]:
            raise SystemExit(1)
    except (ValueError, OSError, av.error.FFmpegError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
