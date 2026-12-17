from __future__ import annotations

from fractions import Fraction
from time import perf_counter
from typing import Callable

from .config import RunConfig
from .io.export import RunWriter
from .io.video_source import VideoSource
from .models import VALUE_FIELDS, frame_field_specs
from .provenance import code_provenance, file_hash, json_hash
from .profiles import load_profile
from .scene import ManualSegments, SceneManager
from .recognizers.hp import HpRecognizer
from .recognizers.drive import DriveRecognizer
from .recognizers.drive_state import DriveStateTracker
from .recognizers.sa import SaRecognizer, SaContinuity
from .recognizers.numbers import NumbersRecognizer, FIELDS as NUMBER_FIELDS
from .normalizer import hp_observations, drive_observations, sa_observations, display_number_observation


def _rational(value: Fraction | None) -> dict | None:
    return {"numerator": value.numerator, "denominator": value.denominator} if value is not None else None


def run_analysis(config: RunConfig, max_frames: int | None = None,
                   progress: Callable[[int, int], None] | None = None,
                   source_factory=VideoSource) -> dict:
    if max_frames is not None and (type(max_frames) is not int or max_frames < 1):
        raise ValueError("max_frames must be a positive integer")
    before = config.video.stat()
    digest = file_hash(config.video)
    after_hash = config.video.stat()
    if (before.st_size, before.st_mtime_ns) != (after_hash.st_size, after_hash.st_mtime_ns):
        raise ValueError("Input changed while computing its hash")
    profile = load_profile(config.hud_profile) if config.hud_profile else None
    manual = ManualSegments(config.manual_segments_file, digest) if config.manual_segments_file else None
    scenes = SceneManager(manual, profile)
    stage = config.effective["analysis"]["stage"]
    selected = config.effective["analysis"]["recognizers"]
    hp = HpRecognizer(profile) if "hp" in selected else None
    drive = DriveRecognizer(profile) if "drive" in selected else None
    drive_states = DriveStateTracker()
    sa = SaRecognizer(profile) if "sa" in selected else None
    sa_continuity = SaContinuity()
    numbers = NumbersRecognizer(profile) if "numbers" in selected else None
    capabilities = {field: "unsupported" for field in VALUE_FIELDS}
    if hp:
        capabilities.update(hp_ratio="enabled", hp_max="enabled", hp_estimate="enabled")
    if drive:
        capabilities.update(drive_stocks="enabled", drive_state="enabled", burnout_recovery_ratio="enabled")
    if sa:
        capabilities.update(sa_level="enabled", sa_partial_ratio="enabled", sa_stocks="enabled")
    if numbers:
        capabilities.update(damage_display="enabled", combo_damage_display="enabled")
    conditions = {}
    if hp:
        conditions.update(hp_max="requires character, battle_version, hp_max and hp_max_source",
                          hp_estimate="requires adopted hp_ratio and verified hp_max")
    if sa:
        conditions.update(sa_stocks="requires current components and two consecutive equal levels; conflicts remain missing",
                          sa_partial_ratio="[0,1); level 3 derives zero; raw full-bar/rollover evidence retained separately")
    if numbers:
        conditions.update(damage_display="primary HUD display for fixed player identity; not a damage event",
                          combo_damage_display="primary HUD display; parenthetical excluded; repeated values are not new combos")
    with source_factory(config.video, config.stream_index) as source:
        metadata = {
            "pipeline_stage": stage, "recognition_performed": bool(selected or (profile and profile.anchors)),
            "hud_value_recognition_performed": bool(selected),
            "validation_status": "development_only; independent_accuracy_not_validated" if selected else "foundation_only",
            "sa_recognizer": sa.provenance() if sa else None,
            "numbers_recognizer": numbers.provenance() if numbers else None,
            "capability_conditions": conditions,
            "hud_profile": profile.provenance() if profile else None,
            "manual_segments": {"path": str(manual.path), "sha256": file_hash(manual.path)} if manual else None,
            "effective_config": config.effective, "effective_config_sha256": json_hash(config.effective),
            "config_path": str(config.config_path), "config_sha256": file_hash(config.config_path),
            "input": {"path": str(config.video), "sha256": digest, "size_bytes": before.st_size, **source.metadata},
            "provenance": code_provenance(), "debug_max_frames": max_frames,
            "requested_range": {"start": config.start, "end_inclusive": config.end},
            "capabilities": {"pts_decode": "enabled", "hud": "+".join(selected) if selected else "unsupported", "scene": "enabled",
                             "inputs": "unsupported", "moves": "unsupported", "events": "burnout_transitions_only" if drive else "unsupported",
                             **capabilities},
            "data_contract": {
                "schema_version": "2.0", "missing": "empty_csv_field", "bool": ["true", "false"],
                "frames_fields": frame_field_specs(),
                "player_ids": "fixed HUD identities, never inferred from screen side",
                "time_unit": "seconds", "pts_s": "decoded pts multiplied by per-frame time_base",
                "timestamp_s": "pts_s minus first valid decoded PTS of the original video",
                "game_frame_index": "unavailable; always missing",
                "status": ["observed", "estimated", "derived", "imputed", "missing"],
                "observation_scope": "+".join(selected) + "; unsupported fields remain missing" if selected else "all missing/unsupported; even configured HP is not a measured value",
                "drive_transitions": "three consecutive decoded images; unresolved onset; no interpolation; reset at boundary or PTS gap > 0.1 s",
            },
        }
        writer = RunWriter(config.output_root, config.match_id, metadata)
        started = perf_counter()
        status, reason, error = "complete", "requested_range_decoded", None
        interrupted = False
        try:
            for frame in source.frames(config.start, config.end):
                frame = scenes.apply(frame)
                observations, evidence, events = [], [], []
                if hp:
                    for player in ("p1", "p2"):
                        measured = hp.recognize(frame.frame_bgr, player, corrupt=frame.is_corrupt, phase=frame.phase)
                        values, details = hp_observations(frame.video_frame_index, player, measured,
                                                         config.effective["players"][player], config.effective.get("battle_version"))
                        observations.extend(values)
                        evidence.append(details)
                if drive:
                    for player in ("p1", "p2"):
                        measured = drive.recognize(frame.frame_bgr, player, corrupt=frame.is_corrupt, phase=frame.phase)
                        measured, event = drive_states.update(frame, player, measured)
                        values, details = drive_observations(frame.video_frame_index, player, measured)
                        observations.extend(values)
                        evidence.append(details)
                        if event:
                            events.append(event)
                if sa:
                    for player in ("p1", "p2"):
                        measured = sa.recognize(frame.frame_bgr, player, corrupt=frame.is_corrupt, phase=frame.phase)
                        measured = sa_continuity.update(frame, player, measured)
                        values, details = sa_observations(frame.video_frame_index, player, measured)
                        observations.extend(values)
                        evidence.append(details)
                if numbers:
                    for player in ("p1", "p2"):
                        for input_field, output_field in NUMBER_FIELDS.items():
                            measured = numbers.recognize(frame.frame_bgr,player,input_field,corrupt=frame.is_corrupt,
                                                         phase=frame.phase,inspection=(frame.scene_details or {}).get("profile"))
                            observation, details = display_number_observation(frame.video_frame_index,player,output_field,measured)
                            observations.append(observation)
                            evidence.append(details)
                writer.write_frame(frame, observations, evidence, events)
                count = writer.counts["frames"]
                if progress is not None and (count == 1 or count % 300 == 0):
                    progress(count, frame.video_frame_index)
                if max_frames is not None and count >= max_frames:
                    status, reason = "partial", "debug_limit"
                    break
            if writer.corrupt_count and status == "complete":
                status, reason = "partial", "corrupt_images"
            if manual and source.reached_eof:
                manual.validate_extent(source.decoded_images)
        except KeyboardInterrupt:
            interrupted = True
            status, reason = ("partial" if writer.counts["frames"] else "failed"), "interrupted"
            error = {"type": "KeyboardInterrupt", "message": "User interrupted processing"}
        except Exception as exc:
            status, reason = ("partial" if writer.counts["frames"] else "failed"), "processing_error"
            error = {"type": type(exc).__name__, "message": str(exc)}
        finally:
            elapsed = perf_counter() - started
            try:
                after = config.video.stat()
                if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                    status, reason = "partial", "input_changed_during_run"
                    error = {"type": "InputChanged", "message": "Size or modification time changed during decoding"}
            except OSError as exc:
                status, reason = "partial", "input_unavailable_after_run"
                error = {"type": type(exc).__name__, "message": str(exc)}
            runtime = {"decode_and_write_elapsed_s": elapsed,
                       "frames_per_second": writer.counts["frames"] / elapsed if elapsed else None,
                       "decoded_images_including_prefix": source.decoded_images,
                       "reached_eof": source.reached_eof,
                       "video_first_valid_pts_s": _rational(source.timeline.first_valid_pts_s)}
            try:
                result = writer.finish(status, reason, error, runtime)
            finally:
                writer.close()
        result["interrupted"] = interrupted
        return result


# Backward-compatible Python entry point for foundation callers.
run_foundation = run_analysis
