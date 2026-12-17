from __future__ import annotations

import argparse
import csv
import re
import shutil
from pathlib import Path
from typing import Iterable, Optional

import cv2
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sf6_analysis.digit_extract import extract_digit_mask, normalize_digit_image
from sf6_analysis.digit_segment import segment_digits
from sf6_analysis.hud_layout import load_layout
from sf6_analysis.hud_locator import FixedHudLocator


LABEL_RE = re.compile(r"damage_(?P<damage>\d+)_combo_(?P<combo>\d+)_(?P<player>[12]P)", re.IGNORECASE)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Collect digit templates from labeled SF6 sample screenshots.")
    parser.add_argument("--samples-dir", type=Path, default=Path("capture_samples"))
    parser.add_argument("--template-dir", type=Path, default=Path("templates/sf6_hud_digits"))
    parser.add_argument("--review-dir", type=Path, default=Path("analysis/digit_template_review"))
    parser.add_argument("--layout-path", type=Path, default=None)
    parser.add_argument("--clear", action="store_true", help="Remove generated template/review outputs before collecting.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.clear:
        _clear_generated(args.template_dir, args.review_dir)

    layout = load_layout(args.layout_path)
    locator = FixedHudLocator(layout)
    image_paths = sorted(
        path for path in args.samples_dir.rglob("*") if path.suffix.lower() in {".png", ".jpg", ".jpeg"}
    )
    report_rows = []

    for image_path in image_paths:
        label = _parse_label(image_path)
        if label is None:
            continue
        frame = cv2.imread(str(image_path))
        if frame is None:
            continue
        fields = locator.locate(frame)
        for field_name, expected, group in _expected_fields(label):
            field = fields.get(field_name)
            if field is None:
                continue
            roi = field.rect.slice_from(frame)
            mask = extract_digit_mask(roi)
            candidates = segment_digits(mask.binary) if mask.visible else []
            expected_text = str(expected)
            if len(candidates) > len(expected_text):
                candidates = _trim_candidates_for_label(candidates, len(expected_text))
            status = "accepted" if len(candidates) == len(expected_text) else "needs_review"

            if status == "accepted":
                for idx, (candidate, digit) in enumerate(zip(candidates, expected_text)):
                    out_dir = args.template_dir / group / digit
                    out_dir.mkdir(parents=True, exist_ok=True)
                    out_path = out_dir / f"{image_path.stem}_{field_name}_{idx}.png"
                    cv2.imwrite(str(out_path), normalize_digit_image(candidate.image))
            else:
                review_dir = args.review_dir / image_path.stem / field_name
                review_dir.mkdir(parents=True, exist_ok=True)
                cv2.imwrite(str(review_dir / "roi.png"), roi)
                cv2.imwrite(str(review_dir / "mask.png"), mask.binary)
                for idx, candidate in enumerate(candidates):
                    cv2.imwrite(str(review_dir / f"candidate_{idx}.png"), normalize_digit_image(candidate.image))

            report_rows.append(
                {
                    "image": str(image_path),
                    "field": field_name,
                    "group": group,
                    "expected": expected_text,
                    "visible": mask.visible,
                    "candidate_count": len(candidates),
                    "status": status,
                }
            )

    args.review_dir.mkdir(parents=True, exist_ok=True)
    report_path = args.review_dir / "collection_report.csv"
    with report_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=["image", "field", "group", "expected", "visible", "candidate_count", "status"],
        )
        writer.writeheader()
        writer.writerows(report_rows)
    print(f"Wrote {report_path}")
    print(f"Accepted fields: {sum(1 for row in report_rows if row['status'] == 'accepted')}/{len(report_rows)}")


def _parse_label(path: Path) -> Optional[dict[str, str]]:
    match = LABEL_RE.search(path.stem)
    return match.groupdict() if match else None


def _expected_fields(label: dict[str, str]) -> Iterable[tuple[str, str, str]]:
    side = "p1" if label["player"].upper() == "1P" else "p2"
    yield f"{side}_damage", label["damage"], "damage"
    yield f"{side}_combo_damage", label["combo"], "combo_damage"


def _clear_generated(template_dir: Path, review_dir: Path) -> None:
    for group in ("damage", "combo_damage", "default"):
        group_dir = template_dir / group
        if group_dir.exists():
            shutil.rmtree(group_dir)
    if review_dir.exists():
        shutil.rmtree(review_dir)


def _trim_candidates_for_label(candidates, expected_count: int):
    ordered = sorted(candidates, key=lambda item: item.rect.left)
    if not ordered:
        return ordered
    areas = sorted(item.rect.area for item in ordered)
    median_area = areas[len(areas) // 2]
    if ordered[0].rect.left <= 2 and ordered[0].rect.area > median_area * 1.4:
        ordered = ordered[1:]
    return ordered[:expected_count]


if __name__ == "__main__":
    main()
