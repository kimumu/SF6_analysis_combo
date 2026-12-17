from __future__ import annotations

import argparse
import csv
import re
from pathlib import Path
from typing import Iterable, Optional

import cv2
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sf6_analysis.hud_layout import load_layout
from sf6_analysis.hud_locator import FixedHudLocator
from sf6_analysis.template_digits import DigitTemplateSet, TemplateDigitRecognizer


LABEL_RE = re.compile(r"damage_(?P<damage>\d+)_combo_(?P<combo>\d+)_(?P<player>[12]P)", re.IGNORECASE)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Validate digit templates against labeled screenshots.")
    parser.add_argument("--samples-dir", type=Path, default=Path("capture_samples"))
    parser.add_argument("--template-dir", type=Path, default=Path("templates/sf6_hud_digits"))
    parser.add_argument("--output-csv", type=Path, default=Path("analysis/digit_template_validation.csv"))
    parser.add_argument("--layout-path", type=Path, default=None)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    layout = load_layout(args.layout_path)
    locator = FixedHudLocator(layout)
    recognizer = TemplateDigitRecognizer(DigitTemplateSet.load(args.template_dir))
    rows = []

    image_paths = sorted(
        path for path in args.samples_dir.rglob("*") if path.suffix.lower() in {".png", ".jpg", ".jpeg"}
    )
    for image_path in image_paths:
        label = _parse_label(image_path)
        if label is None:
            continue
        frame = cv2.imread(str(image_path))
        if frame is None:
            continue
        fields = locator.locate(frame)
        for field_name, expected in _expected_fields(label):
            field = fields.get(field_name)
            if field is None:
                continue
            obs = recognizer.recognize_number(field.rect.slice_from(frame), field)
            rows.append(
                {
                    "image": str(image_path),
                    "field": field_name,
                    "expected": expected,
                    "actual": "" if obs.value is None else str(obs.value),
                    "raw_text": obs.raw_text,
                    "confidence": f"{obs.confidence:.4f}",
                    "visible": obs.visible,
                    "status": obs.status,
                    "match": obs.value is not None and str(obs.value) == expected,
                }
            )

    args.output_csv.parent.mkdir(parents=True, exist_ok=True)
    with args.output_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=["image", "field", "expected", "actual", "raw_text", "confidence", "visible", "status", "match"],
        )
        writer.writeheader()
        writer.writerows(rows)

    matched = sum(1 for row in rows if row["match"])
    print(f"Wrote {args.output_csv}")
    print(f"Matched fields: {matched}/{len(rows)}")


def _parse_label(path: Path) -> Optional[dict[str, str]]:
    match = LABEL_RE.search(path.stem)
    return match.groupdict() if match else None


def _expected_fields(label: dict[str, str]) -> Iterable[tuple[str, str]]:
    side = "p1" if label["player"].upper() == "1P" else "p2"
    yield f"{side}_damage", label["damage"]
    yield f"{side}_combo_damage", label["combo"]


if __name__ == "__main__":
    main()
