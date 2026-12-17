"""Calibrated six-cell drive and continuous burnout bar, without temporal filling."""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from ..profiles import integer
from .hp import color_mask


@dataclass(frozen=True)
class DriveMeasurement:
    stocks: float | None
    state: str | None
    recovery: float | None
    score: float
    visible: bool | None
    reason: str | None
    evidence: dict


def _fit(active, empty):
    """Find a filled prefix, preserving uncertain and contradictory pixels."""
    width = len(active)
    costs = active.sum() - np.r_[0, np.cumsum(active)] + np.r_[0, np.cumsum(empty)]
    choices = np.flatnonzero(costs == costs.min())
    return {"ratio": float((choices[0] + choices[-1]) / 2 / width),
            "boundary_low_px": int(choices[0]), "boundary_high_px": int(choices[-1]),
            "unknown": float((~(active | empty)).mean()),
            "misfit": float(costs.min() / width),
            "uncertainty": float((choices[-1] - choices[0]) / width),
            "overlap": bool(np.any(active & empty))}


class DriveRecognizer:
    def __init__(self, profile):
        self.profile = profile
        self.models = {}
        if profile.data.get("allow_uniform_scaling", False):
            raise ValueError("Drive requires an unscaled calibrated profile")
        for player in ("p1", "p2"):
            field = profile.data["fields"].get(player + "_drive", {})
            m = field.get("drive_model")
            if not isinstance(m, dict) or m.get("version") not in ("cells_v1", "cells_v2"):
                raise ValueError("Drive needs drive_model version=cells_v1 or cells_v2")
            if m["version"] == "cells_v2":
                if type(m.get("boundary_noise_px")) is not int or not 0 <= m["boundary_noise_px"] <= 3:
                    raise ValueError("Drive boundary noise must be 0..3 pixels")
                if type(m.get("max_stock_uncertainty")) not in (int, float) or not 0 < m["max_stock_uncertainty"] <= .2:
                    raise ValueError("Drive total stock interval must be <= .2 stocks")
            if field.get("direction") not in ("left_to_right", "right_to_left"):
                raise ValueError("Drive requires an explicit filling direction")
            roi = profile.fields[player + "_drive"]
            for key in ("filled_hsv", "empty_hsv", "recovery_hsv", "burnout_empty_hsv", "silver_border_hsv"):
                ranges = m.get(key)
                if not isinstance(ranges, list) or not ranges:
                    raise ValueError("Missing drive color range: " + key)
                for bounds in ranges:
                    if not isinstance(bounds, list) or len(bounds) != 6 or any(type(v) is not int for v in bounds):
                        raise ValueError("HSV range needs six integers")
                    if any(not 0 <= bounds[i] <= bounds[i+3] <= limit for i, limit in enumerate((179, 255, 255))):
                        raise ValueError("Invalid drive HSV range")
            for key in ("max_unknown", "max_misfit", "max_uncertainty", "max_row_spread"):
                if type(m.get(key)) not in (int, float) or not 0 <= m[key] <= .1:
                    raise ValueError("Drive thresholds must be conservative fractions <= .1")
            if type(m.get("min_recovery")) not in (int, float) or not .03 <= m["min_recovery"] <= .2:
                raise ValueError("Drive requires positive recovery evidence")
            if type(m.get("min_border")) not in (int, float) or not .8 <= m["min_border"] <= 1:
                raise ValueError("Drive requires silver border agreement >= .8")
            if type(m.get("max_gap_active")) not in (int, float) or not 0 <= m["max_gap_active"] <= .8:
                raise ValueError("Drive requires a non-colored separator in each cell gap")
            if type(m.get("max_gap_brightness_ratio")) not in (int, float) or not 0 < m["max_gap_brightness_ratio"] <= .9:
                raise ValueError("Drive separator brightness contrast must be at least ten percent")
            for key in ("normal_rows", "burnout_rows"):
                rows = m.get(key)
                if not isinstance(rows, list) or len(rows) < 3:
                    raise ValueError("Drive requires at least three independent scanlines")
                seen = set()
                for row in rows:
                    if not isinstance(row, list) or len(row) != 2:
                        raise ValueError("Drive row must be [y, intervals]")
                    y = integer(row[0], "drive row")
                    cells = row[1]
                    if y in seen or not roi.top <= y < roi.bottom or not isinstance(cells, list) or len(cells) != (6 if key == "normal_rows" else 1):
                        raise ValueError("Invalid/duplicate drive row or cell count")
                    seen.add(y)
                    end = roi.left - 1
                    for cell in cells:
                        if not isinstance(cell, list) or len(cell) != 2:
                            raise ValueError("Drive interval must be [left,right_exclusive]")
                        left, right = [integer(v, "drive x") for v in cell]
                        if not (end < left < right <= roi.right and left >= roi.left) or right-left < 8:
                            raise ValueError("Drive cells must be separated and within their ROI")
                        end = right
            borders = m.get("burnout_border_rows")
            if not isinstance(borders, list) or len(borders) != 2 or len(set(borders)) != 2:
                raise ValueError("Drive needs two independent burnout borders")
            if any(type(y) is not int or not roi.top <= y < roi.bottom for y in borders):
                raise ValueError("Burnout border outside drive ROI")
            body_ys = [r[0] for r in m["burnout_rows"]]
            if not min(borders) < min(body_ys) <= max(body_ys) < max(borders):
                raise ValueError("Burnout borders must surround the scanlines")
            self.models[player] = (m, field["direction"])

    def recognize(self, image, player, *, corrupt=False, phase="unknown"):
        m, direction = self.models[player]
        robust = m["version"] == "cells_v2"
        evidence = {"method_version": "drive_" + m["version"], "player_id": player}
        def missing(reason):
            return DriveMeasurement(None, None, None, 0, None, reason, evidence)
        if corrupt:
            return missing("decode_error")
        if phase in ("menu", "intro"):
            return missing("phase_excluded")
        if image is None or image.shape[:2] != (self.profile.height, self.profile.width):
            return missing("profile_mismatch")
        reverse = direction == "right_to_left"
        evidence["direction"] = direction
        def masks(y, left, right, filled_key, empty_key):
            hsv = cv2.cvtColor(image[y:y+1, left:right], cv2.COLOR_BGR2HSV)[0]
            if reverse:
                hsv = hsv[::-1]
            return color_mask(hsv, m[filled_key]), color_mask(hsv, m[empty_key])
        def valid(fit):
            return not fit["overlap"] and all(fit[k] <= m["max_"+k] for k in ("unknown", "misfit", "uncertainty"))
        normal = []
        for y, intervals in m["normal_rows"]:
            cells, actives, empties = [], [], []
            gaps, gap_contrasts = [], []
            for previous, following in zip(intervals, intervals[1:]):
                gap_active, _ = masks(y, previous[1], following[0], "filled_hsv", "empty_hsv")
                gaps.append(float(gap_active.mean()))
                # Bloom can color the gap green while the separator remains darker.
                # A uniformly green rectangle has neither a color nor a brightness gap.
                gap_v = image[y, previous[1]:following[0]].max(axis=-1)
                neighbor_v = max(float(np.median(image[y, previous[0]:previous[1]].max(axis=-1))),
                                 float(np.median(image[y, following[0]:following[1]].max(axis=-1))))
                gap_contrasts.append(float(gap_v.min()) / neighbor_v if neighbor_v else 1.0)
            for left, right in (intervals[::-1] if reverse else intervals):
                active, empty = masks(y, left, right, "filled_hsv", "empty_hsv")
                fit = _fit(active, empty)
                if robust:
                    # Permit a small ambiguous boundary, never an unknown patch in
                    # the body of a cell. The summed stock interval below bounds
                    # uncertainty in units of stocks, not percent of each short cell.
                    x = np.arange(len(active)); pad = m["boundary_noise_px"]
                    near_boundary = ((x >= fit["boundary_low_px"]-pad) &
                                     (x < fit["boundary_high_px"]+pad))
                    near_edge = (x < pad) | (x >= len(active)-pad)
                    unknown = ~(active | empty)
                    fit["unlocalized_unknown_pixels"] = int(np.count_nonzero(unknown & ~(near_boundary | near_edge)))
                cells.append(fit); actives.append(active); empties.append(empty)
            global_fit = _fit(np.concatenate(actives), np.concatenate(empties))
            normal.append({"y": y, "cells_from_filled_edge": cells, "whole_bar": global_fit,
                           "gap_active_fractions": gaps, "gap_brightness_ratios": gap_contrasts,
                           "stocks": sum(c["ratio"] for c in cells)})
        evidence["normal_rows"] = normal
        amounts = [r["stocks"] for r in normal]
        if robust:
            # Each separator needs support in a majority of the scanlines. One
            # bloomed separator may be unresolved when the other four are clear;
            # a uniformly colored rectangle still has no supporting separators.
            separator_support = [sum(r["gap_active_fractions"][i] <= m["max_gap_active"] or
                                     r["gap_brightness_ratios"][i] <= m["max_gap_brightness_ratio"]
                                     for r in normal) for i in range(5)]
            separators_ok = sum(n > len(normal)/2 for n in separator_support) >= 4
            row_intervals = [sum(c["uncertainty"] for c in r["cells_from_filled_edge"]) for r in normal]
            cell_rows_ok = all(all(not c["overlap"] and c["misfit"] <= m["max_misfit"] and
                                  (valid(c) or c["unlocalized_unknown_pixels"] == 0)
                                  for c in r["cells_from_filled_edge"]) for r in normal)
            layout_ok = (separators_ok and cell_rows_ok and
                         max(row_intervals) <= m["max_stock_uncertainty"] and
                         all(not r["whole_bar"]["overlap"] and
                             all(r["whole_bar"][k] <= m["max_"+k] for k in ("unknown", "misfit"))
                             for r in normal))
            evidence["normal_validation"] = {"separator_support": separator_support,
                "separators_ok": separators_ok, "cell_rows_ok": cell_rows_ok,
                "stock_interval_widths": row_intervals,
                "max_stock_uncertainty": m["max_stock_uncertainty"]}
        else:
            layout_ok = all(all(color <= m["max_gap_active"] or brightness <= m["max_gap_brightness_ratio"]
                                for color, brightness in zip(r["gap_active_fractions"], r["gap_brightness_ratios"])) and
                            valid(r["whole_bar"]) and all(valid(c) for c in r["cells_from_filled_edge"]) for r in normal)
        # Positive colored area is required: a dark image cannot establish normal zero.
        normal_ok = (min(amounts) >= .2 and max(amounts)-min(amounts) <= m["max_row_spread"]*6 and
                     layout_ok)
        recovery = []
        for y, ((left, right),) in m["burnout_rows"]:
            active, empty = masks(y, left, right, "recovery_hsv", "burnout_empty_hsv")
            recovery.append({"y": y, **_fit(active, empty)})
        evidence["burnout_rows"] = recovery
        ratios = [r["ratio"] for r in recovery]
        fraction = float(np.median(ratios))
        # Validate bright top AND bottom edges only over the proposed recovered extent.
        # Trim the moving bevel by 5 pixels on each side; never use dark area as evidence.
        _, ((left, right),) = m["burnout_rows"][len(recovery)//2]
        extent = int((right-left)*fraction)
        start, end = (right-extent+5, right-5) if reverse else (left+5, left+extent-5)
        border_scores = []
        for y in m["burnout_border_rows"]:
            score = 0.0
            if end-start >= 6:
                hsv = cv2.cvtColor(image[y:y+1, start:end], cv2.COLOR_BGR2HSV)
                score = float(color_mask(hsv, m["silver_border_hsv"]).mean())
            border_scores.append(score)
        evidence["burnout_border_scores"] = border_scores
        burnout_ok = (min(ratios) >= m["min_recovery"] and max(ratios)-min(ratios) <= m["max_row_spread"] and
                      all(valid(r) for r in recovery) and min(border_scores) >= m["min_border"])
        if normal_ok and burnout_ok:
            return missing("conflicting_drive_layouts")
        if normal_ok:
            score = 1-max(max(c[k] for k in ("unknown", "misfit", "uncertainty")) for r in normal for c in r["cells_from_filled_edge"])
            return DriveMeasurement(float(np.median(amounts)), "normal", None, score, True, None, evidence)
        if burnout_ok:
            score = min(*border_scores, 1-max(max(r[k] for k in ("unknown", "misfit", "uncertainty")) for r in recovery))
            return DriveMeasurement(0.0, "burnout", fraction, score, True, None, evidence)
        return missing("drive_layout_or_amount_unconfirmed")
