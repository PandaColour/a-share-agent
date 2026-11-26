"""Daily research artifacts and pool updates never corrupt an existing pool."""
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from src.utils import hold_stock_io as holdings


def stock(symbol='000001.SZ', **extra):
    return {'symbol': symbol, 'name': '平安银行', 'selection_reason': '新闻与大盘证据',
            'evidence_ids': ['news:1', 'market:1'], **extra}


def metadata(**extra):
    return {'ok': True, 'data_identity': 'real', 'snapshot_id': 'snapshot-1', **extra}


def test_default_pool_migrates_once_without_changing_source(tmp_path, monkeypatch):
    legacy = tmp_path / 'config/hold_stock.json'
    legacy.parent.mkdir()
    original = json.dumps({'hold_stocks': [stock(cost=15, buy_flag=True)]})
    legacy.write_text(original)
    monkeypatch.setattr(holdings, 'HOLD_STOCK_PATH', tmp_path / 'outputs/hold_stock.json')
    monkeypatch.setattr(holdings, 'LEGACY_HOLD_STOCK_PATH', legacy, raising=False)
    target = holdings.ensure_hold_stock_file()
    assert target == tmp_path / 'outputs/hold_stock.json'
    assert target.read_text() == original
    legacy.write_text('{"hold_stocks": []}')
    assert holdings.ensure_hold_stock_file().read_text() == original


def test_explicit_output_is_isolated_from_legacy(tmp_path, monkeypatch):
    legacy = tmp_path / 'legacy.json'
    legacy.write_text(json.dumps({'hold_stocks': [stock()]}))
    monkeypatch.setattr(holdings, 'LEGACY_HOLD_STOCK_PATH', legacy, raising=False)
    assert json.loads(holdings.ensure_hold_stock_file(tmp_path / 'isolated').read_text())['hold_stocks'] == []


def test_replace_pool_preserves_manual_fields_and_uses_new(tmp_path):
    old = holdings.ensure_hold_stock_file(tmp_path)
    old.write_text(json.dumps({'hold_stocks': [stock(cost=12.3, purchase_date='2026-01-02', buy_flag='buy')]}))
    path = holdings.replace_selected_stocks([stock(cost=999, buy_flag='sell'), stock('600519.SH')],
                                           output_dir=tmp_path, selection_metadata=metadata())
    result = json.loads(path.read_text())
    retained, new = result['hold_stocks']
    assert (retained['cost'], retained['purchase_date'], retained['buy_flag']) == (12.3, '2026-01-02', 'buy')
    assert (new['buy_flag'], new['cost'], new['purchase_date']) == ('', 0, '')
    assert retained['selection_reason'] == '新闻与大盘证据'
    assert result['selection_metadata']['snapshot_id'] == 'snapshot-1'
    holdings.replace_selected_stocks([], output_dir=tmp_path, selection_metadata=metadata())
    assert json.loads(path.read_text())['hold_stocks'] == result['hold_stocks']


def test_selection_merges_old_tasks_and_preserves_manual_facts_and_first_join(tmp_path):
    original = stock(cost=12.3, purchase_date='2026-01-02', buy_flag='buy',
                     first_selected_at='2026-01-01T09:00:00+08:00',
                     last_selected_at='2026-01-02T09:00:00+08:00', thesis_ref='original-ref',
                     manual_note='keep my note')
    untouched = stock('600000.SH', thesis_ref='old-unselected-ref', buy_flag='watch')
    path = holdings.ensure_hold_stock_file(tmp_path)
    path.write_text(json.dumps({'hold_stocks': [original, untouched]}))
    now = '2026-11-21T09:00:00+08:00'
    holdings.replace_selected_stocks(
        [stock(selection_reason='新的研究依据', thesis_ref='approved-new-ref',
               first_selected_at='overwrite', cost=999, purchase_date='overwrite', buy_flag='sell'),
         stock('600519.SH')], output_dir=tmp_path, selection_metadata=metadata(selected_at=now))
    rows = {row['symbol']: row for row in json.loads(path.read_text())['hold_stocks']}
    assert set(rows) == {'000001.SZ', '600000.SH', '600519.SH'}
    assert rows['600000.SH'] == untouched
    retained = rows['000001.SZ']
    assert (retained['cost'], retained['purchase_date'], retained['buy_flag']) == (12.3, '2026-01-02', 'buy')
    assert retained['manual_note'] == 'keep my note'
    assert retained['first_selected_at'] == original['first_selected_at']
    assert retained['last_selected_at'] == now
    assert retained['thesis_ref'] == 'approved-new-ref'
    assert retained['selection_reason'] == '新的研究依据'
    assert rows['600519.SH']['first_selected_at'] == rows['600519.SH']['last_selected_at'] == now


def test_selection_report_counts_current_approvals_separately_from_pool(tmp_path):
    from src.research.daily_reports import commit_selection_report
    path = holdings.ensure_hold_stock_file(tmp_path)
    path.write_text(json.dumps({'hold_stocks': [stock(), stock('600000.SH')]}))
    report = {**metadata(), 'task_id': 'run-1', 'as_of': '2026-11-20',
              'report_kind': 'selection', 'stocks': [stock(), stock('600519.SH')]}
    _, daily = commit_selection_report(report, tmp_path, outcome_path=tmp_path/'outcome.json')
    assert len(report['stocks']) == 2
    assert report['tracking_pool_count'] == 3
    assert (report['newly_added_count'], report['reselected_count'], report['retained_count']) == (1, 1, 1)
    assert json.loads(daily.read_text())['tracking_pool_count'] == report['tracking_pool_count']
    assert '持续跟踪池：3' in daily.with_suffix('.md').read_text()


def test_failed_selection_publication_does_not_publish_pool_statistics(tmp_path, monkeypatch):
    from src.research import daily_reports
    path = holdings.ensure_hold_stock_file(tmp_path)
    path.write_text(json.dumps({'hold_stocks': [stock('600000.SH')]}))
    before = path.read_bytes()
    report = {**metadata(), 'task_id': 'run-1', 'as_of': '2026-11-20',
              'report_kind': 'selection', 'stocks': [stock()]}
    def fail(*args):
        raise OSError('summary failed')
    monkeypatch.setattr(daily_reports, '_publish_summary', fail)
    with pytest.raises(OSError, match='summary failed'):
        daily_reports.commit_selection_report(report, tmp_path, outcome_path=tmp_path/'outcome.json')
    assert path.read_bytes() == before
    assert 'tracking_pool_count' not in report
    assert not list((tmp_path/'大盘').glob('*.json'))


@pytest.mark.parametrize('rows,meta', [([stock()], metadata(data_identity='mock')),
    ([stock()], metadata(ok=False)), ([stock('../bad')], metadata()),
    ([stock(), stock()], metadata()), ([stock(evidence_ids=[])], metadata()),
    ([stock(selection_reason='')], metadata())])
def test_invalid_selection_leaves_pool_unchanged(tmp_path, rows, meta):
    path = holdings.ensure_hold_stock_file(tmp_path)
    original = path.read_bytes()
    with pytest.raises(ValueError):
        holdings.replace_selected_stocks(rows, output_dir=tmp_path, selection_metadata=meta)
    assert path.read_bytes() == original


def test_failed_replace_leaves_pool_unchanged(tmp_path, monkeypatch):
    path = holdings.ensure_hold_stock_file(tmp_path)
    original = path.read_bytes()
    def fail(*args, **kwargs):
        raise OSError('disk write failed')
    monkeypatch.setattr(holdings.os, 'replace', fail)
    with pytest.raises(OSError):
        holdings.replace_selected_stocks([stock()], output_dir=tmp_path, selection_metadata=metadata())
    assert path.read_bytes() == original
    assert list(tmp_path.iterdir()) == [path]


def test_daily_reports_use_execution_day_and_overwrite(tmp_path):
    from src.research.daily_reports import write_daily_report
    report = {**metadata(), 'report_kind': 'selection', 'as_of': '2000-01-01', 'stocks': [stock()]}
    path = write_daily_report(report, tmp_path)
    today = datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()
    assert path == tmp_path / '大盘' / f'{today}.json'
    assert path.with_suffix('.md').exists()
    assert '新闻与大盘证据' in path.with_suffix('.md').read_text()
    report['stocks'] = []
    assert write_daily_report(report, tmp_path) == path
    assert json.loads(path.read_text())['stocks'] == []
    assert len(list(path.parent.iterdir())) == 2
    report.update(report_kind='prediction', stocks=[stock()])
    individual = write_daily_report(report, tmp_path, symbol='000001.SZ')
    assert individual == tmp_path / '000001.SZ' / f'{today}.json'


@pytest.mark.parametrize('overrides,symbol', [({'data_identity':'mock'}, None),
    ({'ok':False}, None), ({}, '../outside'), ({'stocks': [{}]}, None),
    ({'report_kind':'prediction'}, '600519.SH')])
def test_daily_reports_reject_invalid_artifacts(tmp_path, overrides, symbol):
    from src.research.daily_reports import write_daily_report
    report = {**metadata(), 'report_kind':'selection', 'stocks':[stock()], **overrides}
    with pytest.raises(ValueError):
        write_daily_report(report, tmp_path, symbol=symbol)
    assert list(tmp_path.iterdir()) == []


def test_latest_selection_ignores_failed_mock_and_legacy(tmp_path):
    from src.research.daily_reports import load_latest_market_selection
    directory = tmp_path / '大盘'
    directory.mkdir()
    good = {**metadata(), 'report_kind':'selection', 'stocks':[stock()]}
    (directory / '2026-11-15.json').write_text(json.dumps(good))
    (directory / '2026-11-16.json').write_text(json.dumps({**good, 'data_identity':'mock'}))
    (directory / '2026-11-17.json').write_text(json.dumps({**good, 'ok':False}))
    (directory / '2026-11-18.json').write_text('{broken')
    assert load_latest_market_selection(tmp_path)['stocks'] == good['stocks']
    assert load_latest_market_selection(tmp_path / 'missing') is None


def test_daily_report_json_failure_restores_existing_markdown(tmp_path, monkeypatch):
    from src.research import daily_reports
    report = {**metadata(), 'report_kind': 'selection', 'stocks': [stock()]}
    path = daily_reports.write_daily_report(report, tmp_path)
    originals = (path.read_bytes(), path.with_suffix('.md').read_bytes())
    real_replace = holdings.os.replace
    def fail_json(source, target):
        if Path(target).suffix == '.json':
            raise OSError('JSON publish failed')
        return real_replace(source, target)
    monkeypatch.setattr(holdings.os, 'replace', fail_json)
    with pytest.raises(OSError):
        daily_reports.write_daily_report({**report, 'stocks': []}, tmp_path)
    assert (path.read_bytes(), path.with_suffix('.md').read_bytes()) == originals


def test_comparison_reads_market_report_and_adds_watch(tmp_path, monkeypatch):
    pytest.importorskip('PyQt6')
    from src.qt import stock_comparison_widget as comparison
    directory = tmp_path / '大盘'
    directory.mkdir()
    row = stock()
    (directory / '2026-11-18.json').write_text(json.dumps(
        {**metadata(), 'report_kind': 'selection', 'stocks': [row]}))
    assert comparison.load_dynamic_stocks(tmp_path) == [row]
    captured = []
    from types import SimpleNamespace
    pool_path = tmp_path / 'hold_stock.json'
    def capture(stock, path):
        assert path == pool_path
        captured.append(stock)
    monkeypatch.setattr(comparison, 'add_stock_to_hold_config', capture)
    comparison.StockComparisonWidget._add_to_hold(SimpleNamespace(hold_stock_path=pool_path), row)
    assert captured[0]['buy_flag'] == 'watch'
    assert captured[0]['cost'] == 0
    assert captured[0]['purchase_date'] == ''
    assert captured[0]['selection_reason'] == row['selection_reason']


def test_later_prediction_file_failure_restores_all_daily_files(tmp_path, monkeypatch):
    from src.research import daily_reports
    rows = [dict(symbol=symbol, name=symbol, monitor=True, predicted_return_5d_pct=1.0)
            for symbol in ('000001.SZ', '600000.SH')]
    report = dict(ok=True, data_identity='real', report_kind='prediction', stocks=rows, task_id='old')
    singles = [dict(report, stocks=[row]) for row in rows]
    outcome = tmp_path / '.runs' / 'result.json'
    daily_reports.commit_prediction_reports(report, singles, tmp_path, outcome_path=outcome)
    paths = [p for p in tmp_path.rglob('*') if p.is_file()]
    before = {p: p.read_bytes() for p in paths}
    real_write = daily_reports.write_daily_report
    calls = []
    def fail_second(*args, **kwargs):
        calls.append(kwargs['symbol'])
        if len(calls) == 2:
            raise OSError('second report unavailable')
        return real_write(*args, **kwargs)
    monkeypatch.setattr(daily_reports, 'write_daily_report', fail_second)
    newer = [dict(single, task_id='new') for single in singles]
    with pytest.raises(OSError):
        daily_reports.commit_prediction_reports(dict(report, task_id='new'), newer, tmp_path, outcome_path=outcome)
    assert {p: p.read_bytes() for p in paths} == before
