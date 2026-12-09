"""Page-entry latest price, with close-only fallback outside the live session."""
import pytest

SYMBOL = '000977.SZ'

@pytest.fixture(autouse=True)
def restore_source(monkeypatch):
    import src.research.tencent_minutes as minutes
    monkeypatch.setattr(minutes, 'SOURCE', minutes.SOURCE)
    import src.research.market_activity as activity
    monkeypatch.setattr(activity, 'ACTIVITY', activity.ACTIVITY)



class Client:
    def __init__(self, *, minute_time='2026-11-27 10:00:00', daily_day='20261126', is_open=1, fail_live=False):
        from src.research.tencent_minutes import TencentMinutes
        import src.research.tencent_minutes as minutes
        from datetime import datetime
        def fetch(symbol):
            self.calls.append(('tencent_m5', {'symbol':symbol}))
            if self.fail_live: raise ValueError('unavailable')
            code,exchange=symbol.split('.')
            return {'code':0,'data':{exchange.lower()+code:{'m5':[[datetime.fromisoformat(self.minute_time).strftime('%Y%m%d%H%M'),'46.0','46.81','47','45','10',{},'0']]}}}
        minutes.SOURCE= TencentMinutes(fetch=fetch)
        import src.research.market_activity as activity
        activity.ACTIVITY=minutes.SOURCE
        self.calls=[];self.minute_time=minute_time;self.daily_day=daily_day;self.is_open=is_open;self.fail_live=fail_live
    def query(self,api,params,fields):
        self.calls.append((api,params))
        if api=='trade_cal':
            return [{'cal_date':params['start_date'],'is_open':self.is_open,'pretrade_date':'20261126'}]
        if api=='rt_min':
            if self.fail_live: raise RuntimeError('minute source unavailable')
            return [{'ts_code':s,'time':self.minute_time,'close':46.81} for s in params['ts_code'].split(',')]
        if api=='daily': return [{'ts_code':params['ts_code'],'trade_date':self.daily_day,'close':42.55}]
        raise AssertionError(api)


def test_intraday_fetches_current_minute_not_yesterdays_close():
    from src.research.tracking_metrics import fetch_tracking_quote
    client=Client()
    quote=fetch_tracking_quote(SYMBOL,as_of='2026-11-27T10:00:30+08:00',client=client)
    assert quote['price']==46.81 and quote['date']=='2026-11-27'
    assert quote['time']=='2026-11-27T10:00:00+08:00'
    assert quote['kind']=='realtime'
    assert not any(api=='daily' for api,_ in client.calls)


@pytest.mark.parametrize('minute_time',['2026-11-26 15:00:00','2026-11-27 10:01:00','2026-11-27 09:50:00'])
def test_intraday_rejects_stale_or_future_without_daily_fallback(minute_time):
    from src.research.tracking_metrics import fetch_tracking_quote
    client=Client(minute_time=minute_time)
    with pytest.raises(ValueError):
        fetch_tracking_quote(SYMBOL,as_of='2026-11-27T10:00:30+08:00',client=client)
    assert not any(api=='daily' for api,_ in client.calls)


def test_lunch_uses_morning_last_price():
    from src.research.tracking_metrics import fetch_tracking_quote
    quote=fetch_tracking_quote(SYMBOL,as_of='2026-11-27T12:30:00+08:00',client=Client(minute_time='2026-11-27 11:30:00'))
    assert quote['price']==46.81 and quote['kind']=='lunch'


def test_after_close_uses_todays_daily_if_available():
    from src.research.tracking_metrics import fetch_tracking_quote
    client=Client(daily_day='20261127')
    quote=fetch_tracking_quote(SYMBOL,as_of='2026-11-27T15:30:00+08:00',client=client)
    assert quote['source']=='tushare.daily' and quote['date']=='2026-11-27'
    assert quote['kind']=='close'
    assert client.calls[-1][1]['end_date']=='20261127'


def test_after_close_uses_closing_minute_before_daily_published():
    from src.research.tracking_metrics import fetch_tracking_quote
    quote=fetch_tracking_quote(SYMBOL,as_of='2026-11-27T15:10:00+08:00',client=Client(minute_time='2026-11-27 15:00:00'))
    assert quote['price']==46.81 and quote['kind']=='close'
    assert quote['time'].startswith('2026-11-27T15:00')


def test_closed_day_uses_last_daily_price():
    from src.research.tracking_metrics import fetch_tracking_quote
    client=Client(is_open=0)
    quote=fetch_tracking_quote(SYMBOL,as_of='2026-11-27T10:00:00+08:00',client=client)
    assert quote['price']==42.55 and quote['kind']=='close'


def test_batch_quotes_single_minute_request():
    from src.research.tracking_quotes import fetch_tracking_quotes
    client=Client()
    quotes=fetch_tracking_quotes([SYMBOL,'000938.SZ'],as_of='2026-11-27T10:00:30+08:00',client=client)
    assert len(quotes)==2
    assert not any(api=='rt_min' for api,_ in client.calls)
    assert sum(api=='tencent_m5' for api,_ in client.calls)==2


def test_profit_uses_latest_and_preserves_timestamp():
    from src.research.tracking_metrics import calculate_tracking_metrics
    stock={'buy_flag':'watch','watch_price':40,'watch_quote_date':'2026-11-26','watch_started_at':'2026-11-26'}
    result=calculate_tracking_metrics(stock,{'price':46,'date':'2026-11-27','source':'tushare.rt_min',
        'time':'2026-11-27T10:00:00+08:00','kind':'realtime','note':'最新五分钟行情'})
    assert result['profit']==6 and result['profit_percent']==pytest.approx(15)
    assert result['quote_time']=='2026-11-27T10:00:00+08:00'


def test_page_entry_refreshes_price_without_price_polling(tmp_path, monkeypatch):
    import os
    os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
    from PyQt6.QtWidgets import QApplication
    from src.qt.main_window import MainWindow
    from src.qt import holdings_widget as ui
    from src.research.intraday_state import write_json
    from test_tracking_async import wait_for_refresh
    app=QApplication.instance() or QApplication([])
    stock={'symbol':SYMBOL,'buy_flag':'buy','cost':40,'purchase_date':'2026-11-26'}
    write_json(tmp_path/'hold_stock.json',{'hold_stocks':[stock]})
    calls=[]
    def collect(rows):
        calls.append(1)
        return [ui.calculate_tracking_metrics(r,{'price':45+len(calls),'date':'2026-11-27','source':'fixture'}) for r in rows]
    monkeypatch.setattr(ui,'collect_tracking_metrics',collect)
    window=MainWindow(output_dir=tmp_path,settings_path=tmp_path/'agents.json')
    window.intraday.set_enabled(False)
    try:
        window.switch_page(2);wait_for_refresh(window.holdings_widget)
        table=window.holdings_widget.holdings_table
        assert table.horizontalHeaderItem(5).text()=='最新价格'
        assert table.item(0,5).text()=='46.00'
        window.switch_page(5);window.switch_page(2);wait_for_refresh(window.holdings_widget)
        assert table.item(0,5).text()=='47.00'
        assert len(calls)==2
        window.holdings_widget._intraday_timer.timeout.emit()
        assert len(calls)==2
    finally:
        window.close()
