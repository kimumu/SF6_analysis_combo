from __future__ import annotations

import copy
from pathlib import Path

import cv2

from .io.export import write_json_atomic
from .io.video_source import VideoSource
from .profiles import HudProfile
from .provenance import file_hash


def save_png(path: Path, image) -> None:
    ok, data = cv2.imencode(".png", image)
    if not ok:
        raise ValueError("PNG encoding failed")
    path.write_bytes(data.tobytes())


def calibrate(video: Path, profile: HudProfile, output: Path, indices: list[int], stream_index=0) -> dict:
    if not indices or any(type(i) is not int or i < 0 for i in indices) or len(set(indices)) != len(indices):
        raise ValueError("Calibration requires unique nonnegative image indices")
    indices = sorted(indices)
    if output.exists():
        raise ValueError("Calibration output already exists")
    records, error, interrupted = [], None, False
    original = video.stat()
    digest = file_hash(video)
    output.mkdir(parents=True, exist_ok=False)
    profile_copy = copy.deepcopy(profile.data)
    for entry, anchor in zip(profile_copy.get("anchors", []), profile.anchors):
        asset = f"anchor_{anchor['id']}.png"
        save_png(output / asset, anchor["image"])
        entry["template"] = asset
    write_json_atomic(output / "profile.json", profile_copy)
    write_json_atomic(output / "calibration.json", {"status": "running", "source_sha256": digest})
    try:
        with VideoSource(video, stream_index) as source:
            for frame in source.frames(end=indices[-1]):
                if frame.video_frame_index not in indices:
                    continue
                image = frame.frame_bgr
                rects = profile.locate(image.shape[1], image.shape[0])
                overlay = image.copy()
                folder = output / f"frame_{frame.video_frame_index:08d}"
                folder.mkdir()
                for name, rect in rects.items():
                    color = (0, 220, 255) if name in profile.fields else (0, 255, 100)
                    cv2.rectangle(overlay, (rect.left, rect.top), (rect.right - 1, rect.bottom - 1), color, 2)
                    cv2.putText(overlay, name, (rect.left, max(14, rect.top - 5)), cv2.FONT_HERSHEY_SIMPLEX, .45, color, 1)
                    save_png(folder / f"{name}.png", rect.slice_from(image))
                save_png(folder / "overlay.png", overlay)
                save_png(folder / "original.png", image)
                records.append({"video_frame_index": frame.video_frame_index, "pts_s": float(frame.pts_s) if frame.pts_s is not None else None,
                                "corrupt": frame.is_corrupt, "preview": f"{folder.name}/overlay.png",
                                "rects": {name: list(rect.to_tuple()) for name, rect in rects.items()},
                                "verification": profile.inspect(image)})
    except KeyboardInterrupt:
        interrupted = True
        error = {"type": "KeyboardInterrupt", "message": "Calibration interrupted"}
    except Exception as exc:
        error = {"type": type(exc).__name__, "message": str(exc)}
    try:
        final = video.stat()
        if (original.st_size, original.st_mtime_ns) != (final.st_size, final.st_mtime_ns):
            error = {"type": "InputChanged", "message": "Source changed during calibration"}
    except OSError as exc:
        error = {"type": type(exc).__name__, "message": str(exc)}
    complete = error is None and len(records) == len(indices) and not any(r["corrupt"] for r in records)
    report = {"schema_version": "1.0", "status": "complete" if complete else "partial" if records else "failed",
              "source": str(video.resolve()), "source_sha256": digest, "profile": profile.provenance(),
              "requested_indices": indices, "frames": records, "error": error, "interrupted": interrupted,
              "human_review_required": True, "note": "Edit profile.json coordinates and rerun in a new directory; geometry alone does not prove HUD alignment."}
    write_json_atomic(output / "calibration.json", report)
    return report
