"""Monitor push updates arithmetic without another network request or stale overwrite."""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import threading
import pytest
from PyQt6.QtWidgets import QApplication
from src.qt import holdings_widget as ui
from src.research.intraday_state import write_json, episode_key
from test_tracking_async import wait_for_refresh

DAY='2026-12-04'


def quote(price,time):
    return {'price':price,'date':DAY,'time':f'{DAY}T{time}:00+08:00','source':'新浪五分钟行情','kind':'realtime'}


def result(stock,price,time,**extra):
    return {'symbol':stock['symbol'],'episode':episode_key(stock),'status':'success',
        'as_of':f'{DAY}T{time}:10+08:00','completed_at':f'{DAY}T{time}:40+08:00',
        'quote':{'close':price,'time':f'{DAY}T{time}:00+08:00','source':'新浪五分钟行情'},
        'decision':{'label':'下跌等待','reason':'本轮判断','change':'延续观察'},**extra}


@pytest.fixture
def page(tmp_path,monkeypatch):
    app=QApplication.instance() or QApplication([])
    stocks=[{'symbol':'000938.SZ','name':'紫光股份','buy_flag':'watch','watch_price':26.78,
             'watch_started_at':'2026-12-01','watch_quote_date':'2026-12-01','watch_quote_source':'tushare.daily'},
            {'symbol':'601138.SH','name':'工业富联','buy_flag':'buy','cost':44.51,'purchase_date':'2026-12-01'}]
    write_json(tmp_path/'hold_stock.json',{'hold_stocks':stocks})
    monkeypatch.setattr(ui,'latest_holding_conclusion',lambda *a:('下探等待','test'))
    widget=ui.HoldingsWidget(tmp_path);wait_for_refresh(widget)
    initial=[ui.calculate_tracking_metrics(s,quote(p,'11:30')) for s,p in zip(stocks,[26.31,42.90])]
    widget._cache={s['symbol']:(s,m) for s,m in zip(stocks,initial)}
    widget.update_holdings_table(initial)
    def unexpected(*args,**kwargs):raise AssertionError('盯盘推送不能另起网络刷新')
    monkeypatch.setattr(ui,'collect_tracking_metrics',unexpected)
    yield widget,stocks
    widget.close();app.processEvents()


def test_monitor_updates_price_profit_time_color_and_cache(page):
    widget,stocks=page;table=widget.holdings_table
    widget.update_intraday(result(stocks[0],27.00,'13:05'))
    widget.update_intraday(result(stocks[1],43.00,'13:05'))
    assert [table.item(0,c).text() for c in (5,6,7)]==['27.00','+0.22','+0.82%']
    assert [table.item(1,c).text() for c in (5,6,7)]==['43.00','-1.51','-3.39%']
    assert '13:05' in table.item(0,8).text()
    assert table.item(0,6).foreground().color().name()=='#d43a3a'
    assert table.item(1,6).foreground().color().name()=='#16856b'
    assert widget._cache[stocks[0]['symbol']][1]['current_price']==27
    assert table.item(0,4).text()=='26.78'
    widget.reload_pool();wait_for_refresh(widget)
    assert table.item(0,5).text()=='27.00'


def test_late_background_quote_cannot_overwrite_monitor_quote(page,monkeypatch):
    widget,stocks=page;entered=threading.Event();release=threading.Event()
    def collect(rows):
        entered.set();assert release.wait(3)
        return [ui.calculate_tracking_metrics(s,quote(26.4 if s['symbol']=='000938.SZ' else 42.95,'13:00')) for s in rows]
    monkeypatch.setattr(ui,'collect_tracking_metrics',collect)
    try:
        widget.refresh_holdings();assert entered.wait(1)
        widget.update_intraday(result(stocks[0],27,'13:05'))
        release.set();wait_for_refresh(widget)
        assert widget.holdings_table.item(0,5).text()=='27.00'
        assert '13:05' in widget.holdings_table.item(0,8).text()
    finally:release.set()


def test_old_monitor_cannot_replace_newer_manual_price_or_wrong_episode(page):
    widget,stocks=page
    fresh=[ui.calculate_tracking_metrics(s,quote(28,'13:10')) for s in stocks]
    widget.update_holdings_table(fresh)
    widget.update_intraday(result(stocks[0],27,'13:05'))
    assert widget.holdings_table.item(0,5).text()=='28.00'
    assert '27.00' in widget.holdings_table.item(0,14).text()
    widget.update_intraday(result(stocks[0],29,'13:15',episode='obsolete'))
    assert widget.holdings_table.item(0,5).text()=='28.00'


@pytest.mark.parametrize('extra',[{'status':'unavailable'},{'quote':{'close':float('nan'),'time':DAY+'T13:05:00+08:00','source':'bad'}}])
def test_failed_or_invalid_monitor_does_not_corrupt_prices(page,extra):
    widget,stocks=page
    widget.update_intraday(result(stocks[0],27,'13:05',**extra))
    assert widget.holdings_table.item(0,5).text()=='26.31'
