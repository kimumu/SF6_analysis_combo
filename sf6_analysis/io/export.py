"""Streaming foundation export. Complete is committed in metadata last."""
from __future__ import annotations

import csv
import json
import os
from collections import Counter, deque
from dataclasses import asdict
from datetime import datetime, timezone
from itertools import zip_longest
from pathlib import Path
from uuid import uuid4

from ..models import (FRAME_COLUMNS, TIMING_COLUMNS, OBSERVATION_COLUMNS, SEGMENT_COLUMNS, SCENE_COLUMNS, EVIDENCE_COLUMNS, EVENT_COLUMNS,
                      SCHEMA_VERSION, VALUE_FIELDS, STATUS_FIELDS, FrameContext, Observation, csv_value)
from ..normalizer import complete_observations, STATUS_SOURCE, FIELD_SPECS
from ..provenance import file_hash


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def write_json_atomic(path: Path, value: dict) -> None:
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    temporary.replace(path)


class RunWriter:
    TABLES = {"frames": FRAME_COLUMNS, "frame_timing": TIMING_COLUMNS,
              "observations": OBSERVATION_COLUMNS, "segments": SEGMENT_COLUMNS, "scene_observations": SCENE_COLUMNS,
              "recognition_evidence": EVIDENCE_COLUMNS, "events": EVENT_COLUMNS}

    def __init__(self, output_root: Path, match_id: str, metadata: dict) -> None:
        self.run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "_" + uuid4().hex[:12]
        self.path = output_root / match_id / self.run_id
        self.path.mkdir(parents=True, exist_ok=False)
        self.keys = {"match_id": match_id, "run_id": self.run_id}
        self.metadata = {**metadata, **self.keys, "schema_version": SCHEMA_VERSION,
                         "run_status": "running", "started_at": utc_now(),
                         "files": {name: {"path": name + ".csv.partial"} for name in self.TABLES}}
        write_json_atomic(self.path / "metadata.json", self.metadata)
        self.handles = {}
        self.writers = {}
        self.counts = Counter()
        self.timing_counts = Counter()
        self.timing_examples = []
        self.corrupt_count = 0
        self.scene_counts = Counter()
        self.missing_counts = Counter()
        self.reason_counts = Counter()
        self.first_index = None
        self.last_index = None
        self.current_segment = None
        try:
            for name, columns in self.TABLES.items():
                handle = (self.path / f"{name}.csv.partial").open("x", encoding="utf-8", newline="")
                self.handles[name] = handle
                writer = csv.DictWriter(handle, fieldnames=columns, lineterminator="\n")
                writer.writeheader()
                self.writers[name] = writer
        except BaseException:
            self.close()
            raise

    def _write(self, table: str, row: dict) -> None:
        self.writers[table].writerow({key: csv_value(value) for key, value in {**self.keys, **row}.items()})
        self.counts[table] += 1

    def write_frame(self, frame: FrameContext, observations=(), evidence=(), events=()) -> None:
        if self.last_index is not None and frame.video_frame_index != self.last_index + 1:
            raise ValueError("Selected video indices must be contiguous")
        values = complete_observations(frame.video_frame_index, observations)
        if self.metadata.get("pipeline_stage", "foundation") == "foundation" and any(o.value is not None for o in values.values()):
            raise ValueError("Foundation must not manufacture measured values")
        expected_refs = {o.evidence_ref for o in values.values() if o.evidence_ref}
        evidence_rows = []
        evidence_refs = set()
        for item in evidence:
            if item["video_frame_index"] != frame.video_frame_index or (item["player_id"], item["field"]) not in values:
                raise ValueError("Evidence key mismatch")
            ref = f"recognition_evidence.csv#{frame.video_frame_index}:{item['player_id']}:{item['field']}"
            if ref in evidence_refs:
                raise ValueError("Duplicate evidence")
            evidence_refs.add(ref)
            evidence_rows.append({"video_frame_index": frame.video_frame_index, "player_id": item["player_id"],
                                  "field": item["field"], "evidence_json": json.dumps(item["evidence"], ensure_ascii=False, allow_nan=False)})
        if evidence_refs != expected_refs:
            raise ValueError("Evidence references do not match observations")
        event_players = set()
        for event in events:
            player = event.get("actor_id")
            state = "burnout" if event.get("event_type") == "burnout_start" else "normal"
            if (self.metadata.get("capabilities", {}).get("events") != "burnout_transitions_only" or
                player not in ("p1", "p2") or player in event_players or
                event.get("event_type") not in ("burnout_start", "burnout_end") or
                event.get("end_video_frame_index") != frame.video_frame_index or
                event.get("start_video_frame_index") != frame.video_frame_index - 2 or
                event.get("segment_id") != frame.segment_id or event.get("round_id") != frame.round_id or
                event.get("boundary_status") != "unresolved" or values[player, "drive_state"].value != state or
                event.get("evidence_ref") != f"recognition_evidence.csv#{frame.video_frame_index}:{player}:drive_stocks" or
                event["evidence_ref"] not in evidence_refs):
                raise ValueError("Invalid drive transition event")
            event_players.add(player)
        selected = self.metadata.get("effective_config", {}).get("analysis", {}).get("recognizers", ["hp"])
        required = [f for r, f in (("hp", "hp_ratio"), ("drive", "drive_stocks"), ("sa", "sa_stocks"),
                                  ("numbers", "damage_display"), ("numbers", "combo_damage_display")) if r in selected]
        row = {"schema_version": SCHEMA_VERSION, "frame_number": self.counts["frames"] + 1,
               "video_frame_index": frame.video_frame_index, "pts_s": frame.pts_s,
               "timestamp_s": frame.timestamp_s, "game_frame_index": None, "round_id": frame.round_id,
               "phase": frame.phase, "frame_quality": "invalid" if frame.is_corrupt else
               ("warning" if frame.timing_flags or frame.scene_flags or
                (self.metadata.get("pipeline_stage") == "hud" and any(values[p, f].value is None for p in ("p1", "p2") for f in required)) else "ok")}
        for player in ("p1", "p2"):
            row.update({f"{player}_{field}": values[player, field].value for field in VALUE_FIELDS})
            if row[f"{player}_drive_state"] is None:
                row[f"{player}_drive_state"] = "unknown"
            row.update({f"{player}_{field}": values[player, source].status for field, source in STATUS_SOURCE.items()})
        # Roll back an interrupted multi-table frame, keeping partial files joinable.
        positions = {name: handle.tell() for name, handle in self.handles.items()}
        old_counts = self.counts.copy()
        new_segment = self.current_segment is None or self.current_segment["segment_id"] != frame.segment_id
        try:
            self._write("frames", row)
            self._write("frame_timing", {
                "video_frame_index": frame.video_frame_index, "segment_id": frame.segment_id,
                "pts": frame.pts,
                "time_base_num": frame.time_base.numerator if frame.time_base else None,
                "time_base_den": frame.time_base.denominator if frame.time_base else None,
                "pts_origin": frame.pts_origin, "delta_pts_s": frame.delta_pts_s,
                "decode_status": "corrupt" if frame.is_corrupt else "ok",
                "timing_flags": "|".join(frame.timing_flags),
            })
            for player in ("p1", "p2"):
                for field in VALUE_FIELDS:
                    self._write("observations", asdict(values[player, field]))
            for item in sorted(evidence_rows, key=lambda e: (e["player_id"], e["field"])):
                self._write("recognition_evidence", item)
            for event in events:
                self._write("events", event)
            details = frame.scene_details or {}
            self._write("scene_observations", {"video_frame_index": frame.video_frame_index,
                        "segment_id": frame.segment_id, "round_id": frame.round_id, "phase": frame.phase,
                        "method": details.get("method", "unknown"), "quality_score": details.get("quality_score"),
                        "flags": "|".join(frame.scene_flags), "evidence_json": json.dumps(details, ensure_ascii=False, allow_nan=False)})
            if new_segment and self.current_segment is not None:
                self._write("segments", self.current_segment)
        except BaseException:
            self.counts = old_counts
            for name, handle in self.handles.items():
                handle.seek(positions[name])
                handle.truncate()
            raise
        if new_segment:
            self.current_segment = {"segment_id": frame.segment_id, "round_id": frame.round_id,
                                    "start_video_frame_index": frame.video_frame_index,
                                    "end_video_frame_index": frame.video_frame_index,
                                    "boundary_reason": frame.boundary_reason or "analysis_range_start",
                                    "boundary_source": frame.boundary_source, "quality_score": None}
        else:
            self.current_segment["end_video_frame_index"] = frame.video_frame_index
        if self.first_index is None:
            self.first_index = frame.video_frame_index
        self.last_index = frame.video_frame_index
        self.corrupt_count += int(frame.is_corrupt)
        self.timing_counts.update(frame.timing_flags)
        self.scene_counts.update(frame.scene_flags)
        for (player, field), observation in values.items():
            if observation.status == "missing":
                self.missing_counts[f"{player}_{field}"] += 1
                self.reason_counts[f"{player}_{field}:{observation.reason}"] += 1
        if frame.timing_flags and len(self.timing_examples) < 20:
            self.timing_examples.append({"video_frame_index": frame.video_frame_index, "flags": frame.timing_flags})

    def _flush_segment(self) -> None:
        if self.current_segment is not None:
            self._write("segments", self.current_segment)
            self.current_segment = None

    def close(self) -> None:
        for handle in self.handles.values():
            if not handle.closed:
                handle.close()

    def _validate(self) -> None:
        paths = {name: self.path / f"{name}.csv.partial" for name in self.TABLES}
        with paths["frames"].open(encoding="utf-8", newline="") as f, \
                paths["frame_timing"].open(encoding="utf-8", newline="") as t, \
                paths["observations"].open(encoding="utf-8", newline="") as o, \
                paths["recognition_evidence"].open(encoding="utf-8", newline="") as e:
            frames, timing, observations = csv.DictReader(f), csv.DictReader(t), csv.DictReader(o)
            evidence = csv.DictReader(e)
            if evidence.fieldnames != EVIDENCE_COLUMNS:
                raise ValueError("Evidence header validation failed")
            if frames.fieldnames != FRAME_COLUMNS or timing.fieldnames != TIMING_COLUMNS or observations.fieldnames != OBSERVATION_COLUMNS:
                raise ValueError("CSV header validation failed")
            count = 0
            for count, (frame, time) in enumerate(zip_longest(frames, timing), 1):
                references = set()
                parsed = []
                if frame is None or time is None or frame["video_frame_index"] != time["video_frame_index"]:
                    raise ValueError("Frame/timing keys do not match")
                if int(frame["frame_number"]) != count or int(frame["video_frame_index"]) != self.first_index + count - 1:
                    raise ValueError("Frame numbering is inconsistent")
                for player in ("p1", "p2"):
                    for field in VALUE_FIELDS:
                        obs = next(observations, None)
                        if obs is None or (obs["video_frame_index"], obs["player_id"], obs["field"]) != (frame["video_frame_index"], player, field):
                            raise ValueError("Observation key mismatch")
                        if self.metadata.get("pipeline_stage", "foundation") == "foundation" and (obs["status"] != "missing" or obs["value"] != ""):
                            raise ValueError("Foundation must not manufacture measured values")
                        kind = FIELD_SPECS[f"{player}_{field}"]["type"]
                        value = None if obs["value"] == "" else int(obs["value"]) if kind == "integer" else float(obs["value"]) if kind == "decimal" else obs["value"]
                        if obs["visible"] not in ("", "true", "false"):
                            raise ValueError("Invalid CSV visibility")
                        parsed.append(Observation(int(frame["video_frame_index"]), player, field, value=value,
                                      status=obs["status"], reason=obs["reason"] or None,
                                      visible=None if obs["visible"] == "" else obs["visible"] == "true",
                                      quality_score=float(obs["quality_score"]) if obs["quality_score"] else None))
                        expected = obs["value"] or ("unknown" if field == "drive_state" else "")
                        if frame[f"{player}_{field}"] != expected:
                            raise ValueError("Frame/observation values disagree")
                        for status_field, source_field in STATUS_SOURCE.items():
                            if source_field == field and frame[f"{player}_{status_field}"] != obs["status"]:
                                raise ValueError("Frame/observation statuses disagree")
                        if obs["evidence_ref"]:
                            references.add(obs["evidence_ref"])
                complete_observations(int(frame["video_frame_index"]), parsed)
                for ref in sorted(references):
                    item = next(evidence, None)
                    if item is None or item["video_frame_index"] != frame["video_frame_index"] or ref != f"recognition_evidence.csv#{item['video_frame_index']}:{item['player_id']}:{item['field']}":
                        raise ValueError("Observation/evidence references disagree")
                    json.loads(item["evidence_json"], parse_constant=lambda v: (_ for _ in ()).throw(ValueError("Non-finite evidence")))
            if count != self.counts["frames"] or next(observations, None) is not None:
                raise ValueError("CSV row counts do not match")
            if next(evidence, None) is not None:
                raise ValueError("Unreferenced evidence rows")
        if self.counts["observations"] != count * 2 * len(VALUE_FIELDS):
            raise ValueError("Observation count does not match")
        with paths["scene_observations"].open(encoding="utf-8", newline="") as s, \
                paths["frames"].open(encoding="utf-8", newline="") as f, \
                paths["frame_timing"].open(encoding="utf-8", newline="") as t:
            scenes, frames, timing = csv.DictReader(s), csv.DictReader(f), csv.DictReader(t)
            if scenes.fieldnames != SCENE_COLUMNS:
                raise ValueError("Scene header mismatch")
            for scene, frame, time in zip_longest(scenes, frames, timing):
                if scene is None or frame is None or time is None or any(scene[k] != frame[k] for k in ("video_frame_index", "round_id", "phase")) or scene["segment_id"] != time["segment_id"]:
                    raise ValueError("Scene/frame references do not match")
        with paths["segments"].open(encoding="utf-8", newline="") as s, \
                paths["frame_timing"].open(encoding="utf-8", newline="") as t:
            segments, timing = csv.DictReader(s), csv.DictReader(t)
            if segments.fieldnames != SEGMENT_COLUMNS:
                raise ValueError("Segment header mismatch")
            segment_count = 0
            for segment in segments:
                segment_count += 1
                start, end = int(segment["start_video_frame_index"]), int(segment["end_video_frame_index"])
                if end < start:
                    raise ValueError("Invalid segment range")
                for index in range(start, end + 1):
                    row = next(timing, None)
                    if row is None or int(row["video_frame_index"]) != index or row["segment_id"] != segment["segment_id"]:
                        raise ValueError("Segment/timing references do not match")
            if next(timing, None) is not None or segment_count != self.counts["segments"]:
                raise ValueError("Segments do not cover all selected frames")
        self._validate_events(paths)

    def _validate_events(self, paths):
        with paths["events"].open(encoding="utf-8", newline="") as e, \
                paths["frames"].open(encoding="utf-8", newline="") as f, \
                paths["frame_timing"].open(encoding="utf-8", newline="") as t, \
                paths["recognition_evidence"].open(encoding="utf-8", newline="") as r:
            events, frames, timing, evidence = map(csv.DictReader, (e, f, t, r))
            if events.fieldnames != EVENT_COLUMNS:
                raise ValueError("Event header mismatch")
            history, seen, count, last_end = deque(maxlen=3), set(), 0, -1
            proof = next(evidence, None)
            for event in events:
                count += 1
                start, end = int(event["start_video_frame_index"]), int(event["end_video_frame_index"])
                if end < last_end or event["event_id"] in seen:
                    raise ValueError("Duplicate/out-of-order transition event")
                seen.add(event["event_id"]); last_end = end
                while not history or int(history[-1][0]["video_frame_index"]) < end:
                    frame, time = next(frames, None), next(timing, None)
                    if frame is None or time is None:
                        raise ValueError("Event outside decoded frames")
                    history.append((frame, time))
                first, first_time = history[0]
                frame, time = history[-1]
                player = event["actor_id"]
                state = "burnout" if event["event_type"] == "burnout_start" else "normal"
                expected_ref = f"recognition_evidence.csv#{end}:{player}:drive_stocks"
                if (player not in ("p1", "p2") or event["event_type"] not in ("burnout_start", "burnout_end") or
                    event["boundary_status"] != "unresolved" or event["definition_version"] != "drive_transition_v1" or
                    start != end-2 or int(first["video_frame_index"]) != start or
                    event["start_time_s"] != first["timestamp_s"] or event["end_time_s"] != frame["timestamp_s"] or
                    event["segment_id"] != time["segment_id"] or first_time["segment_id"] != time["segment_id"] or
                    event["round_id"] != frame["round_id"] or frame[player+"_drive_state"] != state or
                    event["evidence_ref"] != expected_ref):
                    raise ValueError("Event/frame contract mismatch")
                key = (end, player, "drive_stocks")
                while proof is not None and (int(proof["video_frame_index"]), proof["player_id"], proof["field"]) < key:
                    proof = next(evidence, None)
                if proof is None or (int(proof["video_frame_index"]), proof["player_id"], proof["field"]) != key:
                    raise ValueError("Event evidence missing")
                confirmation = json.loads(proof["evidence_json"]).get("state_confirmation", {})
                if confirmation.get("candidate") != state or confirmation.get("consecutive_images") != 3 or confirmation.get("first_candidate_index") != start:
                    raise ValueError("Transition confirmation evidence mismatch")
            if count != self.counts["events"]:
                raise ValueError("Event count mismatch")

    def finish(self, status: str, reason: str, error: dict | None, runtime: dict) -> dict:
        try:
            self._flush_segment()
            for handle in self.handles.values():
                handle.flush()
                os.fsync(handle.fileno())
        finally:
            self.close()
        try:
            self._validate()
        except (OSError, ValueError) as exc:
            status = "failed"
            reason = "output_validation_failed"
            error = {"type": type(exc).__name__, "message": str(exc)}
        quality = {
            "quality_status": "fail" if status == "failed" else "review",
            "notices": ["experimental_hud_accuracy_unvalidated" if self.metadata.get("pipeline_stage") == "hud" else "foundation_only_no_hud_recognition", "pts_provenance_unverified",
                        "scene_labels_require_manual_or_configured_template_evidence", "recording_quality_not_validated"],
            "row_counts": dict(self.counts), "timing_flag_counts": dict(self.timing_counts),
            "scene_flag_counts": dict(self.scene_counts),
            "timing_examples": self.timing_examples, "corrupt_images": self.corrupt_count,
            "field_missing_counts": {f"{p}_{field}": self.missing_counts[f"{p}_{field}"] for p in ("p1", "p2") for field in VALUE_FIELDS},
            "field_missing_rates": {f"{p}_{field}": self.missing_counts[f"{p}_{field}"] / self.counts["frames"] if self.counts["frames"] else None
                                    for p in ("p1", "p2") for field in VALUE_FIELDS},
            "missing_reason_counts": dict(self.reason_counts),
            "first_video_frame_index": self.first_index, "last_video_frame_index": self.last_index,
            "completion_reason": reason, "error": error, **runtime,
        }
        files = {}
        for name in self.TABLES:
            path = self.path / f"{name}.csv.partial"
            if status == "complete":
                destination = self.path / f"{name}.csv"
                path.rename(destination)
                path = destination
            files[name] = {"path": path.name, "rows": self.counts[name], "sha256": file_hash(path)}
        write_json_atomic(self.path / "quality.json", quality)
        files["quality"] = {"path": "quality.json", "sha256": file_hash(self.path / "quality.json")}
        self.metadata.update({"run_status": status, "finished_at": utc_now(), "files": files,
                              "completion_reason": reason, "error": error, "runtime": runtime,
                              "completed_range": {"first": self.first_index, "last": self.last_index}})
        write_json_atomic(self.path / "metadata.json", self.metadata)
        return {"run_id": self.run_id, "run_dir": str(self.path), "run_status": status,
                "quality_status": quality["quality_status"], "frames": self.counts["frames"],
                "completion_reason": reason}
