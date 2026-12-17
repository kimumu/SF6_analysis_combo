from __future__ import annotations

import csv
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from math import isfinite
from pathlib import Path

import numpy as np

from ..io.export import write_json_atomic
from ..models import OBSERVATION_COLUMNS, TIMING_COLUMNS, frame_field_specs
from ..profiles import read_json
from ..provenance import code_provenance, file_hash
from .dataset import Dataset, LABEL_COLUMNS

SPECS = frame_field_specs()
ADOPTED = {"observed", "estimated", "derived"}


def number(value):
    try:
        result = Decimal(value)
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError("Expected a finite decimal number") from exc
    if not result.is_finite() or not isfinite(float(result)):
        raise ValueError("Expected a finite decimal number")
    return result


def field_value(field, text):
    if text == "":
        return None
    spec = SPECS.get(f"p1_{field}")
    if spec is None or field.endswith("status"):
        raise ValueError(f"Unsupported field {field}")
    if spec["type"] == "enum":
        if text not in ("normal", "burnout"):
            raise ValueError("Unknown drive state is missing, not a reference value")
        return text
    value = number(text)
    if value < 0 or (spec["type"] == "integer" and value != value.to_integral_value()):
        raise ValueError(f"Invalid value for {field}")
    maximum = 1 if spec["unit"] == "ratio" else 6 if field == "drive_stocks" else 3 if field in ("sa_level", "sa_stocks") else None
    if maximum is not None and value > maximum:
        raise ValueError(f"Out-of-range value for {field}")
    return value


def csv_rows(path, columns):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != columns:
            raise ValueError(f"Unexpected CSV header: {path.name}")
        for row in reader:
            if None in row or any(v is None for v in row.values()):
                raise ValueError(f"Malformed CSV row: {path.name}")
            yield row


def load_labels(path, sample):
    labels = {}
    for row in csv_rows(path, LABEL_COLUMNS):
        if row["sample_id"] != sample["sample_id"] or row["video_sha256"] != sample["sha256"]:
            raise ValueError("Label sample/hash mismatch")
        if not row["video_frame_index"].isdigit() or row["player_id"] not in ("p1", "p2"):
            raise ValueError("Invalid label image index/player")
        key = (int(row["video_frame_index"]), row["player_id"], row["field"])
        if key in labels:
            raise ValueError("Duplicate label key")
        if row["reviewed"] not in ("true", "false") or any(row[c] not in ("true", "false", "") for c in ("visible", "readable")):
            raise ValueError("reviewed/visible/readable must use true, false (or empty visibility/readability)")
        if row["readable"] == "true" and row["visible"] != "true":
            raise ValueError("Readable labels must be visible")
        if f'p1_{row["field"]}' not in SPECS or row["field"].endswith("status"):
            raise ValueError("Unsupported label field")
        value, low, high = [field_value(row["field"], row[c]) for c in ("value", "minimum", "maximum")]
        if (low is None) != (high is None) or (value is not None and low is not None):
            raise ValueError("Reference must use a value OR a complete inclusive interval")
        if low is not None and (not isinstance(low, Decimal) or low > high):
            raise ValueError("Invalid reference interval")
        if row["readable"] != "true" and (value is not None or low is not None):
            raise ValueError("Unreadable/unknown labels cannot have a value")
        if row["reviewed"] == "true" and row["readable"] == "true" and value is None and low is None:
            raise ValueError("Reviewed readable labels need a value or interval")
        if row["reviewed"] == "true" and not row["condition"].strip():
            raise ValueError("Reviewed labels need a condition (stable/transition/cinematic/etc.)")
        # Preserve the exact source timestamp, including a missing PTS.
        for c in ("pts", "time_base_num", "time_base_den"):
            if row[c]:
                v = number(row[c])
                if v != v.to_integral_value() or (c != "pts" and v <= 0):
                    raise ValueError("Invalid label time base/PTS")
        if bool(row["time_base_num"]) != bool(row["time_base_den"]):
            raise ValueError("Incomplete label time base")
        labels[key] = {**row, "reference": value, "lower": low, "upper": high}
    if not labels:
        raise ValueError("Empty labels CSV")
    return labels


def checked_run_file(root, metadata, name):
    entry = metadata["files"][name]
    path = (root / entry["path"]).resolve()
    if not path.is_relative_to(root) or file_hash(path) != entry["sha256"]:
        raise ValueError(f"Run file hash/path mismatch: {name}")
    return path


def evaluate(dataset: Dataset, name: str, labels_path: Path, run_dir: Path, output: Path):
    if output.exists():
        raise ValueError("Evaluation report already exists")
    sample, _ = dataset.select(name)
    labels = load_labels(labels_path, sample)
    run_dir = run_dir.resolve()
    metadata = read_json(run_dir / "metadata.json")
    if metadata.get("run_status") != "complete" or metadata.get("schema_version") != "2.0":
        raise ValueError("Evaluation requires a complete schema 2.0 run")
    if metadata["input"]["sha256"] != sample["sha256"] or metadata["input"]["video_stream_index"] != sample.get("video_stream_index", 0):
        raise ValueError("Run source hash/stream mismatch")
    hashes = {"manifest": file_hash(dataset.path), "labels": file_hash(labels_path),
              "run_metadata": file_hash(run_dir / "metadata.json")}
    timing_path = checked_run_file(run_dir, metadata, "frame_timing")
    predictions_path = checked_run_file(run_dir, metadata, "observations")
    wanted = {k[0] for k in labels}
    timing = {}
    for row in csv_rows(timing_path, TIMING_COLUMNS):
        i = int(row["video_frame_index"])
        if row["match_id"] != metadata["match_id"] or row["run_id"] != metadata["run_id"]:
            raise ValueError("Run identity mismatch")
        if i in wanted:
            if i in timing:
                raise ValueError("Duplicate run timing index")
            timing[i] = row
    for key, label in labels.items():
        if key[0] not in timing:
            raise ValueError("Label outside run range")
        if any(label[c] != timing[key[0]][c] for c in ("pts", "time_base_num", "time_base_den")):
            raise ValueError("Label PTS/time base differs from run")
    predictions = {}
    for row in csv_rows(predictions_path, OBSERVATION_COLUMNS):
        if row["match_id"] != metadata["match_id"] or row["run_id"] != metadata["run_id"]:
            raise ValueError("Run identity mismatch")
        key = (int(row["video_frame_index"]), row["player_id"], row["field"])
        if key not in labels:
            continue
        if key in predictions:
            raise ValueError("Duplicate prediction key")
        if row["status"] not in ADOPTED | {"missing", "imputed"} or row["visible"] not in ("true", "false", ""):
            raise ValueError("Invalid prediction status/visibility")
        value = field_value(row["field"], row["value"])
        if (row["status"] == "missing") != (value is None):
            raise ValueError("Prediction value/status contradiction")
        predictions[key] = {**row, "parsed": value}
    counts = defaultdict(Counter)
    errors = defaultdict(list)
    confusion = defaultdict(Counter)
    decisions = []
    for key, label in labels.items():
        prediction = predictions.get(key)
        adopted = prediction is not None and prediction["status"] in ADOPTED
        reviewed = label["reviewed"] == "true"
        eligible = reviewed and label["readable"] == "true"
        corrupt = timing[key[0]]["decode_status"] != "ok"
        if reviewed and corrupt:
            raise ValueError("Cannot score a reviewed reference against a corrupt decoded image")
        correct, absolute_error = False, None
        if eligible and adopted:
            value = prediction["parsed"]
            correct = (value == label["reference"]) if label["reference"] is not None else label["lower"] <= value <= label["upper"]
            if isinstance(label["reference"], Decimal):
                absolute_error = float(abs(value - label["reference"]))
        groups = [(key[1], key[2], "all"), (key[1], key[2], "condition:" + label["condition"])]
        for group in groups:
            c = counts[group]
            c["labels"] += 1
            c["reviewed"] += reviewed
            c["unreviewed"] += not reviewed
            c["unknown_visibility"] += reviewed and label["visible"] == ""
            c["visible_unreadable"] += reviewed and label["visible"] == "true" and label["readable"] == "false"
            c["unknown_readability"] += reviewed and label["readable"] == ""
            c["readable"] += eligible
            c["adopted_readable"] += eligible and adopted
            c["correct_readable"] += correct
            c["imputed_excluded"] += reviewed and prediction is not None and prediction["status"] == "imputed"
            c["missing_prediction_rows"] += prediction is None
            hidden = reviewed and label["visible"] == "false"
            c["hidden"] += hidden
            c["hidden_value_adoptions"] += hidden and adopted
            visibility_known = reviewed and label["visible"] != ""
            c["visibility_targets"] += visibility_known
            visibility_predicted = visibility_known and prediction is not None and prediction["visible"] != ""
            c["visibility_predicted"] += visibility_predicted
            c["visibility_correct"] += visibility_predicted and prediction["visible"] == label["visible"]
            if absolute_error is not None:
                errors[group].append(absolute_error)
            if eligible and key[2] == "drive_state":
                confusion[group][(label["reference"], prediction["parsed"] if adopted else "missing")] += 1
        decisions.append({"video_frame_index": key[0], "player_id": key[1], "field": key[2],
                          "eligible": eligible, "adopted": adopted, "correct": correct if eligible and adopted else None,
                          "absolute_error": absolute_error, "prediction_status": prediction["status"] if prediction else "absent",
                          "reason": "unreviewed" if not reviewed else "visibility_unknown" if label["visible"] == "" else
                                    "hidden" if label["visible"] == "false" else "not_readable" if not eligible else "scored" if adopted else "missing_or_imputed"})
    metrics = []
    for (player, field, condition), c in sorted(counts.items()):
        divide = lambda numerator, denominator: c[numerator] / c[denominator] if c[denominator] else None
        e = errors[(player, field, condition)]
        metrics.append({"player_id": player, "field": field, "condition": condition, "counts": dict(c),
                        "coverage": divide("adopted_readable", "readable"),
                        "accuracy_on_adopted": divide("correct_readable", "adopted_readable"),
                        "correct_fraction_of_readable": divide("correct_readable", "readable"),
                        "hidden_adoption_rate": divide("hidden_value_adoptions", "hidden"),
                        "visibility_coverage": divide("visibility_predicted", "visibility_targets"),
                        "visibility_accuracy": divide("visibility_correct", "visibility_predicted"),
                        "exact_numeric_error_count": len(e), "mae": float(np.mean(e)) if e else None,
                        "absolute_error_p95": float(np.percentile(e, 95)) if e else None,
                        "confusion": [{"reference": a, "prediction": b, "count": n}
                                      for (a, b), n in sorted(confusion[(player, field, condition)].items())]})
    for path, key in ((dataset.path, "manifest"), (labels_path, "labels"), (run_dir / "metadata.json", "run_metadata")):
        if file_hash(path) != hashes[key]:
            raise ValueError("Evaluation input changed during scoring")
    checked_run_file(run_dir, metadata, "frame_timing")
    checked_run_file(run_dir, metadata, "observations")
    report = {"schema_version": "1.0", "evaluation_status": "scored" if any(l["reviewed"] == "true" and l["visible"] != "" for l in labels.values()) else "not_evaluated",
              "dataset_id": dataset.data["dataset_id"], "sample_id": name, "split": sample["split"],
              "source_group": sample["source_group"], "run_id": metadata["run_id"], "hashes": hashes,
              "run_files": {k: metadata["files"][k]["sha256"] for k in ("frame_timing", "observations")},
              "metrics": metrics, "decisions": decisions, "acceptance_status": "not_assessed",
              "limitations": ["point_labels_only; event_and_transition_accuracy_not_scored",
                              "split_independence_depends_on_declared_lineage", "dataset_size_and_condition_coverage_not_acceptance_validated"],
              "provenance": code_provenance()}
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as handle:
        handle.write('{"status":"writing"}\n')
    write_json_atomic(output, report)
    return report
