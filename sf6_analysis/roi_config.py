from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional, Tuple


@dataclass(frozen=True)
class NormalizedROI:
    """Rectangle defined in normalized coordinates (0.0 – 1.0)."""

    x_start: float
    x_end: float
    y_start: float
    y_end: float

    def to_pixels(self, width: int, height: int) -> Tuple[int, int, int, int]:
        """Convert to integer pixel coordinates (left, top, right, bottom)."""
        left = int(round(self.x_start * width))
        right = int(round(self.x_end * width))
        top = int(round(self.y_start * height))
        bottom = int(round(self.y_end * height))
        # Clamp to frame bounds to avoid accidental overflow.
        left = max(0, min(left, width - 1))
        right = max(left + 1, min(right, width))
        top = max(0, min(top, height - 1))
        bottom = max(top + 1, min(bottom, height))
        return left, top, right, bottom


DEFAULT_ROI_MAP: Dict[str, NormalizedROI] = {
    # Legacy values gathered during initial analysis. Used as fallback if user ROIs are absent.
    "p1_damage": NormalizedROI(0.310, 0.367, 0.009, 0.069),
    "p1_combo": NormalizedROI(0.367, 0.464, 0.160, 0.209),
    "p2_damage": NormalizedROI(0.595, 0.652, 0.009, 0.069),
    "p2_combo": NormalizedROI(0.493, 0.612, 0.160, 0.208),
}

USER_ROI_PATH = Path("analysis/user_rois.json")
LOGGER = logging.getLogger(__name__)

_ROI_CACHE: Optional[Dict[str, NormalizedROI]] = None
_ROI_CACHE_MTIME: Optional[float] = None


def _find_repo_root(start: Path) -> Path:
    for parent in [start, *start.parents]:
        if (parent / "pyproject.toml").exists():
            return parent
    return start


def _resolve_user_roi_path() -> Path:
    """Resolve user ROI path in a way that works from notebooks/ or repo root."""
    cwd_path = Path.cwd() / USER_ROI_PATH
    if cwd_path.exists():
        return cwd_path
    repo_root = _find_repo_root(Path.cwd())
    repo_path = repo_root / USER_ROI_PATH
    return repo_path


def _load_user_roi_map(path: Optional[Path] = None) -> Optional[Dict[str, NormalizedROI]]:
    if path is None:
        path = _resolve_user_roi_path()
    if not path.exists():
        return None

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        LOGGER.warning("Failed to read ROI file %s: %s", path, exc)
        return None

    rois = data.get("rois")
    if not isinstance(rois, dict):
        LOGGER.warning("ROI file %s does not contain 'rois' object.", path)
        return None

    frame_width = data.get("frame_width")
    frame_height = data.get("frame_height")

    result: Dict[str, NormalizedROI] = {}
    for label, roi_data in rois.items():
        if not isinstance(roi_data, dict):
            continue

        normalized = roi_data.get("normalized")
        if isinstance(normalized, dict):
            try:
                result[label] = NormalizedROI(
                    float(normalized["x_start"]),
                    float(normalized["x_end"]),
                    float(normalized["y_start"]),
                    float(normalized["y_end"]),
                )
                continue
            except (KeyError, TypeError, ValueError):
                LOGGER.debug("Invalid normalized ROI for %s in %s", label, path)

        pixels = roi_data.get("pixels")
        if isinstance(pixels, dict) and frame_width and frame_height:
            try:
                left = float(pixels["left"]) / frame_width
                right = float(pixels["right"]) / frame_width
                top = float(pixels["top"]) / frame_height
                bottom = float(pixels["bottom"]) / frame_height
                result[label] = NormalizedROI(left, right, top, bottom)
            except (KeyError, TypeError, ValueError):
                LOGGER.debug("Invalid pixel ROI for %s in %s", label, path)

    if not result:
        LOGGER.warning("ROI file %s did not yield any usable entries.", path)
        return None

    LOGGER.info("Loaded %d ROI entries from %s", len(result), path)
    return result


def _get_roi_map() -> Dict[str, NormalizedROI]:
    """Load ROI map lazily and refresh when the ROI file changes."""
    global _ROI_CACHE, _ROI_CACHE_MTIME
    path = _resolve_user_roi_path()
    mtime = path.stat().st_mtime if path.exists() else None
    if _ROI_CACHE is None or _ROI_CACHE_MTIME != mtime:
        _ROI_CACHE = _load_user_roi_map(path) or DEFAULT_ROI_MAP
        _ROI_CACHE_MTIME = mtime
    return _ROI_CACHE


def get_roi_pixels(label: str, width: int, height: int) -> Tuple[int, int, int, int]:
    """Return pixel coordinates for a named ROI or raise KeyError."""
    roi = _get_roi_map()[label]
    return roi.to_pixels(width, height)


def iter_roi_pixels(width: int, height: int):
    """Yield (label, (left, top, right, bottom)) tuples for all configured ROIs."""
    for label, roi in _get_roi_map().items():
        yield label, roi.to_pixels(width, height)
