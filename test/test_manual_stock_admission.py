import json
import os
from types import SimpleNamespace

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import pytest

from src.research.manual_stock import resolve_stock
from src.utils.hold_stock_io import add_manual_stock, holding_analysis_eligible


DIRECTORY = [{'ts_code': '300274.SZ', 'name': '阳光电源', 'list_status': 'L'},
             {'ts_code': '000001.SZ', 'name': '平安银行', 'list_status': 'L'}]
TODAY = '2026-11-24T13:30:00+08:00'


@pytest.mark.parametrize('query', ['300274', '300274.sz', ' 阳光电源 '])
def test_resolves_code_or_exact_name_from_real_directory_contract(query):
    client = SimpleNamespace(query=lambda *args: DIRECTORY)
    assert resolve_stock(query, client=client)['symbol'] == '300274.SZ'


def test_lookup_errors_do_not_guess_stock_identity():
    client = SimpleNamespace(query=lambda *args: DIRECTORY)
    for query in ('', '阳光', '123456', '300274.SH'):
        with pytest.raises(ValueError):
            resolve_stock(query, client=client)
    duplicate = SimpleNamespace(query=lambda *args: [*DIRECTORY, dict(DIRECTORY[0], ts_code='600001.SH')])
    with pytest.raises(ValueError, match='多个'):
        resolve_stock('阳光电源', client=duplicate)
    def fail(*args):
        raise RuntimeError('API unavailable')
    with pytest.raises(RuntimeError):
        resolve_stock('阳光电源', client=SimpleNamespace(query=fail))


def read_row(root):
    return json.loads((root / 'hold_stock.json').read_text())['hold_stocks'][0]


def test_manual_admission_is_today_only_and_has_no_fabricated_thesis(tmp_path):
    stock = resolve_stock('阳光电源', client=SimpleNamespace(query=lambda *args: DIRECTORY))
    row = add_manual_stock(stock, output_dir=tmp_path, as_of=TODAY)
    assert row == read_row(tmp_path)
    assert row['selection_reason'] == '用户主动选择'
    assert row['selection_source'] == 'manual'
    assert row['buy_flag'] == '' and row['cost'] == 0 and row['purchase_date'] == ''
    assert row['entry_origin']['selection_reason'] == '用户主动选择'
    assert 'thesis' not in row
    assert holding_analysis_eligible(row, TODAY)
    assert not holding_analysis_eligible(row, '2026-11-25')
    add_manual_stock(stock, output_dir=tmp_path, as_of=TODAY)
    assert len(json.loads((tmp_path / 'hold_stock.json').read_text())['hold_stocks']) == 1


@pytest.mark.parametrize('status', ['watch', 'buy', True])
def test_manual_duplicate_preserves_live_tracking_and_origin(tmp_path, status):
    old = {'symbol': '300274.SZ', 'name': '阳光电源', 'buy_flag': status,
           'cost': 100, 'purchase_date': '2026-11-20', 'first_selected_at': '2026-11-20',
           'selection_reason': '原始原因', 'entry_origin': {'thesis_ref': 'original'},
           'watch_price': 98, 'watch_started_at': '2026-11-20'}
    path = tmp_path / 'hold_stock.json'
    path.write_text(json.dumps({'hold_stocks': [old], 'custom': 123}))
    add_manual_stock({'symbol': '300274.SZ', 'name': '阳光电源'}, output_dir=tmp_path, as_of=TODAY)
    assert read_row(tmp_path) == old
    assert json.loads(path.read_text())['custom'] == 123


@pytest.mark.parametrize('status', ['sell', ''])
def test_readding_closed_or_expired_stock_creates_new_cycle(tmp_path, status):
    old = {'symbol': '300274.SZ', 'name': '阳光电源', 'buy_flag': status,
           'first_selected_at': '2026-11-20', 'cost': 100, 'purchase_date': '2026-11-20',
           'thesis': {'hypothesis': '旧假设'}, 'entry_origin': {'thesis_ref': 'old'}}
    (tmp_path / 'hold_stock.json').write_text(json.dumps({'hold_stocks': [old]}))
    row = add_manual_stock({'symbol': '300274.SZ', 'name': '阳光电源'}, output_dir=tmp_path, as_of=TODAY)
    assert row['first_selected_at'] == TODAY and row['buy_flag'] == ''
    assert row['tracking_history'] == [old]
    assert 'thesis' not in row


def test_manual_provenance_reaches_analysis_without_hotspot_invention(tmp_path):
    from src.research.holding_inputs import holding_provenance
    from src.research.holding_history import collect_holding_history
    row = add_manual_stock({'symbol': '300274.SZ', 'name': '阳光电源'}, output_dir=tmp_path, as_of=TODAY)
    provenance = holding_provenance(row, TODAY)
    assert provenance['selection_reason'] == '用户主动选择'
    assert provenance['selection_source'] == 'manual'
    assert provenance['hotspot_roles'] == []
    assert '缺少首次入池热点' not in provenance['note']
    assert collect_holding_history(tmp_path, row['symbol'], TODAY, row)['original_thesis'] is None


@pytest.fixture
def app():
    from PyQt6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_page_manual_add_refreshes_and_uses_same_analysis_pool(app, tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QDialog
    from PyQt6.QtCore import Qt
    from src.qt.report_pages import HoldingReportPage, StockLookupDialog
    from src.research.live_analysis import _research_symbols
    from src.utils.hold_stock_io import _shanghai_datetime
    def accept(dialog):
        assert dialog.query == '阳光电源'
        dialog.stock = {'symbol': '300274.SZ', 'name': '阳光电源', 'identity_source': 'tushare.stock_basic'}
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(StockLookupDialog, 'exec', accept)
    page = HoldingReportPage(tmp_path)
    signals = []
    page.pool_changed.connect(lambda: signals.append(True))
    page.stock_input.setText('阳光电源')
    page.add_stock_button.click()
    assert signals == [True]
    assert page.stock_list.currentItem().data(Qt.ItemDataRole.UserRole) == '300274.SZ'
    assert page.stock_input.text() == ''
    assert '开始持股分析' in page.admission_label.text()
    assert _research_symbols(SimpleNamespace(output_dir=tmp_path, as_of=_shanghai_datetime().isoformat())) == ['300274.SZ']
    page.set_running(True)
    assert not page.add_stock_button.isEnabled() and not page.stock_input.isEnabled()
    page.set_running(False)
    assert page.add_stock_button.isEnabled()
    page.close()


@pytest.mark.parametrize('outcome', ['cancel', 'failed', 'started_during_lookup'])
def test_page_lookup_does_not_write_on_cancel_failure_or_analysis_start(app, tmp_path, monkeypatch, outcome):
    from PyQt6.QtWidgets import QDialog
    from src.qt.report_pages import HoldingReportPage, StockLookupDialog
    page = HoldingReportPage(tmp_path)
    def lookup(dialog):
        if outcome == 'failed':
            dialog.error = 'Tushare unavailable'
        if outcome == 'started_during_lookup':
            page.set_running(True)
            dialog.stock = {'symbol': '300274.SZ', 'name': '阳光电源'}
            return QDialog.DialogCode.Accepted
        return QDialog.DialogCode.Rejected
    monkeypatch.setattr(StockLookupDialog, 'exec', lookup)
    page.stock_input.setText('阳光电源')
    page.add_stock_button.click()
    assert not (tmp_path / 'hold_stock.json').exists()
    if outcome == 'failed':
        assert 'unavailable' in page.admission_label.text()
    page.close()


def test_rendered_report_identifies_manual_reason(app, tmp_path):
    from test_holding_report_ui import stock
    from src.research.holding_inputs import holding_provenance
    from src.qt.holding_report import holding_html
    from src.research.report_narratives import holding_markdown
    row = add_manual_stock({'symbol': '000001.SZ', 'name': '平安银行'}, output_dir=tmp_path, as_of=TODAY)
    report = stock()
    report['holding_analysis']['chart_path'] = 'test-chart.png'
    report['holding_analysis']['provenance'] = holding_provenance(row, TODAY)
    assert '用户主动选择' in holding_html(report)
    assert '缺少首次入池热点' not in holding_html(report)
    assert '用户主动选择' in '\n'.join(holding_markdown(report))


def test_readmission_does_not_display_previous_cycle_prediction(app, tmp_path):
    from test_research_report_pages import prediction
    from src.qt.report_pages import HoldingReportPage
    old = {'symbol': '000001.SZ', 'name': '平安银行', 'buy_flag': 'sell', 'first_selected_at': '2026-11-19'}
    (tmp_path / 'hold_stock.json').write_text(json.dumps({'hold_stocks': [old]}))
    directory = tmp_path / '000001.SZ'
    directory.mkdir()
    (directory / '2026-11-20.json').write_text(json.dumps(prediction('20', '旧周期的预测')))
    add_manual_stock({'symbol': '000001.SZ', 'name': '平安银行'}, output_dir=tmp_path)
    page = HoldingReportPage(tmp_path)
    page.load_latest()
    assert page.current_report is None
    assert '用户主动选择' in page.business_text.toPlainText()
    assert '旧周期的预测' not in page.prediction_text.toPlainText()
    page.close()


def test_latest_v5_report_uses_full_holding_renderer(app, tmp_path, monkeypatch):
    from test_holding_report_ui import stock
    from test_research_report_pages import prediction
    from src.qt.report_pages import HoldingReportPage
    from src.research.holding_inputs import holding_provenance
    from src.utils.hold_stock_io import _shanghai_datetime
    stamp = _shanghai_datetime().isoformat()
    entry = add_manual_stock({'symbol': '000001.SZ', 'name': '平安银行'}, output_dir=tmp_path, as_of=stamp)
    report = prediction('20', 'reason')
    row = stock()
    row['holding_analysis'].update(version=5, provenance=holding_provenance(entry, stamp))
    report.update(stocks=[row], generated_at=stamp)
    monkeypatch.setattr('src.qt.report_pages.latest_report', lambda *args: (tmp_path / 'report.json', report))
    page = HoldingReportPage(tmp_path)
    page.load_latest()
    assert '用户主动选择' in page.business_text.toPlainText()
    assert '一月预测' in page.business_text.toPlainText()
    assert page.prediction_group.isHidden()
    page.close()
