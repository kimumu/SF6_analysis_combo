from __future__ import annotations

import argparse
import csv
import re
import shutil
import sys
from pathlib import Path
from typing import Optional

import cv2

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sf6_analysis.gauge_recognizer import extract_sa_level_mask, normalize_sa_level_image, split_sa_roi
from sf6_analysis.hud_layout import load_layout
from sf6_analysis.hud_locator import FixedHudLocator


COMMON_LEVEL_RE = re.compile(r"sa_level_(?P<level>[0-3])", re.IGNORECASE)
SIDE_LEVEL_RE = re.compile(r"(?:^|_)p1_(?P<p1>[0-3])_p2_(?P<p2>[0-3])", re.IGNORECASE)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Collect SA level templates from labeled SF6 screenshots.")
    parser.add_argument("--samples-dir", type=Path, default=Path("capture_samples"))
    parser.add_argument("--template-dir", type=Path, default=Path("templates/sf6_hud_digits"))
    parser.add_argument("--review-dir", type=Path, default=Path("analysis/sa_level_template_review"))
    parser.add_argument("--layout-path", type=Path, default=None)
    parser.add_argument("--clear", action="store_true", help="Remove generated SA level templates before collecting.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    output_root = args.template_dir / "sa_level"
    if args.clear:
        if output_root.exists():
            shutil.rmtree(output_root)
        if args.review_dir.exists():
            shutil.rmtree(args.review_dir)

    layout = load_layout(args.layout_path)
    locator = FixedHudLocator(layout)
    image_paths = sorted(
        path for path in args.samples_dir.rglob("*") if path.suffix.lower() in {".png", ".jpg", ".jpeg"}
    )
    rows = []

    for image_path in image_paths:
        expected = _parse_expected_levels(image_path)
        if expected is None:
            continue
        frame = cv2.imread(str(image_path))
        if frame is None:
            continue
        fields = locator.locate(frame)
        for field_name, side in (("p1_sa", "p1"), ("p2_sa", "p2")):
            field = fields[field_name]
            level = expected[side]
            roi = field.rect.slice_from(frame)
            level_roi, _bar_roi = split_sa_roi(roi, field.name)
            normalized = normalize_sa_level_image(level_roi, side)

            out_dir = output_root / side / str(level)
            out_dir.mkdir(parents=True, exist_ok=True)
            out_path = out_dir / f"{image_path.stem}_{field_name}.png"
            cv2.imwrite(str(out_path), normalized)

            review_dir = args.review_dir / image_path.stem
            review_dir.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(review_dir / f"{field_name}_level_roi.png"), level_roi)
            cv2.imwrite(str(review_dir / f"{field_name}_level_mask.png"), extract_sa_level_mask(level_roi, side))
            cv2.imwrite(str(review_dir / f"{field_name}_template.png"), normalized)
            rows.append(
                {
                    "image": str(image_path),
                    "field": field_name,
                    "expected_level": level,
                    "template": str(out_path),
                }
            )

    args.review_dir.mkdir(parents=True, exist_ok=True)
    report_path = args.review_dir / "collection_report.csv"
    with report_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=["image", "field", "expected_level", "template"])
        writer.writeheader()
        writer.writerows(rows)
    print(f"Wrote {report_path}")
    print(f"Collected templates: {len(rows)}")


def _parse_expected_levels(path: Path) -> Optional[dict[str, int]]:
    side_match = SIDE_LEVEL_RE.search(path.stem)
    if side_match:
        return {"p1": int(side_match.group("p1")), "p2": int(side_match.group("p2"))}
    common_match = COMMON_LEVEL_RE.search(path.stem)
    if common_match:
        level = int(common_match.group("level"))
        return {"p1": level, "p2": level}
    return None


if __name__ == "__main__":
    main()
