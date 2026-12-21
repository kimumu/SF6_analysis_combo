"""Prepare local replay groups for a Codex review, without running frame recognition."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

import av

from .codex_reviews import DIGEST, MAX_BYTES, ReviewLibrary, decode_review
from .io.export import write_json_atomic
from .provenance import file_hash, json_hash

ROOT = Path(__file__).resolve().parents[1]
DEFAULT = Path.home() / "Videos" / "Captures"
AUTO_REPLAYS = DEFAULT / "SF6"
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


def prepare(reviews, folder, *, role="自分", player="自動", character="舞", sf6_only=True):
    directory = local_folder(folder)
    if (role not in ("自分", "プロ", "その他") or player not in ("自動", "P1", "P2")
            or type(sf6_only) is not bool or not isinstance(character, str)
            or not character.isprintable() or not 1 <= len(character.strip()) <= 40):
        raise ValueError("区分・プレイヤー・キャラクターを確認してください。")
    report, clips, seen = [], [], set()
    base = reviews.folder.parent / "review_batches"
    for path in sorted(directory.iterdir(), key=lambda p: p.name.casefold()):
        if path.suffix.lower() not in SUFFIXES | {".mkv"} or (sf6_only and not RECORDING.match(path.name)):
            continue
        item = {"name": path.name}
        report.append(item)
        try:
            if path.is_symlink() or not path.is_file() or path.resolve().parent != directory:
                item["status"] = "リンク・対象外"
                continue
            if path.suffix.lower() == ".mkv":
                item["status"] = "MP4に再多重化が必要"
                continue
            if len(path.name) > 160 or not path.name.isprintable():
                item["status"] = "ファイル名を確認"
                continue
            digest, duration = inspect_clip(path)
            item.update(duration_s=duration, video_sha256=digest)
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
        key = json_hash(job)
        base.mkdir(parents=True, exist_ok=True)
        job_path = base / (key + ".json")
        if not job_path.exists():
            write_json_atomic(job_path, job)
    return {"folder": str(directory), "items": report, "pending": len(clips), "batch": key}


def request_text(root, key):
    return (f"{root} の docs/review_batch.md に従って、受付ID {key} の未解析動画を順に直接解析してください。"
            "舞は docs/mai_setplay.md に従い、セットプレイ選択を中央・端別に記録してください。"
            "各試合をアプリに登録し、完了数と保留理由を報告してください。")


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
    job["clips"] = [clip for clip in job["clips"]
                    if (numbers is None or clip["number"] in numbers)
                    and not (reviews.folder / (clip["video_sha256"] + ".json")).exists()]
    return job


def register(reviews, key, result):
    job = load_job(reviews, key)
    with result.open("rb") as f:
        doc = decode_review(f.read(MAX_BYTES + 1))
    digest = doc["video_sha256"]
    clip = next((c for c in job["clips"] if c["video_sha256"] == digest), None)
    if (not clip or clip["video_name"] != doc["video_name"] or abs(clip["duration_s"] - doc["duration_s"]) > .5
            or doc["role"] != job["role"] or job["player"] not in ("自動", doc["player"])):
        raise ValueError("動画名・長さ・ハッシュ・分析対象が受付内容と一致しません。")
    folder = local_folder(job["folder"])
    path = folder / clip["video_name"]
    if path.is_symlink() or path.resolve().parent != folder or file_hash(path) != digest:
        raise ValueError("受付後に動画が変更されました。")
    if (reviews.folder / (digest + ".json")).exists():
        raise ValueError("この試合は登録済みです。更新はアプリのJSON読み込みで行ってください。")
    reviews.remember_video(digest, path)
    return reviews.save(doc)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="command", required=True)
    scan = commands.add_parser("scan")
    scan.add_argument("folder", type=Path, nargs="?", default=DEFAULT)
    scan.add_argument("--role", choices=["自分", "プロ", "その他"], default="自分")
    scan.add_argument("--player", choices=["自動", "P1", "P2"], default="自動")
    scan.add_argument("--character", default="舞")
    scan.add_argument("--all-names", action="store_true")
    remaining = commands.add_parser("pending")
    remaining.add_argument("id")
    remaining.add_argument("--only", nargs="+", type=int)
    save = commands.add_parser("register")
    save.add_argument("id")
    save.add_argument("result", type=Path)
    args = cli.parse_args()
    reviews = ReviewLibrary(ROOT / "analysis" / "app_runs", [ROOT / "videos", DEFAULT, AUTO_REPLAYS])
    try:
        if args.command == "scan":
            result = prepare(reviews, str(args.folder.absolute()), role=args.role, player=args.player,
                             character=args.character, sf6_only=not args.all_names)
            if result["batch"]:
                result["prompt"] = request_text(ROOT, result["batch"])
        elif args.command == "pending":
            result = pending(reviews, args.id, args.only)
        else:
            result = {"registered": register(reviews, args.id, args.result)}
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (ValueError, OSError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
