"""HUD layout profiles for recording checks. Geometry validity does not prove HUD presence."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .geometry import Rect
from .provenance import file_hash

PHASES = {"intro", "playing", "round_end", "menu", "unknown"}


def read_json(path: Path) -> dict:
    def reject(value):
        raise ValueError(f"Non-finite JSON: {value}")
    data = json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=reject)
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object")
    return data


def integer(value, name: str, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}")
    return value


def safe_name(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", value):
        raise ValueError("Profile field/anchor names must be safe ASCII identifiers")
    if re.fullmatch(r"CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9]", value, re.I):
        raise ValueError("Reserved Windows identifier")
    return value


def rectangle(data, width: int, height: int, minimum: tuple[int, int]) -> Rect:
    if not isinstance(data, list) or len(data) != 4:
        raise ValueError("ROI must be [left, top, right, bottom] with exclusive right/bottom")
    left, top, right, bottom = [integer(v, "ROI coordinate") for v in data]
    if right > width or bottom > height or right - left < minimum[0] or bottom - top < minimum[1]:
        raise ValueError(f"ROI out of bounds or too small: {data} for {width}x{height}")
    return Rect(left, top, right, bottom)


@dataclass
class HudProfile:
    path: Path
    data: dict
    width: int
    height: int
    minimum: tuple[int, int]
    fields: dict[str, Rect]
    anchors: list[dict]

    def locate(self, width: int, height: int) -> dict[str, Rect]:
        if (width, height) != (self.width, self.height):
            if not self.data.get("allow_uniform_scaling", False) or width * self.height != height * self.width:
                raise ValueError(f"profile_mismatch: expected {self.width}x{self.height}, got {width}x{height}")
        rects = {**self.fields, **{a["id"]: a["rect"] for a in self.anchors}}
        # Validate after scaling, before any clamping; never invent a 1px ROI.
        return {name: rectangle([round(r.left * width / self.width), round(r.top * height / self.height),
                                 round(r.right * width / self.width), round(r.bottom * height / self.height)],
                                width, height, self.minimum) for name, r in rects.items()}

    def inspect(self, image: np.ndarray) -> dict:
        try:
            rects = self.locate(image.shape[1], image.shape[0])
        except ValueError as exc:
            return {"geometry_valid": False, "reason": str(exc), "hud_status": "unknown",
                    "phase": "unknown", "phase_score": None, "anchor_scores": {}}
        scores, phases = {}, {}
        hud_matches = []
        for anchor in self.anchors:
            rect = rects[anchor["id"]]
            crop = cv2.cvtColor(rect.slice_from(image), cv2.COLOR_BGR2GRAY)
            template = cv2.resize(anchor["image"], (rect.width, rect.height), interpolation=cv2.INTER_AREA)
            score = float(cv2.matchTemplate(crop, template, cv2.TM_CCOEFF_NORMED)[0, 0]) if crop.std() >= 1 and template.std() >= 1 else -1.0
            score = score if np.isfinite(score) else -1.0
            scores[anchor["id"]] = score
            matched = score >= anchor["min_score"]
            if anchor.get("phase"):
                if matched:
                    phases[anchor["phase"]] = max(phases.get(anchor["phase"], -1), score)
            else:
                hud_matches.append(matched)
        # Conflicting phase evidence stays unknown instead of choosing arbitrarily.
        phase = next(iter(phases)) if len(phases) == 1 else "unknown"
        return {"geometry_valid": True, "reason": "phase_ambiguous" if len(phases) > 1 else None,
                "hud_status": ("present" if all(hud_matches) else "mismatch") if hud_matches else "unknown",
                "phase": phase, "phase_score": phases.get(phase), "anchor_scores": scores}

    def provenance(self) -> dict:
        return {"path": str(self.path), "sha256": file_hash(self.path), "profile_id": self.data["profile_id"],
                "profile_version": self.data["profile_version"],
                "templates": {a["id"]: {"path": str(a["path"]), "sha256": file_hash(a["path"])} for a in self.anchors}}


def load_profile(path: Path) -> HudProfile:
    path = path.resolve()
    data = read_json(path)
    if data.get("schema_version") != "1.0" or not data.get("profile_version"):
        raise ValueError("Profile requires schema_version=1.0 and profile_version")
    safe_name(data.get("profile_id"))
    size = data.get("base_resolution")
    if not isinstance(size, list) or len(size) != 2:
        raise ValueError("base_resolution must be [width, height]")
    width, height = [integer(v, "resolution", 1) for v in size]
    if type(data.get("allow_uniform_scaling", False)) is not bool:
        raise ValueError("allow_uniform_scaling must be boolean")
    minimum = data.get("min_roi_size", [4, 4])
    if not isinstance(minimum, list) or len(minimum) != 2:
        raise ValueError("min_roi_size must be [width, height]")
    minimum = tuple(integer(v, "minimum ROI", 2) for v in minimum)
    entries = data.get("fields")
    if not isinstance(entries, dict) or not entries:
        raise ValueError("Profile requires fields")
    fields = {}
    for name, entry in entries.items():
        safe_name(name)
        if not isinstance(entry, dict):
            raise ValueError("Field spec must be an object")
        fields[name] = rectangle(entry.get("rect"), width, height, minimum)
    anchors = []
    names = set(fields)
    if not isinstance(data.get("anchors", []), list):
        raise ValueError("anchors must be a list")
    for entry in data.get("anchors", []):
        if not isinstance(entry, dict):
            raise ValueError("Anchor must be an object")
        name = safe_name(entry.get("id"))
        if name in names:
            raise ValueError("Anchor IDs must be unique, including field names")
        names.add(name)
        rect = rectangle(entry.get("rect"), width, height, minimum)
        if not isinstance(entry.get("template"), str) or not entry["template"]:
            raise ValueError("Anchor requires a template path")
        template_path = (path.parent / entry["template"]).resolve()
        image = cv2.imdecode(np.frombuffer(template_path.read_bytes(), dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
        if image is None or image.shape != (rect.height, rect.width) or image.std() < 1:
            raise ValueError("Anchor template must match ROI size and have nonconstant content")
        score = entry.get("min_score", .9)
        if type(score) not in (int, float) or not 0 < score <= 1:
            raise ValueError("Anchor min_score must be in (0, 1]")
        if entry.get("phase") is not None and entry["phase"] not in PHASES - {"unknown"}:
            raise ValueError("Unsupported anchor phase")
        anchors.append({**entry, "rect": rect, "image": image, "path": template_path, "min_score": score})
    return HudProfile(path, data, width, height, minimum, fields, anchors)
