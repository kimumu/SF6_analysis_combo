from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional

from .geometry import Rect


BASE_WIDTH = 1920
BASE_HEIGHT = 1080


@dataclass(frozen=True)
class FieldSpec:
    name: str
    kind: str
    rect: Rect
    group: str = ""
    direction: str = "left_to_right"
    segments: Optional[int] = None


@dataclass(frozen=True)
class HudLayout:
    base_width: int
    base_height: int
    fields: Dict[str, FieldSpec]

    def scaled_rects(self, width: int, height: int) -> Dict[str, Rect]:
        return {
            name: field.rect.scale_from_base(width, height, self.base_width, self.base_height)
            for name, field in self.fields.items()
        }


# First-pass replay layout for 1920x1080 captures. Gauge rectangles are intentionally
# conservative and should be calibrated with the capture checklist samples.
DEFAULT_FIELDS: Dict[str, FieldSpec] = {
    "p1_damage": FieldSpec("p1_damage", "number", Rect(669, 174, 724, 202), group="damage"),
    "p1_combo_damage": FieldSpec("p1_combo_damage", "number", Rect(664, 199, 724, 230), group="combo_damage"),
    "p2_damage": FieldSpec("p2_damage", "number", Rect(1136, 174, 1185, 202), group="damage"),
    "p2_combo_damage": FieldSpec("p2_combo_damage", "number", Rect(1136, 199, 1185, 230), group="combo_damage"),
    "p1_hp": FieldSpec("p1_hp", "hp", Rect(291, 58, 875, 80), direction="right_to_left"),
    "p2_hp": FieldSpec("p2_hp", "hp", Rect(1038, 58, 1610, 80), direction="left_to_right"),
    "p1_drive": FieldSpec("p1_drive", "drive", Rect(560, 96, 895, 124), direction="left_to_right", segments=6),
    "p2_drive": FieldSpec("p2_drive", "drive", Rect(1030, 96, 1360, 124), direction="right_to_left", segments=6),
    "p1_sa": FieldSpec("p1_sa", "sa", Rect(90, 960, 430, 1025), direction="left_to_right", segments=3),
    "p2_sa": FieldSpec("p2_sa", "sa", Rect(1490, 960, 1860, 1025), direction="right_to_left", segments=3),
}


DEFAULT_LAYOUT = HudLayout(BASE_WIDTH, BASE_HEIGHT, DEFAULT_FIELDS)


def load_layout(path: Optional[Path]) -> HudLayout:
    if path is None:
        return DEFAULT_LAYOUT
    data = json.loads(path.read_text(encoding="utf-8"))
    base_width = int(data.get("base_width", BASE_WIDTH))
    base_height = int(data.get("base_height", BASE_HEIGHT))
    fields: Dict[str, FieldSpec] = {}
    for name, item in data.get("fields", {}).items():
        rect_data = item["rect"]
        fields[name] = FieldSpec(
            name=name,
            kind=str(item["kind"]),
            rect=Rect(
                int(rect_data["left"]),
                int(rect_data["top"]),
                int(rect_data["right"]),
                int(rect_data["bottom"]),
            ),
            group=str(item.get("group", "")),
            direction=str(item.get("direction", "left_to_right")),
            segments=int(item["segments"]) if "segments" in item else None,
        )
    return HudLayout(base_width, base_height, fields)
