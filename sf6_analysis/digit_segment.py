from __future__ import annotations

from dataclasses import dataclass
from typing import List

import cv2
import numpy as np

from .geometry import Rect


@dataclass(frozen=True)
class DigitCandidate:
    rect: Rect
    image: np.ndarray


def segment_digits(binary: np.ndarray) -> List[DigitCandidate]:
    if binary.size == 0:
        return []

    mask = (binary > 0).astype(np.uint8) * 255
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    height, width = mask.shape[:2]
    rects: List[Rect] = []
    min_h = max(5, int(height * 0.25))
    min_area = max(8, int(height * width * 0.003))

    for idx in range(1, count):
        x, y, w, h, area = stats[idx]
        if h < min_h or area < min_area:
            continue
        if w > width * 0.6 and count > 2:
            continue
        rect = Rect(int(x), int(y), int(x + w), int(y + h))
        split_rects = _split_wide_rect(mask, rect)
        for split_rect in split_rects:
            if split_rect.width > split_rect.height * 0.65:
                continue
            if split_rect.right >= width - 1 and split_rect.width < split_rect.height * 0.35:
                continue
            rects.append(split_rect)

    merged = _merge_close_rects(sorted(rects, key=lambda r: r.left), max_gap=max(2, int(width * 0.025)))
    candidates: List[DigitCandidate] = []
    for rect in merged:
        padded = Rect(rect.left - 2, rect.top - 2, rect.right + 2, rect.bottom + 2).clamp(width, height)
        candidates.append(DigitCandidate(padded, padded.slice_from(binary)))
    return candidates


def _split_wide_rect(mask: np.ndarray, rect: Rect) -> List[Rect]:
    if rect.width <= rect.height * 0.65:
        return [rect]
    submask = rect.slice_from(mask)
    density = (submask > 0).mean(axis=0)
    active = density >= 0.08
    segments: List[Rect] = []
    start = None
    for idx, is_active in enumerate(active):
        if is_active and start is None:
            start = idx
        elif not is_active and start is not None:
            if idx - start >= 4:
                segments.append(Rect(rect.left + start, rect.top, rect.left + idx, rect.bottom))
            start = None
    if start is not None and len(active) - start >= 4:
        segments.append(Rect(rect.left + start, rect.top, rect.right, rect.bottom))
    if len(segments) <= 1:
        return [rect]
    return segments


def _merge_close_rects(rects: List[Rect], max_gap: int) -> List[Rect]:
    if not rects:
        return []
    merged: List[Rect] = [rects[0]]
    for rect in rects[1:]:
        last = merged[-1]
        vertical_overlap = min(last.bottom, rect.bottom) - max(last.top, rect.top)
        min_height = max(1, min(last.height, rect.height))
        gap = rect.left - last.right
        if gap <= max_gap and vertical_overlap / min_height >= 0.35:
            merged[-1] = Rect(
                min(last.left, rect.left),
                min(last.top, rect.top),
                max(last.right, rect.right),
                max(last.bottom, rect.bottom),
            )
        else:
            merged.append(rect)
    return merged
