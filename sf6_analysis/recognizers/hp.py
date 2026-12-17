from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from ..profiles import HudProfile, integer, rectangle


@dataclass(frozen=True)
class HpMeasurement:
    ratio: float | None
    score: float
    visible: bool | None
    reason: str | None
    evidence: dict


def color_mask(hsv, ranges):
    result = np.zeros(hsv.shape[:-1], dtype=bool)
    for low_h, low_s, low_v, high_h, high_s, high_v in ranges:
        result |= np.all(hsv >= (low_h, low_s, low_v), axis=-1) & np.all(hsv <= (high_h, high_s, high_v), axis=-1)
    return result


class HpRecognizer:
    """Fit a single filled prefix on several calibrated scanlines; no temporal imputation."""
    def __init__(self, profile: HudProfile):
        self.profile = profile
        self.models = {}
        if profile.data.get("allow_uniform_scaling", False):
            raise ValueError("HP requires an unscaled, calibrated profile")
        for player in ("p1", "p2"):
            field = profile.data["fields"].get(f"{player}_hp", {})
            model = field.get("hp_model")
            if not isinstance(model, dict) or model.get("version") != "scanline_v1":
                raise ValueError(f"{player}_hp needs hp_model version=scanline_v1")
            if model.get("border_mode", "full") not in ("full", "displayed_extent"):
                raise ValueError("Unsupported HP border mode")
            if field.get("direction") not in ("left_to_right", "right_to_left"):
                raise ValueError("HP requires an explicit filling direction")
            rows = model.get("scanlines")
            if not isinstance(rows, list) or len(rows) < 3:
                raise ValueError("HP requires at least three scanlines")
            roi = profile.fields[f"{player}_hp"]
            seen = set()
            for row in rows:
                if not isinstance(row, list) or len(row) != 3:
                    raise ValueError("Scanline must be [y, left, right_exclusive]")
                y, left, right = [integer(v, "scanline coordinate") for v in row]
                if y in seen or not (roi.top <= y < roi.bottom and roi.left <= left < right <= roi.right) or right - left < 8:
                    raise ValueError("Duplicate/out-of-ROI/short HP scanline")
                seen.add(y)
            borders = model.get("border_rects")
            if not isinstance(borders, list) or len(borders) < 2:
                raise ValueError("HP requires at least two independent border strips")
            rects = [rectangle(r, profile.width, profile.height, (2, 2)) for r in borders]
            for i, rect in enumerate(rects):
                if not (roi.left <= rect.left < rect.right <= roi.right and roi.top <= rect.top < rect.bottom <= roi.bottom):
                    raise ValueError("HP border strip must be within its player ROI")
                if any(max(rect.left, other.left) < min(rect.right, other.right) and
                       max(rect.top, other.top) < min(rect.bottom, other.bottom) for other in rects[:i]):
                    raise ValueError("HP border strips must not overlap")
            color_keys = ["current_hsv", "depleted_hsv", "border_hsv"]
            if model.get("border_mode") == "displayed_extent":
                color_keys.append("displayed_hsv")
            for key in color_keys:
                ranges = model.get(key)
                if not isinstance(ranges, list) or not ranges:
                    raise ValueError(f"HP requires {key} color ranges")
                for bounds in ranges:
                    if not isinstance(bounds, list) or len(bounds) != 6 or any(type(v) is not int for v in bounds):
                        raise ValueError("HSV range needs six integers")
                    if any(not 0 <= bounds[i] <= bounds[i+3] <= limit for i, limit in enumerate((179, 255, 255))):
                        raise ValueError("Invalid HSV range")
            for key in ("min_border_fraction", "max_unknown_fraction", "max_misfit_fraction", "max_boundary_uncertainty", "max_row_spread"):
                value = model.get(key)
                if type(value) not in (int, float) or not 0 <= value <= 1:
                    raise ValueError(f"Invalid HP threshold {key}")
            if model["min_border_fraction"] < .5 or any(model[k] > .1 for k in ("max_unknown_fraction", "max_misfit_fraction", "max_boundary_uncertainty", "max_row_spread")):
                raise ValueError("HP thresholds are outside supported conservative limits")
            self.models[player] = (model, rects, field["direction"])

    def recognize(self, image, player, *, corrupt=False, phase="unknown") -> HpMeasurement:
        evidence = {"method_version": "hp_scanline_v1", "player_id": player}
        def missing(reason, visible=None, score=0.0):
            return HpMeasurement(None, score, visible, reason, evidence)
        if corrupt:
            return missing("decode_error")
        if phase in ("menu", "intro"):
            return missing("phase_excluded")
        if image is None or image.shape[:2] != (self.profile.height, self.profile.width):
            return missing("profile_mismatch")
        model, rects, direction = self.models[player]
        dynamic_border = model.get("border_mode") == "displayed_extent"
        def border_agreement(extent=1.0):
            scores = []
            for rect in rects:
                hsv = cv2.cvtColor(rect.slice_from(image), cv2.COLOR_BGR2HSV)
                mask = color_mask(hsv, model["border_hsv"]).any(axis=0)
                if direction == "right_to_left":
                    mask = mask[::-1]
                # Exclude the moving bevel, whose horizontal position varies with y.
                end = max(0, int(len(mask) * extent) - (4 if dynamic_border else 0))
                scores.append(float(mask[:end].mean()) if end >= 8 else 0.0)
            return scores
        border_scores = border_agreement()
        evidence["border_scores"] = border_scores
        evidence["direction"] = direction
        evidence["border_mode"] = model.get("border_mode", "full")
        if not dynamic_border and min(border_scores) < model["min_border_fraction"]:
            # No border is not proof that HP is zero, nor proof the HUD is hidden.
            return missing("border_unconfirmed")
        ratios, row_scores, displayed_extents = [], [], []
        evidence["rows"] = []
        for y, left, right in model["scanlines"]:
            hsv = cv2.cvtColor(image[y:y+1, left:right], cv2.COLOR_BGR2HSV)[0]
            if direction == "right_to_left":
                hsv = hsv[::-1]
            active = color_mask(hsv, model["current_hsv"])
            depleted = color_mask(hsv, model["depleted_hsv"])
            unknown = ~(active | depleted)
            if np.any(active & depleted):
                return missing("ambiguous_color", True)
            width = len(active)
            if dynamic_border:
                displayed = color_mask(hsv, model["displayed_hsv"])
                prefix = np.r_[0, np.cumsum(displayed)]
                display_cost = displayed.sum() - prefix + np.arange(width+1) - prefix
                display_choices = np.flatnonzero(display_cost == display_cost.min())
                extent = float((display_choices[0] + display_choices[-1]) / 2 / width)
                if display_cost.min() / width > model["max_unknown_fraction"] or extent < .05:
                    return missing("displayed_extent_unconfirmed")
                displayed_extents.append(extent)
            active_prefix = np.r_[0, np.cumsum(active)]
            depleted_prefix = np.r_[0, np.cumsum(depleted)]
            costs = active.sum() - active_prefix + depleted_prefix
            choices = np.flatnonzero(costs == costs.min())
            boundary = (int(choices[0]) + int(choices[-1])) / 2
            ratio = boundary / width
            misfit = float(costs.min() / width)
            unknown_fraction = float(unknown.mean())
            uncertainty = float((choices[-1] - choices[0]) / width)
            evidence["rows"].append({"y": y, "left": left, "right_exclusive": right,
                                     "ratio": ratio, "boundary_from_filled_edge_px": boundary,
                                     "unknown_fraction": unknown_fraction, "misfit_fraction": misfit,
                                     "boundary_uncertainty": uncertainty, "depleted_fraction": float(depleted.mean())})
            if unknown_fraction > model["max_unknown_fraction"] or misfit > model["max_misfit_fraction"] or uncertainty > model["max_boundary_uncertainty"]:
                return missing("ambiguous_bar", True)
            ratios.append(ratio)
            row_scores.append(1 - max(misfit, unknown_fraction, uncertainty))
        spread = max(ratios) - min(ratios)
        evidence["row_spread"] = spread
        if spread > model["max_row_spread"]:
            return missing("inconsistent_rows", True)
        if dynamic_border:
            evidence["displayed_extents"] = displayed_extents
            if max(displayed_extents) - min(displayed_extents) > model["max_row_spread"]:
                return missing("displayed_extent_unconfirmed")
            border_scores = border_agreement(float(np.median(displayed_extents)))
            evidence["border_scores"] = border_scores
            if min(border_scores) < model["min_border_fraction"]:
                return missing("border_unconfirmed")
        value = float(np.median(ratios))
        score = min(*border_scores, *row_scores, 1 - spread)
        evidence["ratio"] = value
        return HpMeasurement(value, score, True, None, evidence)
