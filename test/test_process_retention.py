import json
from pathlib import Path

from src.research.process_retention import cleanup_process_files, compact_monitor_report


def test_monitor_keeps_only_target_and_all_reasoning():
    report={'generated_at':'2026-12-03T09:00:00+08:00','stocks':[
        {'symbol':'000977.SZ','selection_reason':'入池原因', 'holding_analysis':{
            'week':{'reason':'周预测理由','range_pct':[-1,3]},
            'longitudinal':{'previous_reports':[{'reason':'历史完整结论'}]},
            'evidence_catalog':[{'id':'e1','source_url':'https://example.test','rows':[{'text':'原文'*10000}]}]}},
        {'symbol':'600141.SH','selection_reason':'其他公司'}]}
    result=compact_monitor_report(report,'000977.SZ')
    assert len(result['stocks'])==1
    stock=result['stocks'][0]
    assert stock['holding_analysis']['week']['reason']=='周预测理由'
    assert stock['holding_analysis']['longitudinal']['previous_reports'][0]['reason']=='历史完整结论'
    assert stock['holding_analysis']['evidence_catalog'][0]['id']=='e1'
    assert len(json.dumps(result))<3000
    assert len(report['stocks'])==2


def test_cleanup_preserves_conclusions_charts_current_runs_and_experience(tmp_path):
    old=tmp_path/'2026-12-02/runs/prediction-test'
    for relative in ['inputs/context.json','base/snapshot.json','agents/flow/raw_stdout.txt','outcome.json','charts/a.png']:
        p=old/relative;p.parent.mkdir(parents=True,exist_ok=True);p.write_text('retained' if relative in ['outcome.json','charts/a.png'] else 'process')
    (old/'outcome.json').write_text(json.dumps({'ok':True,'generated_at':'2026-12-02T10:00:00+08:00'}))
    monitor=tmp_path/'盯盘/2026-12-02/000977.SZ/runs/monitor-abc/inputs/daily_report.json'
    monitor.parent.mkdir(parents=True);monitor.write_text('huge')
    (monitor.parent.parent/'meta.json').write_text(json.dumps({'status':'SUCCESS','finished_at':'2026-12-02T10:00:00+08:00'}))
    history=tmp_path/'盯盘/2026-12-02/000977.SZ/history.json';history.write_text('conclusions')
    for relative in ['2026-12-03/runs/active/inputs/context.json','复盘/经验档案/invalid.json','theses/a/original.json','自媒体/2026-12-03.docx','unrecognized/inputs/context.json']:
        p=tmp_path/relative;p.parent.mkdir(parents=True,exist_ok=True);p.write_text('keep')
    preview=cleanup_process_files(tmp_path,day='2026-12-03',dry_run=True)
    assert preview['planned_bytes']>0 and monitor.exists()
    result=cleanup_process_files(tmp_path,day='2026-12-03')
    assert result['deleted_bytes']==preview['planned_bytes']
    assert json.loads((old/'outcome.json').read_text())['ok']
    assert (old/'charts/a.png').exists() and history.exists()
    assert not monitor.exists()
    assert (tmp_path/'2026-12-03/runs/active/inputs/context.json').exists()
    assert (tmp_path/'复盘/经验档案/invalid.json').exists()
    assert (tmp_path/'unrecognized/inputs/context.json').exists()
    assert cleanup_process_files(tmp_path,day='2026-12-03')['deleted_bytes']==0


def test_cleanup_never_follows_symlink(tmp_path):
    outside=tmp_path/'outside';outside.mkdir();(outside/'context.json').write_text('keep')
    run=tmp_path/'2026-12-02/runs/job';run.mkdir(parents=True)
    (run/'inputs').symlink_to(outside,target_is_directory=True)
    cleanup_process_files(tmp_path,day='2026-12-03')
    assert (outside/'context.json').read_text()=='keep'


def test_keeps_attention_catalog_and_policy_artifact(tmp_path):
    run=tmp_path/'2026-12-02/runs/selection-test'
    for name in ['evidence_catalog.json','base/market/public_context/policy_central/source.raw']:
        p=run/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text('keep')
    cleanup_process_files(tmp_path,day='2026-12-03')
    assert (run/'evidence_catalog.json').exists()
    assert (run/'base/market/public_context/policy_central/source.raw').exists()


def test_previous_day_inflight_run_not_deleted(tmp_path):
    run=tmp_path/'2026-12-02/runs/unfinished/inputs/context.json'
    run.parent.mkdir(parents=True);run.write_text('active across midnight')
    cleanup_process_files(tmp_path,day='2026-12-03')
    assert run.exists()


def test_unknown_artifact_types_inside_process_folder_survive(tmp_path):
    run=tmp_path/'2026-12-02/runs/done'
    folder=run/'inputs';folder.mkdir(parents=True)
    (run/'outcome.json').write_text(json.dumps({'ok':True,'generated_at':'2026-12-02T12:00:00+08:00'}))
    (folder/'user.docx').write_text('not a recognized process artifact')
    (folder/'snapshot.db').write_text('database')
    (folder/'context.json').write_text('{}')
    cleanup_process_files(tmp_path,day='2026-12-03')
    assert (folder/'user.docx').exists() and (folder/'snapshot.db').exists()
    assert not (folder/'context.json').exists()


def test_compact_completed_monitor_input_preserves_story_and_skips_running(tmp_path):
    from src.research.process_retention import compact_completed_monitor_inputs
    for job,finished in [('monitor-done',True),('monitor-running',False)]:
        run=tmp_path/'盯盘/2026-12-03/000977.SZ/runs'/job
        (run/'inputs').mkdir(parents=True)
        payload={'stocks':[{'symbol':'000977.SZ','selection_reason':'original',
                           'thesis':{'evidence_catalog':[{'id':'e','rows':[{'text':'source'*5000}]}]}}]}
        payload.update(task_id='canonical',generated_at='2026-12-03T09:00:00+08:00')
        source=tmp_path/'original.json';source.write_text(json.dumps(payload))
        (run/'inputs/context.json').write_text(json.dumps({'references':{'daily_original':str(source)}}))
        (run/'inputs/daily_report.json').write_text(json.dumps(payload))
        if finished:(run/'meta.json').write_text(json.dumps({'status':'SUCCESS','finished_at':'2026-12-03T10:00:00+08:00'}))
    r=compact_completed_monitor_inputs(tmp_path)
    assert r['compacted_count']==1 and r['saved_bytes']>1000
    path=tmp_path/'盯盘/2026-12-03/000977.SZ/runs'
    done=json.loads((path/'monitor-done/inputs/daily_report.json').read_text())
    assert done['stocks'][0]['selection_reason']=='original'
    assert 'source'*50 in (path/'monitor-running/inputs/daily_report.json').read_text()
