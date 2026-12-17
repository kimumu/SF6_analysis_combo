from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional

import cv2
import numpy as np

from .gauge_recognizer import GaugeObservation, GaugeRecognizer, SaLevelTemplateSet
from .hud_locator import FixedHudLocator
from .hud_layout import HudLayout
from .template_digits import DigitTemplateSet, NumberObservation, TemplateDigitRecognizer


@dataclass(frozen=True)
class HudObservation:
    numbers: Dict[str, NumberObservation]
    gauges: Dict[str, GaugeObservation]


class HudAnalyzer:
    def __init__(
        self,
        layout: HudLayout,
        template_dir: Path,
        debug_dir: Optional[Path] = None,
        debug_frame_step: int = 0,
    ) -> None:
        self.locator = FixedHudLocator(layout)
        self.digit_recognizer = TemplateDigitRecognizer(DigitTemplateSet.load(template_dir))
        self.gauge_recognizer = GaugeRecognizer(SaLevelTemplateSet.load(template_dir))
        self.debug_dir = debug_dir
        self.debug_frame_step = max(0, debug_frame_step)

    def analyze(self, frame: np.ndarray, frame_index: int) -> HudObservation:
        fields = self.locator.locate(frame)
        numbers: Dict[str, NumberObservation] = {}
        gauges: Dict[str, GaugeObservation] = {}

        for field in fields.values():
            roi = field.rect.slice_from(frame)
            if field.kind == "number":
                numbers[field.name] = self.digit_recognizer.recognize_number(roi, field)
            elif field.kind in {"hp", "drive", "sa"}:
                gauges[field.name] = self.gauge_recognizer.recognize(roi, field)

        if self._should_debug(frame_index):
            self._write_debug(frame, frame_index)
        return HudObservation(numbers=numbers, gauges=gauges)

    def _should_debug(self, frame_index: int) -> bool:
        return self.debug_dir is not None and self.debug_frame_step > 0 and frame_index % self.debug_frame_step == 0

    def _write_debug(self, frame: np.ndarray, frame_index: int) -> None:
        if self.debug_dir is None:
            return
        fields = self.locator.locate(frame)
        frame_dir = self.debug_dir / f"frame_{frame_index:06d}"
        frame_dir.mkdir(parents=True, exist_ok=True)

        overlay = frame.copy()
        for field in fields.values():
            color = (0, 255, 255) if field.kind == "number" else (0, 180, 255)
            cv2.rectangle(overlay, (field.rect.left, field.rect.top), (field.rect.right, field.rect.bottom), color, 2)
            cv2.putText(
                overlay,
                field.name,
                (field.rect.left, max(12, field.rect.top - 5)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.45,
                color,
                1,
                cv2.LINE_AA,
            )
            roi = field.rect.slice_from(frame)
            cv2.imwrite(str(frame_dir / f"{field.name}_roi.png"), roi)
        cv2.imwrite(str(frame_dir / "hud_overlay.png"), overlay)
