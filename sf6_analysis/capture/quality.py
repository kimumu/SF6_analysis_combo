from __future__ import annotations

from collections import Counter
from fractions import Fraction
from pathlib import Path
from time import perf_counter

from ..io.export import write_json_atomic
from ..io.video_source import VideoSource
from ..profiles import HudProfile
from ..provenance import code_provenance, file_hash
from ..visual import VisualObserver


def inspect_video(video: Path, output: Path, profile: HudProfile | None = None,
                  expected_size=(1920, 1080), expected_fps=Fraction(60), stream_index=0,
                  max_frames: int | None = None, source_factory=VideoSource) -> dict:
    if output.exists():
        raise ValueError("Inspection report already exists; choose a new output")
    if expected_fps <= 0 or expected_fps > 240 or len(expected_size) != 2 or any(type(v) is not int or v <= 0 for v in expected_size):
        raise ValueError("Invalid expected FPS/resolution")
    if max_frames is not None and (type(max_frames) is not int or max_frames < 1):
        raise ValueError("max_frames must be positive")
    video = video.resolve()
    original = video.stat()
    digest = file_hash(video)
    counts, examples = Counter(), []
    interval_count, interval_sum, interval_min, interval_max = 0, Fraction(0), None, None
    previous_base = None
    static_start = None
    previous_time = None
    longest_static = Fraction(0)
    observer = VisualObserver()
    complete, interrupted, error, stream_metadata = False, False, None, {}
    started = perf_counter()
    def notice(kind, frame):
        counts[kind] += 1
        if len(examples) < 40:
            examples.append({"kind": kind, "video_frame_index": frame.video_frame_index,
                             "pts_s": float(frame.pts_s) if frame.pts_s is not None else None})
    try:
        with source_factory(video, stream_index) as source:
            stream_metadata = source.metadata
            for frame in source.frames():
                counts["images"] += 1
                height, width = frame.frame_bgr.shape[:2]
                if (width, height) != tuple(expected_size):
                    notice("resolution_mismatch", frame)
                for flag in frame.timing_flags:
                    notice(flag, frame)
                if frame.is_corrupt:
                    notice("corrupt_images", frame)
                if frame.delta_pts_s is not None and frame.delta_pts_s > 0:
                    interval = frame.delta_pts_s
                    interval_count += 1
                    interval_sum += interval
                    interval_min = interval if interval_min is None else min(interval_min, interval)
                    interval_max = interval if interval_max is None else max(interval_max, interval)
                    # Allow quantization jitter, but a coarse clock must not hide 30fps as 60fps.
                    tolerance = min(max(frame.time_base or Fraction(0), previous_base or Fraction(0)),
                                    Fraction(1, 10) / expected_fps) + Fraction(1, 10**9)
                    if abs(interval - 1 / expected_fps) > tolerance:
                        notice("cadence_mismatch", frame)
                previous_base = frame.time_base
                visual = observer.observe(frame.frame_bgr)
                if visual["black"]:
                    notice("black_frame_candidate", frame)
                if visual["scene_change_candidate"]:
                    notice("scene_change_candidate", frame)
                continuous = frame.pts_s is not None and previous_time is not None and frame.delta_pts_s is not None and frame.delta_pts_s > 0
                if visual["static_candidate"] and continuous and not frame.is_corrupt:
                    counts["static_pair_candidates"] += 1
                    static_start = previous_time if static_start is None else static_start
                    longest_static = max(longest_static, frame.pts_s - static_start)
                else:
                    static_start = None
                previous_time = frame.pts_s
                if profile is not None:
                    check = profile.inspect(frame.frame_bgr)
                    if not check["geometry_valid"]:
                        notice("profile_geometry_mismatch", frame)
                    counts[f"hud_{check['hud_status']}"] += 1
                    if check["hud_status"] == "mismatch":
                        notice("hud_anchor_mismatch", frame)
                if max_frames is not None and counts["images"] >= max_frames:
                    break
            else:
                complete = source.reached_eof
    except KeyboardInterrupt:
        interrupted = True
        error = {"type": "KeyboardInterrupt", "message": "Inspection interrupted"}
    except Exception as exc:
        error = {"type": type(exc).__name__, "message": str(exc)}
    try:
        final = video.stat()
        unchanged = (original.st_size, original.st_mtime_ns) == (final.st_size, final.st_mtime_ns)
    except OSError:
        unchanged = False
    def check(status, reason):
        return {"status": status, "reason": reason}
    checks = {
        "decode": check("fail" if (error and not interrupted) or counts["corrupt_images"] or not counts["images"] else ("pass" if complete else "review"),
                        "all_images_decoded" if complete and not counts["corrupt_images"] else "incomplete_or_corrupt"),
        "resolution": check("fail" if counts["resolution_mismatch"] else ("pass" if counts["images"] else "review"), "expected_size_comparison"),
        "timing": check("review" if not complete or interval_count == 0 or any(counts[k] for k in ("missing_pts", "missing_time_base", "nonincreasing_pts", "cadence_mismatch")) else "pass", "PTS_cadence_with_time_base_quantization"),
        "visual": check("review" if counts["black_frame_candidate"] or counts["scene_change_candidate"] or longest_static >= 2 or not complete else "pass", "visual_candidates_are_not_proof_of_capture_failure"),
        "hud_geometry": check("fail" if counts["profile_geometry_mismatch"] else ("pass" if profile and counts["images"] else "review"), "profile_required" if profile is None else "ROI_geometry_only"),
        "hud_presence": check("pass" if complete and counts["images"] and counts["hud_present"] == counts["images"] else "review", "anchor_evidence_required; absence_may_be_game_cinematic"),
        "obs_statistics": check("review", "not_collected; skipped_frames_unknown"),
        "source_unchanged": check("pass" if unchanged else "fail", "size_and_mtime_checked"),
    }
    status = "fail" if any(c["status"] == "fail" for c in checks.values()) else ("review" if any(c["status"] == "review" for c in checks.values()) else "pass")
    report = {
        "schema_version": "1.0", "inspection_scope": "offline_full_decode" if complete else "offline_partial_decode",
        "quality_status": status, "complete": complete, "interrupted": interrupted,
        "input": {"path": str(video), "sha256": digest, **stream_metadata},
        "expected": {"size": list(expected_size), "fps": str(expected_fps)},
        "profile": profile.provenance() if profile else None,
        "checks": checks, "counts": dict(counts), "examples": examples,
        "positive_intervals": {"count": interval_count, "minimum_s": float(interval_min) if interval_min is not None else None,
                               "maximum_s": float(interval_max) if interval_max is not None else None,
                               "mean_s": float(interval_sum / interval_count) if interval_count else None},
        "longest_static_candidate_s": float(longest_static), "error": error,
        "elapsed_s": perf_counter() - started, "provenance": code_provenance(),
        "game_frame_coverage": "unverified", "note": "No interpolation, resampling or duplicate removal performed.",
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    # Reserve the path so a concurrent inspection cannot replace another report.
    with output.open("x", encoding="utf-8") as handle:
        handle.write('{"inspection_status":"writing"}\n')
    write_json_atomic(output, report)
    return report
