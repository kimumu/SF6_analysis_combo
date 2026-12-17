"""Manual semantic labels + conservative visual evidence, scoped to one run."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from .models import FrameContext
from .profiles import PHASES, HudProfile, integer, read_json
from .visual import VisualObserver


class ManualSegments:
    def __init__(self, path: Path, expected_video_sha256: str):
        self.path = path.resolve()
        data = read_json(self.path)
        if set(data) - {"schema_version", "video_sha256", "ranges", "boundaries"}:
            raise ValueError("Unknown manual-segment keys")
        if data.get("schema_version") != "1.0" or data.get("video_sha256") != expected_video_sha256:
            raise ValueError("Manual segments require schema_version=1.0 and matching video_sha256")
        self.ranges = data.get("ranges", [])
        boundaries = data.get("boundaries", [])
        if not isinstance(self.ranges, list) or not isinstance(boundaries, list):
            raise ValueError("ranges and boundaries must be lists")
        end = -1
        for item in self.ranges:
            if not isinstance(item, dict):
                raise ValueError("Each range must be an object")
            if set(item) - {"start_video_frame_index", "end_video_frame_index", "round_id", "phase"}:
                raise ValueError("Unknown manual-range keys")
            start = integer(item.get("start_video_frame_index"), "range start")
            current_end = integer(item.get("end_video_frame_index"), "range end")
            if start <= end or current_end < start:
                raise ValueError("Manual ranges must be sorted, disjoint and inclusive")
            if not isinstance(item.get("phase", "unknown"), str) or item.get("phase", "unknown") not in PHASES:
                raise ValueError("Invalid phase")
            if item.get("round_id") is not None:
                integer(item["round_id"], "round_id", 1)
            end = current_end
        self.boundaries = {}
        for item in boundaries:
            if not isinstance(item, dict):
                raise ValueError("Boundary must be an object")
            if set(item) - {"video_frame_index", "reason"}:
                raise ValueError("Unknown boundary keys")
            index = integer(item.get("video_frame_index"), "boundary index")
            if index in self.boundaries or not isinstance(item.get("reason"), str) or not item["reason"].strip():
                raise ValueError("Boundaries need unique indices and nonempty reasons")
            self.boundaries[index] = item["reason"]
        self.cursor = 0

    def validate_extent(self, decoded_images: int) -> None:
        if any(r["end_video_frame_index"] >= decoded_images for r in self.ranges) or any(i >= decoded_images for i in self.boundaries):
            raise ValueError("Manual annotation extends beyond decoded video")

    def at(self, index: int):
        while self.cursor < len(self.ranges) and self.ranges[self.cursor]["end_video_frame_index"] < index:
            self.cursor += 1
        if self.cursor < len(self.ranges):
            item = self.ranges[self.cursor]
            if item["start_video_frame_index"] <= index:
                return self.cursor, item
        return None, None


class SceneManager:
    def __init__(self, manual: ManualSegments | None = None, profile: HudProfile | None = None):
        self.manual, self.profile = manual, profile
        self.visual = VisualObserver()
        self.previous_timing_segment = None
        self.previous_label = None
        self.segment_id = 0
        self.last_index = None

    def apply(self, frame: FrameContext) -> FrameContext:
        if self.last_index is not None and frame.video_frame_index <= self.last_index:
            raise ValueError("SceneManager requires increasing image indices")
        evidence = self.visual.observe(frame.frame_bgr)
        checked = self.profile.inspect(frame.frame_bgr) if self.profile and frame.frame_bgr is not None and not frame.is_corrupt else None
        label, annotation = self.manual.at(frame.video_frame_index) if self.manual else (None, None)
        phase, round_id, method, score = "unknown", None, "unknown", None
        if annotation is not None:
            phase, round_id, method = annotation.get("phase", "unknown"), annotation.get("round_id"), "manual"
        elif checked and checked["phase"] != "unknown" and not evidence["black"]:
            phase, method, score = checked["phase"], "template", checked["phase_score"]
        reasons, sources = [], []
        if self.last_index is None:
            reasons.append("analysis_range_start")
            sources.append("detected")
        elif frame.segment_id != self.previous_timing_segment:
            reasons.append("timing_discontinuity")
            sources.append("detected")
        if label != self.previous_label:
            reasons.append("manual_range_start" if label is not None else "manual_range_end")
            sources.append("manual")
        if self.manual and frame.video_frame_index in self.manual.boundaries:
            reasons.append(self.manual.boundaries[frame.video_frame_index])
            sources.append("manual")
        # Template phase observations are candidates; only manual/time boundaries split.
        if reasons:
            self.segment_id += 1
        flags = []
        if evidence["black"]:
            flags.append("black_frame_candidate")
        if evidence["scene_change_candidate"]:
            flags.append("scene_change_candidate")
        if checked and (not checked["geometry_valid"] or checked["hud_status"] == "mismatch"):
            flags.append("profile_mismatch")
        if checked and checked.get("reason") == "phase_ambiguous":
            flags.append("phase_ambiguous")
        details = {"method": method, "quality_score": score, "visual": evidence, "profile": checked}
        self.previous_timing_segment, self.previous_label, self.last_index = frame.segment_id, label, frame.video_frame_index
        source = "manual" if sources and set(sources) == {"manual"} else ("mixed" if "manual" in sources else "detected")
        return replace(frame, segment_id=self.segment_id, boundary_reason="|".join(reasons),
                       boundary_source=source, round_id=round_id, phase=phase,
                       scene_flags=tuple(flags), scene_details=details)
