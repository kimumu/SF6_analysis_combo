"""Read-only OBS configuration checks; never activate or change a user's settings."""
from __future__ import annotations

import configparser
import os
import shutil
from fractions import Fraction
from pathlib import Path

from ..io.export import write_json_atomic
from ..profiles import read_json
from ..provenance import code_provenance, file_hash


def inspect_obs_profile(path: Path) -> dict:
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read_string(path.read_text(encoding="utf-8-sig"))
    except configparser.Error as exc:
        raise ValueError("Invalid OBS profile INI") from exc
    get = lambda section, key: parser.get(section, key, fallback=None)
    size = [get("Video", k) for k in ("BaseCX", "BaseCY", "OutputCX", "OutputCY")]
    fps_type = get("Video", "FPSType")
    try:
        if fps_type == "0":
            fps = Fraction(get("Video", "FPSCommon"))
        elif fps_type == "1":
            fps = Fraction(get("Video", "FPSInt"))
        elif fps_type == "2":
            fps = Fraction(int(get("Video", "FPSNum")), int(get("Video", "FPSDen")))
        else:
            fps = None
    except (TypeError, ValueError, ZeroDivisionError):
        fps = None
    mode = get("Output", "Mode")
    section = "SimpleOutput" if mode == "Simple" else "AdvOut" if mode == "Advanced" else None
    # Explicit allowlist: never copy service keys, account data or websocket passwords.
    container = (get(section, "RecFormat2") or get(section, "RecFormat")) if section else None
    folder = get(section, "FilePath" if mode == "Simple" else "RecFilePath") if section else None
    encoder = get(section, "RecEncoder") if section else None
    rescale = get("AdvOut", "RecRescale") if mode == "Advanced" else "false" if mode == "Simple" else None
    return {"path": str(path.resolve()), "sha256": file_hash(path), "base_and_output_size": size,
            "fps": str(fps) if fps is not None else None, "output_mode": mode,
            "container": container, "recording_directory": folder, "encoder": encoder,
            "recording_rescale": rescale, "recording_type": get("AdvOut", "RecType") if mode == "Advanced" else "Standard" if mode == "Simple" else None}


def capture_check(output: Path, profile=None, obs_profile: Path | None = None,
                  scene_collection: Path | None = None, recording_dir: Path | None = None,
                  obs_executable: Path | None = None, min_free_gib: float = 10) -> dict:
    if output.exists():
        raise ValueError("Capture check output already exists")
    if not 0 <= min_free_gib < 10**6:
        raise ValueError("Invalid minimum free space")
    candidates = [obs_executable] if obs_executable else [Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "obs-studio/bin/64bit/obs64.exe",
                                                        Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "obs-studio/bin/64bit/obs64.exe"]
    found = next((p.resolve() for p in candidates if p.is_file()), None)
    saved = inspect_obs_profile(obs_profile) if obs_profile else None
    checks = {}
    def check(name, status, reason):
        checks[name] = {"status": status, "reason": reason}
    check("obs_executable", "pass" if found else "review", "file_found; runtime_version_unverified" if found else "not_found_in_checked_paths")
    check("saved_video_settings", "review", "OBS_profile_not_supplied")
    check("recording_format", "review", "OBS_profile_not_supplied")
    check("recording_rescale", "review", "OBS_profile_not_supplied")
    if saved:
        size = saved["base_and_output_size"]
        status = "review" if None in size or saved["fps"] is None else "pass" if size == ["1920", "1080", "1920", "1080"] and saved["fps"] == "60" else "fail"
        check("saved_video_settings", status, "saved_config_only; active_profile_unverified")
        check("recording_format", "pass" if saved["container"] == "mkv" else "review", "MKV_recommended; inspect_actual_recording")
        rescale = saved["recording_rescale"]
        check("recording_rescale", "pass" if rescale == "false" else "fail" if rescale == "true" else "review", "secondary_encoder_scaling")
        check("recording_type", "pass" if saved["recording_type"] == "Standard" else "review", "custom_ffmpeg_settings_not_validated")
    source_types = []
    if scene_collection:
        scenes = read_json(scene_collection)
        sources = scenes.get("sources", [])
        if not isinstance(sources, list) or any(not isinstance(s, dict) for s in sources):
            raise ValueError("Invalid OBS scene sources")
        source_types = sorted({str(s.get("unversioned_id") or s.get("id", "unknown")) for s in sources})
    if "game_capture" in source_types:
        check("capture_method", "fail", "game_capture_present; agreed_workflow_uses_OS_window_or_display_capture")
    else:
        check("capture_method", "review", "OS_source_present; active_scene_and_transform_unverified" if any(s in source_types for s in ("window_capture", "monitor_capture")) else "OS_capture_source_not_confirmed")
    if recording_dir is None and saved and saved["recording_directory"]:
        configured_dir = Path(saved["recording_directory"])
        if configured_dir.is_absolute():
            recording_dir = configured_dir
    free = None
    if recording_dir and recording_dir.is_dir():
        free = shutil.disk_usage(recording_dir).free
        check("free_space", "pass" if free >= min_free_gib * 1024**3 else "fail", "free_space_only; write_access_and_sustained_speed_unverified")
    else:
        check("free_space", "review", "recording_directory_missing_or_unspecified")
    check("hud_layout", "review", "profile_loaded; verify_using_recorded_preview" if profile else "profile_not_supplied")
    check("runtime_statistics", "review", "not_connected; render_and_encode_skips_unknown")
    report = {"schema_version": "1.0", "quality_status": "fail" if any(c["status"] == "fail" for c in checks.values()) else "review",
              "scope": "read_only_saved_settings_check", "obs_executable": str(found) if found else None,
              "saved_profile": saved, "source_types": source_types,
              "scene_collection_sha256": file_hash(scene_collection) if scene_collection else None,
              "hud_profile": profile.provenance() if profile else None,
              "recording_directory": str(recording_dir.resolve()) if recording_dir else None,
              "free_bytes": free, "minimum_free_gib": min_free_gib, "checks": checks,
              "provenance": code_provenance()}
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as handle:
        handle.write('{"status":"writing"}\n')
    write_json_atomic(output, report)
    return report
