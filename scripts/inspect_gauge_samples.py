from __future__ import annotations

import argparse
import csv
from pathlib import Path

import cv2
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sf6_analysis.gauge_recognizer import GaugeRecognizer, SaLevelTemplateSet
from sf6_analysis.hud_layout import load_layout
from sf6_analysis.hud_locator import FixedHudLocator


GAUGE_FIELDS = ["p1_hp", "p2_hp", "p1_drive", "p2_drive", "p1_sa", "p2_sa"]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Inspect current gauge recognizer outputs on sample screenshots.")
    parser.add_argument("--samples-dir", type=Path, default=Path("capture_samples"))
    parser.add_argument("--output-csv", type=Path, default=Path("analysis/gauge_sample_report.csv"))
    parser.add_argument("--template-dir", type=Path, default=Path("templates/sf6_hud_digits"))
    parser.add_argument("--layout-path", type=Path, default=None)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    layout = load_layout(args.layout_path)
    locator = FixedHudLocator(layout)
    recognizer = GaugeRecognizer(SaLevelTemplateSet.load(args.template_dir))
    rows = []
    image_paths = sorted(
        path for path in args.samples_dir.rglob("*") if path.suffix.lower() in {".png", ".jpg", ".jpeg"}
    )

    for image_path in image_paths:
        frame = cv2.imread(str(image_path))
        if frame is None:
            continue
        fields = locator.locate(frame)
        for field_name in GAUGE_FIELDS:
            field = fields[field_name]
            obs = recognizer.recognize(field.rect.slice_from(frame), field)
            rows.append(
                {
                    "image": str(image_path),
                    "field": field_name,
                    "value": _fmt(obs.value),
                    "fill_ratio": _fmt(obs.fill_ratio),
                    "segments_filled": _fmt(obs.segments_filled),
                    "segments_total": obs.segments_total,
                    "level": obs.level,
                    "next_ratio": _fmt(obs.next_ratio),
                    "state": obs.state,
                    "confidence": _fmt(obs.confidence),
                    "visible": obs.visible,
                }
            )

    args.output_csv.parent.mkdir(parents=True, exist_ok=True)
    with args.output_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=[
                "image",
                "field",
                "value",
                "fill_ratio",
                "segments_filled",
                "segments_total",
                "level",
                "next_ratio",
                "state",
                "confidence",
                "visible",
            ],
        )
        writer.writeheader()
        writer.writerows(rows)
    print(f"Wrote {args.output_csv}")


def _fmt(value: object) -> object:
    if value is None:
        return ""
    try:
        return f"{float(value):.4f}"
    except (TypeError, ValueError):
        return value


if __name__ == "__main__":
    main()
