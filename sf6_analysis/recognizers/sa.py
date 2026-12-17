"""Independent SA digit and bar observations; no rounding near rollover."""
from __future__ import annotations

from dataclasses import dataclass, replace
from hashlib import sha256

import cv2
import numpy as np

from ..profiles import rectangle
from .hp import HpRecognizer, color_mask


def digit_mask(hsv, ranges):
    mask = color_mask(hsv, ranges).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    # Remove only tiny, disconnected bright speckles; never join broken strokes.
    largest = int(stats[1:, cv2.CC_STAT_AREA].max()) if count > 1 else 0
    limit = min(20, largest * .025)
    for component in range(1, count):
        if stats[component, cv2.CC_STAT_AREA] <= limit:
            mask[labels == component] = 0
    return mask.astype(bool)


@dataclass(frozen=True)
class SaMeasurement:
    level: int | None
    partial: float | None
    level_score: float
    partial_score: float
    level_reason: str | None
    partial_reason: str | None
    total_reason: str | None
    evidence: dict


class SaRecognizer:
    def __init__(self, profile):
        self.profile = profile
        self.models = {}
        self.assets = {}
        fields, rects = {}, {}
        for player in ("p1", "p2"):
            field = profile.data["fields"].get(player + "_sa", {})
            model = field.get("sa_model")
            if not isinstance(model, dict) or model.get("version") != "digit_bar_v1":
                raise ValueError("SA requires sa_model version=digit_bar_v1")
            digit = rectangle(model.get("level_rect"), profile.width, profile.height, (8, 8))
            roi = profile.fields[player + "_sa"]
            if not (roi.left <= digit.left < digit.right <= roi.right and roi.top <= digit.top < digit.bottom <= roi.bottom):
                raise ValueError("SA digit must be inside its player ROI")
            for key, low, high in (("min_level_score", .8, 1), ("min_level_margin", .03, 1)):
                if type(model.get(key)) not in (int, float) or not low <= model[key] <= high:
                    raise ValueError("Invalid SA level threshold: " + key)
            ranges = model.get("digit_hsv")
            if not isinstance(ranges, list) or not ranges:
                raise ValueError("SA requires digit HSV ranges")
            for bounds in ranges:
                if not isinstance(bounds, list) or len(bounds) != 6 or any(type(v) is not int for v in bounds) or any(
                        not 0 <= bounds[i] <= bounds[i+3] <= limit for i, limit in enumerate((179,255,255))):
                    raise ValueError("Invalid SA digit HSV bounds")
            templates = model.get("level_templates")
            if not isinstance(templates, dict) or set(templates) != {"0", "1", "2", "3"}:
                raise ValueError("SA needs explicit templates for all four levels")
            images = {}
            for label, paths in templates.items():
                if not isinstance(paths, list) or not paths:
                    raise ValueError("SA templates must be nonempty lists")
                images[int(label)] = []
                for name in paths:
                    if not isinstance(name, str) or not name.strip():
                        raise ValueError("Invalid SA template path")
                    path = (profile.path.parent / name).resolve()
                    data = path.read_bytes()
                    mask = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
                    if mask is None or mask.shape != (digit.height, digit.width) or not np.isin(mask, [0,255]).all() or not .03 < (mask>0).mean() < .85:
                        raise ValueError("SA template must be a binary digit mask of the calibrated size")
                    if np.any(mask[[0,-1]]) or np.any(mask[:,[0,-1]]):
                        raise ValueError("SA template digit cannot touch the crop boundary")
                    images[int(label)].append(mask>0)
                    self.assets[str(path)] = {"path": str(path), "sha256": sha256(data).hexdigest()}
            self.models[player] = (model, digit, images)
            fields[player+"_hp"] = {"direction": field.get("direction"), "hp_model": model.get("bar_model")}
            rects[player+"_hp"] = roi
        # Reuse the validated multi-scanline engine; keep the actual HUD profile immutable.
        bar_profile = replace(profile, data={**profile.data, "fields": fields}, fields=rects)
        self.bars = HpRecognizer(bar_profile)

    def provenance(self):
        return {"method_version": "sa_digit_bar_v1", "templates": list(self.assets.values())}

    def recognize(self, image, player, *, corrupt=False, phase="unknown"):
        evidence = {"method_version": "sa_digit_bar_v1", "player_id": player}
        unavailable = "decode_error" if corrupt else "phase_excluded" if phase in ("menu", "intro") else (
            "profile_mismatch" if image is None or image.shape[:2] != (self.profile.height, self.profile.width) else None)
        if unavailable:
            return SaMeasurement(None,None,0,0,unavailable,unavailable,unavailable,evidence)
        model, rect, templates = self.models[player]
        hsv = cv2.cvtColor(rect.slice_from(image), cv2.COLOR_BGR2HSV)
        mask = digit_mask(hsv, model["digit_hsv"])
        level, level_score, reason = None, 0.0, "sa_digit_unconfirmed"
        evidence["digit_foreground_fraction"] = float(mask.mean())
        clipped = bool(np.any(mask[[0,-1]]) or np.any(mask[:,[0,-1]]))
        evidence["digit_touches_crop"] = clipped
        scores = {}
        for label, variants in templates.items():
            # Same-size masks: no crop/rescale that could turn a cut-off 3 into 1.
            scores[label] = max(float(2*np.count_nonzero(mask & t)/(np.count_nonzero(mask)+np.count_nonzero(t))) for t in variants)
        ranked = sorted(scores, key=scores.get, reverse=True)
        best = ranked[0]; level_score = scores[best]
        margin = level_score-scores[ranked[1]]
        evidence.update(level_scores=scores, level_best_candidate=best, level_margin=margin)
        if not clipped and level_score >= model["min_level_score"] and margin >= model["min_level_margin"]:
            level, reason = best, None
        bar = self.bars.recognize(image, player, corrupt=corrupt, phase=phase)
        evidence["bar"] = bar.evidence
        evidence["bar_raw_ratio"] = bar.ratio
        partial, partial_reason, total_reason = bar.ratio, bar.reason, None
        if level == 3:
            # A full SA display is not a fourth stock. Preserve contradictory raw bar evidence.
            partial, partial_reason = 0.0, None
            if bar.ratio is not None and bar.ratio < .98:
                total_reason = "sa_components_conflict"
        elif partial == 1:
            partial, partial_reason = None, "sa_rollover_unresolved"
            total_reason = "sa_rollover_unresolved"
        return SaMeasurement(level,partial,level_score,bar.score,reason,partial_reason,total_reason,evidence)


class SaContinuity:
    """Retain components, but require two consistent level images for an arithmetic total."""
    def __init__(self):
        self.previous = {}

    def update(self, frame, player, measurement):
        old = self.previous.get(player)
        continuous = (old is not None and old == (frame.video_frame_index-1,frame.segment_id,frame.round_id,measurement.level) and
                      not frame.timing_flags and not frame.scene_flags and not frame.is_corrupt and
                      frame.phase not in ("intro","menu","round_end") and frame.delta_pts_s is not None and
                      0 < frame.delta_pts_s <= .1 and measurement.level is not None)
        if frame.is_corrupt or frame.timing_flags or frame.phase in ("intro","menu","round_end") or measurement.level is None:
            self.previous.pop(player, None)
        else:
            self.previous[player] = (frame.video_frame_index,frame.segment_id,frame.round_id,measurement.level)
        evidence = {**measurement.evidence, "level_continuity_confirmed": bool(continuous)}
        return replace(measurement, total_reason=measurement.total_reason or (None if continuous else "sa_level_continuity_pending"), evidence=evidence)
