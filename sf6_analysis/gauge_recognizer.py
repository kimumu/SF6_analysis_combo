from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional

import cv2
import numpy as np

from .hud_locator import LocatedField


HP_FULL_RATIO_BY_SIDE = {"p1": 0.9772, "p2": 0.9650}


@dataclass(frozen=True)
class GaugeObservation:
    fill_ratio: float | None
    value: float | None
    segments_filled: float | None
    segments_total: int | None
    state: str
    confidence: float
    visible: bool
    level: int | None = None
    next_ratio: float | None = None


@dataclass(frozen=True)
class SaLevelMatch:
    level: int | None
    score: float
    second_level: int | None
    second_score: float
    status: str


class SaLevelTemplateSet:
    def __init__(self, templates: Dict[str, Dict[int, List[np.ndarray]]]) -> None:
        self.templates = templates

    @classmethod
    def load(cls, template_dir: Path) -> "SaLevelTemplateSet":
        root = template_dir / "sa_level" if (template_dir / "sa_level").exists() else template_dir
        templates: Dict[str, Dict[int, List[np.ndarray]]] = {}
        if not root.exists():
            return cls(templates)

        for side in ("p1", "p2"):
            side_templates: Dict[int, List[np.ndarray]] = {}
            side_dir = root / side
            if not side_dir.exists():
                continue
            for level in range(4):
                images = _load_template_images((side_dir / str(level)).glob("*.png"))
                if images:
                    side_templates[level] = images
            if side_templates:
                templates[side] = side_templates
        return cls(templates)

    def recognize(self, level_roi_bgr: np.ndarray, side: str) -> SaLevelMatch:
        side_templates = self.templates.get(side, {})
        if not side_templates:
            return SaLevelMatch(None, 0.0, None, 0.0, "no_templates")

        candidate = normalize_sa_level_image(level_roi_bgr, side)
        scores: List[tuple[int, float]] = []
        for level, templates in side_templates.items():
            best_score = max((_template_score(candidate, template) for template in templates), default=-1.0)
            scores.append((level, best_score))
        if not scores:
            return SaLevelMatch(None, 0.0, None, 0.0, "no_templates")

        scores.sort(key=lambda item: item[1], reverse=True)
        best_level, best_score = scores[0]
        second_level, second_score = scores[1] if len(scores) > 1 else (None, -1.0)
        if best_score < 0.65 or best_score - second_score < 0.015:
            return SaLevelMatch(None, best_score, second_level, second_score, "low_confidence")
        return SaLevelMatch(best_level, best_score, second_level, second_score, "accepted")


class GaugeRecognizer:
    def __init__(self, sa_level_templates: SaLevelTemplateSet | None = None) -> None:
        self.sa_level_templates = sa_level_templates or SaLevelTemplateSet({})

    def recognize(self, roi_bgr: np.ndarray, field: LocatedField) -> GaugeObservation:
        if field.kind == "hp":
            return self._recognize_hp(roi_bgr, field)
        if field.kind == "drive":
            return self._recognize_segmented(roi_bgr, field, total_segments=6, value_scale=6.0)
        if field.kind == "sa":
            return self._recognize_sa(roi_bgr, field)
        return GaugeObservation(None, None, None, field.segments, "unsupported", 0.0, False)

    def _recognize_hp(self, roi_bgr: np.ndarray, field: LocatedField) -> GaugeObservation:
        if roi_bgr.size == 0:
            return GaugeObservation(None, None, None, None, "blank", 0.0, False)
        mask = _hp_color_mask(roi_bgr, field.name)
        ratio, confidence = _horizontal_fill_ratio(mask, min_density=0.12)
        normalized_ratio = min(1.0, ratio / HP_FULL_RATIO_BY_SIDE[_field_side(field.name)])
        hp_value = float(round(normalized_ratio * 10000))
        visible = confidence >= 0.05
        return GaugeObservation(
            normalized_ratio,
            hp_value,
            None,
            None,
            "normal" if visible else "unknown",
            confidence,
            visible,
        )

    def _recognize_sa(self, roi_bgr: np.ndarray, field: LocatedField) -> GaugeObservation:
        if roi_bgr.size == 0:
            return GaugeObservation(None, None, None, 3, "blank", 0.0, False)
        side = _field_side(field.name)
        level_roi, bar_roi = split_sa_roi(roi_bgr, field.name)
        level_match = self.sa_level_templates.recognize(level_roi, side)
        next_ratio, bar_confidence = _sa_next_ratio(bar_roi, side)

        if level_match.level is None:
            return GaugeObservation(
                None,
                None,
                None,
                3,
                level_match.status,
                max(level_match.score, bar_confidence),
                False,
                None,
                next_ratio,
            )

        level = level_match.level
        effective_next_ratio = 0.0 if level >= 3 else next_ratio
        value = min(3.0, level + effective_next_ratio)
        total_ratio = value / 3.0
        return GaugeObservation(
            total_ratio,
            value,
            value,
            3,
            "normal",
            level_match.score,
            True,
            level,
            effective_next_ratio,
        )

    def _recognize_segmented(
        self,
        roi_bgr: np.ndarray,
        field: LocatedField,
        total_segments: int,
        value_scale: float,
    ) -> GaugeObservation:
        if roi_bgr.size == 0:
            return GaugeObservation(None, None, None, total_segments, "blank", 0.0, False)

        burnout_score = _burnout_score(roi_bgr)
        mask = _gauge_color_mask(roi_bgr, field.kind)
        segment_ratios = _segment_fill_ratios(mask, total_segments, field.direction)
        if not segment_ratios:
            return GaugeObservation(None, None, None, total_segments, "unknown", 0.0, False)

        segment_values = [_segment_value(ratio) for ratio in segment_ratios]
        segments_filled = float(sum(segment_values))
        fill_ratio = max(0.0, min(1.0, segments_filled / total_segments))
        value = fill_ratio * value_scale
        confidence = float(np.mean([abs(r - 0.08) / 0.08 if r < 0.16 else min(1.0, r / 0.35) for r in segment_ratios]))
        state = "burnout" if field.kind == "drive" and fill_ratio < 0.25 and burnout_score >= 0.62 else "normal"
        visible = confidence >= 0.03 or fill_ratio > 0.02
        return GaugeObservation(fill_ratio, value, segments_filled, total_segments, state, confidence, visible)


def _hp_color_mask(roi_bgr: np.ndarray, field_name: str) -> np.ndarray:
    hsv = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2HSV)
    h, s, v = cv2.split(hsv)
    if field_name.startswith("p1_"):
        color = (((h <= 15) | (h >= 145)) & (s > 45) & (v > 70))
    else:
        color = ((h >= 82) & (h <= 135) & (s > 40) & (v > 70))
    mask = color.astype(np.uint8) * 255
    kernel = np.ones((3, 3), np.uint8)
    return cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=1)


def _gauge_color_mask(roi_bgr: np.ndarray, kind: str) -> np.ndarray:
    hsv = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2HSV)
    h, s, v = cv2.split(hsv)
    if kind == "drive":
        color = (s > 45) & (v > 70) & (h >= 20) & (h <= 100)
    elif kind == "sa":
        color = (s > 35) & (v > 70)
    else:
        color = (s > 45) & (v > 65)
    mask = color.astype(np.uint8) * 255
    kernel = np.ones((3, 3), np.uint8)
    return cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=1)


def split_sa_roi(roi_bgr: np.ndarray, field_name: str) -> tuple[np.ndarray, np.ndarray]:
    if roi_bgr.size == 0:
        return roi_bgr, roi_bgr
    height, width = roi_bgr.shape[:2]
    side = _field_side(field_name)
    bar_top = int(height * 0.43)
    bar_bottom = int(height * 0.78)
    if side == "p1":
        level_roi = roi_bgr[:, : int(width * 0.16)]
        bar_roi = roi_bgr[bar_top:bar_bottom, int(width * 0.22) : int(width * 0.88)]
    else:
        level_roi = roi_bgr[:, int(width * 0.82) : int(width * 0.98)]
        bar_roi = roi_bgr[bar_top:bar_bottom, int(width * 0.12) : int(width * 0.80)]
    return level_roi, bar_roi


def normalize_sa_level_image(level_roi_bgr: np.ndarray, side: str) -> np.ndarray:
    mask = _clean_sa_level_mask(extract_sa_level_mask(level_roi_bgr, side))
    ys, xs = np.where(mask > 0)
    if len(xs) == 0:
        return np.zeros((64, 48), dtype=np.uint8)

    crop = mask[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
    height, width = crop.shape[:2]
    scale = min(44 / max(width, 1), 60 / max(height, 1))
    new_width = max(1, round(width * scale))
    new_height = max(1, round(height * scale))
    resized = cv2.resize(crop, (new_width, new_height), interpolation=cv2.INTER_AREA)
    canvas = np.zeros((64, 48), dtype=np.uint8)
    top = (canvas.shape[0] - new_height) // 2
    left = (canvas.shape[1] - new_width) // 2
    canvas[top : top + new_height, left : left + new_width] = resized
    return canvas


def extract_sa_level_mask(level_roi_bgr: np.ndarray, side: str) -> np.ndarray:
    if level_roi_bgr.size == 0:
        return np.zeros((0, 0), dtype=np.uint8)
    hsv = cv2.cvtColor(level_roi_bgr, cv2.COLOR_BGR2HSV)
    h, s, v = cv2.split(hsv)
    if side == "p1":
        color = ((v > 120) & (s > 35) & ((h >= 145) | (h <= 8))) | ((v > 190) & (s < 85))
    else:
        color = ((v > 120) & (s > 35) & (h >= 85) & (h <= 130)) | ((v > 190) & (s < 85))
    mask = color.astype(np.uint8) * 255
    kernel = np.ones((3, 3), np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel, iterations=1)
    return cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=1)


def _clean_sa_level_mask(mask: np.ndarray) -> np.ndarray:
    if mask.size == 0:
        return mask
    component_count, labels, stats, _centroids = cv2.connectedComponentsWithStats((mask > 0).astype(np.uint8), 8)
    if component_count <= 1:
        return mask

    components = [
        (
            idx,
            int(stats[idx, cv2.CC_STAT_AREA]),
            int(stats[idx, cv2.CC_STAT_HEIGHT]),
        )
        for idx in range(1, component_count)
    ]
    max_area = max(area for _idx, area, _height in components)
    max_height = max(height for _idx, _area, height in components)
    cleaned = np.zeros_like(mask)
    for idx, area, height in components:
        if area >= max_area * 0.65 or height >= max_height * 0.55:
            cleaned[labels == idx] = 255
    return cleaned


def _sa_next_ratio(bar_roi_bgr: np.ndarray, side: str) -> tuple[float, float]:
    if bar_roi_bgr.size == 0:
        return 0.0, 0.0
    mask = _sa_fill_mask(bar_roi_bgr, side)
    col_density = (mask > 0).mean(axis=0)
    active = col_density >= 0.30
    ratio = float(active.mean()) if active.size else 0.0
    if ratio < 0.08:
        ratio = 0.0
    elif ratio > 0.86:
        ratio = 1.0
    confidence = float(np.clip(col_density.mean(), 0.0, 1.0))
    return ratio, confidence


def _sa_fill_mask(bar_roi_bgr: np.ndarray, side: str) -> np.ndarray:
    hsv = cv2.cvtColor(bar_roi_bgr, cv2.COLOR_BGR2HSV)
    h, s, v = cv2.split(hsv)
    if side == "p1":
        color = ((h <= 8) | (h >= 145)) & (s > 55) & (v > 125)
    else:
        color = (h >= 85) & (h <= 125) & (s > 45) & (v > 120)
    mask = color.astype(np.uint8) * 255
    kernel = np.ones((3, 3), np.uint8)
    return cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=1)


def _horizontal_fill_ratio(mask: np.ndarray, min_density: float = 0.25) -> tuple[float, float]:
    if mask.size == 0:
        return 0.0, 0.0
    col_density = (mask > 0).mean(axis=0)
    active = col_density >= min_density
    ratio = float(active.mean())
    confidence = float(np.clip(col_density.mean(), 0.0, 1.0))
    return ratio, confidence


def _segment_fill_ratios(mask: np.ndarray, total_segments: int, direction: str) -> List[float]:
    if mask.size == 0 or total_segments <= 0:
        return []
    width = mask.shape[1]
    ratios: List[float] = []
    for idx in range(total_segments):
        start = int(round(width * idx / total_segments))
        end = int(round(width * (idx + 1) / total_segments))
        segment = mask[:, start:end]
        ratio = float((segment > 0).mean()) if segment.size else 0.0
        ratios.append(max(0.0, min(1.0, ratio)))
    if direction == "right_to_left":
        ratios.reverse()
    return ratios


def _segment_value(ratio: float) -> float:
    if ratio >= 0.16:
        return 1.0
    if ratio >= 0.05:
        return max(0.0, min(1.0, ratio / 0.16))
    return 0.0


def _burnout_score(roi_bgr: np.ndarray) -> float:
    hsv = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2HSV)
    h, s, v = cv2.split(hsv)
    grayish = (s < 50) & (v > 80)
    reddish_orange = ((h < 20) | (h > 165)) & (s > 50) & (v > 70)
    return float((grayish | reddish_orange).mean())


def _field_side(field_name: str) -> str:
    return "p1" if field_name.startswith("p1_") else "p2"


def _load_template_images(paths: Iterable[Path]) -> List[np.ndarray]:
    images: List[np.ndarray] = []
    for path in paths:
        image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
        if image is not None:
            images.append(image)
    return images


def _template_score(candidate: np.ndarray, template: np.ndarray) -> float:
    if candidate.shape != template.shape:
        template = cv2.resize(template, (candidate.shape[1], candidate.shape[0]), interpolation=cv2.INTER_AREA)
    if float(candidate.std()) < 1.0 or float(template.std()) < 1.0:
        return -1.0
    result = cv2.matchTemplate(candidate, template, cv2.TM_CCOEFF_NORMED)
    return float(result.max())
