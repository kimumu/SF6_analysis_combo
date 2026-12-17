from __future__ import annotations

import argparse
import logging
from pathlib import Path
from typing import List

import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sf6_analysis.hud_analyzer import HudAnalyzer
from sf6_analysis.hud_layout import load_layout
from sf6_analysis.video_analyzer import analyze_video


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Analyze Street Fighter 6 replay videos.")
    parser.add_argument(
        "--videos-dir",
        type=Path,
        default=Path("videos"),
        help="Directory that contains mp4 files to analyze.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("analysis"),
        help="Directory to store analysis outputs.",
    )
    parser.add_argument(
        "--template-dir",
        type=Path,
        default=Path("templates/sf6_hud_digits"),
        help="Directory that contains digit templates.",
    )
    parser.add_argument(
        "--layout-path",
        type=Path,
        default=None,
        help="Optional HUD layout JSON. Uses built-in 1080p replay layout when omitted.",
    )
    parser.add_argument(
        "--frame-stride",
        type=int,
        default=1,
        help="Process every Nth frame to reduce workload.",
    )
    parser.add_argument(
        "--max-frames",
        type=int,
        default=None,
        help="Optional cap for quick debug runs.",
    )
    parser.add_argument(
        "--debug-frame-step",
        type=int,
        default=0,
        help="Save ROI/debug images every N processed source frames. 0 disables debug images.",
    )
    return parser


def main() -> None:
    parser = build_arg_parser()
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    if not args.videos_dir.exists():
        raise SystemExit(f"Videos directory not found: {args.videos_dir}")

    video_paths: List[Path] = sorted(args.videos_dir.glob("*.mp4"))
    if not video_paths:
        logging.warning("No mp4 files found in %s", args.videos_dir)
        return

    if not args.template_dir.exists():
        logging.warning(
            "Template directory %s does not exist yet. Number fields will stay empty until templates are added.",
            args.template_dir,
        )

    layout = load_layout(args.layout_path)
    debug_dir = args.output_dir / "debug_frames" if args.debug_frame_step > 0 else None
    hud_analyzer = HudAnalyzer(
        layout=layout,
        template_dir=args.template_dir,
        debug_dir=debug_dir,
        debug_frame_step=args.debug_frame_step,
    )

    for video_path in video_paths:
        logging.info("Analyzing %s", video_path)
        try:
            analyze_video(
                video_path=video_path,
                output_dir=args.output_dir,
                hud_analyzer=hud_analyzer,
                frame_stride=max(1, args.frame_stride),
                max_frames=args.max_frames,
            )
        except Exception as exc:
            logging.exception("Failed to analyze %s: %s", video_path, exc)


if __name__ == "__main__":
    main()
