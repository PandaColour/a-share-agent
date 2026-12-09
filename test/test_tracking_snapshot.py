"""The page now shares five-minute data; no realtime snapshots or Tushare minutes."""
from src.research.tracking_quotes import fetch_tracking_quotes
from src.research.tencent_minutes import TencentMinutes


def test_shared_page_source_does_not_request_tushare_minutes():
    class Client:
        def query(self,api,params,fields):
            assert api=='trade_cal'
            return [{'cal_date':'20261203','is_open':1,'pretrade_date':'20261202'}]
    calls=[]
    def fetch(symbol):
        calls.append(symbol)
        return {'code':0,'data':{'sz000977':{'m5':[['202612031000','50','51','52','49','100',{},'0']]}}}
    source=TencentMinutes(fetch=fetch)
    now='2026-12-03T10:00:30+08:00'
    result=fetch_tracking_quotes(['000977.SZ'],as_of=now,client=Client(),minute_source=source)
    assert result['000977.SZ']['price']==51
    assert result['000977.SZ']['source']=='腾讯五分钟行情'
    from src.research.intraday_state import local_time
    assert source.latest(['000977.SZ'],local_time(now))['000977.SZ']['close']==51
    assert calls==['000977.SZ']
