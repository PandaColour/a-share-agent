import json
import os
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import pytest
from PyQt6.QtWidgets import QApplication, QDialog, QMessageBox

from src.utils import hold_stock_io as pool


@pytest.fixture(autouse=True)
def recorded_watch_quote(monkeypatch):
    from src.qt.watch_point import WatchQuoteDialog
    def accept(self):
        self.quote={'price':10,'date':'2026-11-20','source':'test fixture'}
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(WatchQuoteDialog,'exec',accept)


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def write_pool(tmp_path, rows):
    path = tmp_path / 'hold_stock.json'
    path.write_text(json.dumps({'hold_stocks': rows, 'custom': 'preserved'}))
    return path


@pytest.mark.parametrize('row, expected', [
    ({'buy_flag': 'buy'}, True), ({'buy_flag': True}, True),
    ({'buy_flag': 'watch'}, True), ({'buy_flag': False}, False),
    ({'buy_flag': 'sell'}, False), ({'buy_flag': 'invalid'}, False), ({}, False),
    ({'buy_flag': 'sell', 'first_selected_at': '2026-11-21'}, False),
    ({'buy_flag': 'sell', 'first_selected_at': '2026-11-20', 'last_selected_at': '2026-11-21'}, False),
    ({'first_selected_at': '2026-11-20T17:00:00+00:00'}, True),
    ({'first_selected_at': 'invalid'}, False),
])
def test_holding_analysis_eligibility_uses_first_shanghai_day(row, expected):
    assert pool.holding_analysis_eligible(row, '2026-11-21') is expected


def test_status_changes_preserve_origin_and_start_only_once(tmp_path):
    original = {'symbol': '000001.SZ', 'buy_flag': 'sell', 'entry_origin': {'thesis_ref': 'old'},
                'first_selected_at': '2026-11-01', 'thesis': {'hypothesis': 'original'}}
    path = write_pool(tmp_path, [original, {'symbol': '600519.SH', 'buy_flag': 'unknown'}])
    pool.set_stock_tracking_status('000001.SZ', 'watch', watch_quote={'price':10,'date':'2026-11-20','source':'test fixture'}, hold_stock_path=path, as_of='2026-11-21')
    pool.set_stock_tracking_status('000001.SZ', 'buy', cost=12.34, purchase_date='2026-11-20',
                                   hold_stock_path=path, as_of='2026-11-22')
    config = json.loads(path.read_text())
    row = config['hold_stocks'][0]
    assert row['cost'] == 12.34 and row['purchase_date'] == '2026-11-20' and row['buy_flag'] == 'buy'
    assert row['analysis_tracking_started_at'].startswith('2026-11-01')
    assert row['entry_origin'] == original['entry_origin']
    assert row['first_selected_at'] == '2026-11-01' and row['thesis'] == original['thesis']
    assert config['hold_stocks'][1]['buy_flag'] == 'unknown'
    pool.set_stock_tracking_status('000001.SZ', 'watch', watch_quote={'price':10,'date':'2026-11-20','source':'test fixture'}, hold_stock_path=path)
    row = json.loads(path.read_text())['hold_stocks'][0]
    assert (row['cost'], row['purchase_date'], row['buy_flag']) == (0, '', 'watch')


@pytest.mark.parametrize('cost', [0, -1, float('nan'), float('inf'), True])
def test_invalid_purchase_does_not_write(tmp_path, cost):
    path = write_pool(tmp_path, [{'symbol': '000001.SZ', 'buy_flag': 'watch'}])
    before = path.read_bytes()
    with pytest.raises(ValueError):
        pool.set_stock_tracking_status('000001.SZ', 'buy', cost=cost, purchase_date='2026-11-20', hold_stock_path=path)
    assert path.read_bytes() == before


def test_cli_and_page_pool_share_eligibility(tmp_path):
    from src.qt.report_repository import pool_stocks
    from src.research.live_analysis import _research_symbols
    write_pool(tmp_path, [
        {'symbol': '000001.SZ', 'buy_flag': 'watch'},
        {'symbol': '600519.SH', 'buy_flag': 'sell', 'first_selected_at': '2026-11-21'},
        {'symbol': '000002.SZ', 'buy_flag': 'unknown'},
        {'symbol': '000003.SZ', 'buy_flag': 'sell', 'first_selected_at': '2026-11-20', 'last_selected_at': '2026-11-21'},
    ])
    assert len(pool_stocks(tmp_path)) == 4
    expected = ['000001.SZ']
    assert [r['symbol'] for r in pool_stocks(tmp_path, holding_only=True, as_of='2026-11-21')] == expected
    assert _research_symbols(SimpleNamespace(output_dir=tmp_path, as_of='2026-11-21')) == expected


def test_row_buttons_cancel_and_update_selected_stock(app, tmp_path):
    from src.qt.report_pages import HoldingReportPage, PurchaseDialog
    today=pool._shanghai_datetime().date().isoformat()
    path = write_pool(tmp_path, [{'symbol': '000001.SZ', 'buy_flag': '', 'first_selected_at': today},
                                {'symbol': '600519.SH', 'buy_flag': 'buy', 'cost': 123, 'purchase_date': '2026-11-01'}])
    page = HoldingReportPage(tmp_path)
    try:
        page.load_latest()
        before = path.read_bytes()
        with patch.object(PurchaseDialog, 'exec', return_value=QDialog.DialogCode.Rejected):
            page.row_actions['000001.SZ']['buy'].click()
        assert path.read_bytes() == before
        assert page.stock_list.currentItem().data(256) == '000001.SZ'
        assert page.row_actions['600519.SH']=={}
        changes = []
        page.pool_changed.connect(lambda: changes.append(True))
        page.row_actions['000001.SZ']['watch'].click()
        row = json.loads(path.read_text())['hold_stocks'][0]
        assert (row['cost'], row['purchase_date'], row['buy_flag']) == (0, '', 'watch')
        assert changes == [True]
        assert set(page.row_actions['000001.SZ'])=={'buy'}
        page.set_running(True)
        assert all(not button.isEnabled() for actions in page.row_actions.values() for button in actions.values())
        page.load_latest()
        assert all(not button.isEnabled() for actions in page.row_actions.values() for button in actions.values())
    finally:
        page.close()


def test_review_button_and_latest_view_are_safe(app, tmp_path):
    from src.qt.review_page import ReviewReportPage
    directory = tmp_path / '复盘'; directory.mkdir()
    (directory / 'latest.json').write_text(json.dumps({'ok': True, 'data_identity': 'real', 'report_kind': 'review',
        'summary': '<img src="file:///secret">', 'lessons': [{'topic': '供需', 'observation': '尚未兑现'}], 'limitations': ['样本不足']}))
    page = ReviewReportPage(tmp_path)
    try:
        modes = []
        page.start_requested.connect(modes.append)
        page.start_button.click()
        assert modes == ['review']
        page.refresh_button.click()
        assert '<img src="file:///secret">' in page.review_browser.toPlainText()
        assert '尚未兑现' in page.review_browser.toPlainText()
        page.set_running(True)
        assert not page.start_button.isEnabled()
    finally:
        page.close()


def test_main_routes_review_and_refreshes_holdings_in_background(app, tmp_path):
    from src.qt.main_window import MainWindow
    write_pool(tmp_path, [{'symbol': '000001.SZ', 'buy_flag': 'watch', 'cost': 0, 'purchase_date': ''}])
    window = MainWindow(output_dir=tmp_path, settings_path=tmp_path / 'agents.json')
    try:
        with patch.object(window.analysis_widget, 'start_analysis') as start:
            window.review_page.start_button.click()
            start.assert_called_once_with('review')
            assert window.stacked_widget.currentWidget() is window.review_page
        from src.research.tracking_metrics import calculate_tracking_metrics
        with patch('src.qt.holdings_widget.collect_tracking_metrics', side_effect=lambda rows: [calculate_tracking_metrics(r) for r in rows]) as quote:
            window.hold_analysis_page.pool_changed.emit()
            from test_tracking_async import wait_for_refresh
            wait_for_refresh(window.holdings_widget)
            quote.assert_called_once()
        assert window.holdings_widget.holdings_table.rowCount() == 1
        assert window.holdings_widget.holdings_table.item(0, 9).text() == '观察'
        window.analysis_widget.running_changed.emit(True)
        assert not window.holdings_widget.isEnabled()
        report = {'ok': True, 'data_identity': 'real', 'report_kind': 'review', 'summary': '真实核验', 'stocks': []}
        window._report_ready(report, str(tmp_path / '复盘' / 'latest.json'))
        assert window.selection_page.output_dir == tmp_path
        assert '真实核验' in window.review_page.review_browser.toPlainText()
    finally:
        window.close()


def test_purchase_dialog_rejects_nonfinite_and_accepts_real_input(app):
    from src.qt.report_pages import PurchaseDialog
    dialog = PurchaseDialog('000001.SZ')
    try:
        dialog.cost_input.setText('nan')
        dialog.accept()
        assert dialog.result() == QDialog.DialogCode.Rejected
        dialog.cost_input.setText('12.34')
        dialog.accept()
        assert dialog.result() == QDialog.DialogCode.Accepted
        assert dialog.values()[0] == 12.34
    finally:
        dialog.close()


def test_new_selection_does_not_promote_unrelated_unknown_state(tmp_path):
    path = write_pool(tmp_path, [{'symbol': '000001.SZ', 'buy_flag': 'unknown'}])
    pool.replace_selected_stocks([{'symbol': '600519.SH', 'name': '测试', 'selection_reason': '证据',
                                   'evidence_ids': ['news:1']}], output_dir=tmp_path,
                                 selection_metadata={'ok': True, 'data_identity': 'real', 'selected_at': '2026-11-21'})
    rows = json.loads(path.read_text())['hold_stocks']
    assert rows[0]['buy_flag'] == 'unknown'
    assert not pool.holding_analysis_eligible(rows[0], '2026-11-21')
    assert rows[1]['buy_flag'] == ''


def test_buy_action_persists_actual_inputs_and_write_failure_keeps_original(app, tmp_path):
    from src.qt.report_pages import HoldingReportPage, PurchaseDialog
    path = write_pool(tmp_path, [{'symbol': '000001.SZ', 'buy_flag': 'watch'}])
    page = HoldingReportPage(tmp_path)
    try:
        page.load_latest()
        before = path.read_bytes()
        with patch.object(PurchaseDialog, 'exec', return_value=QDialog.DialogCode.Accepted), \
             patch.object(PurchaseDialog, 'values', return_value=(12.34, '2026-11-20')):
            with patch.object(pool, 'atomic_write_text', side_effect=OSError('disk full')):
                page.row_actions['000001.SZ']['buy'].click()
            assert path.read_bytes() == before
            assert '保存失败' in page.status_label.text()
            page.row_actions['000001.SZ']['buy'].click()
        row = json.loads(path.read_text())['hold_stocks'][0]
        assert (row['cost'], row['purchase_date'], row['buy_flag']) == (12.34, '2026-11-20', 'buy')
        assert '已买入' in page.stock_list.currentItem().text()
    finally:
        page.close()


def test_new_selection_expires_next_day_until_manual_tracking(tmp_path):
    selected = [{'symbol': '000001.SZ', 'name': '平安', 'selection_reason': '新闻', 'evidence_ids': ['news:1']}]
    path = pool.replace_selected_stocks(selected, output_dir=tmp_path,
        selection_metadata={'ok': True, 'data_identity': 'real', 'selected_at': '2026-11-21T09:00:00+08:00'})
    row = json.loads(path.read_text())['hold_stocks'][0]
    assert row['buy_flag'] == ''
    assert pool.normalize_buy_flag('new') == 'new'
    assert not pool.is_buy_status('new') and not pool.is_watch_status('new')
    assert pool.load_hold_stocks(path)[0]['buy_flag'] == ''
    assert pool.holding_analysis_eligible(row, '2026-11-21')
    assert not pool.holding_analysis_eligible(row, '2026-11-22')
    pool.replace_selected_stocks(selected, output_dir=tmp_path,
        selection_metadata={'ok': True, 'data_identity': 'real', 'selected_at': '2026-11-22T09:00:00+08:00'})
    row = json.loads(path.read_text())['hold_stocks'][0]
    assert row['first_selected_at'].startswith('2026-11-21')
    assert not pool.holding_analysis_eligible(row, '2026-11-22')
    pool.set_stock_tracking_status('000001.SZ', 'watch', watch_quote={'price':10,'date':'2026-11-20','source':'test fixture'}, hold_stock_path=path, as_of='2026-11-22T10:00:00+08:00')
    row = json.loads(path.read_text())['hold_stocks'][0]
    assert row['analysis_tracking_started_at'] == '2026-11-21T09:00:00+08:00'
    assert row['tracking_status_updated_at'] == '2026-11-22T10:00:00+08:00'
    assert pool.holding_analysis_eligible(row, '2026-11-23')


def test_new_holdings_status_is_never_displayed_as_bought(app, tmp_path):
    from src.qt.holdings_widget import HoldingsWidget
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    today = datetime.now(ZoneInfo('Asia/Shanghai')).date()
    rows = [{'symbol': '000001.SZ', 'buy_flag': 'new', 'first_selected_at': str(today), 'cost': 0},
            {'symbol': '600519.SH', 'buy_flag': 'new', 'first_selected_at': str(today - timedelta(days=1)), 'cost': 0}]
    widget = HoldingsWidget(output_dir=tmp_path)
    try:
        widget.update_holdings_table(rows)
        assert widget.holdings_table.rowCount() == 0
    finally:
        widget.close()


def test_future_actual_purchase_rejected_without_writing(tmp_path):
    path = write_pool(tmp_path, [{'symbol': '000001.SZ', 'buy_flag': 'new'}])
    before = path.read_bytes()
    with pytest.raises(ValueError):
        pool.set_stock_tracking_status('000001.SZ', 'buy', cost=12, purchase_date='2026-11-22',
                                       hold_stock_path=path, as_of='2026-11-21')
    assert path.read_bytes() == before


def test_stock_row_delegate_leaves_text_to_widget_and_preserves_item_semantics(app, tmp_path):
    from PyQt6.QtWidgets import QStyleOptionViewItem, QStyle, QLabel
    from src.qt import report_pages
    write_pool(tmp_path, [{'symbol': '000001.SZ', 'name': '平安银行', 'buy_flag': 'watch'}])
    page = report_pages.HoldingReportPage(tmp_path)
    try:
        page.load_latest()
        delegate = page.stock_list.itemDelegate()
        assert type(delegate).__name__ == 'StockRowDelegate'
        item = page.stock_list.item(0)
        option = QStyleOptionViewItem()
        option.state |= QStyle.StateFlag.State_Selected
        delegate.initStyleOption(option, page.stock_list.model().index(0, 0))
        assert option.text == ''
        assert option.state & QStyle.StateFlag.State_Selected
        assert '000001.SZ' in item.text() and '平安银行' in item.text()
        row_widget = page.stock_list.itemWidget(item)
        label = row_widget.findChild(QLabel)
        assert label.text() == item.text()
        page.resize(1350, 900)
        page.show()
        app.processEvents()
        assert label.height() >= label.sizeHint().height()
        assert '平安银行' in page.stock_title.text()
    finally:
        page.close()
