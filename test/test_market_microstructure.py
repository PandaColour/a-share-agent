import pytest
from src.research.intraday_state import local_time
from src.research.market_microstructure import order_book, vwap_metrics, relative_strength, BenchmarkProvider


def bar(time,close=10,volume=100,amount=1000,opened=10):
    return dict(time='2026-12-'+time+'+08:00',close=close,open=opened,vol=volume,amount=amount)


def test_order_book_lots_and_partial_depth_no_fictitious_flow():
    result=order_book([(10,20),(9.9,10)],[(10.1,10)],volume_scale=100)
    assert result['bid_volume_shares']==3000 and result['ask_volume_shares']==1000
    assert result['available_bid_levels']==2 and result['available_ask_levels']==1
    assert result['depth_imbalance'] is None  # unequal depth is not comparable
    assert result['spread']==pytest.approx(.1)
    assert order_book([(10,20)],[(10.1,10)])['depth_imbalance']==pytest.approx(1/3)
    assert order_book([(10,20)],[(9,20)])['status']=='unavailable'
    assert order_book([(0,0)],[(0,0)])['spread'] is None


def test_vwap_same_source_amount_and_no_inferred_amount():
    rows=[bar('03T09:35:00',close=11,amount=1050),bar('03T09:40:00',close=12,volume=300,amount=3450)]
    result=vwap_metrics(rows)
    assert result['vwap']==11.25
    assert result['deviation_pct']==pytest.approx((12/11.25-1)*100)
    assert result['scope']=='session'
    assert vwap_metrics(rows[1:])['scope']=='available_window'
    assert vwap_metrics([dict(rows[0],amount=None)])['vwap'] is None
    assert vwap_metrics([dict(rows[0],vol=0,amount=0)])['vwap'] is None


def test_strength_matches_end_and_previous_close_date():
    stock=[bar('02T15:00:00',close=10),bar('03T09:35:00',close=11)]
    index=[bar('02T15:00:00',close=100),bar('03T09:35:00',close=105,opened=100)]
    r=relative_strength(stock,index)
    assert r['relative_session_pp']==pytest.approx(5)
    assert r['relative_bar_pp']==pytest.approx(5)
    assert r['reference_time'].startswith('2026-12-02T15:00')
    assert relative_strength(stock,index[:-1])['status']=='unavailable'
    assert relative_strength(stock,index[1:])['relative_session_pp'] is None


def test_benchmark_cache_shared_per_market_slot_and_failures_cached():
    calls=[]
    def fetch(symbol): calls.append(symbol);raise ValueError('unavailable')
    source=BenchmarkProvider(fetch=fetch)
    now=local_time('2026-12-03T10:20:00+08:00')
    for stock in ['000977.SZ','000938.SZ']:
        assert source.compare(stock,[],now)['status']=='unavailable'
    assert calls==['399001.SZ']


def test_snapshot_order_book_field_units_and_vwap():
    from src.research.market_activity_sources import ths_snapshot,tencent_snapshot
    now=local_time('2026-12-03T10:20:30+08:00')
    ths={'items':{'5':'000977','10':'11','13':'100','19':'1050','24':'10.9','25':'1000','30':'11.1','31':'500','time':'2026-12-03 10:20:20'}}
    value=ths_snapshot(ths,'000977.SZ',now)
    assert value['order_book']['bid_volume_shares']==1000
    assert value['session_vwap']==10.5
    row=['']*50
    for key,val in {2:'000977',3:'11',6:'1',30:'20261203102020',37:'0.105',9:'10.9',10:'10',19:'11.1',20:'5'}.items():row[key]=val
    value=tencent_snapshot({'data':{'sz000977':{'qt':{'sz000977':row}}}},'000977.SZ',now)
    assert value['order_book']['bid_volume_shares']==1000
    assert value['session_vwap']==10.5


def test_gapped_depth_and_missing_previous_session_are_not_filled():
    r=order_book([(10,1),(None,None),(9,1)],[(11,1),(12,1)])
    assert r['depth_imbalance'] is None
    assert order_book([],[])['bid_volume_shares'] is None
    stock=[bar('01T15:00:00',close=10),bar('03T09:35:00',close=11)]
    index=[bar('01T15:00:00',close=100),bar('02T15:00:00',close=101),bar('03T09:35:00',close=105,opened=100)]
    assert relative_strength(stock,index)['relative_session_pp'] is None
