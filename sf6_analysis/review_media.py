"""Create a smaller, local video for direct review. Never upload or bind this file to a review."""
from fractions import Fraction
from pathlib import Path
import json
import uuid

import av

from .io.export import write_json_atomic
from .provenance import file_hash


def make_proxy(source: Path, folder: Path, clip: dict) -> Path:
    """Use the original time axis and frame cadence, without audio or capture metadata."""
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / (clip["video_sha256"] + ".mp4")
    receipt = target.with_suffix(".json")
    if (target.is_file() and not target.is_symlink() and receipt.is_file() and not receipt.is_symlink()):
        try:
            if json.loads(receipt.read_text(encoding="utf-8"))["sha256"] == file_hash(target):
                return target
        except (OSError, ValueError, TypeError, KeyError):
            pass
    temporary = folder / (uuid.uuid4().hex + ".mp4")
    before = source.stat()
    try:
        with av.open(str(source), options={"protocol_whitelist": "file",
                     "format_whitelist": "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm"}) as src:
            video = src.streams.video[0]
            video.thread_type = "AUTO"
            scale = min(1, 1280 / video.width, 720 / video.height)
            origin = Fraction(src.start_time or 0, av.time_base)
            with av.open(str(temporary), "w", options={"movflags": "+faststart"}) as out:
                rate = video.average_rate or Fraction(60)
                stream = out.add_stream("libx264", rate=Fraction(rate.numerator, rate.denominator).limit_denominator(1001))
                stream.width = 2 * int(video.width * scale / 2)
                stream.height = 2 * int(video.height * scale / 2)
                stream.pix_fmt = "yuv420p"
                clock = Fraction(1, 90000)
                stream.codec_context.time_base = clock
                stream.options = {"preset": "veryfast", "crf": "21", "maxrate": "4200k", "bufsize": "8400k"}
                last = None
                for frame in src.decode(video):
                    if frame.pts is None:
                        raise ValueError("フレームの時刻がありません。元動画を確認してください。")
                    base = frame.time_base
                    pts = round((frame.pts * Fraction(base.numerator, base.denominator) - origin) / clock)
                    if last is not None and pts <= last:
                        raise ValueError("録画時刻が不連続です。元動画を確認してください。")
                    last = pts
                    scaled = frame.reformat(width=stream.width, height=stream.height, format=stream.pix_fmt)
                    scaled.pts, scaled.time_base = pts, clock
                    scaled.pict_type = av.video.frame.PictureType.NONE
                    out.mux(stream.encode(scaled))
                out.mux(stream.encode())
        after = source.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError("作成中に元動画が変更されました。")
        with av.open(str(temporary)) as check:
            if not check.duration or abs(check.duration / av.time_base - clip["duration_s"]) > .5:
                raise ValueError("元動画と解析用コピーの長さが一致しません。")
        temporary.replace(target)
        write_json_atomic(receipt, {"sha256": file_hash(target)})
        return target
    finally:
        temporary.unlink(missing_ok=True)
