import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PyQt6.QtWidgets import QApplication
from PyQt6.QtTest import QTest
from src.research.intraday_state import write_json, episode_key


def test_result_in_table_and_top_of_stock_report(tmp_path):
    from src.qt.holdings_widget import HoldingsWidget
    from src.qt.report_pages import HoldingReportPage
    app=QApplication.instance() or QApplication([])
    stock={'symbol':'000977.SZ','name':'浪潮信息','buy_flag':'watch'}
    write_json(tmp_path/'hold_stock.json',{'hold_stocks':[stock]})
    tracking=HoldingsWidget(tmp_path);page=HoldingReportPage(tmp_path)
    try:
        for _ in range(100):
            QTest.qWait(10)
            if tracking._worker is None: break
        page.load_latest()
        result={'symbol':stock['symbol'],'episode':episode_key(stock),'status':'success',
                'as_of':'2026-11-27T10:00:12+08:00','completed_at':'2026-11-27T10:00:40+08:00',
                'quote':{'close':42,'time':'2026-11-27T10:00:00+08:00'},
                'decision':{'label':'上升买入','reason':'放量回升','change':'由等待转为上升'},'coverage':{}}
        tracking.update_intraday(result);page.update_intraday(result)
        assert '上升买入' in tracking.holdings_table.item(0,12).text()
        assert '放量回升' in page.monitor_panel.toPlainText()
        assert page.monitor_panel.parentWidget().layout().indexOf(page.monitor_panel) < page.monitor_panel.parentWidget().layout().indexOf(page.business_group)
        assert '行情时点' in page.monitor_panel.toPlainText()
    finally:
        tracking.shutdown();tracking.close();page.close()


def test_independent_jobs_deduplicate_and_calendar_gate(tmp_path):
    import threading
    from src.qt.intraday_controller import IntradayController
    from src.research.intraday_state import local_time
    app=QApplication.instance() or QApplication([])
    gate=threading.Event();entered=threading.Event()
    class Service:
        cancelled=threading.Event()
        def __init__(self): self.calls=[]
        def calendar(self): return {'date':'2026-11-27','is_open':True}
        def collect(self,kind):
            self.calls.append(kind);entered.set();gate.wait(2)
            return {'snapshot_id':kind,'items':[],'last_error':None}
        def monitor(self,settings,publish): self.calls.append('monitor');return []
        def cancel(self): self.cancelled.set();gate.set()
        def resume(self): self.cancelled.clear()
    service=Service()
    controller=IntradayController(tmp_path,lambda:{'default_backend':'codex','role_backends':{}},service=service,
        clock=lambda:local_time('2026-11-27T10:00:12+08:00'))
    try:
        controller.set_enabled(True)
        controller.tick()
        for _ in range(30): QTest.qWait(5)
        assert entered.wait(1)
        for _ in range(4): controller.tick()
        assert service.calls.count('news') == 1
        assert service.calls.count('social') == 1
        assert service.calls.count('monitor') == 1
        gate.set()
        for _ in range(30): QTest.qWait(5)
    finally: controller.shutdown()


def test_missing_timestamp_never_looks_like_current_time():
    from src.qt.intraday_view import short_time
    assert short_time(None) == '未提供'
    assert short_time('') == '未提供'


def test_worker_completion_pushes_both_views_without_refresh(tmp_path, monkeypatch):
    from src.qt.main_window import MainWindow
    from src.qt import holdings_widget as ui
    app=QApplication.instance() or QApplication([])
    stock={'symbol':'000977.SZ','name':'浪潮信息','buy_flag':'watch'}
    write_json(tmp_path/'hold_stock.json',{'hold_stocks':[stock]})
    monkeypatch.setattr(ui,'collect_tracking_metrics',lambda rows:[ui.calculate_tracking_metrics(r) for r in rows])
    window=MainWindow(output_dir=tmp_path,settings_path=tmp_path/'agents.json')
    try:
        window.intraday.timer.stop()
        window.holdings_widget.reload_pool(fetch_quotes=False)
        window.hold_analysis_page.load_latest()
        for _ in range(100):
            QTest.qWait(10)
            if window.holdings_widget._worker is None:break
        result={'symbol':stock['symbol'],'episode':episode_key(stock),'status':'success',
                'as_of':'2026-12-03T10:00:12+08:00','completed_at':'2026-12-03T10:00:40+08:00',
                'quote':{'close':42,'time':'2026-12-03T10:00:00+08:00'},
                'decision':{'label':'上升买入','reason':'五分钟放量回升','change':'由等待转强'},'coverage':{}}
        def operation(emit): emit(result);return [result]
        assert window.intraday._launch('monitor','test',operation)
        for _ in range(100):
            QTest.qWait(10)
            if not window.intraday.jobs:break
        table=window.holdings_widget.holdings_table
        assert '上升买入' in table.item(0,12).text()
        assert '由等待转强' in table.item(0,13).text()
        assert '五分钟放量回升' in window.hold_analysis_page.monitor_panel.toPlainText()
    finally:window.close()
