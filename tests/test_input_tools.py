from dataclasses import replace
from fractions import Fraction
from pathlib import Path
import csv
import json

import av
import cv2
import numpy as np
import pytest

from sf6_analysis.calibration import calibrate, save_png
from sf6_analysis.capture.quality import inspect_video
from sf6_analysis.cli import main
from sf6_analysis.config import load_config
from sf6_analysis.io.video_source import Timeline, VideoSource
from sf6_analysis.pipeline import run_foundation
from sf6_analysis.profiles import load_profile
from sf6_analysis.provenance import file_hash
from sf6_analysis.scene import ManualSegments, SceneManager


@pytest.fixture
def inputs(tmp_path):
    video = tmp_path / "clip.mkv"
    image = np.random.default_rng(7).integers(20, 220, (16, 16, 3), dtype=np.uint8)
    with av.open(str(video), "w") as container:
        stream = container.add_stream("ffv1", rate=60)
        stream.width, stream.height, stream.pix_fmt = 16, 16, "yuv420p"
        stream.time_base = stream.codec_context.time_base = Fraction(1, 1000)
        for pts in (1000, 1017, 1033, 1050, 1067):
            frame = av.VideoFrame.from_ndarray(image, format="bgr24")
            frame.pts, frame.time_base = pts, Fraction(1, 1000)
            container.mux(stream.encode(frame))
        container.mux(stream.encode())
    profile = {"schema_version": "1.0", "profile_id": "test", "profile_version": "1",
               "base_resolution": [16, 16], "allow_uniform_scaling": False,
               "fields": {"p1_hp": {"rect": [0, 0, 8, 8]}}, "anchors": []}
    profile_path = tmp_path / "profile.json"
    profile_path.write_text(json.dumps(profile), encoding="utf-8")
    config = {"config_version": "2.0", "match_id": "scene_test", "input": {"video": "clip.mkv"},
              "analysis": {"stage": "foundation"}, "output": {"root": "runs"}}
    return video, profile, profile_path, config


def profile_from(inputs):
    inputs[2].write_text(json.dumps(inputs[1]), encoding="utf-8")
    return load_profile(inputs[2])


def add_anchor(inputs, tmp_path, phase=None, name="anchor"):
    with VideoSource(inputs[0]) as source:
        image = next(source.frames()).frame_bgr
    save_png(tmp_path / f"{name}.png", image[:8, :8])
    inputs[1]["anchors"].append({"id": name, "rect": [0, 0, 8, 8], "template": f"{name}.png", "min_score": .9, "phase": phase})
    return image


@pytest.mark.parametrize("rect", [[0, 0, 1, 8], [0, 0, 17, 8], [-1, 0, 8, 8], [8, 0, 4, 8], [True, 0, 8, 8]])
def test_bad_rois_are_rejected_without_clamping(inputs, rect):
    inputs[1]["fields"]["p1_hp"]["rect"] = rect
    with pytest.raises(ValueError):
        profile_from(inputs)


def test_scaling_is_explicit_and_preserves_aspect_and_minimum(inputs):
    profile = profile_from(inputs)
    with pytest.raises(ValueError):
        profile.locate(32, 32)
    inputs[1]["allow_uniform_scaling"] = True
    profile = profile_from(inputs)
    assert profile.locate(32, 32)["p1_hp"].to_tuple() == (0, 0, 16, 16)
    with pytest.raises(ValueError):
        profile.locate(32, 16)
    with pytest.raises(ValueError):
        profile.locate(4, 4)


def test_geometry_does_not_claim_hud_presence(inputs, tmp_path):
    profile = profile_from(inputs)
    unknown = profile.inspect(np.zeros((16, 16, 3), dtype=np.uint8))
    assert unknown["geometry_valid"] and unknown["hud_status"] == "unknown"
    image = add_anchor(inputs, tmp_path)
    profile = profile_from(inputs)
    assert profile.inspect(image)["hud_status"] == "present"
    assert profile.inspect(np.zeros_like(image))["hud_status"] == "mismatch"
    save_png(tmp_path / "anchor.png", np.zeros((8, 8, 3), dtype=np.uint8))
    with pytest.raises(ValueError, match="nonconstant"):
        profile_from(inputs)


def test_conflicting_phase_anchors_stay_unknown(inputs, tmp_path):
    image = add_anchor(inputs, tmp_path, "intro", "intro_label")
    assert profile_from(inputs).inspect(image)["phase"] == "intro"
    add_anchor(inputs, tmp_path, "round_end", "end_label")
    result = profile_from(inputs).inspect(image)
    assert result["phase"] == "unknown" and result["reason"] == "phase_ambiguous"


def test_full_inspection_measures_quantized_60fps_but_obs_remains_unknown(inputs, tmp_path):
    report = inspect_video(inputs[0], tmp_path / "quality.json", profile_from(inputs), (16, 16))
    assert report["complete"] and report["counts"]["images"] == 5
    assert report["checks"]["timing"]["status"] == "pass"
    assert report["checks"]["decode"]["status"] == "pass"
    assert report["checks"]["obs_statistics"]["status"] == "review"
    assert report["checks"]["hud_presence"]["status"] == "review"
    assert report["quality_status"] == "review" and report["game_frame_coverage"] == "unverified"
    with pytest.raises(ValueError, match="already exists"):
        inspect_video(inputs[0], tmp_path / "quality.json")


def test_inspection_bad_cadence_size_and_limit_are_reported(inputs, tmp_path):
    report = inspect_video(inputs[0], tmp_path / "cadence.json", expected_size=(1920, 1080), expected_fps=Fraction(30))
    assert report["quality_status"] == "fail"
    assert report["counts"]["cadence_mismatch"] == 4
    assert report["counts"]["resolution_mismatch"] == 5
    report = inspect_video(inputs[0], tmp_path / "partial.json", expected_size=(16, 16), max_frames=2)
    assert not report["complete"] and report["counts"]["images"] == 2
    assert report["checks"]["decode"]["status"] == "review"


def test_coarse_clock_does_not_hide_30fps_as_60fps(inputs, tmp_path):
    class ThirtyFps(VideoSource):
        def frames(self, *args, **kwargs):
            for frame in super().frames(*args, **kwargs):
                i = frame.video_frame_index
                yield replace(frame, pts=i, time_base=Fraction(1, 30), pts_s=Fraction(i, 30),
                              timestamp_s=Fraction(i, 30), delta_pts_s=Fraction(1, 30) if i else None)
    report = inspect_video(inputs[0], tmp_path / "coarse_clock.json", expected_size=(16, 16), source_factory=ThirtyFps)
    assert report["counts"]["cadence_mismatch"] == 4
    assert report["checks"]["timing"]["status"] == "review"


def test_inspection_corruption_and_interrupt_save_reports(inputs, tmp_path):
    class Corrupt(VideoSource):
        def frames(self, *args, **kwargs):
            for frame in super().frames(*args, **kwargs):
                yield replace(frame, is_corrupt=True)
    report = inspect_video(inputs[0], tmp_path / "corrupt.json", expected_size=(16, 16), source_factory=Corrupt)
    assert report["quality_status"] == "fail" and report["counts"]["corrupt_images"] == 5
    class Interrupted(VideoSource):
        def frames(self, *args, **kwargs):
            for frame in super().frames(*args, **kwargs):
                if frame.video_frame_index == 2:
                    raise KeyboardInterrupt()
                yield frame
    report = inspect_video(inputs[0], tmp_path / "interrupt.json", expected_size=(16, 16), source_factory=Interrupted)
    assert report["interrupted"] and not report["complete"] and report["counts"]["images"] == 2


def test_calibration_produces_editable_profile_previews_and_crops(inputs, tmp_path):
    output = tmp_path / "calibration"
    report = calibrate(inputs[0], profile_from(inputs), output, [0, 3])
    assert report["status"] == "complete" and report["human_review_required"]
    assert len(report["frames"]) == 2
    crop = cv2.imread(str(output / "frame_00000000/p1_hp.png"))
    assert crop.shape[:2] == (8, 8)
    assert (output / "frame_00000003/overlay.png").is_file()
    assert load_profile(output / "profile.json").width == 16
    with pytest.raises(ValueError, match="exists"):
        calibrate(inputs[0], profile_from(inputs), output, [0])
    missing = calibrate(inputs[0], profile_from(inputs), tmp_path / "missing", [0, 99])
    assert missing["status"] == "partial" and len(missing["frames"]) == 1


def manual_file(tmp_path, video, ranges, boundaries=None):
    path = tmp_path / "segments.json"
    path.write_text(json.dumps({"schema_version": "1.0", "video_sha256": file_hash(video),
                               "ranges": ranges, "boundaries": boundaries or []}), encoding="utf-8")
    return path


def test_manual_labels_gaps_and_boundaries_join_all_csvs(inputs, tmp_path):
    manual = manual_file(tmp_path, inputs[0], [{"start_video_frame_index": 1, "end_video_frame_index": 2,
                                               "round_id": 1, "phase": "playing"}],
                         [{"video_frame_index": 4, "reason": "replay_seek"}])
    config = inputs[3]
    config["input"]["manual_segments_file"] = str(manual)
    config["hud_profile"] = str(inputs[2])
    path = tmp_path / "run.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    result = run_foundation(load_config(path, tmp_path))
    assert result["run_status"] == "complete"
    directory = Path(result["run_dir"])
    with (directory / "frames.csv").open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert [r["round_id"] for r in rows] == ["", "1", "1", "", ""]
    assert [r["phase"] for r in rows] == ["unknown", "playing", "playing", "unknown", "unknown"]
    with (directory / "frame_timing.csv").open(newline="", encoding="utf-8") as f:
        assert [r["segment_id"] for r in csv.DictReader(f)] == ["1", "2", "2", "3", "4"]
    with (directory / "scene_observations.csv").open(newline="", encoding="utf-8") as f:
        scenes = list(csv.DictReader(f))
    assert len(scenes) == 5 and scenes[1]["method"] == "manual"
    metadata = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["manual_segments"]["sha256"] == file_hash(manual)
    # New run state must not inherit labels/rounds from the previous video's end.
    result2 = run_foundation(load_config(path, tmp_path))
    with (Path(result2["run_dir"]) / "frames.csv").open(newline="", encoding="utf-8") as f:
        assert next(csv.DictReader(f))["round_id"] == ""


def test_annotations_reject_wrong_source_overlaps_and_invalid_round(inputs, tmp_path):
    path = manual_file(tmp_path, inputs[0], [])
    with pytest.raises(ValueError, match="video_sha256"):
        ManualSegments(path, "0" * 64)
    path = manual_file(tmp_path, inputs[0], [{"start_video_frame_index": 0, "end_video_frame_index": 3},
                                            {"start_video_frame_index": 3, "end_video_frame_index": 4}])
    with pytest.raises(ValueError, match="disjoint"):
        ManualSegments(path, file_hash(inputs[0]))
    path = manual_file(tmp_path, inputs[0], [{"start_video_frame_index": 0, "end_video_frame_index": 3, "round_id": True}])
    with pytest.raises(ValueError):
        ManualSegments(path, file_hash(inputs[0]))


def test_visual_cut_and_black_frames_are_candidates_not_rounds():
    timeline, manager = Timeline(), SceneManager()
    first = manager.apply(timeline.observe(0, 0, Fraction(1, 60), np.zeros((16, 16, 3), dtype=np.uint8)))
    second = manager.apply(timeline.observe(1, 1, Fraction(1, 60), np.full((16, 16, 3), 255, dtype=np.uint8)))
    assert "black_frame_candidate" in first.scene_flags
    assert "scene_change_candidate" in second.scene_flags
    assert first.segment_id == second.segment_id and first.round_id is second.round_id is None
    assert first.phase == second.phase == "unknown"


def test_cli_full_inspection_and_calibration(inputs, tmp_path, capsys):
    assert main(["inspect", str(inputs[0]), "--full", "--expected-size", "16x16",
                 "--output", str(tmp_path / "cli.json")]) == 0
    assert json.loads(capsys.readouterr().out)["complete"]
    assert main(["calibrate", str(inputs[0]), "--profile", str(inputs[2]), "--frames", "0,2",
                 "--output", str(tmp_path / "cli_calibration")]) == 0
    assert json.loads(capsys.readouterr().out)["frames"] == 2


def test_manual_and_timing_boundaries_combine_without_losing_annotation(inputs, tmp_path):
    path = manual_file(tmp_path, inputs[0], [{"start_video_frame_index": 0, "end_video_frame_index": 3,
                                            "round_id": 2, "phase": "playing"}],
                       [{"video_frame_index": 1, "reason": "cut"}])
    manager = SceneManager(ManualSegments(path, file_hash(inputs[0])))
    timeline = Timeline()
    first = manager.apply(timeline.observe(0, 10, Fraction(1, 60)))
    second = manager.apply(timeline.observe(1, 9, Fraction(1, 60)))
    assert second.segment_id == first.segment_id + 1
    assert "timing_discontinuity" in second.boundary_reason and "cut" in second.boundary_reason
    assert second.boundary_source == "mixed" and second.round_id == 2


def test_manual_extent_and_typo_are_rejected(inputs, tmp_path):
    path = manual_file(tmp_path, inputs[0], [{"start_video_frame_index": 0, "end_video_frame_index": 99}])
    with pytest.raises(ValueError, match="beyond"):
        ManualSegments(path, file_hash(inputs[0])).validate_extent(5)
    path = manual_file(tmp_path, inputs[0], [{"start_video_frame_index": 0, "end_video_frame_index": 4, "roudn_id": 1}])
    with pytest.raises(ValueError, match="Unknown manual-range"):
        ManualSegments(path, file_hash(inputs[0]))


def test_calibration_copies_templates_so_profile_stays_usable(inputs, tmp_path):
    add_anchor(inputs, tmp_path)
    output = tmp_path / "portable_calibration"
    result = calibrate(inputs[0], profile_from(inputs), output, [0])
    assert result["status"] == "complete"
    copied = load_profile(output / "profile.json")
    assert copied.anchors[0]["path"].parent == output


def test_inspection_unknown_time_does_not_invent_static_duration(inputs, tmp_path):
    class NoTimes(VideoSource):
        def frames(self, *args, **kwargs):
            for frame in super().frames(*args, **kwargs):
                yield replace(frame, pts=None, pts_s=None, timestamp_s=None, delta_pts_s=None, timing_flags=("missing_pts",))
    report = inspect_video(inputs[0], tmp_path / "no_times.json", expected_size=(16, 16), source_factory=NoTimes)
    assert report["counts"]["missing_pts"] == 5
    assert report["positive_intervals"]["count"] == 0
    assert report["longest_static_candidate_s"] == 0
    assert report["checks"]["timing"]["status"] == "review"
