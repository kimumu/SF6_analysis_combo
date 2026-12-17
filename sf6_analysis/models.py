"""Contracts for the v2 pipeline; independent of the legacy HUD analyzer."""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from math import isfinite
from typing import Any

SCHEMA_VERSION = "2.0"
COMMON_COLUMNS = [
    "schema_version", "match_id", "run_id", "frame_number", "video_frame_index",
    "pts_s", "timestamp_s", "game_frame_index", "round_id", "phase", "frame_quality",
]
VALUE_FIELDS = [
    "hp_ratio", "hp_max", "hp_estimate", "hp_exact", "drive_stocks", "drive_state",
    "burnout_recovery_ratio", "sa_level", "sa_partial_ratio", "sa_stocks",
    "damage_display", "combo_damage_display",
]
STATUS_FIELDS = ["hp_status", "drive_status", "sa_status", "damage_status", "combo_damage_status"]
FRAME_COLUMNS = COMMON_COLUMNS + [f"{p}_{f}" for p in ("p1", "p2") for f in VALUE_FIELDS + STATUS_FIELDS]
KEY_COLUMNS = ["match_id", "run_id"]
TIMING_COLUMNS = KEY_COLUMNS + [
    "video_frame_index", "segment_id", "pts", "time_base_num", "time_base_den",
    "pts_origin", "delta_pts_s", "decode_status", "timing_flags",
]
OBSERVATION_COLUMNS = KEY_COLUMNS + [
    "video_frame_index", "player_id", "field", "raw_value", "value", "status",
    "reason", "method", "quality_score", "visible", "evidence_ref",
]
SEGMENT_COLUMNS = KEY_COLUMNS + [
    "segment_id", "round_id", "start_video_frame_index", "end_video_frame_index",
    "boundary_reason", "boundary_source", "quality_score",
]
SCENE_COLUMNS = KEY_COLUMNS + ["video_frame_index", "segment_id", "round_id", "phase", "method",
                               "quality_score", "flags", "evidence_json"]
EVIDENCE_COLUMNS = KEY_COLUMNS + ["video_frame_index", "player_id", "field", "evidence_json"]
EVENT_COLUMNS = KEY_COLUMNS + ["event_id", "event_type", "segment_id", "round_id", "actor_id", "target_id",
    "start_video_frame_index", "end_video_frame_index", "start_time_s", "end_time_s",
    "start_game_frame_index", "end_game_frame_index", "boundary_status", "outcome", "move_id", "move_instance_id",
    "combo_id", "damage_dealt_event", "damage_taken_event", "damage_status", "quality_score", "evidence_ref", "definition_version"]


def frame_field_specs() -> dict:
    """Machine-readable units/types of the exported 45-column contract."""
    specs = {name: {"type": "string", "nullable": False} for name in ("schema_version", "match_id", "run_id")}
    for name, unit, nullable in (("frame_number", "selected_video_image_1_based", False),
                                 ("video_frame_index", "source_video_image_0_based", False),
                                 ("game_frame_index", "verified_game_update", True),
                                 ("round_id", "round_1_based", True)):
        specs[name] = {"type": "integer", "unit": unit, "nullable": nullable}
    for name in ("pts_s", "timestamp_s"):
        specs[name] = {"type": "decimal", "unit": "seconds", "nullable": True}
    specs["phase"] = {"type": "enum", "values": ["intro", "playing", "round_end", "menu", "unknown"], "nullable": False}
    specs["frame_quality"] = {"type": "enum", "values": ["ok", "warning", "invalid"], "nullable": False}
    integer_fields = {"hp_max", "hp_estimate", "hp_exact", "sa_level", "damage_display", "combo_damage_display"}
    for player in ("p1", "p2"):
        for field in VALUE_FIELDS:
            unit = "ratio" if "ratio" in field else ("stocks" if "stocks" in field or field == "sa_level" else "points")
            specs[f"{player}_{field}"] = {"type": "integer" if field in integer_fields else "decimal", "unit": unit, "nullable": True}
        specs[f"{player}_drive_state"] = {"type": "enum", "values": ["normal", "burnout", "unknown"], "nullable": False}
        for field in STATUS_FIELDS:
            specs[f"{player}_{field}"] = {"type": "enum", "nullable": False,
                                          "values": ["observed", "estimated", "derived", "imputed", "missing"]}
    return {name: specs[name] for name in FRAME_COLUMNS}


@dataclass(frozen=True)
class Observation:
    video_frame_index: int
    player_id: str
    field: str
    raw_value: Any = None
    value: Any = None
    status: str = "missing"
    reason: str | None = "unsupported"
    method: str = "not_implemented"
    quality_score: float | None = None
    visible: bool | None = None
    evidence_ref: str | None = None

    def __post_init__(self) -> None:
        if self.player_id not in ("p1", "p2"):
            raise ValueError("Observation player_id must be p1 or p2")
        if self.status not in {"observed", "estimated", "derived", "imputed", "missing"}:
            raise ValueError("Unknown observation status")
        if (self.status == "missing") != (self.value is None):
            raise ValueError("Missing observations require None; adopted observations require a value")
        if self.status == "missing" and not self.reason:
            raise ValueError("Missing observations require a reason")
        if self.quality_score is not None and not 0 <= self.quality_score <= 1:
            raise ValueError("quality_score must be in [0, 1]")
        if isinstance(self.value, float) and not isfinite(self.value):
            raise ValueError("Observation value must be finite")


@dataclass(frozen=True)
class FrameContext:
    video_frame_index: int
    pts: int | None
    time_base: Fraction | None
    pts_s: Fraction | None
    timestamp_s: Fraction | None
    delta_pts_s: Fraction | None
    segment_id: int
    boundary_reason: str
    timing_flags: tuple[str, ...]
    is_corrupt: bool
    frame_bgr: Any
    # FFmpeg may infer presentation timestamps. Do not assert container provenance.
    pts_origin: str = "unknown"
    round_id: int | None = None
    phase: str = "unknown"
    boundary_source: str = "detected"
    scene_flags: tuple[str, ...] = ()
    scene_details: dict | None = None


def csv_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Fraction):
        return f"{float(value):.9f}"
    if isinstance(value, float) and not isfinite(value):
        raise ValueError("Non-finite CSV value")
    return value
