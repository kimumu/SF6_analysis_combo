from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any, Iterator

import av


@dataclass(frozen=True)
class FrameContext:
    video_frame_index: int
    pts: int | None
    time_base: Fraction | None
    pts_s: Fraction | None
    timestamp_s: Fraction | None
    delta_pts_s: Fraction | None
    segment_id: int
    boundary_reason: str
    timing_flags: tuple[str, ...]
    is_corrupt: bool
    frame_bgr: Any


class VideoInputError(ValueError):
    pass


class Timeline:
    """Track observed time only. No fps-based timestamps or image deduplication."""

    def __init__(self) -> None:
        self.first_valid_pts_s: Fraction | None = None
        self.previous: Fraction | None = None
        self.segment_id = 1

    def observe(self, index: int, pts: int | None, time_base: Fraction | None,
                image=None, corrupt: bool = False) -> FrameContext:
        valid_base = time_base is not None and time_base > 0
        seconds = pts * time_base if pts is not None and valid_base else None
        flags = []
        if pts is None:
            flags.append("missing_pts")
        if not valid_base:
            flags.append("missing_time_base")
        if self.first_valid_pts_s is None and seconds is not None:
            self.first_valid_pts_s = seconds
        delta = seconds - self.previous if seconds is not None and self.previous is not None else None
        if delta is not None and delta <= 0:
            flags.append("nonincreasing_pts")
        boundary = "video_start" if index == 0 else ""
        if index > 0 and (seconds is None or self.previous is None or (delta is not None and delta <= 0)):
            self.segment_id += 1
            boundary = "timing_discontinuity"
        timestamp = seconds - self.first_valid_pts_s if seconds is not None else None
        result = FrameContext(index, pts, time_base, seconds, timestamp, delta,
                              self.segment_id, boundary, tuple(flags), corrupt, image)
        self.previous = seconds
        return result


class VideoSource:
    def __init__(self, path: Path, stream_index: int = 0) -> None:
        self.path = path
        self.container = av.open(str(path))
        try:
            self.stream = next((s for s in self.container.streams if s.index == stream_index and s.type == "video"), None)
            if self.stream is None:
                raise VideoInputError(f"No video stream with container index {stream_index}")
            self.timeline = Timeline()
            self.decoded_images = 0
            self.selected_images = 0
            self.reached_eof = False
            self._used = False
            self.metadata = {
                "video_stream_index": self.stream.index,
                "width": self.stream.width, "height": self.stream.height,
                "codec": self.stream.codec_context.name,
                "reported_frame_count": self.stream.frames or None,
                "average_rate": str(self.stream.average_rate) if self.stream.average_rate else None,
                "time_base": str(self.stream.time_base) if self.stream.time_base else None,
                "pts_source": "pyav_decoded_frame.pts",
                "pts_origin": "unknown",
                "pts_provenance_note": "Decoder timestamps retained; container vs inferred provenance is not verified.",
            }
        except BaseException:
            self.container.close()
            raise

    def __enter__(self) -> VideoSource:
        return self

    def __exit__(self, *args) -> None:
        self.container.close()

    def frames(self, start: int = 0, end: int | None = None) -> Iterator[FrameContext]:
        if self._used:
            raise RuntimeError("VideoSource is single-use")
        self._used = True
        for index, frame in enumerate(self.container.decode(self.stream)):
            self.decoded_images += 1
            base = Fraction(frame.time_base) if frame.time_base is not None else None
            context = self.timeline.observe(index, frame.pts, base,
                                            frame.to_ndarray(format="bgr24") if index >= start else None,
                                            bool(frame.is_corrupt))
            if index >= start:
                self.selected_images += 1
                yield context
            if end is not None and index == end:
                return
        self.reached_eof = True
        if self.selected_images == 0:
            raise VideoInputError("Requested range contains no decoded images")
        if end is not None and self.decoded_images <= end:
            raise VideoInputError(f"Requested end {end} exceeds decoded end {self.decoded_images - 1}")
        reported = self.metadata["reported_frame_count"]
        if reported is not None and self.decoded_images != reported:
            raise VideoInputError(f"Decoded {self.decoded_images} images but container reports {reported}; possible truncated input")
