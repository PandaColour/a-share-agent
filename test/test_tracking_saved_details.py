import json
import threading
from PyQt6.QtWidgets import QApplication
from src.research.tracking_metrics import calculate_tracking_metrics
from src.qt import holdings_widget as ui
from test_tracking_async import wait_for_refresh


def test_days_and_missing_baseline_are_available_without_network():
    row={'buy_flag':'watch','watch_started_at':'2026-11-24T18:00:00+08:00','watch_price':22.32}
    result=calculate_tracking_metrics(row,as_of='2026-11-26')
    assert result['holding_days']==2
    assert result['baseline_price']==22.32
    missing=calculate_tracking_metrics({'buy_flag':'watch'},as_of='2026-11-26')
    assert '更新观察点' in missing['note']
    assert missing['baseline_price'] is None and missing['profit'] is None


def test_saved_watch_details_display_before_slow_report_read(tmp_path,monkeypatch):
    app=QApplication.instance() or QApplication([])
    row={'symbol':'000001.SZ','buy_flag':'watch','watch_started_at':'2026-11-24T18:00:00+08:00',
         'watch_price':22.32,'watch_quote_date':'2026-11-24','watch_quote_source':'tushare.daily'}
    (tmp_path/'hold_stock.json').write_text(json.dumps({'hold_stocks':[row]}))
    gate=threading.Event();entered=threading.Event()
    def slow(*args):
        entered.set(); assert gate.wait(3)
        return '下探等待','fixture'
    monkeypatch.setattr(ui,'latest_holding_conclusion',slow)
    w=ui.HoldingsWidget(tmp_path)
    try:
        assert entered.wait(1)
        app.processEvents()
        assert w.holdings_table.rowCount()==1
        assert w.holdings_table.item(0,2).text()=='2026-11-24'
        assert w.holdings_table.item(0,4).text()=='22.32'
        assert w.holdings_table.item(0,5).text()=='22.32'
        assert '缓存' in w.holdings_table.item(0,8).text()
        gate.set();wait_for_refresh(w)
    finally:gate.set();w.close()


def test_buy_recomputes_using_saved_cost_and_cached_quote():
    from src.research.tracking_metrics import cached_tracking_metrics
    stock={'buy_flag':'buy','cost':20,'purchase_date':'2026-11-25'}
    cached={'current_price':22,'quote_date':'2026-11-25','quote_source':'tushare.daily'}
    result=cached_tracking_metrics(stock,cached,as_of='2026-11-26')
    assert result['baseline_price']==20 and result['profit']==2
    assert result['holding_days']==1 and result['start_date']=='2026-11-25'
    assert '缓存' in result['note']


def test_quote_failure_preserves_saved_watch_baseline_and_labels_staleness():
    from src.research.tracking_metrics import collect_tracking_metrics
    row={'symbol':'000001.SZ','buy_flag':'watch','watch_started_at':'2026-11-24T18:00:00+08:00',
         'watch_price':22.32,'watch_quote_date':'2026-11-24','watch_quote_source':'tushare.daily'}
    def fail(*args,**kwargs):raise ValueError('source unavailable')
    result=collect_tracking_metrics([row],as_of='2026-11-26',quote_loader=fail)[0]
    assert result['current_price'] is None and result['holding_days']==2
    assert result['baseline_price']==22.32
    assert result['quote_date']==''
    assert '失败' in result['note'] and '缓存' not in result['note']
