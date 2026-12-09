from concurrent.futures import ThreadPoolExecutor
import pytest
from src.research.intraday_state import local_time, validate_bar


def sample():
    return {'code':0,'data':{'sz000977':{'m5':[
        ['202612030950','50.43','50.30','50.43','50.10','16113',{},'10.98'],
        ['202612030955','50.30','50.40','50.40','50.28','5258',{},'3.58']]}}}


def test_completed_bar_and_explicit_missing_amount():
    from src.research.tencent_minutes import parse_bars
    rows=parse_bars(sample(),'000977.SZ',local_time('2026-12-03T09:52:00+08:00'))
    assert len(rows)==1
    bar=validate_bar(rows[0],'000977.SZ',local_time('2026-12-03T09:50:00+08:00'),local_time('2026-12-03T09:52:00+08:00'))
    assert bar['vol']==1611300 and bar['amount'] is None
    assert bar['source']=='腾讯五分钟行情'
    assert '成交额' in bar['missing_fields'][0]


def test_bad_ohlc_is_rejected():
    from src.research.tencent_minutes import parse_bars
    payload=sample();payload['data']['sz000977']['m5'][0][3]='40'
    with pytest.raises(ValueError):
        parse_bars(payload,'000977.SZ',local_time('2026-12-03T09:52:00+08:00'))


def test_same_slot_shares_request_across_threads():
    from src.research.tencent_minutes import TencentMinutes
    calls=[]
    def fetch(symbol): calls.append(symbol);return sample()
    source=TencentMinutes(fetch=fetch)
    now=local_time('2026-12-03T09:52:00+08:00')
    with ThreadPoolExecutor(max_workers=4) as pool:
        results=list(pool.map(lambda _:source.bars('000977.SZ',now),range(4)))
    assert len(calls)==1 and all(len(r)==1 for r in results)
    results[0][0]['close']=0
    assert source.bars('000977.SZ',now)[0]['close']==50.30


def test_batch_isolates_failure_and_filters_stale():
    from src.research.tencent_minutes import TencentMinutes
    def fetch(symbol):
        if symbol!='000977.SZ':raise ValueError('missing')
        return sample()
    source=TencentMinutes(fetch=fetch)
    result=source.latest(['000977.SZ','600000.SH'],local_time('2026-12-03T09:52:00+08:00'))
    assert result['000977.SZ']['close']==50.30
    assert isinstance(result['600000.SH'],Exception)
    later=source.latest(['000977.SZ'],local_time('2026-12-03T10:02:00+08:00'))
    assert isinstance(later['000977.SZ'],Exception)
