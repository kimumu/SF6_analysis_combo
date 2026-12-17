"""Record one replay from My Replays > Self. All recording stays on this PC."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime
import json
import shutil
import subprocess
import sys
import time
import uuid

import av

from ..review_batch import AUTO_REPLAYS as OUTPUT
from .replay_screen import (MatchWatch, OPEN_LATEST, PLAY, SIZE, date_strips,
                            first_row, has_hud, matches_detail, replay_ended)


def log(message):
    print(message, flush=True)


def game_window(windows):
    targets = [w for w in windows if w.title == "Street Fighter 6"
               and (w.process_name or "").casefold() == "streetfighter6.exe"
               and w.is_visible and not w.is_minimized and not w.capture_excluded]
    if len(targets) != 1:
        raise RuntimeError("SF6のウィンドウを1つだけ表示してください。")
    return targets[0]


@contextmanager
def exclusive(folder):
    import msvcrt
    folder.mkdir(exist_ok=True, parents=True)
    with (folder / "record.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError("録画処理がすでに実行中です。") from exc
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def select_replay(cap, press, assisted):
    deadline = time.monotonic() + 22
    previous = None
    while True:
        image = cap.grab(new_only=True).data
        current = date_strips(image) if first_row(image) else None
        if current is not None and previous is not None and all(
                similar(a, b) for a, b in zip(current, previous)):
            break
        previous = current
        if time.monotonic() > deadline:
            raise RuntimeError("マイリプレイの「自分」を開き、一覧の先頭を表示してください。")
        time.sleep(.18)
    strips = current
    press(OPEN_LATEST)
    start = last_press = time.monotonic()
    hits = 0
    while time.monotonic() - start < (90 if assisted else 14):
        image = cap.grab(new_only=True).data
        if matches_detail(image, strips):
            hits += 1
            if hits >= 3:
                log("先頭の試合と詳細の日付・時刻が一致しました。")
                return strips
        else:
            hits = 0
        if not assisted and time.monotonic() - last_press > 2 and first_row(image):
            active = date_strips(image)
            if all(similar(x, y) for x, y in zip(strips, active)):
                press(OPEN_LATEST)
                last_press = time.monotonic()
        time.sleep(.12)
    raise RuntimeError("先頭の試合と詳細の日時を照合できず、再生前に停止しました。")


def similar(a, b):
    import cv2
    return cv2.matchTemplate(a, b, cv2.TM_CCOEFF_NORMED)[0, 0] > .91


def finish(raw, dest, ffmpeg, watch):
    # Seek to the preceding keyframe, keeping the introduction and the victory.
    start = max(0, watch.first - 5)
    end = min(watch.menu_since + .1, watch.last + 7)
    part = raw.with_suffix(".mp4")
    subprocess.run([ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-n",
                    "-ss", f"{start:.3f}", "-i", str(raw), "-t", f"{end - start:.3f}",
                    "-map", "0:v:0", "-map", "0:a?", "-c", "copy", "-movflags", "+faststart",
                    str(part)], check=True, timeout=120)
    with av.open(str(part)) as video:
        stream = video.streams.video[0]
        seconds = (video.duration or 0) / av.time_base
        if (stream.width != 1920 or stream.height != 1080 or seconds < end - start - 1
                or not stream.average_rate or abs(float(stream.average_rate) - 60) > .1):
            raise RuntimeError("保存したMP4の長さ・映像形式の検証に失敗しました。")
        for at in (0, seconds / 2, seconds - 1):
            video.seek(int(at * av.time_base))
            if next(video.decode(stream), None) is None:
                raise RuntimeError("保存したMP4を再生できません。")
    if dest.exists() or dest.with_suffix(".json").exists():
        raise FileExistsError(dest)
    part.rename(dest)
    return seconds


class Monitor:
    def __init__(self, strips):
        self.watch = MatchWatch()
        self.strips = strips
        self.last_sample = -1
        self.play_ready = 0
        self.detail = False
        self.error = None

    def frame(self, frame):
        now = frame.timestamp_ns * 1e-9
        if now < self.last_sample + .12:
            return
        self.last_sample = now
        try:
            image = frame.data
            if image.shape[:2] != SIZE:
                raise RuntimeError("録画中にサイズが変わりました。")
            self.detail = self.watch.first is None and matches_detail(image, self.strips)
            self.play_ready = self.play_ready + 1 if self.detail else 0
            self.watch.update(now, has_hud(image),
                              self.watch.last is not None and replay_ended(image))
        except Exception as error:
            self.error = error


def follow(rec, monitor, press, assisted, folder):
    began = time.monotonic()
    last_report = -10
    sent = 0
    last_press = -10
    announced = False
    while True:
        age = time.monotonic() - began
        if rec.error or monitor.error:
            raise rec.error or monitor.error
        if rec.state.value != "recording":
            raise RuntimeError(f"録画停止 {rec.state.value}")
        if age > 735 or age - monitor.last_sample > 10:
            raise RuntimeError("SF6の新しい映像を取得できません。")
        if monitor.play_ready >= 3 and (sent == 0 or not assisted) and age - last_press > 2 and sent < 4:
            press(PLAY)
            last_press = age
            sent += 1
        if not sent and age > 8:
            raise RuntimeError("録画開始直前の試合詳細が一致しません。")
        if not assisted and sent >= 4 and monitor.detail and age - last_press > 3:
            raise RuntimeError("再生ボタンが反応しません。SF6を前面にしてやり直してください。")
        watch = monitor.watch
        if watch.first is not None and not announced:
            log(f"試合開始を確認しました（録画の {watch.first:.1f} 秒地点）。")
            announced = True
        if age - last_report >= 10:
            if shutil.disk_usage(folder).free < 1024**3:
                raise RuntimeError("空き容量が少ないため録画を中止しました。")
            hud = "待機中" if watch.last is None else f"{watch.last:.1f}秒"
            log(f"録画 {age:.0f}秒 / 試合表示 {hud} / {rec.stats.video.frames_encoded} frames")
            last_report = age
        if watch.reason:
            return
        time.sleep(.12)


def capture(assisted):
    import capturekit as ck
    import imageio_ffmpeg

    scratch = OUTPUT / "_recording"
    with exclusive(scratch):
        if shutil.disk_usage(OUTPUT).free < 5 * 1024**3:
            raise RuntimeError("録画先に5GB以上の空きが必要です。")
        window = game_window(ck.list_windows())
        source = ck.WindowSource(window, client_area_only=True)
        if assisted:
            def press(point):
                log(f"COMPUTER_USE {window.handle} {point[0]} {point[1]}")
        else:
            from .replay_menu import Menu
            menu = Menu(window)
            menu.focus()
            press = menu.click

        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        log("マイリプレイ → 自分 → 一覧の先頭を確認しています。")
        with ck.ScreenCapture(source) as cap:
            strips = select_replay(cap, press, assisted)

        stamp = datetime.now().strftime("%Y-%m-%d %H-%M-%S") + "-" + uuid.uuid4().hex[:6]
        raw = scratch / (stamp + ".mkv")
        dest = OUTPUT / ("SF6 " + stamp + ".mp4")
        tracker = Monitor(strips)
        audio = [ck.ProcessAudioSource.for_window(window)] if sys.getwindowsversion().build >= 20348 else []
        log("SF6の音声のみ録音します。" if audio else "この環境では映像のみ録画します。")
        config = ck.RecordingConfig(fps=60, encoder=ck.EncoderConfig(
            ffmpeg_path=ffmpeg, quality=18, keyframe_interval_s=1.0))
        rec = ck.Recorder(source, audio, raw, config, on_video_frame=tracker.frame)
        log(f"一時ファイル {raw}")
        rec.start()
        try:
            follow(rec, tracker, press, assisted, scratch)
        finally:
            result = rec.stop()
        if result.error:
            raise result.error
        watch = tracker.watch
        if watch.reason != "replay_menu":
            raise RuntimeError(f"試合の開始と終了を確認できませんでした ({watch.reason})。")
        info = result.stats.video
        if info.target_lost or info.frames_encoded < 1:
            raise RuntimeError("ウィンドウが閉じられたため録画を完了できません。")
        duration = finish(raw, dest, ffmpeg, watch)
        report = dict(video=dest.name, audio=bool(audio), duration_s=duration,
                      first_hud_s=watch.first, last_hud_s=watch.last, reason=watch.reason,
                      menu_s=watch.menu_since,
                      fps=60, encoder=info.encoder, frames=info.frames_encoded,
                      dropped=info.frames_dropped, duplicated=info.frames_duplicated)
        dest.with_suffix(".json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        log(f"保存完了 {dest} ({duration:.1f}秒)")
        log(json.dumps(report))
        raw.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--computer-use", action="store_true", help="Use the Codex Computer Use driver")
    args = parser.parse_args()
    try:
        if sys.platform == "win32" and not args.computer_use:
            import ctypes
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        capture(args.computer_use)
    except (Exception, KeyboardInterrupt) as error:
        log(f"停止しました。{error or '中断'}")
        log(f"録画開始後の一時ファイルは {OUTPUT / '_recording'} に残ります。")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
