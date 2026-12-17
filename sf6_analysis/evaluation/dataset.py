from __future__ import annotations

import csv
import re
from pathlib import Path

from ..calibration import save_png
from ..io.export import write_json_atomic
from ..io.video_source import VideoSource
from ..models import VALUE_FIELDS
from ..profiles import integer, read_json, safe_name
from ..provenance import code_provenance, file_hash

LABEL_COLUMNS = ["sample_id", "video_sha256", "video_frame_index", "pts", "time_base_num", "time_base_den",
                 "player_id", "field", "visible", "readable", "value", "minimum", "maximum", "reviewed", "condition", "note"]


def require_hash(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("SHA-256 must be 64 lowercase hexadecimal characters")
    return value


class Dataset:
    def __init__(self, path: Path):
        self.path = path.resolve()
        self.data = read_json(self.path)
        if self.data.get("schema_version") != "1.0" or not self.data.get("dataset_id"):
            raise ValueError("Dataset needs schema_version=1.0 and dataset_id")
        samples = self.data.get("samples")
        if not isinstance(samples, list) or not samples:
            raise ValueError("Dataset needs a nonempty samples list")
        self.samples = {}
        groups, hashes = {}, {}
        for sample in samples:
            if not isinstance(sample, dict):
                raise ValueError("Sample must be an object")
            name = safe_name(sample.get("sample_id"))
            if name in self.samples:
                raise ValueError("Duplicate sample_id")
            split = sample.get("split")
            if split not in ("development", "evaluation"):
                raise ValueError("split must be development or evaluation")
            group = sample.get("source_group")
            if not isinstance(group, str) or not group.strip():
                raise ValueError("source_group must identify the original match/session")
            if group in groups and groups[group] != split:
                raise ValueError("Source group leaks across dataset splits")
            groups[group] = split
            digest = require_hash(sample.get("sha256"))
            lineage = sample.get("lineage_sha256", [])
            if not isinstance(lineage, list):
                raise ValueError("lineage_sha256 must be a list")
            for value in [digest, *lineage]:
                require_hash(value)
                if value in hashes and hashes[value] != split:
                    raise ValueError("Source hash/lineage leaks across dataset splits")
                hashes[value] = split
            if not isinstance(sample.get("video"), str) or not sample["video"]:
                raise ValueError("Sample needs video path relative to manifest")
            integer(sample.get("video_stream_index", 0), "video_stream_index")
            self.samples[name] = sample

    def select(self, name: str):
        if name not in self.samples:
            raise ValueError(f"Unknown sample: {name}")
        sample = self.samples[name]
        video = (self.path.parent / sample["video"]).resolve()
        if file_hash(video) != sample["sha256"]:
            raise ValueError("Video SHA-256 differs from dataset manifest")
        return sample, video

    def validate(self):
        for name in self.samples:
            self.select(name)
        return {"dataset_id": self.data["dataset_id"], "samples": len(self.samples),
                "split_counts": {s: sum(x["split"] == s for x in self.samples.values()) for s in ("development", "evaluation")},
                "independence": "declared_source_groups_and_lineage_checked; undisclosed_derivatives_not_detectable"}


def extract_labels(dataset: Dataset, name: str, output: Path, indices: list[int],
                   fields: list[str], profile=None) -> dict:
    if not indices or len(set(indices)) != len(indices):
        raise ValueError("Choose unique image indices")
    for i in indices:
        integer(i, "image index")
    if not fields or len(set(fields)) != len(fields) or any(f not in VALUE_FIELDS for f in fields):
        raise ValueError("Choose unique supported observation fields")
    sample, video = dataset.select(name)
    if output.exists():
        raise ValueError("Label package already exists")
    output.mkdir(parents=True)
    manifest_hash = file_hash(dataset.path)
    metadata = {"schema_version": "1.0", "status": "running", "dataset_id": dataset.data["dataset_id"],
                "sample": sample, "manifest_sha256": manifest_hash, "requested_indices": sorted(indices),
                "fields": fields, "profile": profile.provenance() if profile else None, "frames": [],
                "provenance": code_provenance(), "labels_are_ground_truth": False}
    write_json_atomic(output / "package.json", metadata)
    error, interrupted = None, False
    wanted = set(indices)
    try:
        with (output / "labels.csv").open("x", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=LABEL_COLUMNS)
            writer.writeheader()
            with VideoSource(video, sample.get("video_stream_index", 0)) as source:
                for frame in source.frames(end=max(indices)):
                    if frame.video_frame_index not in wanted:
                        continue
                    if frame.is_corrupt:
                        raise ValueError("Cannot prepare reference labels from a corrupt image")
                    folder = output / f"frame_{frame.video_frame_index:08d}"
                    folder.mkdir()
                    save_png(folder / "original.png", frame.frame_bgr)
                    crops = {}
                    if profile:
                        for field, rect in profile.locate(frame.frame_bgr.shape[1], frame.frame_bgr.shape[0]).items():
                            save_png(folder / f"{field}.png", rect.slice_from(frame.frame_bgr))
                            crops[field] = f"{folder.name}/{field}.png"
                    timing = {"pts": frame.pts, "time_base_num": frame.time_base.numerator if frame.time_base else None,
                              "time_base_den": frame.time_base.denominator if frame.time_base else None}
                    for player in ("p1", "p2"):
                        for field in fields:
                            writer.writerow({"sample_id": name, "video_sha256": sample["sha256"],
                                             "video_frame_index": frame.video_frame_index, **timing,
                                             "player_id": player, "field": field, "reviewed": "false"})
                    handle.flush()
                    metadata["frames"].append({"video_frame_index": frame.video_frame_index, **timing,
                                               "image": f"{folder.name}/original.png", "crops": crops})
        if file_hash(video) != sample["sha256"] or file_hash(dataset.path) != manifest_hash:
            raise ValueError("Source or manifest changed during extraction")
    except KeyboardInterrupt:
        interrupted, error = True, "Interrupted"
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
    metadata.update(status="complete" if error is None else "partial" if metadata["frames"] else "failed",
                    error=error, interrupted=interrupted)
    metadata["files"] = {p.relative_to(output).as_posix(): file_hash(p) for p in output.rglob("*.png")}
    # The labels file is deliberately editable; its final hash is recorded by evaluate.
    from .review import write_review
    write_review(output, metadata)
    write_json_atomic(output / "package.json", metadata)
    return {"status": metadata["status"], "frames": len(metadata["frames"]), "output": str(output.resolve()),
            "error": error, "interrupted": interrupted}
