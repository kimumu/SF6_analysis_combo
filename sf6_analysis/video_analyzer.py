from __future__ import annotations

import csv
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from time import perf_counter
from typing import Dict, Iterable, List, Optional

import cv2

from .hud_analyzer import HudAnalyzer, HudObservation


NUMBER_FIELDS = ["p1_damage", "p1_combo_damage", "p2_damage", "p2_combo_damage"]
GAUGE_FIELDS = ["p1_hp", "p2_hp", "p1_drive", "p2_drive", "p1_sa", "p2_sa"]


CSV_FIELDNAMES = [
    "frame_index",
    "timestamp_s",
    "p1_damage",
    "p1_damage_raw",
    "p1_damage_confidence",
    "p1_damage_visible",
    "p1_damage_status",
    "p1_combo_damage",
    "p1_combo_damage_raw",
    "p1_combo_damage_confidence",
    "p1_combo_damage_visible",
    "p1_combo_damage_status",
    "p2_damage",
    "p2_damage_raw",
    "p2_damage_confidence",
    "p2_damage_visible",
    "p2_damage_status",
    "p2_combo_damage",
    "p2_combo_damage_raw",
    "p2_combo_damage_confidence",
    "p2_combo_damage_visible",
    "p2_combo_damage_status",
    "p1_hp_value",
    "p1_hp_ratio",
    "p1_hp_confidence",
    "p1_hp_visible",
    "p2_hp_value",
    "p2_hp_ratio",
    "p2_hp_confidence",
    "p2_hp_visible",
    "p1_drive_value",
    "p1_drive_segments_filled",
    "p1_drive_segments_total",
    "p1_drive_ratio",
    "p1_drive_state",
    "p1_drive_confidence",
    "p2_drive_value",
    "p2_drive_segments_filled",
    "p2_drive_segments_total",
    "p2_drive_ratio",
    "p2_drive_state",
    "p2_drive_confidence",
    "p1_sa_value",
    "p1_sa_level",
    "p1_sa_next_ratio",
    "p1_sa_total_ratio",
    "p1_sa_confidence",
    "p2_sa_value",
    "p2_sa_level",
    "p2_sa_next_ratio",
    "p2_sa_total_ratio",
    "p2_sa_confidence",
    "source_video",
]


@dataclass
class FrameRecord:
    frame_index: int
    timestamp_s: float
    values: Dict[str, object] = field(default_factory=dict)


def analyze_video(
    video_path: Path,
    output_dir: Path,
    hud_analyzer: HudAnalyzer,
    frame_stride: int = 1,
    max_frames: Optional[int] = None,
) -> List[FrameRecord]:
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise RuntimeError(f"Failed to open video: {video_path}")

    fps = cap.get(cv2.CAP_PROP_FPS) or 0.0
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))

    records: List[FrameRecord] = []
    processed = 0
    started = perf_counter()
    frame_idx = 0
    try:
        while True:
            success, frame = cap.read()
            if not success:
                break
            if frame_idx % frame_stride != 0:
                frame_idx += 1
                continue
            if max_frames is not None and processed >= max_frames:
                break

            observation = hud_analyzer.analyze(frame, frame_idx)
            timestamp_s = frame_idx / fps if fps > 0 else 0.0
            records.append(FrameRecord(frame_idx, timestamp_s, _flatten_observation(observation)))
            processed += 1
            frame_idx += 1
    finally:
        cap.release()

    output_csv = save_records_to_csv(records, video_path, output_dir)
    save_summary(
        output_dir=output_dir,
        video_path=video_path,
        output_csv=output_csv,
        width=width,
        height=height,
        fps=fps,
        total_frames=total_frames,
        processed_frames=processed,
        elapsed_s=perf_counter() - started,
    )
    return records


def _flatten_observation(observation: HudObservation) -> Dict[str, object]:
    row: Dict[str, object] = {}
    for field in NUMBER_FIELDS:
        number = observation.numbers.get(field)
        row[field] = number.value if number is not None else None
        row[f"{field}_raw"] = number.raw_text if number is not None else ""
        row[f"{field}_confidence"] = _fmt(number.confidence if number is not None else None)
        row[f"{field}_visible"] = number.visible if number is not None else False
        row[f"{field}_status"] = number.status if number is not None else "missing"

    for field in GAUGE_FIELDS:
        gauge = observation.gauges.get(field)
        if field.endswith("_hp"):
            row[f"{field}_value"] = _fmt(gauge.value if gauge is not None else None, digits=0)
            row[f"{field}_ratio"] = _fmt(gauge.fill_ratio if gauge is not None else None)
            row[f"{field}_confidence"] = _fmt(gauge.confidence if gauge is not None else None)
            row[f"{field}_visible"] = gauge.visible if gauge is not None else False
        elif field.endswith("_drive"):
            row[f"{field}_value"] = _fmt(gauge.value if gauge is not None else None)
            row[f"{field}_segments_filled"] = _fmt(gauge.segments_filled if gauge is not None else None)
            row[f"{field}_segments_total"] = gauge.segments_total if gauge is not None else 6
            row[f"{field}_ratio"] = _fmt(gauge.fill_ratio if gauge is not None else None)
            row[f"{field}_state"] = gauge.state if gauge is not None else "unknown"
            row[f"{field}_confidence"] = _fmt(gauge.confidence if gauge is not None else None)
        elif field.endswith("_sa"):
            row[f"{field}_value"] = _fmt(gauge.value if gauge is not None else None)
            row[f"{field}_level"] = gauge.level if gauge is not None else None
            row[f"{field}_next_ratio"] = _fmt(gauge.next_ratio if gauge is not None else None)
            row[f"{field}_total_ratio"] = _fmt(gauge.fill_ratio if gauge is not None else None)
            row[f"{field}_confidence"] = _fmt(gauge.confidence if gauge is not None else None)
    return row


def _fmt(value: object, digits: int = 4) -> object:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, str)):
        return value
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return value


def save_records_to_csv(records: Iterable[FrameRecord], video_path: Path, output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    output_csv = output_dir / f"{video_path.stem}_analysis.csv"

    with output_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_FIELDNAMES)
        writer.writeheader()
        for record in records:
            row = {
                "frame_index": record.frame_index,
                "timestamp_s": f"{record.timestamp_s:.4f}",
                "source_video": video_path.name,
            }
            row.update(record.values)
            writer.writerow(row)

    logging.info("Saved analysis CSV: %s", output_csv)
    return output_csv


def save_summary(
    output_dir: Path,
    video_path: Path,
    output_csv: Path,
    width: int,
    height: int,
    fps: float,
    total_frames: int,
    processed_frames: int,
    elapsed_s: float,
) -> Path:
    summary_path = output_dir / "summary.json"
    summary = {
        "video": str(video_path),
        "output_csv": str(output_csv),
        "width": width,
        "height": height,
        "fps": fps,
        "total_frames": total_frames,
        "processed_frames": processed_frames,
        "elapsed_s": elapsed_s,
        "frames_per_second_processed": processed_frames / elapsed_s if elapsed_s > 0 else None,
        "engine": "template_matching_and_gauge_recognition",
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    if summary_path.exists():
        try:
            existing = json.loads(summary_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            existing = {}
    else:
        existing = {}
    runs = [run for run in existing.get("runs", []) if run.get("video") != str(video_path)]
    runs.append(summary)
    summary_path.write_text(json.dumps({"runs": runs}, ensure_ascii=False, indent=2), encoding="utf-8")
    logging.info("Saved summary JSON: %s", summary_path)
    return summary_path
