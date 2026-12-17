from __future__ import annotations

from pathlib import Path

from ..calibration import save_png
from ..io.export import write_json_atomic
from ..io.video_source import VideoSource
from ..profiles import read_json
from ..provenance import file_hash
from .quality import inspect_video


def register_video(video: Path, output: Path, profile=None, session_path: Path | None = None, stream_index=0):
    if output.exists():
        raise ValueError("Capture registration already exists")
    session = read_json(session_path) if session_path else {}
    allowed = {"capture_method", "obs_version", "encoder", "battle_version", "hud_language", "replay_speed", "both_input_histories", "damage_display", "notes"}
    if set(session) - allowed:
        raise ValueError("Unknown capture session field; only recording annotations are allowed")
    if session.get("capture_method") not in (None, "unknown", "os_window", "os_display"):
        raise ValueError("Capture method must be unknown, os_window or os_display")
    for key in ("both_input_histories", "damage_display"):
        if key in session and session[key] is not None and type(session[key]) is not bool:
            raise ValueError(f"{key} must be boolean or null")
    for key in allowed - {"both_input_histories", "damage_display"}:
        if key in session and session[key] is not None and not isinstance(session[key], str):
            raise ValueError(f"{key} must be text or null")
    video = video.resolve()
    digest = file_hash(video)
    output.mkdir(parents=True)
    metadata = {"schema_version": "1.0", "status": "running", "video": {"path": str(video), "sha256": digest, "storage": "external_reference"},
                "session": session, "session_information_source": "user_annotation; not_runtime_verified",
                "session_sha256": file_hash(session_path) if session_path else None,
                "obs_statistics": None, "files": {}, "error": None}
    write_json_atomic(output / "capture_metadata.json", metadata)
    interrupted = False
    try:
        report = inspect_video(video, output / "capture_quality.json", profile, stream_index=stream_index)
        interrupted = report["interrupted"]
        metadata.update(status="complete" if report["complete"] and report["quality_status"] != "fail" else "partial",
                        quality_status=report["quality_status"], error=report["error"], input_stream=report["input"])
        if not interrupted and report["counts"].get("images"):
            with VideoSource(video, stream_index) as source:
                frame = next(source.frames())
                save_png(output / "preview.png", frame.frame_bgr)
                metadata["preview"] = {"video_frame_index": frame.video_frame_index, "pts": frame.pts,
                                       "time_base": str(frame.time_base) if frame.time_base else None}
        if report["input"]["sha256"] != digest or file_hash(video) != digest:
            raise ValueError("Recording changed during registration")
    except KeyboardInterrupt:
        interrupted = True
        metadata.update(status="partial", error={"type": "KeyboardInterrupt", "message": "Registration interrupted"})
    except Exception as exc:
        metadata.update(status="failed", error={"type": type(exc).__name__, "message": str(exc)})
    metadata["interrupted"] = interrupted
    metadata["files"] = {p.name: file_hash(p) for p in (output / "capture_quality.json", output / "preview.png") if p.is_file()}
    write_json_atomic(output / "capture_metadata.json", metadata)
    return metadata
