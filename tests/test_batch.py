import csv
import json
from pathlib import Path

import pytest

from sf6_analysis.batch import run_batch
from sf6_analysis.cli import main
from sf6_analysis.config import load_config
from sf6_analysis.pipeline import run_analysis
from sf6_analysis.provenance import file_hash
from sf6_analysis.reporting import summarize_run, report_runs
from test_foundation import sample


def manifest(tmp_path, jobs):
    path = tmp_path / 'batch.json'
    path.write_text(json.dumps({'schema_version': '1.0', 'jobs': jobs}), encoding='utf-8')
    return path


def job(name, config):
    return {'id': name, 'config': str(config)}


def test_batch_failure_isolation_retry_snapshot_and_no_overwrite(sample, tmp_path):
    source = manifest(tmp_path, [job('bad', 'missing.json'), job('good', sample[3])])
    output = tmp_path / 'batch_output'
    result = run_batch(source, tmp_path, output)
    assert result['status'] == 'incomplete'
    assert [x['status'] for x in result['items']] == ['failed', 'complete']
    assert result['items'][1]['summary']['frames'] == 5
    assert result['items'][1]['summary']['fields'] == []  # no fabricated foundation coverage
    retry = json.loads((output/'retry.json').read_text())
    assert retry['jobs'] == [job('bad', tmp_path/'missing.json')]
    assert Path(result['items'][1]['effective_config']).is_file()
    with pytest.raises(FileExistsError):
        run_batch(source, tmp_path, output)
    assert json.loads((output/'report.json').read_text())['status'] == 'incomplete'


def test_partial_retry_runs_full_range_with_original_effective_config(sample, tmp_path):
    source = manifest(tmp_path, [job('test', sample[3])])
    first = run_batch(source, tmp_path, tmp_path/'first', max_frames=2)
    old_run = Path(first['items'][0]['run_dir'])
    old_hash = file_hash(old_run/'frames.csv.partial')
    sample[3].write_text('{}')  # retry is detached from the edited source config
    second = run_batch(tmp_path/'first/retry.json', tmp_path, tmp_path/'retry')
    item = second['items'][0]
    assert second['status'] == 'complete' and item['summary']['frames'] == 5
    assert item['run_dir'] != str(old_run)
    assert file_hash(old_run/'frames.csv.partial') == old_hash
    assert json.loads((tmp_path/'retry/retry.json').read_text())['jobs'] == []


@pytest.mark.parametrize('bad', [[], [job('same','a'),job('SAME','b')], [job('../bad','a')], [job('ok','')], [{'id':'ok','config':'a','extra':True}]])
def test_invalid_manifest_creates_no_output(tmp_path, bad):
    source = manifest(tmp_path, bad)
    with pytest.raises(ValueError):
        run_batch(source, tmp_path, tmp_path/'out')
    assert not (tmp_path/'out').exists()


def test_interruption_preserves_pending_jobs_and_stops(sample, tmp_path, monkeypatch):
    source = manifest(tmp_path, [job('first', sample[3]),job('second',sample[3])])
    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt
    monkeypatch.setattr('sf6_analysis.batch.run_analysis', interrupt)
    result = run_batch(source, tmp_path, tmp_path/'out')
    assert result['interrupted'] and result['status'] == 'interrupted'
    assert [x['status'] for x in result['items']] == ['interrupted', 'pending']
    assert len(json.loads((tmp_path/'out/retry.json').read_text())['jobs']) == 2


def test_pipeline_interrupt_retains_partial_run(sample, tmp_path):
    def interrupt(*args):
        raise KeyboardInterrupt
    source = manifest(tmp_path, [job('first',sample[3]),job('second',sample[3])])
    result = run_batch(source, tmp_path, tmp_path/'out', progress=interrupt)
    assert result['status'] == 'interrupted'
    assert result['items'][0]['summary']['run_status'] == 'partial'
    assert result['items'][0]['summary']['frames'] == 1
    assert result['items'][1]['status'] == 'pending'


def test_report_hash_checks_and_performance(sample, tmp_path):
    result = run_analysis(load_config(sample[3], tmp_path))
    run = Path(result['run_dir'])
    summary = summarize_run(run)
    assert summary['performance']['selected_pts_span_s'] == pytest.approx(.1)
    assert summary['acceptance_status'] == 'not_evaluated'
    original = (run/'frames.csv').read_bytes()
    (run/'frames.csv').write_bytes(original+b'\n')
    report = report_runs([run], tmp_path/'report')
    assert report['status'] == 'incomplete'
    assert report['items'][0]['status'] == 'report_error'
    assert 'hash mismatch' in report['items'][0]['error']['message']


@pytest.mark.parametrize('pts', [['1','1','1','1','1'],['1','','1.1','1.2','1.3']])
def test_unreliable_pts_do_not_produce_speed_ratio(sample, tmp_path, pts):
    result = run_analysis(load_config(sample[3],tmp_path))
    run = Path(result['run_dir']);path=run/'frames.csv'
    with path.open(newline='') as handle:
        reader=csv.DictReader(handle);columns=reader.fieldnames;rows=list(reader)
    for row,time in zip(rows,pts):row['pts_s']=time
    with path.open('w',newline='') as handle:
        writer=csv.DictWriter(handle,fieldnames=columns);writer.writeheader();writer.writerows(rows)
    meta=json.loads((run/'metadata.json').read_text())
    meta['files']['frames']['sha256']=file_hash(path)
    (run/'metadata.json').write_text(json.dumps(meta))
    assert summarize_run(run)['performance']['processing_to_pts_span_ratio'] is None


def test_enabled_fields_only_and_csv_zero_missing_count(sample, tmp_path):
    result=run_analysis(load_config(sample[3],tmp_path));run=Path(result['run_dir'])
    meta=json.loads((run/'metadata.json').read_text());quality=json.loads((run/'quality.json').read_text())
    # A report-unit fixture: enables only a field and sets its known count; not a HUD accuracy test.
    meta['capabilities']['damage_display']='enabled'
    quality['field_missing_counts']['p1_damage_display']=0
    (run/'quality.json').write_text(json.dumps(quality))
    meta['files']['quality']['sha256']=file_hash(run/'quality.json')
    (run/'metadata.json').write_text(json.dumps(meta))
    report=report_runs([run],tmp_path/'report')
    fields=report['items'][0]['summary']['fields']
    assert len(fields)==2 and fields[0]['adopted']==5 and fields[0]['missing_rate']==0
    with (tmp_path/'report/fields.csv').open(encoding='utf-8-sig',newline='') as handle:
        rows=list(csv.DictReader(handle))
    assert rows[0]['missing_rate']=='0.0' and rows[1]['missing_rate']=='1.0'


def test_cli_success_partial_report_and_invalid_manifest(sample,tmp_path):
    source=manifest(tmp_path,[job('ok',sample[3])])
    assert main(['batch','--manifest',str(source),'--project-root',str(tmp_path),'--output',str(tmp_path/'out')])==0
    report=json.loads((tmp_path/'out/report.json').read_text())
    assert main(['report','--run',report['items'][0]['run_dir'],'--output',str(tmp_path/'report')])==0
    assert main(['batch','--manifest',str(source),'--project-root',str(tmp_path),'--output',str(tmp_path/'partial'),'--max-frames','1'])==3
    source.write_text('{}')
    assert main(['batch','--manifest',str(source),'--output',str(tmp_path/'invalid')])==2


def test_duplicate_source_group_and_one_image_performance(sample, tmp_path):
    source=manifest(tmp_path,[job('one',sample[3]),job('two',sample[3])])
    result=run_batch(source,tmp_path,tmp_path/'out',max_frames=1)
    assert result['duplicate_source_groups'][0]['item_ids']==['one','two']
    assert result['items'][0]['summary']['performance']['selected_pts_span_s'] is None
    assert result['items'][0]['run_dir']!=result['items'][1]['run_dir']


def test_failure_before_run_directory_does_not_stop_next_video(sample, tmp_path):
    bad=tmp_path/'invalid.mp4';bad.write_bytes(b'not a video')
    cfg=dict(sample[2]);cfg['input']={'video':str(bad)}
    bad_config=tmp_path/'bad.json';bad_config.write_text(json.dumps(cfg))
    source=manifest(tmp_path,[job('broken',bad_config),job('ok',sample[3])])
    result=run_batch(source,tmp_path,tmp_path/'out')
    assert [j['status'] for j in result['items']]==['failed','complete']
    assert result['items'][0]['error'] and 'run_dir' not in result['items'][0]


@pytest.mark.parametrize('case',['quality_hash','unsafe_path','unfinished'])
def test_reports_reject_untrusted_or_unfinished_inputs(sample,tmp_path,case):
    result=run_analysis(load_config(sample[3],tmp_path));run=Path(result['run_dir'])
    meta=json.loads((run/'metadata.json').read_text())
    if case=='quality_hash':(run/'quality.json').write_text('{}')
    if case=='unsafe_path':meta['files']['frames']['path']='../frames.csv'
    if case=='unfinished':meta['run_status']='running'
    (run/'metadata.json').write_text(json.dumps(meta))
    with pytest.raises(ValueError):summarize_run(run)
