from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np


@dataclass(frozen=True)
class DigitMask:
    binary: np.ndarray
    visible: bool
    foreground_ratio: float
    edge_ratio: float


def extract_digit_mask(roi_bgr: np.ndarray) -> DigitMask:
    if roi_bgr.size == 0:
        empty = np.zeros((1, 1), dtype=np.uint8)
        return DigitMask(empty, False, 0.0, 0.0)

    scaled_bgr = cv2.resize(roi_bgr, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
    gray = cv2.cvtColor(scaled_bgr, cv2.COLOR_BGR2GRAY)
    hsv = cv2.cvtColor(scaled_bgr, cv2.COLOR_BGR2HSV)
    saturation = hsv[:, :, 1]
    value = hsv[:, :, 2]

    color_mask = (((saturation > 35) & (value > 120)) | (value > 210)).astype(np.uint8) * 255
    kernel = np.ones((2, 2), np.uint8)
    color_mask = cv2.morphologyEx(color_mask, cv2.MORPH_OPEN, kernel, iterations=1)

    if float((color_mask > 0).mean()) < 0.01:
        blurred = cv2.GaussianBlur(gray, (3, 3), 0)
        _, fallback = cv2.threshold(blurred, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        if float((fallback == 0).mean()) > 0.5:
            fallback = cv2.bitwise_not(fallback)
        color_mask = fallback

    foreground = color_mask == 255
    foreground_ratio = float(foreground.mean())
    edges = cv2.Canny(gray, 60, 160)
    edge_ratio = float((edges > 0).mean())

    visible = 0.005 <= foreground_ratio <= 0.65 and edge_ratio >= 0.005
    return DigitMask(color_mask, visible, foreground_ratio, edge_ratio)


def normalize_digit_image(image: np.ndarray, size: tuple[int, int] = (24, 36)) -> np.ndarray:
    if image.size == 0:
        return np.zeros((size[1], size[0]), dtype=np.uint8)
    if image.ndim == 3:
        image = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    resized = cv2.resize(image, size, interpolation=cv2.INTER_AREA)
    _, binary = cv2.threshold(resized, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return binary
