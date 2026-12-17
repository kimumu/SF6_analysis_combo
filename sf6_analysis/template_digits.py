from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional

import cv2
import numpy as np

from .digit_extract import DigitMask, extract_digit_mask, normalize_digit_image
from .digit_segment import segment_digits
from .hud_locator import LocatedField


@dataclass(frozen=True)
class DigitMatch:
    digit: Optional[int]
    score: float
    second_digit: Optional[int]
    second_score: float
    status: str


@dataclass(frozen=True)
class NumberObservation:
    value: Optional[int]
    raw_text: str
    confidence: float
    visible: bool
    status: str


class DigitTemplateSet:
    def __init__(self, templates: Dict[str, Dict[int, List[np.ndarray]]]) -> None:
        self.templates = templates

    @classmethod
    def load(cls, template_dir: Path) -> "DigitTemplateSet":
        templates: Dict[str, Dict[int, List[np.ndarray]]] = {}
        if not template_dir.exists():
            return cls(templates)

        for group_dir in sorted(p for p in template_dir.iterdir() if p.is_dir()):
            group_templates: Dict[int, List[np.ndarray]] = {}
            for digit in range(10):
                images: List[np.ndarray] = []
                digit_dir = group_dir / str(digit)
                if digit_dir.exists():
                    images.extend(_load_images(digit_dir.glob("*.png")))
                images.extend(_load_images(group_dir.glob(f"{digit}*.png")))
                if images:
                    group_templates[digit] = images
            if group_templates:
                templates[group_dir.name] = group_templates
        return cls(templates)

    def has_group(self, group: str) -> bool:
        return group in self.templates and bool(self.templates[group])

    def for_group(self, group: str) -> Dict[int, List[np.ndarray]]:
        return self.templates.get(group) or self.templates.get("default", {})


class TemplateDigitRecognizer:
    def __init__(self, template_set: DigitTemplateSet, min_score: float = 0.65, min_margin: float = 0.05) -> None:
        self.template_set = template_set
        self.min_score = min_score
        self.min_margin = min_margin

    def recognize_number(self, roi_bgr: np.ndarray, field: LocatedField) -> NumberObservation:
        mask = extract_digit_mask(roi_bgr)
        if not mask.visible:
            return NumberObservation(None, "", 0.0, False, "blank")

        group_templates = self.template_set.for_group(field.group)
        if not group_templates:
            return NumberObservation(None, "", 0.0, mask.visible, "no_templates")

        candidates = segment_digits(mask.binary)
        if not candidates:
            return NumberObservation(None, "", 0.0, mask.visible, "no_digit_segments")

        matches = [self.recognize_digit(candidate.image, group_templates) for candidate in candidates]
        accepted = [m for m in matches if m.digit is not None]
        if len(accepted) != len(matches):
            raw = "".join(str(m.digit) if m.digit is not None else "?" for m in matches)
            confidence = min((m.score for m in matches), default=0.0)
            return NumberObservation(None, raw, confidence, True, "low_confidence_digit")

        raw_text = "".join(str(m.digit) for m in accepted)
        confidence = min((m.score for m in accepted), default=0.0)
        try:
            value = int(raw_text)
        except ValueError:
            return NumberObservation(None, raw_text, confidence, True, "invalid_number")
        return NumberObservation(value, raw_text, confidence, True, "accepted")

    def recognize_digit(self, image: np.ndarray, templates: Dict[int, List[np.ndarray]]) -> DigitMatch:
        candidate = normalize_digit_image(image)
        scores: List[tuple[int, float]] = []
        for digit, digit_templates in templates.items():
            best_for_digit = max((_score(candidate, template) for template in digit_templates), default=-1.0)
            scores.append((digit, best_for_digit))
        if not scores:
            return DigitMatch(None, 0.0, None, 0.0, "no_templates")
        scores.sort(key=lambda item: item[1], reverse=True)
        best_digit, best_score = scores[0]
        second_digit, second_score = scores[1] if len(scores) > 1 else (None, -1.0)
        margin = best_score - second_score
        if best_score < self.min_score or margin < self.min_margin:
            return DigitMatch(None, best_score, second_digit, second_score, "low_confidence")
        return DigitMatch(best_digit, best_score, second_digit, second_score, "accepted")


def _load_images(paths: Iterable[Path]) -> List[np.ndarray]:
    images: List[np.ndarray] = []
    for path in paths:
        image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
        if image is None:
            continue
        images.append(normalize_digit_image(image))
    return images


def _score(candidate: np.ndarray, template: np.ndarray) -> float:
    if candidate.shape != template.shape:
        template = cv2.resize(template, (candidate.shape[1], candidate.shape[0]), interpolation=cv2.INTER_AREA)
    if float(candidate.std()) < 1.0 or float(template.std()) < 1.0:
        return -1.0
    result = cv2.matchTemplate(candidate, template, cv2.TM_CCOEFF_NORMED)
    return float(result.max())
