from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np

DEFAULT_LABELS = ["p1_damage", "p1_combo", "p2_damage", "p2_combo"]


@dataclass
class ROI:
    left: int
    top: int
    right: int
    bottom: int

    def clamp(self, width: int, height: int) -> "ROI":
        left = max(0, min(self.left, width - 1))
        right = max(0, min(self.right, width - 1))
        top = max(0, min(self.top, height - 1))
        bottom = max(0, min(self.bottom, height - 1))
        left, right = sorted((left, right))
        top, bottom = sorted((top, bottom))
        return ROI(left=left, top=top, right=right, bottom=bottom)

    def to_normalized(self, width: int, height: int) -> Dict[str, float]:
        return {
            "x_start": self.left / width,
            "x_end": self.right / width,
            "y_start": self.top / height,
            "y_end": self.bottom / height,
        }

    def to_pixel_dict(self) -> Dict[str, int]:
        return {"left": self.left, "top": self.top, "right": self.right, "bottom": self.bottom}


class ROISelector:
    def __init__(
        self,
        cap: cv2.VideoCapture,
        video_path: Path,
        labels: List[str],
        frame_step: int,
        output_json: Path,
    ) -> None:
        self.cap = cap
        self.video_path = video_path
        self.labels = labels
        self.frame_step = max(1, frame_step)
        self.output_json = output_json

        self.total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        self.width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        self.height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        self.fps = cap.get(cv2.CAP_PROP_FPS) or 0.0

        self.frame_index = 0
        self.frame: Optional[np.ndarray] = None
        self.display_frame: Optional[np.ndarray] = None

        self.current_label_index = 0
        self.rois: Dict[str, ROI] = {}

        self.drawing = False
        self.start_point: Optional[Tuple[int, int]] = None
        self.active_rect: Optional[ROI] = None

    def run(self) -> None:
        cv2.namedWindow("ROI Selector", cv2.WINDOW_NORMAL)
        cv2.setMouseCallback("ROI Selector", self._on_mouse)
        self._load_frame(self.frame_index)
        self._print_help()

        while True:
            if self.display_frame is None:
                break

            cv2.imshow("ROI Selector", self.display_frame)
            key = cv2.waitKey(20) & 0xFF
            if key == 0xFF:
                continue

            if key in (ord("q"), 27):  # q or ESC
                break
            elif key == ord("h"):
                self._print_help()
            elif key == ord("s"):
                self._save_config()
            elif key == ord("c"):
                self._clear_current()
            elif key == ord("r"):
                self.rois.clear()
                print("All ROIs cleared.")
                self._refresh_display()
            elif key == ord("n"):
                self._step_frames(self.frame_step)
            elif key == ord("p"):
                self._step_frames(-self.frame_step)
            elif key == ord("f"):
                self._jump_to_frame(self.frame_index + 50)
            elif key == ord("b"):
                self._jump_to_frame(self.frame_index - 50)
            elif key == ord(" "):
                self._step_frames(1)
            elif key == ord("H"):
                self._jump_to_frame(0)
            elif key == ord("E"):
                self._jump_to_frame(self.total_frames - 1)
            elif key in range(ord("1"), ord("9")):
                idx = key - ord("1")
                if 0 <= idx < len(self.labels):
                    self.current_label_index = idx
                    print(f"Switched to label: {self.current_label}")
                    self._refresh_display()
            else:
                continue

        cv2.destroyAllWindows()

    @property
    def current_label(self) -> str:
        return self.labels[self.current_label_index]

    def _on_mouse(self, event: int, x: int, y: int, flags: int, param) -> None:
        if self.frame is None:
            return

        if event == cv2.EVENT_LBUTTONDOWN:
            self.drawing = True
            self.start_point = (x, y)
            self.active_rect = None
        elif event == cv2.EVENT_MOUSEMOVE and self.drawing and self.start_point:
            rect = ROI(self.start_point[0], self.start_point[1], x, y).clamp(self.width, self.height)
            self.active_rect = rect
            self._refresh_display(temp_rect=rect)
        elif event == cv2.EVENT_LBUTTONUP and self.drawing and self.start_point:
            self.drawing = False
            rect = ROI(self.start_point[0], self.start_point[1], x, y).clamp(self.width, self.height)
            self.rois[self.current_label] = rect
            print(
                f"Set ROI for {self.current_label}: "
                f"left={rect.left}, top={rect.top}, right={rect.right}, bottom={rect.bottom}"
            )
            self.active_rect = None
            self._refresh_display()

    def _load_frame(self, index: int) -> None:
        index = max(0, min(index, self.total_frames - 1))
        self.cap.set(cv2.CAP_PROP_POS_FRAMES, index)
        success, frame = self.cap.read()
        if not success:
            print(f"Failed to load frame {index}.")
            return
        self.frame_index = index
        self.frame = frame
        self._refresh_display()
        timestamp = self.frame_index / self.fps if self.fps > 0 else 0.0
        print(f"Loaded frame {self.frame_index}/{self.total_frames - 1} (t={timestamp:.2f}s)")

    def _refresh_display(self, temp_rect: Optional[ROI] = None) -> None:
        if self.frame is None:
            return

        display = self.frame.copy()
        overlay = display.copy()

        # Draw existing ROIs.
        for label, roi in self.rois.items():
            color = (0, 255, 0) if label == self.current_label else (255, 0, 0)
            cv2.rectangle(overlay, (roi.left, roi.top), (roi.right, roi.bottom), color, 2)
            cv2.putText(
                overlay,
                label,
                (roi.left, max(roi.top - 5, 10)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.6,
                color,
                1,
                cv2.LINE_AA,
            )

        if temp_rect is not None:
            cv2.rectangle(overlay, (temp_rect.left, temp_rect.top), (temp_rect.right, temp_rect.bottom), (0, 255, 255), 1)

        alpha = 0.5
        cv2.addWeighted(overlay, alpha, display, 1 - alpha, 0, display)

        info_lines = [
            f"Label [{self.current_label_index + 1}/{len(self.labels)}]: {self.current_label}",
            "Mouse: drag to set ROI | n/p: +/- frame | space: next frame",
            "1-9: switch label | c: clear label | r: reset all",
            "s: save JSON | q/Esc: exit | h: help",
        ]
        y0 = 25
        for line in info_lines:
            cv2.putText(display, line, (10, y0), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1, cv2.LINE_AA)
            y0 += 22

        self.display_frame = display

    def _step_frames(self, delta: int) -> None:
        new_index = self.frame_index + delta
        self._load_frame(new_index)

    def _jump_to_frame(self, index: int) -> None:
        self._load_frame(index)

    def _clear_current(self) -> None:
        label = self.current_label
        if label in self.rois:
            del self.rois[label]
            print(f"Cleared ROI for {label}")
        else:
            print(f"No ROI set for {label}")
        self._refresh_display()

    def _save_config(self) -> None:
        if not self.rois:
            print("No ROIs to save.")
            return

        data = {
            "video": str(self.video_path),
            "frame_index": self.frame_index,
            "frame_width": self.width,
            "frame_height": self.height,
            "fps": self.fps,
            "rois": {},
        }

        for label, roi in self.rois.items():
            data["rois"][label] = {
                "pixels": roi.to_pixel_dict(),
                "normalized": roi.to_normalized(self.width, self.height),
            }

        self.output_json.parent.mkdir(parents=True, exist_ok=True)
        with self.output_json.open("w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        print(f"Saved ROI config to {self.output_json}")

    @staticmethod
    def _print_help() -> None:
        help_text = """
ROI Selector Controls
---------------------
Mouse drag       : Draw ROI for current label
1-9              : Switch label slot
Space / n / p    : Advance / go back frames (space = +1, n = +step, p = -step)
f / b            : Jump +/-50 frames
H / E            : Jump to head / end of video
c                : Clear ROI for current label
r                : Reset all ROIs
s                : Save ROIs to JSON
h                : Print this help
q or Esc         : Quit
"""
        print(help_text)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Interactive ROI selector for SF6 HUD.")
    parser.add_argument("video", type=Path, help="Path to the target video file.")
    parser.add_argument(
        "--labels",
        type=str,
        nargs="+",
        default=DEFAULT_LABELS,
        help="Labels to annotate (default: %(default)s).",
    )
    parser.add_argument("--frame-step", type=int, default=5, help="Frame step for n/p navigation (default: 5).")
    parser.add_argument(
        "--output-json",
        type=Path,
        default=Path("analysis/user_rois.json"),
        help="Destination JSON file for saving ROIs.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    cap = cv2.VideoCapture(str(args.video))
    if not cap.isOpened():
        raise SystemExit(f"Failed to open video: {args.video}")

    selector = ROISelector(
        cap=cap,
        video_path=args.video,
        labels=args.labels,
        frame_step=args.frame_step,
        output_json=args.output_json,
    )
    selector.run()


if __name__ == "__main__":
    main()
