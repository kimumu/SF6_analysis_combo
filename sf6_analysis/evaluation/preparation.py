"""Deterministic review sampling; recognition output is never a reference label."""
from collections import defaultdict
from pathlib import Path

from ..io.export import write_json_atomic
from ..models import FRAME_COLUMNS, TIMING_COLUMNS
from ..profiles import integer, read_json
from ..provenance import file_hash
from .dataset import extract_labels
from .scoring import checked_run_file, csv_rows


def spread(items, count):
    """Select evenly by position, preserving both endpoints when count >= 2."""
    if not items or count == 0:
        return []
    if count >= len(items):
        return list(items)
    if count == 1:
        return [items[len(items) // 2]]
    return [items[i * (len(items) - 1) // (count - 1)] for i in range(count)]


def select_frames(rows, timing, fields, uniform_count, change_count):
    reasons = defaultdict(set)
    for index in spread(list(timing), uniform_count):
        reasons[index].add("uniform_image_index")
    candidates = []
    previous = None
    for row in rows:
        index = int(row["video_frame_index"])
        if previous is not None:
            before = int(previous["video_frame_index"])
            # Do not interpret cuts, undecodable images or skipped images as changes.
            if index == before + 1 and timing[index]["segment_id"] == timing[before]["segment_id"]:
                changed = [f"{p}_{f}" for p in ("p1", "p2") for f in fields
                           if row[f"{p}_{f}"] != previous[f"{p}_{f}"]]
                if changed:
                    candidates.append((before, index, changed))
        previous = row
    for before, index, fields_changed in spread(candidates, change_count):
        reason = "prediction_change_candidate:" + ",".join(fields_changed)
        reasons[before].add(reason + ":before")
        reasons[index].add(reason + ":after")
    return [{"video_frame_index": i, "reasons": sorted(reasons[i])} for i in sorted(reasons)], len(candidates)


def prepare_labels(dataset, name, run_dir, output, fields, profile=None, uniform_count=24, change_count=0):
    integer(uniform_count, "uniform_count", minimum=1)
    integer(change_count, "change_count")
    if uniform_count + change_count * 2 > 1000:
        raise ValueError("One review package supports at most 1000 requested images")
    if output.exists():
        raise ValueError("Label package already exists")
    sample, _ = dataset.select(name)
    if sample["split"] == "evaluation" and change_count:
        raise ValueError("Prediction-based sampling is development-only; use uniform sampling for evaluation")
    run_dir = run_dir.resolve()
    meta_path = run_dir / "metadata.json"
    before_hash = file_hash(meta_path)
    manifest_hash = file_hash(dataset.path)
    meta = read_json(meta_path)
    if meta.get("run_status") != "complete" or meta.get("schema_version") != "2.0":
        raise ValueError("Review preparation requires a complete schema 2.0 run")
    if meta["input"]["sha256"] != sample["sha256"] or meta["input"]["video_stream_index"] != sample.get("video_stream_index", 0):
        raise ValueError("Run source hash/stream mismatch")
    paths = {name: checked_run_file(run_dir, meta, name) for name in ("frames", "frame_timing")}
    timing, previous = {}, -1
    for row in csv_rows(paths["frame_timing"], TIMING_COLUMNS):
        index = int(row["video_frame_index"])
        if index <= previous or (row["match_id"], row["run_id"]) != (meta["match_id"], meta["run_id"]):
            raise ValueError("Invalid timing order/identity")
        timing[index] = row
        previous = index
    rows = list(csv_rows(paths["frames"], FRAME_COLUMNS))
    if [int(r["video_frame_index"]) for r in rows] != list(timing):
        raise ValueError("Frames and timing indices differ")
    if any((r["match_id"], r["run_id"]) != (meta["match_id"], meta["run_id"]) for r in rows):
        raise ValueError("Invalid frame identity")
    if not rows or any(len(rows) != meta["files"][k]["rows"] for k in paths):
        raise ValueError("Run row counts disagree or are empty")
    if any(r["decode_status"] != "ok" for r in timing.values()):
        raise ValueError("Corrupt decoded images require manual sampling; not silently excluded")
    if not fields or len(set(fields)) != len(fields) or any(f"p1_{f}" not in FRAME_COLUMNS or f.endswith("status") for f in fields):
        raise ValueError("Choose unique supported observation fields")
    selection, candidates = select_frames(rows, timing, fields, uniform_count, change_count)
    result = extract_labels(dataset, name, output, [x["video_frame_index"] for x in selection], fields, profile)
    # Check that the freshly decoded labels still describe the same source timing.
    package = read_json(output / "package.json")
    try:
        if before_hash != file_hash(meta_path) or manifest_hash != file_hash(dataset.path):
            raise ValueError("Run metadata/manifest changed during preparation")
        for key in paths:
            checked_run_file(run_dir, meta, key)
        for frame in package["frames"]:
            expected = timing[frame["video_frame_index"]]
            if any((str(frame[k]) if frame[k] is not None else "") != expected[k]
                   for k in ("pts", "time_base_num", "time_base_den")):
                raise ValueError("Extracted PTS/time base differs from run")
    except (ValueError, OSError) as exc:
        result.update(status="failed", error=str(exc))
        package.update(status="failed", error=str(exc))
        write_json_atomic(output / "package.json", package)
        from .review import write_review
        write_review(output, package)
    selection_report = {"schema_version": "1.0", "status": result["status"], "error": result.get("error"),
                        "sample_id": name, "split": sample["split"], "source_group": sample["source_group"],
                        "run_id": meta["run_id"], "run_metadata_sha256": before_hash,
                        "manifest_sha256": manifest_hash, "run_files": {k: meta["files"][k]["sha256"] for k in paths},
                        "uniform_count": uniform_count, "change_count": change_count,
                        "prediction_change_candidates": candidates, "selection": selection,
                        "acceptance_status": "not_assessed", "labels_are_ground_truth": False,
                        "limitations": ["uniform_by_image_index_not_time", "changes_are_unverified_predictions_not_events",
                                        "human_review_and_independent_matches_still_required"]}
    write_json_atomic(output / "selection.json", selection_report)
    return {**result, "selected_images": len(selection), "acceptance_status": "not_assessed"}
