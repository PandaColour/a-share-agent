import json
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import pytest
from src.utils import hold_stock_io as pool
from test_tracking_async import wait_for_refresh


def test_sell_reselection_starts_new_cycle_and_preserves_history(tmp_path):
    previous={'symbol':'000001.SZ','buy_flag':'buy','cost':10,'purchase_date':'2026-11-01',
              'first_selected_at':'2026-11-01','entry_origin':{'thesis_ref':'old'},
              'analysis_tracking_started_at':'2026-11-01','watch_started_at':'2026-11-01'}
    path=tmp_path/'hold_stock.json'
    path.write_text(json.dumps({'hold_stocks':[previous]}))
    pool.set_stock_tracking_status('000001.SZ','sell',hold_stock_path=path,as_of='2026-11-23')
    sold=json.loads(path.read_text())['hold_stocks'][0]
    assert not pool.holding_analysis_eligible(sold,'2026-11-23')
    selected={'symbol':'000001.SZ','name':'平安','selection_reason':'new','evidence_ids':['news:1'],
              'thesis':{'thesis_ref':'new','hotspot_context':[{'name':'new'}]}}
    pool.replace_selected_stocks([selected],output_dir=tmp_path,
        selection_metadata={'ok':True,'data_identity':'real','selected_at':'2026-11-23T10:00:00+08:00'})
    row=json.loads(path.read_text())['hold_stocks'][0]
    assert (row['buy_flag'],row['cost'],row['purchase_date'])==('',0,'')
    assert row['first_selected_at']=='2026-11-23T10:00:00+08:00'
    assert row['entry_origin']['thesis_ref']=='new'
    assert 'analysis_tracking_started_at' not in row and 'watch_started_at' not in row
    assert row['tracking_history'][0]['entry_origin']==previous['entry_origin']
    assert row['tracking_history'][0]['cost']==10
    assert pool.holding_analysis_eligible(row,'2026-11-23')
    assert not pool.holding_analysis_eligible(row,'2026-11-24')
    assert json.loads(path.read_text())['selection_metadata']['newly_added_count']==1


def test_sold_same_day_excluded_and_empty_status_not_bought():
    assert not pool.holding_analysis_eligible({'buy_flag':'sell','first_selected_at':'2026-11-23'},'2026-11-23')
    for status in ('',None,'unknown'):
        assert not pool.is_buy_status(status)


def test_explicit_watch_action_resets_observation_point(tmp_path):
    path=tmp_path/'hold_stock.json'; path.write_text(json.dumps({'hold_stocks':[{'symbol':'000001.SZ'}]}))
    pool.set_stock_tracking_status('000001.SZ','watch',watch_quote={'price':10,'date':'2026-11-20','source':'test fixture'},hold_stock_path=path,as_of='2026-11-20')
    pool.set_stock_tracking_status('000001.SZ','watch',watch_quote={'price':10,'date':'2026-11-20','source':'test fixture'},hold_stock_path=path,as_of='2026-11-23')
    assert json.loads(path.read_text())['hold_stocks'][0]['watch_started_at'].startswith('2026-11-23')


def test_calculation_buy_watch_and_invalid_data():
    from src.research.tracking_metrics import calculate_tracking_metrics
    quote={'price':12,'date':'2026-11-23','source':'tushare.daily'}
    buy=calculate_tracking_metrics({'buy_flag':'buy','cost':10,'purchase_date':'2026-11-20'},quote)
    assert buy['profit']==2 and buy['profit_percent']==pytest.approx(20)
    no_quote=calculate_tracking_metrics({'buy_flag':'buy','cost':10,'purchase_date':'2026-11-20'})
    assert no_quote['baseline_price']==10 and no_quote['start_date']=='2026-11-20'
    assert no_quote['profit'] is None
    watch=calculate_tracking_metrics({'buy_flag':'watch','watch_started_at':'2026-11-20T08:00:00+08:00',
        'watch_price':8,'watch_quote_date':'2026-11-19'},quote)
    assert watch['profit_percent']==50 and watch['return_label']=='观察涨跌'
    missing=calculate_tracking_metrics({'buy_flag':'watch'},quote)
    assert missing['profit_percent'] is None and '起点' in missing['note']
    future=calculate_tracking_metrics({'buy_flag':'buy','cost':10,'purchase_date':'2026-11-24'},quote)
    assert future['profit'] is None
    with pytest.raises(ValueError):
        calculate_tracking_metrics({'buy_flag':'buy','cost':10},dict(quote,price=float('nan')))


def test_quote_uses_completed_session_and_reports_no_data():
    from src.research.tracking_metrics import fetch_tracking_quote
    calls=[]
    class Client:
        def query(self,api,params,fields):
            calls.append((api,params))
            if api=='trade_cal':
                return [{'cal_date':'20261123','is_open':1,'pretrade_date':'20261120'}]
            return [{'ts_code':'000001.SZ','trade_date':'20261120','close':10}]
    q=fetch_tracking_quote('000001.SZ',as_of='2026-11-23T16:00:00+08:00',client=Client())
    assert q['date']=='2026-11-20' and calls[1][1]['end_date']=='20261123'
    class Empty:
        def query(self,*args): return []
    with pytest.raises(ValueError,match='无可用'):
        fetch_tracking_quote('000001.SZ',as_of='2026-11-23',client=Empty())


def test_tracking_ui_filters_and_edit_saves_or_cancels(tmp_path):
    from PyQt6.QtWidgets import QApplication, QDialog, QPushButton
    from unittest.mock import patch
    from src.qt.holdings_widget import HoldingsWidget, TrackingStatusDialog
    app=QApplication.instance() or QApplication([])
    path=tmp_path/'hold_stock.json'
    rows=[{'symbol':'000001.SZ','name':'平安','buy_flag':'watch'},
          {'symbol':'600000.SH','buy_flag':'buy','cost':10,'purchase_date':'2026-11-20'},
          {'symbol':'600001.SH','buy_flag':'sell'}, {'symbol':'600002.SH','buy_flag':''}]
    path.write_text(json.dumps({'hold_stocks':rows}))
    widget=HoldingsWidget(output_dir=tmp_path)
    wait_for_refresh(widget)
    try:
        assert widget.holdings_table.rowCount()==2
        assert widget.holdings_table.cellWidget(0,10).findChildren(QPushButton)[0].text()=='修改'
        assert '总盈亏' not in widget.profit_label.text()
        before=path.read_bytes()
        with patch.object(TrackingStatusDialog,'exec',return_value=QDialog.DialogCode.Rejected):
            widget.holdings_table.cellWidget(0,10).findChildren(QPushButton)[0].click()
        assert path.read_bytes()==before
        changes=[];widget.pool_changed.connect(lambda:changes.append(1))
        with patch.object(TrackingStatusDialog,'exec',return_value=QDialog.DialogCode.Accepted), \
             patch.object(TrackingStatusDialog,'values',return_value=('sell',None,None)):
            widget.holdings_table.cellWidget(0,10).findChildren(QPushButton)[0].click()
        wait_for_refresh(widget)
        assert json.loads(path.read_text())['hold_stocks'][0]['buy_flag']=='sell'
        assert widget.holdings_table.rowCount()==1 and changes==[1]
    finally:
        widget.close()


def test_refresh_is_background_and_failed_quotes_do_not_become_cost(tmp_path,monkeypatch):
    from PyQt6.QtWidgets import QApplication
    from PyQt6.QtCore import QEventLoop,QTimer
    from src.qt import holdings_widget as ui
    from src.research.tracking_metrics import calculate_tracking_metrics
    from threading import get_ident
    app=QApplication.instance() or QApplication([])
    row={'symbol':'000001.SZ','buy_flag':'buy','cost':10,'purchase_date':'2026-11-20'}
    (tmp_path/'hold_stock.json').write_text(json.dumps({'hold_stocks':[row]}))
    main_thread=get_ident(); called=[]
    def collect(rows):
        called.append(get_ident())
        return [calculate_tracking_metrics(r) for r in rows]
    monkeypatch.setattr(ui,'collect_tracking_metrics',collect)
    widget=ui.HoldingsWidget(tmp_path)
    wait_for_refresh(widget)
    widget.refresh_holdings()
    assert not widget.refresh_btn.isEnabled()
    loop=QEventLoop();widget._worker.finished.connect(loop.quit);QTimer.singleShot(3000,loop.quit);loop.exec()
    try:
        assert called and called[0]!=main_thread
        assert widget.refresh_btn.isEnabled()
        assert widget.holdings_table.item(0,5).text()=='行情缺失'
        assert widget.holdings_table.item(0,6).text()=='—'
    finally: widget.close()


def test_navigation_during_refresh_accepts_unchanged_pool(tmp_path,monkeypatch):
    from PyQt6.QtWidgets import QApplication
    from PyQt6.QtCore import QEventLoop,QTimer
    from src.qt import holdings_widget as ui
    from src.research.tracking_metrics import calculate_tracking_metrics
    from threading import Event
    app=QApplication.instance() or QApplication([])
    row={'symbol':'000001.SZ','buy_flag':'buy','cost':10,'purchase_date':'2026-11-20'}
    (tmp_path/'hold_stock.json').write_text(json.dumps({'hold_stocks':[row]}))
    gate=Event()
    def collect(rows):
        gate.wait(2)
        return [calculate_tracking_metrics(r,{'price':12,'date':'2026-11-23','source':'test fixture'}) for r in rows]
    monkeypatch.setattr(ui,'collect_tracking_metrics',collect)
    widget=ui.HoldingsWidget(tmp_path);wait_for_refresh(widget);widget.refresh_holdings();widget.reload_pool()
    loop=QEventLoop();widget._worker.finished.connect(loop.quit);QTimer.singleShot(3000,loop.quit)
    gate.set();loop.exec();wait_for_refresh(widget)
    try: assert widget.holdings_table.item(0,5).text()=='12.00'
    finally: widget.close()


def test_report_actions_follow_saved_status(tmp_path):
    from PyQt6.QtWidgets import QApplication
    from src.qt.report_pages import HoldingReportPage
    app=QApplication.instance() or QApplication([])
    today=pool._shanghai_datetime().date().isoformat()
    rows=[{'symbol':'000001.SZ','buy_flag':'watch'}, {'symbol':'600000.SH','buy_flag':'buy'},
          {'symbol':'600001.SH','buy_flag':'','first_selected_at':today}]
    (tmp_path/'hold_stock.json').write_text(json.dumps({'hold_stocks':rows}))
    page=HoldingReportPage(tmp_path);page.load_latest()
    try:
        assert set(page.row_actions['000001.SZ'])=={'buy'}
        assert page.row_actions['600000.SH']=={}
        assert set(page.row_actions['600001.SH'])=={'watch','buy'}
    finally: page.close()


def test_tracking_displays_latest_valid_same_stock_conclusion(tmp_path):
    from PyQt6.QtWidgets import QApplication
    from src.qt.holdings_widget import HoldingsWidget
    app=QApplication.instance() or QApplication([])
    (tmp_path/'hold_stock.json').write_text(json.dumps({'hold_stocks':[{'symbol':'000001.SZ','buy_flag':'watch'}]}))
    directory=tmp_path/'000001.SZ';directory.mkdir()
    def report(day,label,ok=True,symbol='000001.SZ'):
        from test_holding_report_ui import stock
        from test_holding_contracts import conclusion
        row=stock();row['symbol']=symbol
        final=conclusion(label, 'HIGH' if label=='高点卖出' else 'LOW', 'RISING' if label=='上升买入' else 'NO_UPTREND')
        final['reason']='对应股票理由'
        row['holding_analysis']['final_conclusion']=final
        row['holding_analysis']['research']['PRICE']={'evidence_ids':final['evidence_ids'],'final_conclusion':final}
        return {'ok':ok,'data_identity':'real','report_kind':'prediction','generated_at':day+'T10:00:00+08:00',
                'stocks':[row]}
    (directory/'2026-11-20.json').write_text(json.dumps(report('2026-11-20','下探等待')))
    (directory/'2026-11-23.json').write_text(json.dumps(report('2026-11-23','上升买入')))
    (tmp_path/'full_analysis.json').write_text(json.dumps(report('2026-11-24','高点卖出',False)))
    w=HoldingsWidget(tmp_path)
    wait_for_refresh(w)
    try:
        col=next(i for i in range(w.holdings_table.columnCount()) if w.holdings_table.horizontalHeaderItem(i).text()=='日级结论')
        item=w.holdings_table.item(0,col)
        assert '上升买入' in item.text() and '2026-11-23' in item.text()
        assert '对应股票理由' in item.toolTip()
        (directory/'2026-11-23.json').write_text(json.dumps(report('2026-11-23','高点卖出',symbol='600000.SH')))
        w.reload_pool()
        wait_for_refresh(w)
        assert '下探等待' in w.holdings_table.item(0,col).text()
    finally: w.close()
