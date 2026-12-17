from __future__ import annotations

import csv
import json
from fractions import Fraction
from pathlib import Path

import av
import numpy as np
import pytest

from sf6_analysis.cli import main
from sf6_analysis.config import ConfigError, load_config
from sf6_analysis.io.export import RunWriter
from sf6_analysis.io.video_source import Timeline, VideoSource
from sf6_analysis.models import FRAME_COLUMNS, Observation
from sf6_analysis.pipeline import run_foundation
from sf6_analysis.provenance import file_hash


@pytest.fixture
def sample(tmp_path):
    """Known VFR times with a nonzero origin and identical images (no dedup)."""
    video = tmp_path / "sample.mkv"
    pts = [1000, 1017, 1035, 1068, 1100]
    with av.open(str(video), "w") as output:
        stream = output.add_stream("ffv1", rate=60)
        stream.width, stream.height, stream.pix_fmt = 16, 16, "yuv420p"
        stream.time_base = Fraction(1, 1000)
        stream.codec_context.time_base = Fraction(1, 1000)
        for time in pts:
            frame = av.VideoFrame.from_ndarray(np.zeros((16, 16, 3), dtype=np.uint8), format="rgb24")
            frame.pts, frame.time_base = time, Fraction(1, 1000)
            output.mux(stream.encode(frame))
        output.mux(stream.encode())
    cfg = {
        "config_version": "2.0", "example_only": False, "match_id": "test_match",
        "input": {"video": "sample.mkv"},
        "analysis": {"stage": "foundation", "recognizers": []},
        "output": {"root": "output"},
    }
    config_path = tmp_path / "run.json"
    config_path.write_text(json.dumps(cfg), encoding="utf-8")
    return video, pts, cfg, config_path


def configuration(sample, tmp_path):
    sample[3].write_text(json.dumps(sample[2]), encoding="utf-8")
    return load_config(sample[3], tmp_path)


def outputs(result):
    directory = Path(result["run_dir"])
    metadata = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
    tables = {}
    for name in RunWriter.TABLES:
        with (directory / metadata["files"][name]["path"]).open(encoding="utf-8", newline="") as handle:
            tables[name] = list(csv.DictReader(handle))
    return directory, metadata, tables


def test_pts_and_range_keep_original_origin(sample):
    with VideoSource(sample[0]) as source:
        frames = list(source.frames(2, 3))
        assert [f.video_frame_index for f in frames] == [2, 3]
        assert [f.pts_s for f in frames] == [Fraction(1035, 1000), Fraction(1068, 1000)]
        assert [f.timestamp_s for f in frames] == [Fraction(35, 1000), Fraction(68, 1000)]
        assert source.timeline.first_valid_pts_s == 1
        assert source.decoded_images == 4
        assert not source.reached_eof
        assert all(f.frame_bgr.shape == (16, 16, 3) for f in frames)


def test_missing_repeated_and_reversed_pts_are_not_filled():
    timeline = Timeline()
    frames = [timeline.observe(i, pts, Fraction(1, 1000))
              for i, pts in enumerate([-10, None, 20, 20, 19, 40])]
    assert frames[0].pts_s == Fraction(-1, 100)
    assert frames[1].pts_s is None and frames[1].timestamp_s is None
    assert frames[2].timestamp_s == Fraction(3, 100)
    assert frames[1].timing_flags == ("missing_pts",)
    assert [f.segment_id for f in frames] == [1, 2, 3, 4, 5, 5]
    assert frames[3].timing_flags == ("nonincreasing_pts",)
    assert frames[4].delta_pts_s == Fraction(-1, 1000)
    missing_base = timeline.observe(6, 80, None)
    assert missing_base.pts_s is None
    assert "missing_time_base" in missing_base.timing_flags


def test_first_valid_pts_is_origin_after_initial_missing():
    timeline = Timeline()
    assert timeline.observe(0, None, Fraction(1, 60)).timestamp_s is None
    assert timeline.observe(1, 20, Fraction(1, 60)).timestamp_s == 0


def test_missing_is_not_zero():
    with pytest.raises(ValueError):
        Observation(0, "p1", "hp_ratio", value=0)
    adopted = Observation(0, "p1", "hp_ratio", value=0, status="estimated", reason=None)
    assert adopted.value == 0


@pytest.mark.parametrize("section,key,value", [
    (None, "example_only", True), (None, "match_id", "../escape"),
    (None, "match_id", "CON"), (None, "config_version", "1.0"),
    ("analysis", "stage", "hud"), ("analysis", "stage", "combat"),
    ("analysis", "recognizers", ["hp"]), ("analysis", "frame_stride", 2),
    ("analysis", "frame_stride", True), ("analysis", "timestamp_source", "fps"),
    ("analysis", "imputation", {"enabled": True}),
    ("input", "manual_segments_file", "segments.csv"),
    ("input", "start_video_frame_index", -1), ("input", "video_stream_index", False),
    ("output", "overwrite", True), ("output", "debug_policy", "all"),
    (None, "hud_profile", "profiles/replay.json"), (None, "target_player_id", "p3"),
])
def test_invalid_or_unsupported_config_creates_no_output(sample, tmp_path, section, key, value):
    target = sample[2] if section is None else sample[2].setdefault(section, {})
    target[key] = value
    with pytest.raises(ConfigError):
        configuration(sample, tmp_path)
    assert not (tmp_path / "output").exists()


def test_complete_export_retains_all_images_and_no_invented_measurements(sample, tmp_path):
    result = run_foundation(configuration(sample, tmp_path))
    directory, metadata, tables = outputs(result)
    assert result["run_status"] == "complete"
    assert result["quality_status"] == "review"
    assert metadata["recognition_performed"] is False
    assert metadata["runtime"]["reached_eof"] is True
    assert len(tables["frames"]) == 5  # Identical pictures still get separate rows.
    assert list(tables["frames"][0]) == FRAME_COLUMNS
    assert len(FRAME_COLUMNS) == 45
    assert [r["pts"] for r in tables["frame_timing"]] == [str(p) for p in sample[1]]
    assert [float(r["timestamp_s"]) for r in tables["frames"]] == [0, .017, .035, .068, .100]
    assert all(r["p1_hp_estimate"] == r["game_frame_index"] == "" for r in tables["frames"])
    assert len(tables["observations"]) == 5 * 24
    assert all(r["value"] == "" and r["status"] == "missing" and r["reason"] == "unsupported"
               for r in tables["observations"])
    assert not list(directory.glob("*.partial"))
    assert tables["segments"][0]["start_video_frame_index"] == "0"
    assert tables["segments"][0]["end_video_frame_index"] == "4"
    for description in metadata["files"].values():
        assert file_hash(directory / description["path"]) == description["sha256"]


def test_range_output_has_local_row_numbers_but_global_source_indices(sample, tmp_path):
    sample[2]["input"].update(start_video_frame_index=2, end_video_frame_index=3)
    _, metadata, tables = outputs(run_foundation(configuration(sample, tmp_path)))
    assert [r["frame_number"] for r in tables["frames"]] == ["1", "2"]
    assert [r["video_frame_index"] for r in tables["frames"]] == ["2", "3"]
    assert float(tables["frames"][0]["timestamp_s"]) == .035
    assert metadata["completed_range"] == {"first": 2, "last": 3}


def test_debug_limit_remains_partial_and_rerun_does_not_overwrite(sample, tmp_path):
    config = configuration(sample, tmp_path)
    first = run_foundation(config, max_frames=2)
    directory, metadata, tables = outputs(first)
    saved_metadata = (directory / "metadata.json").read_bytes()
    second = run_foundation(config)
    assert first["run_status"] == "partial" and first["completion_reason"] == "debug_limit"
    assert len(tables["frames"]) == 2
    assert metadata["files"]["frames"]["path"] == "frames.csv.partial"
    assert second["run_id"] != first["run_id"] and second["frames"] == 5
    assert (directory / "metadata.json").read_bytes() == saved_metadata


@pytest.mark.parametrize("start,end,status,rows", [(0, 99, "partial", 5), (99, None, "failed", 0)])
def test_unavailable_range_is_not_success(sample, tmp_path, start, end, status, rows):
    sample[2]["input"].update(start_video_frame_index=start, end_video_frame_index=end)
    result = run_foundation(configuration(sample, tmp_path))
    assert result["run_status"] == status and result["frames"] == rows
    assert result["completion_reason"] == "processing_error"


@pytest.mark.parametrize("exception", [KeyboardInterrupt, RuntimeError])
def test_interrupted_or_failed_decode_preserves_joinable_partial_csvs(sample, tmp_path, exception):
    class InterruptedSource(VideoSource):
        def frames(self, start=0, end=None):
            for frame in super().frames(start, end):
                if frame.video_frame_index == 2:
                    raise exception("injected interruption")
                yield frame
    result = run_foundation(configuration(sample, tmp_path), source_factory=InterruptedSource)
    _, metadata, tables = outputs(result)
    assert result["run_status"] == "partial"
    assert result["interrupted"] is (exception is KeyboardInterrupt)
    assert len(tables["frames"]) == len(tables["frame_timing"]) == 2
    assert len(tables["observations"]) == 48
    assert metadata["error"]["type"] == exception.__name__


def test_interrupt_during_frame_write_rolls_back_all_three_tables(tmp_path, monkeypatch):
    writer = RunWriter(tmp_path, "rollback", {})
    timeline = Timeline()
    writer.write_frame(timeline.observe(0, 0, Fraction(1, 60)))
    original = writer._write
    def interrupt(table, row):
        original(table, row)
        if table == "observations":
            raise KeyboardInterrupt()
    monkeypatch.setattr(writer, "_write", interrupt)
    with pytest.raises(KeyboardInterrupt):
        writer.write_frame(timeline.observe(1, 1, Fraction(1, 60)))
    monkeypatch.setattr(writer, "_write", original)
    result = writer.finish("partial", "interrupted", None, {})
    _, _, tables = outputs(result)
    assert len(tables["frames"]) == len(tables["frame_timing"]) == 1
    assert len(tables["observations"]) == 24


def test_missing_and_reverse_timestamps_export_blank_values_and_segments(tmp_path):
    writer = RunWriter(tmp_path, "timing", {})
    timeline = Timeline()
    for i, pts in enumerate([10, None, 20, 19]):
        writer.write_frame(timeline.observe(i, pts, Fraction(1, 1000)))
    result = writer.finish("complete", "requested_range_decoded", None, {})
    _, _, tables = outputs(result)
    assert tables["frames"][1]["pts_s"] == tables["frames"][1]["timestamp_s"] == ""
    assert tables["frames"][1]["frame_quality"] == "warning"
    assert len(tables["segments"]) == 4


def test_invalid_stream_and_empty_file_fail_before_output(sample, tmp_path):
    sample[2]["input"]["video_stream_index"] = 12
    with pytest.raises(ValueError, match="No video stream"):
        run_foundation(configuration(sample, tmp_path))
    assert not (tmp_path / "output").exists()
    sample[2]["input"]["video_stream_index"] = 0
    sample[0].write_bytes(b"")
    with pytest.raises(av.error.FFmpegError):
        run_foundation(configuration(sample, tmp_path))
    assert not (tmp_path / "output").exists()


def test_cli_rejects_future_stages_and_reports_partial_exit(sample, tmp_path, capsys):
    args = ["analyze", "--config", str(sample[3]), "--project-root", str(tmp_path)]
    assert main(args + ["--stage", "combat"]) == 2
    assert "not implemented" in capsys.readouterr().err
    assert main(args + ["--max-frames", "1"]) == 3
    assert json.loads(capsys.readouterr().out)["run_status"] == "partial"
    assert main(["inspect", str(sample[0])]) == 0
    info = json.loads(capsys.readouterr().out)
    assert info["quality_status"] == "not_evaluated" and info["decoded"] is False


def test_interrupted_segment_transition_rolls_back_with_its_frame(tmp_path, monkeypatch):
    writer = RunWriter(tmp_path, "segment_rollback", {})
    timeline = Timeline()
    writer.write_frame(timeline.observe(0, 10, Fraction(1, 60)))
    original = writer._write
    def interrupt(table, row):
        original(table, row)
        if table == "segments":
            raise KeyboardInterrupt()
    monkeypatch.setattr(writer, "_write", interrupt)
    with pytest.raises(KeyboardInterrupt):
        writer.write_frame(timeline.observe(1, 9, Fraction(1, 60)))
    monkeypatch.setattr(writer, "_write", original)
    result = writer.finish("partial", "interrupted", None, {})
    _, _, tables = outputs(result)
    assert len(tables["frames"]) == 1 and len(tables["segments"]) == 1
    assert tables["segments"][0]["end_video_frame_index"] == "0"


def test_output_with_broken_segment_references_cannot_be_complete(tmp_path):
    writer = RunWriter(tmp_path, "invalid_segment", {})
    writer.write_frame(Timeline().observe(0, 0, Fraction(1, 60)))
    writer.current_segment["end_video_frame_index"] = 99
    result = writer.finish("complete", "requested_range_decoded", None, {})
    assert result["run_status"] == "failed"
    assert result["completion_reason"] == "output_validation_failed"
    assert (Path(result["run_dir"]) / "frames.csv.partial").exists()


def test_corrupt_decoded_image_is_retained_but_run_is_partial(sample, tmp_path):
    from dataclasses import replace
    class CorruptSource(VideoSource):
        def frames(self, start=0, end=None):
            for frame in super().frames(start, end):
                yield replace(frame, is_corrupt=frame.video_frame_index == 2)
    result = run_foundation(configuration(sample, tmp_path), source_factory=CorruptSource)
    _, _, tables = outputs(result)
    assert result["run_status"] == "partial" and result["completion_reason"] == "corrupt_images"
    assert len(tables["frames"]) == 5
    assert tables["frames"][2]["frame_quality"] == "invalid"


def test_config_and_pts_are_not_silently_accepted_in_invalid_forms(sample, tmp_path):
    sample[3].write_text('{"config_version":"2.0", "match_id": NaN}', encoding="utf-8")
    with pytest.raises(ConfigError, match="Non-finite"):
        load_config(sample[3], tmp_path)
    sample[2]["input"].update(start_video_frame_index=4, end_video_frame_index=2)
    with pytest.raises(ConfigError, match="must be >= start"):
        configuration(sample, tmp_path)
