from __future__ import annotations

import argparse
from pathlib import Path

import cv2
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sf6_analysis.hud_layout import load_layout
from sf6_analysis.hud_locator import FixedHudLocator
from sf6_analysis.gauge_recognizer import split_sa_roi


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Export HUD ROI overlays/crops for capture sample screenshots.")
    parser.add_argument("--samples-dir", type=Path, default=Path("capture_samples"))
    parser.add_argument("--output-dir", type=Path, default=Path("analysis/capture_debug"))
    parser.add_argument("--layout-path", type=Path, default=None)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    layout = load_layout(args.layout_path)
    locator = FixedHudLocator(layout)
    image_paths = sorted(
        path for path in args.samples_dir.rglob("*") if path.suffix.lower() in {".png", ".jpg", ".jpeg"}
    )
    if not image_paths:
        raise SystemExit(f"No screenshots found under {args.samples_dir}")

    for image_path in image_paths:
        frame = cv2.imread(str(image_path))
        if frame is None:
            print(f"SKIP unreadable image: {image_path}")
            continue

        fields = locator.locate(frame)
        sample_dir = args.output_dir / image_path.stem
        sample_dir.mkdir(parents=True, exist_ok=True)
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
            cv2.imwrite(str(sample_dir / f"{field.name}_roi.png"), roi)
            if field.kind == "sa":
                level_roi, bar_roi = split_sa_roi(roi, field.name)
                cv2.imwrite(str(sample_dir / f"{field.name}_level_roi.png"), level_roi)
                cv2.imwrite(str(sample_dir / f"{field.name}_bar_roi.png"), bar_roi)
        cv2.imwrite(str(sample_dir / "hud_overlay.png"), overlay)
        print(f"WROTE {sample_dir}")


if __name__ == "__main__":
    main()
