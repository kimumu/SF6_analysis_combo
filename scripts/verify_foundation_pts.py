"""Compare every exported foundation/HUD frame with an explicit local ffprobe binary.

This is a developer timing check, not a HUD/recording-quality evaluator.
"""
from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sf6_analysis.provenance import file_hash


def verify(run: Path, ffprobe: Path) -> dict:
    metadata = json.loads((run / "metadata.json").read_text(encoding="utf-8"))
    if metadata.get("pipeline_stage") not in ("foundation", "hud") or metadata.get("schema_version") != "2.0":
        raise ValueError("Only schema 2.0 foundation/hud runs are supported")
    source = Path(metadata["input"]["path"])
    if file_hash(source) != metadata["input"]["sha256"]:
        raise ValueError("Source hash differs from analyzed input")
    for name in ("frames", "frame_timing"):
        info = metadata["files"][name]
        if file_hash(run / info["path"]) != info["sha256"]:
            raise ValueError(f"Output hash mismatch: {name}")
    version = subprocess.check_output([str(ffprobe), "-version"], text=True, encoding="utf-8").splitlines()[0]
    result = subprocess.run([
        str(ffprobe), "-v", "error", "-select_streams", str(metadata["input"]["video_stream_index"]),
        "-show_frames", "-show_streams", "-show_entries", "frame=pts:stream=index,time_base",
        "-of", "json", str(source),
    ], capture_output=True, text=True, encoding="utf-8", check=True)
    data = json.loads(result.stdout)
    if len(data["streams"]) != 1:
        raise ValueError("Expected one video stream")
    base = Fraction(data["streams"][0]["time_base"])
    frames = data["frames"]
    first = next((f["pts"] * base for f in frames if "pts" in f), None)
    mismatches = []
    mismatch_count = 0
    checked = 0
    def failure(message):
        nonlocal mismatch_count
        mismatch_count += 1
        if len(mismatches) < 20:
            mismatches.append(message)
    with (run / metadata["files"]["frames"]["path"]).open(encoding="utf-8", newline="") as f, \
            (run / metadata["files"]["frame_timing"]["path"]).open(encoding="utf-8", newline="") as t:
        timing = csv.DictReader(t)
        for row in csv.DictReader(f):
            checked += 1
            index = int(row["video_frame_index"])
            details = next(timing, None)
            if details is None or details["video_frame_index"] != str(index) or index >= len(frames):
                failure(f"Frame {index}: row/index mismatch")
                continue
            native = frames[index].get("pts")
            expected = native * base if native is not None else None
            actual = (int(details["pts"]) * Fraction(int(details["time_base_num"]), int(details["time_base_den"]))) if details["pts"] else None
            if expected != actual:
                failure(f"Frame {index}: raw PTS/time_base mismatch")
            for key, value in (("pts_s", expected), ("timestamp_s", expected - first if expected is not None and first is not None else None)):
                serialized = Fraction(row[key]) if row[key] else None
                if (serialized is None) != (value is None) or (serialized is not None and abs(serialized - value) > Fraction(1, 10**9)):
                    failure(f"Frame {index}: {key} mismatch")
        if next(timing, None) is not None:
            failure("Extra timing rows")
    if checked != metadata["files"]["frames"]["rows"]:
        failure("Exported row count mismatch")
    if metadata["run_status"] == "complete":
        start = metadata["requested_range"]["start"]
        end = metadata["requested_range"]["end_inclusive"]
        expected_count = (end + 1 if end is not None else len(frames)) - start
        if checked != expected_count:
            failure("Complete range does not contain every ffprobe frame")
    if result.stderr.strip():
        failure("ffprobe reported decode errors")
    return {"passed": not mismatch_count, "run_id": metadata["run_id"], "run_status": metadata["run_status"],
            "checked_images": checked, "ffprobe_images": len(frames), "ffprobe_version": version,
            "ffprobe_sha256": file_hash(ffprobe), "source_sha256": metadata["input"]["sha256"],
            "first_valid_pts_s": str(first), "time_base": str(base),
            "mismatch_count": mismatch_count, "mismatch_examples": mismatches,
            "ffprobe_errors": result.stderr.strip(),
            "scope": "Selected video-frame timestamps, not game frames or HUD accuracy"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--ffprobe", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Output already exists; choose a new report path")
    report = verify(args.run.resolve(), args.ffprobe.resolve())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
