from __future__ import annotations

from dataclasses import dataclass
from typing import Tuple

import numpy as np


@dataclass(frozen=True)
class Rect:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return max(0, self.right - self.left)

    @property
    def height(self) -> int:
        return max(0, self.bottom - self.top)

    @property
    def area(self) -> int:
        return self.width * self.height

    def clamp(self, width: int, height: int) -> "Rect":
        left = max(0, min(self.left, width - 1))
        right = max(left + 1, min(self.right, width))
        top = max(0, min(self.top, height - 1))
        bottom = max(top + 1, min(self.bottom, height))
        return Rect(left, top, right, bottom)

    def scale_from_base(self, width: int, height: int, base_width: int, base_height: int) -> "Rect":
        sx = width / base_width
        sy = height / base_height
        return Rect(
            left=int(round(self.left * sx)),
            top=int(round(self.top * sy)),
            right=int(round(self.right * sx)),
            bottom=int(round(self.bottom * sy)),
        ).clamp(width, height)

    def slice_from(self, frame: np.ndarray) -> np.ndarray:
        return frame[self.top : self.bottom, self.left : self.right]

    def to_tuple(self) -> Tuple[int, int, int, int]:
        return self.left, self.top, self.right, self.bottom
