from __future__ import annotations

import argparse
import json
import sys
from fractions import Fraction
from pathlib import Path

from .config import load_config
from .io.video_source import VideoSource
from .pipeline import run_analysis
from .profiles import load_profile
from .capture.quality import inspect_video
from .calibration import calibrate


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="SF6 v2 analysis and input tools (experimental HP/drive/SA/display-number HUD stage)")
    commands = parser.add_subparsers(dest="command", required=True)
    app = commands.add_parser("app", help="Open the simple local video analysis application")
    app.add_argument("--port",type=int,default=0)
    app.add_argument("--no-browser",action="store_true")
    updates = commands.add_parser("display-updates", help="Extract HUD number change candidates, not hit or combo events")
    updates.add_argument("--csv", type=Path, required=True)
    updates.add_argument("--output", type=Path, required=True)
    updates.add_argument("--confirmation-images", type=int, default=3)
    combos = commands.add_parser("combo-candidates", help="Group combo display episodes and compare adjacent gauge values")
    combos.add_argument("--csv", type=Path, required=True)
    combos.add_argument("--output", type=Path, required=True)
    combos.add_argument("--confirmation-images", type=int, default=3)
    analyze = commands.add_parser("analyze", help="Export foundation CSVs or experimental HP/drive/SA/display-number measurements")
    analyze.add_argument("--config", required=True, type=Path)
    analyze.add_argument("--project-root", type=Path, default=Path(__file__).resolve().parents[1])
    analyze.add_argument("--stage", help="foundation or hud (requires explicit recognizers: hp, drive, sa and/or numbers); combat unavailable")
    analyze.add_argument("--max-frames", type=int, help="Debug cap; output is always marked partial")
    batch = commands.add_parser("batch", help="Analyze a manifest sequentially, saving quality summaries and retry jobs")
    batch.add_argument("--manifest", type=Path, required=True)
    batch.add_argument("--output", type=Path, required=True, help="New batch report directory")
    batch.add_argument("--project-root", type=Path, default=Path(__file__).resolve().parents[1])
    batch.add_argument("--max-frames", type=int, help="Per-job debug cap; runs remain partial")
    report = commands.add_parser("report", help="Summarize existing finalized runs without reanalysis")
    report.add_argument("--run", type=Path, action="append", required=True)
    report.add_argument("--output", type=Path, required=True, help="New report directory")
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
    dataset = commands.add_parser("dataset", help="Validate source splits or prepare human reference labels")
    actions = dataset.add_subparsers(dest="dataset_action", required=True)
    validate = actions.add_parser("validate")
    validate.add_argument("--manifest", type=Path, required=True)
    extract = actions.add_parser("extract")
    extract.add_argument("--manifest", type=Path, required=True)
    extract.add_argument("--sample", required=True)
    extract.add_argument("--frames", type=lambda v: [int(x) for x in v.split(",")], required=True)
    extract.add_argument("--fields", type=lambda v: v.split(","), default=["hp_ratio", "drive_stocks", "drive_state", "sa_level", "sa_partial_ratio", "damage_display", "combo_damage_display"])
    extract.add_argument("--profile", type=Path)
    extract.add_argument("--output", type=Path, required=True)
    prepare = actions.add_parser("prepare", help="Sample a completed run and create an offline human label editor")
    prepare.add_argument("--manifest", type=Path, required=True)
    prepare.add_argument("--sample", required=True)
    prepare.add_argument("--run", type=Path, required=True)
    prepare.add_argument("--output", type=Path, required=True)
    prepare.add_argument("--profile", type=Path)
    prepare.add_argument("--uniform-count", type=int, default=24)
    prepare.add_argument("--change-count", type=int, default=0, help="Additional change candidates with before/after images (development only)")
    prepare.add_argument("--fields", type=lambda v: v.split(","), default=["hp_ratio", "drive_stocks", "drive_state", "sa_level", "sa_partial_ratio", "damage_display", "combo_damage_display"])
    evaluation = commands.add_parser("evaluate", help="Score human labels against a completed observations run")
    evaluation.add_argument("--manifest", type=Path, required=True)
    evaluation.add_argument("--sample", required=True)
    evaluation.add_argument("--labels", type=Path, required=True)
    evaluation.add_argument("--run", type=Path, required=True)
    evaluation.add_argument("--output", type=Path, required=True)
    capture = commands.add_parser("capture", help="Read-only recording setup checks and manual video registration")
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
        if args.command == "combo-candidates":
            from .combo_candidates import export_combo_candidates
            result = export_combo_candidates(args.csv, args.output, args.confirmation_images)
            print(json.dumps({"candidate_count": result["candidate_count"], "output": str(args.output.resolve()),
                              "acceptance_status": "not_assessed"}, ensure_ascii=False, indent=2))
            return 0
        if args.command == "display-updates":
            from .display_updates import export_display_updates
            result = export_display_updates(args.csv, args.output, args.confirmation_images)
            print(json.dumps({"candidate_count": result["candidate_count"], "output": str(args.output.resolve()),
                              "acceptance_status": "not_assessed"}, ensure_ascii=False, indent=2))
            return 0
        if args.command == "app":
            from .app import serve
            root=Path(__file__).resolve().parents[1]
            serve(root,root/"analysis/app_runs",args.port,not args.no_browser)
            return 0
        if args.command in ("batch", "report"):
            if args.command == "batch":
                from .batch import run_batch
                result = run_batch(args.manifest, args.project_root, args.output, args.max_frames,
                                   progress=lambda job, count, frame: print(f"{job}: {count} images (source index {frame})", file=sys.stderr))
            else:
                from .reporting import report_runs
                result = report_runs(args.run, args.output)
            print(json.dumps({"status": result["status"], "items": len(result["items"]),
                              "output": str(args.output.resolve()), "acceptance_status": "not_evaluated"}, indent=2))
            return 130 if result.get("interrupted") else 0 if result["status"] == "complete" else 3
        if args.command == "dataset":
            from .evaluation.dataset import Dataset, extract_labels
            dataset = Dataset(args.manifest)
            if args.dataset_action == "validate":
                result = dataset.validate()
            elif args.dataset_action == "prepare":
                from .evaluation.preparation import prepare_labels
                result = prepare_labels(dataset, args.sample, args.run, args.output, args.fields,
                                        load_profile(args.profile) if args.profile else None,
                                        args.uniform_count, args.change_count)
            else:
                result = extract_labels(dataset, args.sample, args.output, args.frames, args.fields,
                                        load_profile(args.profile) if args.profile else None)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 130 if result.get("interrupted") else {"complete": 0, "partial": 3, "failed": 1}.get(result.get("status"), 0)
        if args.command == "evaluate":
            from .evaluation.dataset import Dataset
            from .evaluation.scoring import evaluate
            result = evaluate(Dataset(args.manifest), args.sample, args.labels, args.run, args.output)
            print(json.dumps({"evaluation_status": result["evaluation_status"], "acceptance_status": result["acceptance_status"],
                              "output": str(args.output.resolve())}, ensure_ascii=False, indent=2))
            return 0
        if args.command == "capture":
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
            report = calibrate(args.video.resolve(), load_profile(args.profile), args.output.resolve(), args.frames, args.stream_index)
            print(json.dumps({"status": report["status"], "frames": len(report["frames"]), "output": str(args.output.resolve()),
                              "human_review_required": True, "error": report["error"]}, ensure_ascii=False, indent=2))
            return 130 if report["interrupted"] else {"complete": 0, "partial": 3, "failed": 1}[report["status"]]
        if args.command == "inspect":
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
        config = load_config(args.config, args.project_root, args.stage)
        result = run_analysis(config, args.max_frames,
                                progress=lambda count, index: print(f"Decoded/exported {count} images (source index {index})", file=sys.stderr))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if result["interrupted"]:
            return 130
        return {"complete": 0, "partial": 3, "failed": 1}[result["run_status"]]
    except (ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        print(f"Processing failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
