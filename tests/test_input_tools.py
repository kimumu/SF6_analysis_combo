from dataclasses import replace
from fractions import Fraction
import json

import av
import cv2
import numpy as np
import pytest

from sf6_analysis.calibration import calibrate, save_png
from sf6_analysis.capture.quality import inspect_video
from sf6_analysis.capture.register import register_video
from sf6_analysis.capture.setup import capture_check, inspect_obs_profile
from sf6_analysis.cli import main
from sf6_analysis.io.video_source import VideoSource
from sf6_analysis.profiles import load_profile
from sf6_analysis.provenance import file_hash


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
    return video, profile, profile_path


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


def test_cli_full_inspection_and_calibration(inputs, tmp_path, capsys):
    assert main(["inspect", str(inputs[0]), "--full", "--expected-size", "16x16",
                 "--output", str(tmp_path / "cli.json")]) == 0
    assert json.loads(capsys.readouterr().out)["complete"]
    assert main(["calibrate", str(inputs[0]), "--profile", str(inputs[2]), "--frames", "0,2",
                 "--output", str(tmp_path / "cli_calibration")]) == 0
    assert json.loads(capsys.readouterr().out)["frames"] == 2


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


def write_json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")


def test_capture_saved_settings_detect_failures_without_exposing_secrets(tmp_path):
    ini = tmp_path / "basic.ini"
    ini.write_text('[Video]\nBaseCX=1920\nBaseCY=1080\nOutputCX=1920\nOutputCY=1080\nFPSType=2\nFPSNum=60\nFPSDen=1\n'
                   '[Output]\nMode=Advanced\n[AdvOut]\nRecFormat2=mkv\nRecRescale=false\nRecType=Standard\n'
                   '[Service]\nKey=DO_NOT_PRINT_SECRET\n', encoding="utf-8")
    scene = tmp_path / "scene.json"
    write_json(scene, {"sources": [{"id": "window_capture", "settings": {"secret": "DO_NOT_PRINT_SECRET"}}]})
    before = file_hash(ini), file_hash(scene)
    result = capture_check(tmp_path / "check.json", obs_profile=ini, scene_collection=scene, recording_dir=tmp_path, min_free_gib=0)
    assert result["checks"]["saved_video_settings"]["status"] == "pass"
    assert result["checks"]["runtime_statistics"]["status"] == "review"
    assert "DO_NOT_PRINT_SECRET" not in json.dumps(result)
    assert before == (file_hash(ini), file_hash(scene))
    ini.write_text(ini.read_text().replace('FPSNum=60', 'FPSNum=30').replace('RecRescale=false', 'RecRescale=true'))
    write_json(scene, {"sources": [{"id": "game_capture"}]})
    result = capture_check(tmp_path / "bad.json", obs_profile=ini, scene_collection=scene)
    assert result["quality_status"] == "fail"
    assert all(result["checks"][k]["status"] == "fail" for k in ("saved_video_settings", "recording_rescale", "capture_method"))


def test_unknown_capture_settings_stay_unknown_and_ini_percent_does_not_interpolate(tmp_path):
    ini = tmp_path / "unknown.ini"
    ini.write_text('[Output]\nMode=Simple\n[SimpleOutput]\nFilePath=C:/Videos/100%\n', encoding="utf-8")
    assert inspect_obs_profile(ini)["recording_directory"] == "C:/Videos/100%"
    report = capture_check(tmp_path / "unknown.json", obs_profile=ini, obs_executable=tmp_path / "absent.exe")
    assert report["checks"]["saved_video_settings"]["status"] == "review"
    assert report["obs_executable"] is None and report["free_bytes"] is None
    with pytest.raises(ValueError, match="already exists"):
        capture_check(tmp_path / "unknown.json")


def test_manual_registration_retains_video_and_unknown_obs_stats(inputs, tmp_path):
    video = inputs[0]
    original = file_hash(video)
    report = register_video(video, tmp_path / "registered")
    assert report["status"] == "partial"  # Synthetic 16x16 fails the 1080p capture contract.
    assert report["quality_status"] == "fail" and report["obs_statistics"] is None
    assert report["video"]["storage"] == "external_reference" and file_hash(video) == original
    assert (tmp_path / "registered/preview.png").exists()
    with pytest.raises(ValueError, match="already exists"):
        register_video(video, tmp_path / "registered")
    session = tmp_path / "session.json"
    write_json(session, {"password": "secret"})
    with pytest.raises(ValueError, match="Unknown capture"):
        register_video(video, tmp_path / "rejected", session_path=session)
    assert not (tmp_path / "rejected").exists()


def test_cli_capture_check(tmp_path, capsys):
    assert main(["capture", "check", "--output", str(tmp_path / "cli_capture.json")]) == 0
    assert json.loads(capsys.readouterr().out)["quality_status"] == "review"
