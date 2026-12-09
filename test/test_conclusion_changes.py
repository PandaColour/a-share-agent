import json
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from test_holding_report_ui import stock_with_conclusion


def report(stamp, label='下探等待'):
    position, trend = {'下探等待': ('LOW', 'NO_UPTREND'),
                       '上升买入': ('LOW', 'RISING'),
                       '高点卖出': ('HIGH', 'PEAK_REVERSAL')}[label]
    return {'ok': True, 'data_identity': 'real', 'report_kind': 'prediction',
            'task_id': stamp, 'generated_at': stamp, 'as_of': stamp[:10],
            'stocks': [stock_with_conclusion(label, position, trend)]}


def save(root, stamp, label='下探等待', **changes):
    value = dict(report(stamp, label), **changes)
    path = root/'runs'/stamp.replace(':', '')/'outcome.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))
    return path


STOCK = {'symbol': '000001.SZ', 'buy_flag': 'watch',
         'watch_started_at': '2026-12-01T10:00:00+08:00'}


def test_unchanged_uses_watch_date_not_report_date(tmp_path):
    from src.research.conclusion_changes import latest_conclusion_change
    save(tmp_path, '2026-11-30T16:00:00+08:00')
    save(tmp_path, '2026-12-02T16:00:00+08:00')
    text, detail = latest_conclusion_change(tmp_path, STOCK, as_of='2026-12-09')
    assert text == '2026-12-01\n未变更（下探等待）'


def test_latest_actual_transition_even_if_returns_to_original(tmp_path):
    from src.research.conclusion_changes import latest_conclusion_change
    save(tmp_path, '2026-11-30T16:00:00+08:00')
    save(tmp_path, '2026-12-02T09:00:00+08:00', '上升买入')
    save(tmp_path, '2026-12-02T16:00:00+08:00')
    save(tmp_path, '2026-12-03T16:00:00+08:00')
    save(tmp_path, '2026-12-04T16:00:00+08:00', '高点卖出', ok=False)
    save(tmp_path, '2026-12-10T16:00:00+08:00', '高点卖出')
    text, detail = latest_conclusion_change(tmp_path, STOCK, as_of='2026-12-09')
    assert text == '2026-12-02\n上升买入 → 下探等待'
    assert '16:00' in detail


def test_new_observation_point_resets_window_and_no_reports_is_unknown(tmp_path):
    from src.research.conclusion_changes import latest_conclusion_change
    assert latest_conclusion_change(tmp_path, STOCK)[0] == '2026-12-01\n暂无有效日级结论'
    save(tmp_path, '2026-12-01T16:00:00+08:00', '高点卖出')
    save(tmp_path, '2026-12-02T16:00:00+08:00')
    reset = dict(STOCK, watch_started_at='2026-12-03T10:00:00+08:00')
    assert latest_conclusion_change(tmp_path, reset, as_of='2026-12-09')[0] == '2026-12-03\n未变更（下探等待）'
    assert latest_conclusion_change(tmp_path, {'symbol': '000001.SZ', 'buy_flag': 'watch'})[0] == '—\n缺少观察日期'


def test_publication_archives_and_history_survives_report_removal(tmp_path):
    from src.research.daily_reports import write_daily_report
    from src.research.conclusion_changes import latest_conclusion_change
    write_daily_report(report('2026-12-01T16:00:00+08:00'), tmp_path, symbol=STOCK['symbol'])
    path = write_daily_report(report('2026-12-02T16:00:00+08:00', '上升买入'), tmp_path, symbol=STOCK['symbol'])
    path.unlink()
    assert latest_conclusion_change(tmp_path, STOCK, as_of='2026-12-09')[0] == '2026-12-02\n下探等待 → 上升买入'


def test_buy_preserves_watch_start_and_new_cycle_excludes_old_conclusions(tmp_path):
    from src.research.conclusion_changes import latest_conclusion_change
    save(tmp_path, '2026-11-30T16:00:00+08:00', '高点卖出')
    save(tmp_path, '2026-12-02T16:00:00+08:00')
    buy = dict(STOCK, buy_flag='buy', purchase_date='2026-12-03')
    assert '高点卖出 → 下探等待' in latest_conclusion_change(tmp_path, buy, as_of='2026-12-09')[0]
    reentered = dict(buy, first_selected_at='2026-12-02T10:00:00+08:00', watch_started_at='')
    assert latest_conclusion_change(tmp_path, reentered, as_of='2026-12-09')[0] == '2026-12-03\n未变更（下探等待）'


def test_retention_saves_conclusions_before_deleting_non_monday_reports(tmp_path):
    from src.research.report_retention import cleanup_analysis_reports
    from src.research.conclusion_changes import latest_conclusion_change
    from src.utils.hold_stock_io import _shanghai_datetime
    old = save(tmp_path, '2026-12-01T16:00:00+08:00')
    changed = save(tmp_path, '2026-12-02T16:00:00+08:00', '上升买入')
    cleanup_analysis_reports(tmp_path, now=_shanghai_datetime('2026-12-12T16:00:00+08:00'))
    assert not old.exists() and not changed.exists()
    assert latest_conclusion_change(tmp_path, STOCK, as_of='2026-12-12')[0] == '2026-12-02\n下探等待 → 上升买入'


def test_failed_publication_rolls_back_conclusion_archive(tmp_path, monkeypatch):
    from src.research import daily_reports
    value = report('2026-12-02T16:00:00+08:00', '上升买入')
    def fail(*args):
        raise OSError('publication failed')
    monkeypatch.setattr(daily_reports, '_publish_summary', fail)
    import pytest
    with pytest.raises(OSError, match='publication failed'):
        daily_reports.commit_prediction_reports(value, [value], tmp_path,
                                                outcome_path=tmp_path/'runs/new/outcome.json')
    assert not list((tmp_path/'conclusion_history').glob('*/*.json'))


def test_timezone_conversion_and_mock_are_not_false_changes(tmp_path):
    from src.research.conclusion_changes import latest_conclusion_change
    save(tmp_path, '2026-11-30T16:00:00+08:00')
    save(tmp_path, '2026-12-02T17:00:00+00:00', '上升买入')
    save(tmp_path, '2026-12-04T16:00:00+08:00', '高点卖出', data_identity='mock')
    text, detail = latest_conclusion_change(tmp_path, STOCK, as_of='2026-12-09')
    assert text == '2026-12-03\n下探等待 → 上升买入'
    assert '01:00:00' in detail


def test_table_places_change_after_days_and_refreshes(tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QApplication
    from src.qt import holdings_widget as ui
    from test_tracking_async import wait_for_refresh
    app = QApplication.instance() or QApplication([])
    (tmp_path/'hold_stock.json').write_text(json.dumps({'hold_stocks': [STOCK]}))
    save(tmp_path, '2026-12-01T16:00:00+08:00')
    w = ui.HoldingsWidget(tmp_path)
    try:
        wait_for_refresh(w)
        table = w.holdings_table
        col = next(i for i in range(table.columnCount())
                   if table.horizontalHeaderItem(i).text() == '上一次变更日期')
        assert table.horizontalHeader().visualIndex(col) == table.horizontalHeader().visualIndex(3) + 1
        assert '未变更' in table.item(0, col).text()
        save(tmp_path, '2026-12-02T16:00:00+08:00', '上升买入')
        w.reload_pool(); wait_for_refresh(w)
        assert table.item(0, col).text() == '2026-12-02\n下探等待 → 上升买入'
    finally:
        w.close()
