"""Background tracking refresh stays responsive and deduplicates active work."""
import json
import os
import threading
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtWidgets import QApplication, QWidget, QHBoxLayout, QPushButton, QStackedWidget
from PyQt6.QtCore import QEventLoop, QTimer, Qt
from PyQt6.QtTest import QTest
from src.qt import holdings_widget as ui


def wait_for_refresh(widget):
    loop = QEventLoop()
    poll = QTimer()
    poll.timeout.connect(lambda: loop.quit() if widget._worker is None else None)
    poll.start(5)
    deadline = QTimer()
    deadline.setSingleShot(True)
    deadline.timeout.connect(loop.quit)
    deadline.start(5000)
    if widget._worker is not None:
        loop.exec()
    poll.stop(); deadline.stop()
    assert widget._worker is None, 'tracking refresh did not finish'


def test_report_reads_are_background_and_refresh_deduplicates(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    (tmp_path/'hold_stock.json').write_text(json.dumps({'hold_stocks':[
        {'symbol':'000001.SZ', 'buy_flag':'watch'}]}))
    entered = threading.Event(); release = threading.Event(); threads = []
    main_thread = threading.get_ident()
    def conclusion(*args):
        threads.append(threading.get_ident())
        entered.set()
        assert release.wait(3), 'report read blocked the UI thread'
        return '下探等待', 'test evidence'
    monkeypatch.setattr(ui, 'latest_holding_conclusion', conclusion)
    widget = ui.HoldingsWidget(tmp_path)
    try:
        assert entered.wait(1)
        worker = widget._worker
        assert worker is not None
        widget.reload_pool(); widget.reload_pool()
        assert widget._worker is worker
        release.set()
        wait_for_refresh(widget)
        assert all(thread != main_thread for thread in threads)
        assert widget.holdings_table.item(0,11).text() == '下探等待'
        # Explicit quote refresh and repeated navigation share one in-flight worker.
        gate = threading.Event(); calls = []
        def collect(rows):
            calls.append(1); assert gate.wait(3)
            return [ui.calculate_tracking_metrics(r) for r in rows]
        monkeypatch.setattr(ui, 'collect_tracking_metrics', collect)
        widget.refresh_holdings(); worker = widget._worker
        for _ in range(5): widget.refresh_holdings()
        assert widget._worker is worker
        gate.set(); wait_for_refresh(widget)
        assert len(calls) == 1
    finally:
        release.set()
        widget.close()


def test_failed_refresh_keeps_table_and_allows_retry(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    path = tmp_path/'hold_stock.json'
    data = json.dumps({'hold_stocks':[{'symbol':'000001.SZ', 'buy_flag':'watch'}]})
    path.write_text(data)
    widget = ui.HoldingsWidget(tmp_path)
    try:
        wait_for_refresh(widget)
        path.write_text('broken json')
        widget.reload_pool(); wait_for_refresh(widget)
        assert widget.holdings_table.item(0,0).text() == '000001.SZ'
        assert '刷新失败' in widget.status_label.text()
        assert widget.refresh_btn.isEnabled()
        assert widget.table_stack.currentWidget() is widget.holdings_table
        path.write_text(data)
        widget.reload_pool(); wait_for_refresh(widget)
        assert '已加载' in widget.status_label.text()
    finally:
        widget.close()


def test_pool_change_during_refresh_does_not_restore_sold_stock(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    path = tmp_path/'hold_stock.json'
    row = {'symbol':'000001.SZ', 'buy_flag':'watch'}
    path.write_text(json.dumps({'hold_stocks':[row]}))
    widget = ui.HoldingsWidget(tmp_path)
    gate = threading.Event(); entered = threading.Event()
    def collect(rows):
        entered.set(); assert gate.wait(3)
        return [ui.calculate_tracking_metrics(r) for r in rows]
    monkeypatch.setattr(ui, 'collect_tracking_metrics', collect)
    try:
        wait_for_refresh(widget)
        widget.refresh_holdings(); assert entered.wait(1)
        worker = widget._worker
        path.write_text(json.dumps({'hold_stocks':[dict(row,buy_flag='sell')]}))
        widget.reload_pool()
        assert widget._worker is worker
        gate.set(); wait_for_refresh(widget)
        assert widget.holdings_table.rowCount() == 0
    finally:
        gate.set(); widget.close()


def test_close_during_refresh_detaches_ui_and_releases_worker(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    path = tmp_path/'hold_stock.json'
    path.write_text(json.dumps({'hold_stocks':[{'symbol':'000001.SZ','buy_flag':'watch'}]}))
    gate = threading.Event(); entered = threading.Event()
    def conclusion(*args):
        entered.set(); assert gate.wait(3)
        return '下探等待', 'fixture'
    monkeypatch.setattr(ui, 'latest_holding_conclusion', conclusion)
    widget = ui.HoldingsWidget(tmp_path)
    assert entered.wait(1)
    worker = widget._worker
    widget.close()
    assert widget._worker is None
    gate.set()
    assert worker.wait(3000)
    app.processEvents()
    assert worker not in ui._ACTIVE_WORKERS
    assert widget.holdings_table.rowCount() == 0


def test_loading_is_page_local_and_navigation_does_not_duplicate_refresh(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    (tmp_path/'hold_stock.json').write_text(json.dumps({'hold_stocks':[
        {'symbol':'000001.SZ', 'buy_flag':'watch'}]}))
    widget = ui.HoldingsWidget(tmp_path)
    wait_for_refresh(widget)
    gate = threading.Event(); entered = threading.Event(); calls = []
    def collect(rows):
        calls.append(1); entered.set(); assert gate.wait(3)
        return [ui.calculate_tracking_metrics(r) for r in rows]
    monkeypatch.setattr(ui, 'collect_tracking_metrics', collect)
    window = QWidget(); layout = QHBoxLayout(window)
    navigation = QPushButton('其他页面'); layout.addWidget(navigation)
    pages = QStackedWidget(); pages.addWidget(widget); pages.addWidget(QWidget())
    layout.addWidget(pages)
    navigation.clicked.connect(lambda: pages.setCurrentIndex(1))
    window.show()
    try:
        widget.refresh_holdings(); assert entered.wait(1)
        worker = widget._worker
        app.processEvents()
        assert widget.loading_page.isVisible()
        assert not widget.holdings_table.isVisible()
        assert QApplication.activeModalWidget() is None
        QTest.mouseClick(navigation, Qt.MouseButton.LeftButton)
        assert pages.currentIndex() == 1
        assert not widget.loading_page.isVisible()
        pages.setCurrentIndex(0); widget.refresh_holdings()
        assert widget._worker is worker
        assert widget.loading_page.isVisible()
        gate.set(); wait_for_refresh(widget)
        assert len(calls) == 1
        assert widget.table_stack.currentWidget() is widget.holdings_table
        assert not widget.loading_page.isVisible()
    finally:
        gate.set(); widget.close(); window.close()
