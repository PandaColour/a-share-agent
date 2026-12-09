from datetime import timedelta
import pytest
from src.research.intraday_state import local_time

NOW=local_time('2026-12-03T10:23:30+08:00')


def test_sina_bars_preserve_amount_shares_and_exclude_forming():
    from src.research.market_activity_sources import sina_bars
    raw=[dict(day='2026-12-03 10:20:00',open='10',close='11',high='11',low='9',volume='1000',amount='10500'),
         dict(day='2026-12-03 10:25:00',open='11',close='11',high='11',low='11',volume='20',amount='220')]
    rows=sina_bars(raw,'000977.SZ',NOW)
    assert len(rows)==1 and rows[0]['vol']==1000 and rows[0]['amount']==10500
    assert rows[0]['source']=='新浪五分钟行情'


def test_ths_snapshot_normalizes_units_and_keeps_unknown_count_missing():
    from src.research.market_activity_sources import ths_snapshot
    raw={'items':{'5':'000977','10':'50','13':'1000000','19':'50000000','407':'100000000','1771976':'1.24','130':'1234','time':'2026-12-03 10:23:18 北京时间'}}
    result=ths_snapshot(raw,'000977.SZ',NOW)
    assert result['volume_shares']==1000000 and result['amount_cny']==50000000
    assert result['turnover_float_pct']==1 and result['volume_ratio']==1.24
    assert result['trade_count'] is None
    with pytest.raises(ValueError):ths_snapshot(raw,'600000.SH',NOW)
    with pytest.raises(ValueError):ths_snapshot(raw,'000977.SZ',NOW-timedelta(minutes=5))


def test_activity_comparisons_use_matching_time_and_same_source():
    from src.research.market_activity import activity_metrics
    bars=[]
    for day,mult in [('2026-12-01',1),('2026-12-02',2),('2026-12-03',3)]:
        for time in ['09:35','09:40','09:45','09:50']:
            bars.append({'time':day+'T'+time+':00+08:00','vol':100*mult,'amount':1000*mult,'close':10,'open':10})
    result=activity_metrics(bars)
    assert result['volume_vs_previous']==1
    assert result['volume_vs_previous3_mean']==1
    assert result['same_slot_relative_volume']==2
    assert result['same_time_cumulative_relative_volume']==2
    assert result['comparison_sessions']==2
    assert activity_metrics(bars[-1:])['same_slot_relative_volume'] is None


def test_sina_bad_values_are_not_silently_coerced():
    from src.research.market_activity_sources import sina_bars
    for value in ['nan',True,-1]:
        raw=[dict(day='2026-12-03 10:20:00',open='10',close='11',high='11',low='9',volume=value,amount='100')]
        with pytest.raises(ValueError):sina_bars(raw,'000977.SZ',NOW)


def test_provider_fallback_and_source_failure_are_explicit():
    from src.research.market_activity import ActivityProvider
    calls=[]
    def fetch(source,symbol):
        calls.append(source)
        if source!='sina':raise RuntimeError('source down')
        return [dict(day='2026-12-03 10:20:00',open='10',close='11',high='11',low='9',volume='1000',amount='10500')]
    provider=ActivityProvider(fetch=fetch,clock=lambda:NOW)
    a=provider.collect('000977.SZ')
    assert a['sources']['sina']['status']=='available'
    assert a['sources']['ths']['status']=='unavailable'
    q=provider.latest(['000977.SZ'],NOW)['000977.SZ']
    assert q['source']=='新浪五分钟行情' and q['amount']==10500
    assert len(calls)==3
    earlier=provider.collect('000977.SZ','2026-12-03T10:19:00+08:00')
    assert earlier['sources']['sina']['bars']==[]


def test_monitor_activity_preserved_as_reference_and_citable(tmp_path):
    from src.research.market_activity import ActivityProvider
    from src.research.intraday_service import IntradayService
    def fetch(source,symbol):
        if source!='sina':raise RuntimeError('down')
        return [dict(day='2026-12-03 10:20:00',open='10',close='11',high='11',low='9',volume='1000',amount='10500')]
    activity=ActivityProvider(fetch=fetch,clock=lambda:NOW).collect('000977.SZ')
    bar=dict(activity['sources']['sina']['bars'][0],activity=activity)
    service=IntradayService(tmp_path,client=object(),clock=lambda:NOW)
    context=service._context({'symbol':'000977.SZ','buy_flag':'watch'},bar,{},tmp_path/'work',NOW)
    assert activity['id'] in context['evidence_ids']
    assert context['activity']['sources']['sina']['metrics']['volume_shares']==1000
    assert 'bars' not in context['activity']['sources']['sina']
    assert (tmp_path/'work/inputs/activity.json').exists()
    assert 'activity' not in context['quote']


def test_daily_collection_context_and_prompt_preserve_full_activity(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace
    from src.research.market_activity import ActivityProvider
    from src.research.live_data import LiveSnapshotProvider
    from src.research.holding_context import enrich_holding_context
    from src.research.holding_prompt import indexed_context
    symbol='000977.SZ'
    def fetch(source, stock):
        if source!='sina':raise RuntimeError('down')
        return [dict(day='2026-12-02 15:00:00',open='10',close='11',high='11',low='9',volume='1000',amount='10500'),
                dict(day='2026-12-03 10:20:00',open='11',close='12',high='12',low='11',volume='2000',amount='23000')]
    monkeypatch.setattr('src.research.market_activity.ACTIVITY',ActivityProvider(fetch=fetch,clock=lambda:NOW))
    cutoff='2026-12-03T06:15:00+08:00'
    monkeypatch.setattr('src.research.holding_inputs.HoldingEvidenceProvider.collect',
                        lambda *a,**kw:{'records':[],'coverage':{'to':cutoff},'sources':[]})
    provider=LiveSnapshotProvider(tmp_path,primary='tencent',
        operating_collector=lambda *args: (None, {'source':'同花顺 F10', 'status':'unavailable'}))
    evidence=provider.collect_holding(symbol,'浪潮信息',{},'2026-12-03')
    assert evidence['activity']['as_of']==cutoff
    assert evidence['activity']['sources']['sina']['latest_bar']['time'].startswith('2026-12-02')
    bars=SimpleNamespace(dates=['2026-12-01','2026-12-02'],open=[10,11],high=[10,11],low=[10,11],close=[10,11],volume=[100,200])
    context={'as_of':cutoff,'stocks':{symbol:{'thesis_evidence_catalog':[]}}}
    ids={symbol:set()}
    enrich_holding_context(context,ids,SimpleNamespace(bars={symbol:bars}),
                           {symbol:{'holding_evidence':evidence}},{symbol:{'buy_flag':'watch'}})
    assert evidence['activity']['id'] in context['stocks'][symbol]['evidence_ids']
    assert context['stocks'][symbol]['forecast_reference']['price']==11
    full=json.loads((tmp_path/'holding'/symbol/'market_activity.json').read_text())
    task=tmp_path/'agent'
    compact=indexed_context(context,task)
    ref=compact['stocks'][symbol]['activity']['full_input_ref']
    assert json.loads((task/ref).read_text())==full
    assert context['stocks'][symbol]['activity']['full_input_ref']!=ref
    assert len(full['sources']['sina']['bars'])==1


def test_multi_source_cache_is_single_flight_and_stale_bars_not_published():
    from concurrent.futures import ThreadPoolExecutor
    from src.research.market_activity import ActivityProvider
    calls=[]
    def fetch(source,symbol):
        calls.append(source)
        if source!='sina':raise RuntimeError('down')
        return [dict(day='2026-12-03 10:15:00',open='10',close='11',high='11',low='9',volume='1000',amount='10500')]
    provider=ActivityProvider(fetch=fetch,clock=lambda:NOW)
    with ThreadPoolExecutor(max_workers=4) as executor:
        values=list(executor.map(lambda _:provider.collect('000977.SZ'),range(4)))
    assert len(calls)==3
    assert isinstance(provider.latest(['000977.SZ'],NOW)['000977.SZ'],Exception)
    values[0]['sources']['sina']['bars'][0]['vol']=99999
    assert provider.collect('000977.SZ')['sources']['sina']['bars'][0]['vol']==1000


def test_tencent_fallback_preserves_own_bar_when_sina_missing():
    from src.research.market_activity import ActivityProvider
    from test_tencent_minutes import sample
    def fetch(source,symbol):
        if source=='tencent':return sample()
        raise RuntimeError('unavailable')
    now=local_time('2026-12-03T09:52:00+08:00')
    provider=ActivityProvider(fetch=fetch,clock=lambda:now)
    bar=provider.latest(['000977.SZ'],now)['000977.SZ']
    assert bar['source']=='腾讯五分钟行情'
    assert bar['time']=='2026-12-03T09:50:00+08:00'
    assert bar['vol']==1611300 and bar['amount'] is None
    assert bar['activity']['sources']['sina']['status']=='unavailable'
    assert bar['activity']['sources']['ths']['status']=='unavailable'


def test_closed_market_retains_previous_session_without_current_claim():
    from src.research.market_activity import ActivityProvider
    now=local_time('2026-12-05T10:00:00+08:00')
    def fetch(source,symbol):
        if source!='sina':raise RuntimeError('down')
        return [dict(day='2026-12-04 15:00:00',open='10',close='11',high='11',low='9',volume='1000',amount='10500')]
    provider=ActivityProvider(fetch=fetch,clock=lambda:now)
    quote=provider.latest(['000977.SZ'],now,kind='close',target=(now-timedelta(days=1)).date())['000977.SZ']
    assert quote['time'].startswith('2026-12-04')
    assert quote['activity']['sources']['sina']['metrics']['session_date']=='2026-12-04'
    assert isinstance(provider.latest(['000977.SZ'],now)['000977.SZ'],Exception)


def test_fallback_benchmark_matches_selected_bar_and_request_cutoff():
    from src.research.market_activity import ActivityProvider
    from test_tencent_minutes import sample
    calls=[]
    class Benchmark:
        def compare(self,symbol,bars,now):
            return {'status':'available','time':bars[-1]['time'] if bars else None}
    def fetch(source,symbol):
        if source=='tencent':return sample()
        if source=='sina':return [dict(day='2026-12-03 09:45:00',open='10',close='11',high='11',low='9',volume='100',amount='1000')]
        raise ValueError('down')
    now=local_time('2026-12-03T09:52:00+08:00')
    provider=ActivityProvider(fetch=fetch,clock=lambda:now+timedelta(minutes=4),benchmark=Benchmark())
    result=provider.latest(['000977.SZ'],now)['000977.SZ']
    activity=result['activity']
    assert activity['market_comparison']['stock_source']=='tencent'
    assert activity['market_comparison']['time']==result['time']=='2026-12-03T09:50:00+08:00'
    assert activity['sources']['tencent']['bars'][-1]['time']==result['time']
    assert activity['as_of']==now.isoformat()
