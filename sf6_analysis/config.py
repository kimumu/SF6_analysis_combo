"""Validation for the implemented foundation stage, before any output is created."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class ConfigError(ValueError):
    pass


def _object(value: Any, name: str) -> dict:
    if not isinstance(value, dict):
        raise ConfigError(f"{name} must be an object")
    return value


def _keys(value: dict, allowed: set[str], name: str) -> None:
    extra = set(value) - allowed
    if extra:
        raise ConfigError(f"Unknown {name} keys: {', '.join(sorted(extra))}")


def _integer(value: Any, name: str, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise ConfigError(f"{name} must be an integer >= {minimum}")
    return value


def _path(value: Any, root: Path, name: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{name} must be a nonempty local path")
    path = Path(value)
    return (path if path.is_absolute() else root / path).resolve()


@dataclass(frozen=True)
class RunConfig:
    config_path: Path
    project_root: Path
    video: Path
    output_root: Path
    match_id: str
    stream_index: int
    start: int
    end: int | None
    effective: dict
    hud_profile: Path | None = None
    manual_segments_file: Path | None = None


def load_config(path: Path, project_root: Path, stage: str | None = None) -> RunConfig:
    root = project_root.resolve()
    path = path.resolve()
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=lambda v: _reject_constant(v))
    except (OSError, ValueError) as exc:
        raise ConfigError(f"Cannot read config: {exc}") from exc
    cfg = _object(raw, "config")
    _keys(cfg, {"config_version", "example_only", "match_id", "input", "output", "players",
                "battle_version", "target_player_id", "hud_profile", "move_dictionary", "analysis", "report"}, "config")
    if cfg.get("config_version") != "2.0":
        raise ConfigError("config_version must be '2.0'")
    if cfg.get("example_only", False) is not False:
        raise ConfigError("Example config cannot run; set real inputs and example_only=false")
    match_id = cfg.get("match_id")
    if not isinstance(match_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", match_id):
        raise ConfigError("match_id must contain 1-64 ASCII letters/digits/underscore/hyphen")
    if re.fullmatch(r"CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9]", match_id, re.IGNORECASE):
        raise ConfigError("match_id is a reserved Windows filename")
    analysis = _object(cfg.get("analysis", {}), "analysis")
    _keys(analysis, {"stage", "frame_stride", "timestamp_source", "imputation", "recognizers"}, "analysis")
    selected_stage = stage or analysis.get("stage", "hud")
    if selected_stage not in ("foundation", "hud"):
        raise ConfigError(f"Stage {selected_stage!r} is not implemented; use foundation or hud")
    if _integer(analysis.get("frame_stride", 1), "frame_stride", 1) != 1:
        raise ConfigError("foundation requires frame_stride=1")
    if analysis.get("timestamp_source", "pts") != "pts":
        raise ConfigError("Only PTS timestamps are supported")
    imputation = _object(analysis.get("imputation", {"enabled": False}), "imputation")
    _keys(imputation, {"enabled"}, "imputation")
    if imputation.get("enabled", False) is not False:
        raise ConfigError("Imputation is not implemented")
    recognizers = analysis.get("recognizers", [])
    valid_hud = (isinstance(recognizers, list) and bool(recognizers) and
                 all(isinstance(r, str) and r in ("hp", "drive", "sa", "numbers") for r in recognizers) and len(set(recognizers)) == len(recognizers))
    if (selected_stage == "foundation" and recognizers != []) or (selected_stage == "hud" and not valid_hud):
        raise ConfigError("foundation requires recognizers=[]; hud requires an explicit nonempty subset of ['hp','drive','sa','numbers']")
    source = _object(cfg.get("input"), "input")
    _keys(source, {"video", "video_stream_index", "start_video_frame_index", "end_video_frame_index", "manual_segments_file"}, "input")
    manual = _path(source["manual_segments_file"], root, "manual_segments_file") if source.get("manual_segments_file") is not None else None
    if manual is not None and not manual.is_file():
        raise ConfigError(f"Manual segments file not found: {manual}")
    start = _integer(source.get("start_video_frame_index", 0), "start_video_frame_index")
    end = source.get("end_video_frame_index")
    if end is not None and _integer(end, "end_video_frame_index") < start:
        raise ConfigError("end_video_frame_index must be >= start")
    stream_index = _integer(source.get("video_stream_index", 0), "video_stream_index")
    video = _path(source.get("video"), root, "input.video")
    if not video.is_file():
        raise ConfigError(f"Video does not exist: {video}")
    output = _object(cfg.get("output", {}), "output")
    _keys(output, {"root", "overwrite", "debug_policy"}, "output")
    if output.get("overwrite", False) is not False:
        raise ConfigError("Overwriting previous runs is not supported")
    if output.get("debug_policy", "none") != "none":
        raise ConfigError("foundation supports debug_policy='none' only")
    output_root = _path(output.get("root", "analysis"), root, "output.root")
    profile = _path(cfg["hud_profile"], root, "hud_profile") if cfg.get("hud_profile") is not None else None
    if profile is not None and not profile.is_file():
        raise ConfigError(f"HUD profile not found: {profile}")
    if selected_stage == "hud" and profile is None:
        raise ConfigError("hud requires a calibrated HUD profile")
    if cfg.get("move_dictionary") is not None:
        raise ConfigError("move_dictionary must be null for foundation")
    players = _object(cfg.get("players", {"p1": {}, "p2": {}}), "players")
    if set(players) != {"p1", "p2"}:
        raise ConfigError("players must contain exactly p1 and p2")
    for player_id, player in players.items():
        player = _object(player, player_id)
        _keys(player, {"character", "control_type", "hp_max", "hp_max_source"}, player_id)
        if player.get("hp_max_source") is not None and (not isinstance(player["hp_max_source"], str) or not player["hp_max_source"].strip()):
            raise ConfigError("hp_max_source must describe the verified source or be null")
        if player.get("character") is not None and not isinstance(player["character"], str):
            raise ConfigError(f"{player_id}.character must be a string or null")
        if player.get("control_type") not in (None, "classic", "modern"):
            raise ConfigError(f"{player_id}.control_type must be classic, modern or null")
        if player.get("hp_max") is not None:
            _integer(player["hp_max"], f"{player_id}.hp_max", 1)
    if cfg.get("target_player_id", "p1") not in ("p1", "p2"):
        raise ConfigError("target_player_id must be p1 or p2")
    if cfg.get("battle_version") is not None and not isinstance(cfg["battle_version"], str):
        raise ConfigError("battle_version must be a string or null")
    _object(cfg.get("report", {}), "report")  # Deferred; never executed in foundation.
    effective = dict(cfg)
    effective["input"] = {**source, "video": str(video), "video_stream_index": stream_index,
                          "start_video_frame_index": start, "end_video_frame_index": end,
                          "manual_segments_file": str(manual) if manual else None}
    effective["output"] = {**output, "root": str(output_root), "overwrite": False, "debug_policy": "none"}
    effective["analysis"] = {"stage": selected_stage, "frame_stride": 1, "timestamp_source": "pts",
                             "imputation": {"enabled": False}, "recognizers": recognizers}
    effective["players"] = players
    effective["hud_profile"] = str(profile) if profile else None
    return RunConfig(path, root, video, output_root, match_id, stream_index, start, end, effective, profile, manual)


def _reject_constant(value: str) -> None:
    raise ValueError(f"Non-finite JSON number: {value}")
