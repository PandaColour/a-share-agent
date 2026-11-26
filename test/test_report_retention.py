import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import pytest

NOW = datetime(2026,11,21,18,tzinfo=ZoneInfo('Asia/Shanghai'))
SYMBOL = '000001.SZ'


def seed(root, day, kind='prediction', *, where=None, hour=18, task=None):
    folder = '大盘' if kind=='selection' else SYMBOL
    path = root/(where or f'{folder}/{day}.json')
    path.parent.mkdir(parents=True,exist_ok=True)
    report = {'ok':True,'data_identity':'real','report_kind':kind,'task_id':task or day,
              'as_of':day,'generated_at':f'{day}T{hour:02d}:00:00+08:00',
              'stocks':[] if kind=='selection' else [{'symbol':SYMBOL,'predicted_return_5d_pct':1}]}
    path.write_text(json.dumps(report,ensure_ascii=False))
    path.with_suffix('.md').write_text('report '+report['task_id'])
    return path


def test_selection_only_mondays_and_stocks_keep_current_week(tmp_path):
    from src.research.report_retention import cleanup_analysis_reports
    days = ['2026-10-19','2026-10-21','2026-10-26','2026-11-02','2026-11-09',
            '2026-11-10','2026-11-16','2026-11-17','2026-11-21']
    for day in days:
        seed(tmp_path,day,'selection'); seed(tmp_path,day)
    result = cleanup_analysis_reports(tmp_path, now=NOW)
    market = {p.stem for p in (tmp_path/'大盘').glob('*.json')}
    stocks = {p.stem for p in (tmp_path/SYMBOL).glob('*.json')}
    assert market == {'2026-10-26','2026-11-02','2026-11-09','2026-11-16'}
    assert stocks == market | {'2026-11-17','2026-11-21'}
    assert result['cutoff_date'] == '2026-10-21'
    assert result['week_start'] == '2026-11-16'
    assert result['status'] == 'COMPLETE'
    assert {p.stem for p in (tmp_path/SYMBOL).glob('*.md')} == stocks


def test_duplicate_monday_reports_consolidated_and_deleted_copies_cannot_reappear(tmp_path):
    from src.research.report_retention import cleanup_analysis_reports
    seed(tmp_path,'2026-11-09',hour=17,task='earlier')
    newer = seed(tmp_path,'2026-11-09',where='2026-11-09/runs/late/outcome.json',hour=19,task='later')
    stale = seed(tmp_path,'2026-11-10',where='history/old/full_analysis.json')
    seed(tmp_path,'2026-11-10',kind='selection',where='full_analysis.json')
    keep = seed(tmp_path,'2026-11-20',where='2026-11-20/runs/current/outcome.json')
    cleanup_analysis_reports(tmp_path,now=NOW)
    assert json.loads((tmp_path/SYMBOL/'2026-11-09.json').read_text())['task_id']=='later'
    assert not newer.exists() and not stale.exists() and not (tmp_path/'full_analysis.json').exists()
    assert keep.exists()
    from src.research.holding_history import read_holding_history
    assert {x['report']['task_id'] for x in read_holding_history(tmp_path,SYMBOL,NOW.isoformat())} == {'later','2026-11-20'}


def test_protect_user_data_reviews_unknown_files_and_symlink_targets(tmp_path):
    from src.research.report_retention import cleanup_analysis_reports
    seed(tmp_path,'2026-09-01')
    protected = ['hold_stock.json','theses/original.json','review_feedback.json','复盘/latest.json',
                 '2026-09-01/runs/task/base/snapshot.json','大盘/custom.md','大盘/2026-09-02.json']
    for name in protected:
        p=tmp_path/name; p.parent.mkdir(parents=True,exist_ok=True); p.write_text('user data')
    external = tmp_path/'other'; external.mkdir()
    target=seed(external,'2026-09-01','selection')
    (tmp_path/'大盘/2026-09-01.json').symlink_to(target)
    cleanup_analysis_reports(tmp_path,now=NOW)
    assert all((tmp_path/name).read_text()=='user data' for name in protected)
    assert target.exists() and (tmp_path/'大盘/2026-09-01.json').is_symlink()


def test_month_end_clamps_and_current_monday_preserved(tmp_path):
    from src.research.report_retention import retention_dates
    now=datetime(2026,3,31,18,tzinfo=ZoneInfo('Asia/Shanghai'))
    assert tuple(str(x) for x in retention_dates(now)) == ('2026-02-28','2026-03-30')


def test_unknown_stock_identity_and_mismatched_daily_folder_are_not_deleted(tmp_path):
    from src.research.report_retention import cleanup_analysis_reports
    unknown=seed(tmp_path,'2026-11-09',where='history/unknown/full_analysis.json')
    report=json.loads(unknown.read_text())
    report['stocks'][0]['symbol']='000001'
    unknown.write_text(json.dumps(report))
    mismatch=seed(tmp_path,'2026-10-01',where='600000.SH/2026-10-01.json')
    result=cleanup_analysis_reports(tmp_path,now=NOW)
    assert unknown.exists() and mismatch.exists()
    assert {x['path'] for x in result['skipped']}=={str(unknown),str(mismatch)}
    assert result['deleted_count']==0


def test_five_mondays_and_shanghai_week_boundary(tmp_path):
    from src.research.report_retention import cleanup_analysis_reports,retention_dates
    now=datetime(2026,11,30,18,tzinfo=ZoneInfo('Asia/Shanghai'))
    mondays=['2026-11-02','2026-11-09','2026-11-16','2026-11-23','2026-11-30']
    for day in mondays:
        seed(tmp_path,day,'selection')
    cleanup_analysis_reports(tmp_path,now=now)
    assert len(list((tmp_path/'大盘').glob('*.json')))==5
    utc=datetime(2026,11,15,17,tzinfo=ZoneInfo('UTC'))
    assert tuple(str(x) for x in retention_dates(utc))==('2026-10-16','2026-11-16')


def test_no_monday_does_not_fallback_to_tuesday_and_cleanup_is_idempotent(tmp_path):
    from src.research.report_retention import cleanup_analysis_reports
    seed(tmp_path,'2026-11-10','selection'); seed(tmp_path,'2026-11-10')
    first=cleanup_analysis_reports(tmp_path,now=NOW)
    second=cleanup_analysis_reports(tmp_path,now=NOW)
    assert first['deleted_count']==4 and second['deleted_count']==0
    assert not list((tmp_path/'大盘').glob('*.json'))


def test_weekend_cleanup_runs_before_collection_and_failure_stops_research(tmp_path,monkeypatch):
    from src.research import weekend_review as review
    from types import SimpleNamespace
    order=[]
    def clean(*a,**kw):
        order.append('cleanup')
        raise OSError('cannot delete')
    monkeypatch.setattr(review,'cleanup_analysis_reports',clean)
    monkeypatch.setattr(review,'build_review_input',lambda *a,**kw: order.append('collect'))
    report=review.run_weekend_review(SimpleNamespace(output_dir=str(tmp_path),as_of='2026-11-21',backend='dsh'))
    assert order==['cleanup'] and report['ok'] is False
    assert 'cannot delete' in report['errors'][0]


def test_orphan_markdown_and_dry_run(tmp_path):
    from src.research.report_retention import cleanup_analysis_reports
    for folder in ('大盘',SYMBOL):
        (tmp_path/folder).mkdir()
        for day in ('2026-10-01','2026-11-09','2026-11-20'):
            (tmp_path/folder/f'{day}.md').write_text('export')
    preview = cleanup_analysis_reports(tmp_path,now=NOW,dry_run=True)
    assert len(preview['planned_deletions'])==3
    assert len(list(tmp_path.glob('*/*.md')))==6
    assert not (tmp_path/'复盘').exists()
    cleanup_analysis_reports(tmp_path,now=NOW)
    assert {str(p.relative_to(tmp_path)) for p in tmp_path.glob('*/*.md')} == {
        '大盘/2026-11-09.md',SYMBOL+'/2026-11-09.md',SYMBOL+'/2026-11-20.md'}


def test_retained_report_source_change_aborts_before_delete(tmp_path,monkeypatch):
    from src.research import report_retention as retention
    old=seed(tmp_path,'2026-10-01')
    keep=seed(tmp_path,'2026-11-09')
    write=retention.atomic_write_text
    def changed(path,content):
        result=write(path,content)
        if Path(path).parent.name=='cleanup':
            keep.write_text(keep.read_text()+' ')
        return result
    monkeypatch.setattr(retention,'atomic_write_text',changed)
    with pytest.raises(RuntimeError,match='清理规划后发生变化'):
        retention.cleanup_analysis_reports(tmp_path,now=NOW)
    assert old.exists()
    journal=json.loads(next((tmp_path/'复盘/cleanup').glob('*.json')).read_text())
    assert journal['status']=='FAILED' and journal['deleted_count']==0
