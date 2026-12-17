from __future__ import annotations

from dataclasses import dataclass
from typing import Dict

import numpy as np

from .geometry import Rect
from .hud_layout import HudLayout


@dataclass(frozen=True)
class LocatedField:
    name: str
    kind: str
    rect: Rect
    group: str
    direction: str
    segments: int | None


class FixedHudLocator:
    def __init__(self, layout: HudLayout) -> None:
        self.layout = layout

    def locate(self, frame: np.ndarray) -> Dict[str, LocatedField]:
        height, width = frame.shape[:2]
        rects = self.layout.scaled_rects(width, height)
        fields: Dict[str, LocatedField] = {}
        for name, spec in self.layout.fields.items():
            fields[name] = LocatedField(
                name=name,
                kind=spec.kind,
                rect=rects[name],
                group=spec.group,
                direction=spec.direction,
                segments=spec.segments,
            )
        return fields
