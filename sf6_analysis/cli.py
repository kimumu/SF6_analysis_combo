from __future__ import annotations

import argparse
import json
import sys
from fractions import Fraction
from pathlib import Path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="SF6 Codex replay viewer and recording tools")
    commands = parser.add_subparsers(dest="command", required=True)
    app = commands.add_parser("app", help="Open the local Codex replay viewer")
    app.add_argument("--port", type=int, default=0)
    app.add_argument("--no-browser", action="store_true")
    app.add_argument("--project-root", type=Path, help="既存の analysis/app_runs と videos があるアプリのルート")
    app.add_argument("--move-logs", type=Path, help="技振りの保存先（標準はプロジェクト直下の move_logs）")
    app.add_argument("--open-moves", action="store_true", help="技振りの記録がある試合を優先して開く")
    inspect = commands.add_parser("inspect", help="Read metadata, or inspect decoded recording quality with --full")
    inspect.add_argument("video", type=Path)
    inspect.add_argument("--stream-index", type=int, default=0, help="Absolute container stream index")
    inspect.add_argument("--full", action="store_true", help="Decode every image and save an offline quality report")
    inspect.add_argument("--output", type=Path)
    inspect.add_argument("--profile", type=Path)
    inspect.add_argument("--expected-fps", type=Fraction, default=Fraction(60))
    inspect.add_argument("--expected-size", default="1920x1080")
    inspect.add_argument("--max-frames", type=int)
    calibration = commands.add_parser("calibrate", help="Validate ROI geometry, export overlays/crops and editable profile")
    calibration.add_argument("video", type=Path)
    calibration.add_argument("--profile", type=Path, required=True)
    calibration.add_argument("--output", type=Path, required=True)
    calibration.add_argument("--frames", type=lambda v: [int(x) for x in v.split(",")], default=[0])
    calibration.add_argument("--stream-index", type=int, default=0)
    capture = commands.add_parser("capture", help="Check OBS settings, record a replay or inspect an existing recording")
    actions = capture.add_subparsers(dest="capture_action", required=True)
    check = actions.add_parser("check")
    check.add_argument("--output", type=Path, required=True)
    check.add_argument("--profile", type=Path)
    check.add_argument("--obs-profile", type=Path, help="Saved OBS basic.ini")
    check.add_argument("--scene-collection", type=Path)
    check.add_argument("--recording-dir", type=Path)
    check.add_argument("--obs-executable", type=Path)
    check.add_argument("--min-free-gib", type=float, default=10)
    register = actions.add_parser("register")
    register.add_argument("video", type=Path)
    register.add_argument("--output", type=Path, required=True)
    register.add_argument("--profile", type=Path)
    register.add_argument("--session", type=Path)
    register.add_argument("--stream-index", type=int, default=0)
    for action in ("live-check", "record"):
        live = actions.add_parser(action, help="Authenticated local OBS check" if action == "live-check" else "Record once using the active OBS OS-capture scene")
        live.add_argument("--output", type=Path, required=True, help="New session directory")
        live.add_argument("--scene", required=True, help="Expected active program scene name")
        live.add_argument("--recording-dir", type=Path, required=True, help="Expected OBS recording directory")
        live.add_argument("--port", type=int, default=4455)
        live.add_argument("--min-free-gib", type=float, default=10)
        live.add_argument("--profile", type=Path, help="HUD profile for post-recording inspection")
        if action == "record":
            live.add_argument("--seconds", type=float, required=True, help="Recording duration (1-43200 seconds)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "app":
            from .app import serve
            from .locations import locations
            root, moves = locations(project_root=args.project_root, move_logs=args.move_logs)
            serve(root, root / "analysis/app_runs", args.port, not args.no_browser,
                  move_logs=moves, open_moves=args.open_moves)
            return 0
        if args.command == "capture":
            from .profiles import load_profile
            profile = load_profile(args.profile) if args.profile else None
            if args.capture_action in ("live-check", "record"):
                import getpass
                import os
                from .capture.record import capture_obs
                password = os.environ.get("SF6_OBS_PASSWORD")
                if not password:
                    if not sys.stdin.isatty():
                        raise ValueError("Set SF6_OBS_PASSWORD or use an interactive terminal for the hidden password prompt")
                    password = getpass.getpass("OBS WebSocket password: ")
                result = capture_obs(args.output, password, args.scene, args.recording_dir,
                                     getattr(args,"seconds",None), args.port, args.min_free_gib, profile,
                                     progress=lambda message: print(message,file=sys.stderr))
                print(json.dumps({k: result.get(k) for k in ("status","quality_status","interrupted","error","manual_recording_check_required")}, ensure_ascii=False, indent=2))
                return 130 if result["interrupted"] else {"complete":0,"partial":3,"failed":1}[result["status"]]
            if args.capture_action == "check":
                from .capture.setup import capture_check
                result = capture_check(args.output, profile, args.obs_profile, args.scene_collection,
                                       args.recording_dir, args.obs_executable, args.min_free_gib)
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 1 if result["quality_status"] == "fail" else 0
            from .capture.register import register_video
            result = register_video(args.video, args.output, profile, args.session, args.stream_index)
            print(json.dumps({k: result.get(k) for k in ("status", "quality_status", "error")}, ensure_ascii=False, indent=2))
            return 130 if result["interrupted"] else {"complete": 0, "partial": 3, "failed": 1}[result["status"]]
        if args.command == "calibrate":
            from .calibration import calibrate
            from .profiles import load_profile
            report = calibrate(args.video.resolve(), load_profile(args.profile), args.output.resolve(), args.frames, args.stream_index)
            print(json.dumps({"status": report["status"], "frames": len(report["frames"]), "output": str(args.output.resolve()),
                              "human_review_required": True, "error": report["error"]}, ensure_ascii=False, indent=2))
            return 130 if report["interrupted"] else {"complete": 0, "partial": 3, "failed": 1}[report["status"]]
        return inspect_recording(args)
    except (ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        print(f"Processing failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


def inspect_recording(args) -> int:
    from .io.video_source import VideoSource
    from .capture.quality import inspect_video
    from .profiles import load_profile

    if not args.video.is_file():
        raise ValueError(f"Video does not exist: {args.video}")
    if args.full:
        if args.output is None:
            raise ValueError("--full requires --output to preserve the quality report")
        size = tuple(int(v) for v in args.expected_size.split("x"))
        profile = load_profile(args.profile) if args.profile else None
        report = inspect_video(args.video, args.output, profile, size, args.expected_fps, args.stream_index, args.max_frames)
        print(json.dumps({"quality_status": report["quality_status"], "complete": report["complete"],
                          "counts": report["counts"], "output": str(args.output.resolve()), "error": report["error"]}, ensure_ascii=False, indent=2))
        return 130 if report["interrupted"] else 1 if report["quality_status"] == "fail" else 0
    if args.output or args.profile or args.max_frames is not None:
        raise ValueError("Inspection output/profile/max-frames require --full")
    with VideoSource(args.video.resolve(), args.stream_index) as source:
        print(json.dumps({"inspection_scope": "container_metadata_only", "decoded": False,
                          "quality_status": "not_evaluated", **source.metadata}, ensure_ascii=False, indent=2))
    return 0
