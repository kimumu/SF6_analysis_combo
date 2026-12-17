import csv
import json
from fractions import Fraction
from pathlib import Path

import av
import numpy as np
import pytest

from sf6_analysis.capture.register import register_video
from sf6_analysis.capture.setup import capture_check, inspect_obs_profile
from sf6_analysis.cli import main
from sf6_analysis.config import load_config
from sf6_analysis.evaluation.dataset import Dataset, LABEL_COLUMNS, extract_labels
from sf6_analysis.evaluation.scoring import evaluate, load_labels
from sf6_analysis.evaluation.preparation import prepare_labels, select_frames, spread
from sf6_analysis.pipeline import run_foundation
from sf6_analysis.provenance import file_hash


def write_json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(path, rows, columns=None):
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns or list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


@pytest.fixture
def dataset_case(tmp_path):
    video = tmp_path / "video.mkv"
    with av.open(str(video), "w") as container:
        stream = container.add_stream("ffv1", rate=60)
        stream.width, stream.height, stream.pix_fmt = 16, 16, "yuv420p"
        stream.time_base = stream.codec_context.time_base = Fraction(1, 1000)
        for i in range(8):
            image = np.random.default_rng(i).integers(0, 255, (16, 16, 3), dtype=np.uint8)
            frame = av.VideoFrame.from_ndarray(image, format="bgr24")
            frame.pts, frame.time_base = 1000 + round(i * 1000 / 60), Fraction(1, 1000)
            container.mux(stream.encode(frame))
        container.mux(stream.encode())
    manifest = tmp_path / "manifest.json"
    data = {"schema_version": "1.0", "dataset_id": "synthetic", "samples": [
        {"sample_id": "test", "video": "video.mkv", "sha256": file_hash(video),
         "source_group": "synthetic_session", "split": "development"}]}
    write_json(manifest, data)
    dataset = Dataset(manifest)
    output = tmp_path / "labels"
    extract_labels(dataset, "test", output, list(range(8)), ["hp_ratio"])
    cfg = tmp_path / "run.json"
    write_json(cfg, {"config_version": "2.0", "match_id": "test", "input": {"video": "video.mkv"},
                     "analysis": {"stage": "foundation"}, "output": {"root": "runs"}})
    run = Path(run_foundation(load_config(cfg, tmp_path))["run_dir"])
    return dataset, output / "labels.csv", run, data


def score(case, tmp_path, name="score.json"):
    return evaluate(case[0], "test", case[1], case[2], tmp_path / name)


def edit_predictions(run, edit):
    path = run / "observations.csv"
    rows = edit(read_csv(path))
    write_csv(path, rows)
    metadata_path = run / "metadata.json"
    meta = json.loads(metadata_path.read_text())
    meta["files"]["observations"]["sha256"] = file_hash(path)
    write_json(metadata_path, meta)


def test_extracted_labels_are_unreviewed_with_exact_pts_and_never_fake_accuracy(dataset_case, tmp_path):
    dataset, labels, run, _ = dataset_case
    rows = read_csv(labels)
    assert len(rows) == 16 and all(r["reviewed"] == "false" and r["value"] == "" for r in rows)
    assert rows[0]["pts"] == "1000" and rows[0]["time_base_den"] == "1000"
    assert (labels.parent / "review.html").is_file()
    report = score(dataset_case, tmp_path)
    assert report["evaluation_status"] == "not_evaluated"
    assert all(m["accuracy_on_adopted"] is None and m["coverage"] is None for m in report["metrics"])
    with pytest.raises(ValueError, match="already exists"):
        score(dataset_case, tmp_path)
    result = extract_labels(dataset, "test", tmp_path / "partial", [0, 99], ["hp_ratio"])
    assert result["status"] == "partial" and result["frames"] == 1


def test_metrics_keep_coverage_missing_zero_intervals_and_hidden_adoptions_separate(dataset_case, tmp_path):
    rows = read_csv(dataset_case[1])
    for row in rows:
        if row["player_id"] != "p1":
            continue
        i = int(row["video_frame_index"])
        row.update(reviewed="true", condition="stable", visible="true", readable="true", value="0")
        if i in (1, 6): row["value"] = "0.5"
        if i == 2: row.update(value="", minimum="0.4", maximum="0.6", condition="transition")
        if i == 3: row["value"] = "1"
        if i == 5: row.update(visible="false", readable="false", value="")
        if i == 7: row.update(visible="", readable="", value="")
    write_csv(dataset_case[1], rows)
    def edit(rows):
        for row in rows:
            if row["player_id"] == "p1" and row["field"] == "hp_ratio":
                i = int(row["video_frame_index"])
                if i in (0, 1, 2, 4, 5):
                    row.update(value={0: "0", 1: "0.7", 2: "0.5", 4: "0", 5: "0.1"}[i],
                               status="imputed" if i == 4 else "estimated", reason="", visible="true")
        return [r for r in rows if not (r["player_id"] == "p1" and r["field"] == "hp_ratio" and r["video_frame_index"] == "6")]
    edit_predictions(dataset_case[2], edit)
    report = score(dataset_case, tmp_path)
    metric = next(m for m in report["metrics"] if m["player_id"] == "p1" and m["condition"] == "all")
    assert metric["coverage"] == .5 and metric["accuracy_on_adopted"] == pytest.approx(2/3)
    assert metric["correct_fraction_of_readable"] == pytest.approx(2/6)
    assert metric["mae"] == pytest.approx(.1) and metric["absolute_error_p95"] == pytest.approx(.19)
    assert metric["exact_numeric_error_count"] == 2 and metric["hidden_adoption_rate"] == 1
    assert metric["counts"]["imputed_excluded"] == 1 and metric["counts"]["missing_prediction_rows"] == 1
    assert report["acceptance_status"] == "not_assessed"


@pytest.mark.parametrize("changes", [{"value": "NaN"}, {"value": "1.1"}, {"visible": "false", "value": "0"},
                                    {"minimum": "0.2", "maximum": "0.1", "value": ""}, {"minimum": "0.2"},
                                    {"reviewed": "yes"}, {"condition": ""}])
def test_invalid_reference_labels_rejected(dataset_case, changes):
    rows = read_csv(dataset_case[1])
    rows[0].update(reviewed="true", visible="true", readable="true", value="0", condition="stable")
    rows[0].update(changes)
    write_csv(dataset_case[1], rows)
    with pytest.raises(ValueError):
        load_labels(dataset_case[1], dataset_case[3]["samples"][0])


@pytest.mark.parametrize("kind", ["group", "hash", "lineage"])
def test_split_leakage_rejected(dataset_case, kind):
    data = dataset_case[3]
    original = data["samples"][0]
    other = {**original, "sample_id": "other", "split": "evaluation"}
    if kind != "group": other["source_group"] = "other_group"
    if kind == "group": other["sha256"] = "1" * 64
    if kind == "lineage":
        other.update(sha256="2" * 64, lineage_sha256=[original["sha256"]])
    data["samples"].append(other)
    write_json(dataset_case[0].path, data)
    with pytest.raises(ValueError, match="leaks"):
        Dataset(dataset_case[0].path)


def test_wrong_label_pts_and_run_tampering_rejected(dataset_case, tmp_path):
    rows = read_csv(dataset_case[1])
    rows[0]["pts"] = "999"
    write_csv(dataset_case[1], rows)
    with pytest.raises(ValueError, match="PTS"):
        score(dataset_case, tmp_path)
    rows[0]["pts"] = "1000"
    write_csv(dataset_case[1], rows)
    with (dataset_case[2] / "observations.csv").open("a") as handle:
        handle.write("tampered\n")
    with pytest.raises(ValueError, match="hash/path"):
        score(dataset_case, tmp_path)


def test_duplicate_labels_and_prediction_keys_rejected(dataset_case, tmp_path):
    rows = read_csv(dataset_case[1])
    write_csv(dataset_case[1], [*rows, rows[0]])
    with pytest.raises(ValueError, match="Duplicate label"):
        score(dataset_case, tmp_path)
    write_csv(dataset_case[1], rows)
    edit_predictions(dataset_case[2], lambda rows: [*rows, rows[0]])
    with pytest.raises(ValueError, match="Duplicate prediction"):
        score(dataset_case, tmp_path)


def test_labels_outside_run_rejected(dataset_case, tmp_path):
    rows = read_csv(dataset_case[1])
    rows[0]["video_frame_index"] = "999"
    write_csv(dataset_case[1], rows)
    with pytest.raises(ValueError, match="outside"):
        score(dataset_case, tmp_path)


def test_visible_but_unreadable_is_not_scored_as_hidden_or_readable(dataset_case, tmp_path):
    rows = read_csv(dataset_case[1])
    rows[0].update(reviewed="true", visible="true", readable="false", condition="cinematic")
    write_csv(dataset_case[1], rows)
    result = score(dataset_case, tmp_path)
    metric = next(m for m in result["metrics"] if m["player_id"] == "p1" and m["condition"] == "all")
    assert metric["counts"]["visible_unreadable"] == 1 and metric["counts"]["hidden"] == 0
    assert metric["coverage"] is None and metric["counts"]["visibility_targets"] == 1


def test_drive_confusion_keeps_missing_predictions(dataset_case, tmp_path):
    rows = read_csv(dataset_case[1])[:2]
    for row in rows:
        row.update(field="drive_state", reviewed="true", visible="true", readable="true", value="burnout", condition="transition")
    write_csv(dataset_case[1], rows)
    result = score(dataset_case, tmp_path)
    assert all(m["confusion"] == [{"reference": "burnout", "prediction": "missing", "count": 1}] for m in result["metrics"])
    assert all(m["coverage"] == 0 and m["accuracy_on_adopted"] is None for m in result["metrics"])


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


def test_manual_registration_retains_video_and_unknown_obs_stats(dataset_case, tmp_path):
    sample, video = dataset_case[0].select("test")
    report = register_video(video, tmp_path / "registered")
    assert report["status"] == "partial"  # Synthetic 16x16 fails the 1080p capture contract.
    assert report["quality_status"] == "fail" and report["obs_statistics"] is None
    assert report["video"]["storage"] == "external_reference" and file_hash(video) == sample["sha256"]
    assert (tmp_path / "registered/preview.png").exists()
    with pytest.raises(ValueError, match="already exists"):
        register_video(video, tmp_path / "registered")
    session = tmp_path / "session.json"
    write_json(session, {"password": "secret"})
    with pytest.raises(ValueError, match="Unknown capture"):
        register_video(video, tmp_path / "rejected", session_path=session)
    assert not (tmp_path / "rejected").exists()


def test_cli_dataset_evaluate_and_capture_check(dataset_case, tmp_path, capsys):
    manifest = str(dataset_case[0].path)
    assert main(["dataset", "validate", "--manifest", manifest]) == 0
    assert json.loads(capsys.readouterr().out)["samples"] == 1
    assert main(["evaluate", "--manifest", manifest, "--sample", "test", "--labels", str(dataset_case[1]),
                 "--run", str(dataset_case[2]), "--output", str(tmp_path / "cli_eval.json")]) == 0
    assert json.loads(capsys.readouterr().out)["evaluation_status"] == "not_evaluated"
    assert main(["capture", "check", "--output", str(tmp_path / "cli_capture.json")]) == 0
    assert json.loads(capsys.readouterr().out)["quality_status"] == "review"


def test_prepare_uniform_package_preserves_pts_and_empty_reference(dataset_case,tmp_path):
    dataset,_,run,_=dataset_case
    result=prepare_labels(dataset,'test',run,tmp_path/'prepared',['hp_ratio'],uniform_count=3)
    assert result['status']=='complete' and result['frames']==3
    rows=read_csv(tmp_path/'prepared/labels.csv')
    assert sorted({int(r['video_frame_index']) for r in rows})==[0,3,7]
    assert all(r['value']=='' and r['reviewed']=='false' for r in rows)
    assert rows[0]['pts']=='1000'
    report=json.loads((tmp_path/'prepared/selection.json').read_text())
    assert report['acceptance_status']=='not_assessed' and report['split']=='development'
    assert report['selection'][0]['reasons']==['uniform_image_index']
    html=(tmp_path/'prepared/review.html').read_text(encoding='utf-8')
    assert 'ラベルCSVを保存' in html and '<script>const DATA=' in html
    assert '<script src=' not in html and 'type="module"' not in html
    with pytest.raises(ValueError,match='already exists'):
        prepare_labels(dataset,'test',run,tmp_path/'prepared',['hp_ratio'])


@pytest.mark.parametrize('edit,match',[
    (lambda m:m.update(run_status='partial'),'complete'),
    (lambda m:m['input'].update(sha256='0'*64),'source hash'),
    (lambda m:m['input'].update(video_stream_index=1),'source hash'),
    (lambda m:m['files']['frames'].update(rows=99),'row counts'),
])
def test_prepare_rejects_wrong_run(dataset_case,tmp_path,edit,match):
    run=dataset_case[2];p=run/'metadata.json';meta=json.loads(p.read_text());edit(meta);write_json(p,meta)
    with pytest.raises(ValueError,match=match):
        prepare_labels(dataset_case[0],'test',run,tmp_path/'reject',['hp_ratio'])
    assert not (tmp_path/'reject').exists()


def test_prepare_rejects_corrupt_or_changed_timing(dataset_case,tmp_path):
    run=dataset_case[2];p=run/'frame_timing.csv';original=read_csv(p)
    original[0]['decode_status']='corrupt';write_csv(p,original)
    with pytest.raises(ValueError,match='hash/path'):
        prepare_labels(dataset_case[0],'test',run,tmp_path/'bad_hash',['hp_ratio'])
    meta_path=run/'metadata.json';meta=json.loads(meta_path.read_text());meta['files']['frame_timing']['sha256']=file_hash(p);write_json(meta_path,meta)
    with pytest.raises(ValueError,match='Corrupt'):
        prepare_labels(dataset_case[0],'test',run,tmp_path/'corrupt',['hp_ratio'])
    original[0]['decode_status']='ok';original[0]['pts']='1001';write_csv(p,original)
    meta['files']['frame_timing']['sha256']=file_hash(p);write_json(meta_path,meta)
    result=prepare_labels(dataset_case[0],'test',run,tmp_path/'wrong_time',['hp_ratio'],uniform_count=2)
    assert result['status']=='failed' and 'PTS' in result['error']
    assert json.loads((tmp_path/'wrong_time/package.json').read_text())['status']=='failed'


def test_evaluation_never_uses_prediction_changes_for_sampling(dataset_case,tmp_path):
    data=dataset_case[3];data['samples'][0]['split']='evaluation';write_json(dataset_case[0].path,data)
    dataset=Dataset(dataset_case[0].path)
    with pytest.raises(ValueError,match='development-only'):
        prepare_labels(dataset,'test',dataset_case[2],tmp_path/'reject',['hp_ratio'],change_count=1)
    assert not (tmp_path/'reject').exists()
    assert prepare_labels(dataset,'test',dataset_case[2],tmp_path/'uniform',['hp_ratio'],uniform_count=2)['frames']==2


@pytest.mark.parametrize('uniform,change',[(0,0),(-1,0),(1,-1),(1001,0),(2,500)])
def test_prepare_rejects_invalid_counts(dataset_case,tmp_path,uniform,change):
    with pytest.raises(ValueError):
        prepare_labels(dataset_case[0],'test',dataset_case[2],tmp_path/'reject',['hp_ratio'],uniform_count=uniform,change_count=change)
    assert not (tmp_path/'reject').exists()


def test_change_candidates_keep_zero_missing_and_do_not_cross_segments():
    rows=[{'video_frame_index':i,'p1_hp_ratio':v,'p2_hp_ratio':'1'} for i,v in enumerate(['0','0','','.5','.4'])]
    timing={i:{'segment_id':str(i//3)} for i in range(5)}
    selection,total=select_frames(rows,timing,['hp_ratio'],1,5)
    assert total==2  # 0 -> missing, .5 -> .4; missing -> .5 crosses segment boundary.
    assert [s['video_frame_index'] for s in selection]==[1,2,3,4]
    assert any('before' in reason for reason in selection[0]['reasons'])
    assert spread(list(range(5)),3)==[0,2,4]
    assert spread([1],100)==[1] and spread([],3)==[]


def test_prepare_cli_is_reproducible(dataset_case,tmp_path,capsys):
    assert main(['dataset','prepare','--manifest',str(dataset_case[0].path),'--sample','test',
                 '--run',str(dataset_case[2]),'--output',str(tmp_path/'cli_prepared'),
                 '--uniform-count','2','--fields','hp_ratio'])==0
    assert json.loads(capsys.readouterr().out)['selected_images']==2
