"""Observed order book and same-clock strength. These are inputs, never decisions."""
from copy import deepcopy
from datetime import timedelta
import math
import threading

from src.research.intraday_state import local_time


def _positive(value):
    try:
        value=float(value) if not isinstance(value,bool) else 0
        return value if math.isfinite(value) and value>0 else None
    except (TypeError,ValueError): return None


def order_book(bids, asks, *, volume_scale=1):
    def levels(rows):
        return [{'level':rank,'price':p,'volume_shares':v*volume_scale} for rank,(price,vol) in enumerate(rows,1)
                if (p:=_positive(price)) is not None and (v:=_positive(vol)) is not None]
    bid,ask=levels(bids),levels(asks)
    valid=bool(bid and ask and bid[0]['level']==ask[0]['level']==1 and bid[0]['price']<=ask[0]['price'])
    matched=bool(bid and [r['level'] for r in bid]==[r['level'] for r in ask]==list(range(1,len(bid)+1)))
    b,a=sum(r['volume_shares'] for r in bid),sum(r['volume_shares'] for r in ask)
    return {'status':'available' if valid else 'unavailable','bids':bid,'asks':ask,
            'available_bid_levels':len(bid),'available_ask_levels':len(ask),
            'bid_volume_shares':b if bid else None,'ask_volume_shares':a if ask else None,
            'spread':ask[0]['price']-bid[0]['price'] if valid else None,
            'depth_imbalance':(b-a)/(b+a) if valid and matched and b+a else None,
            'limitation':'采样时点可见挂单，可撤单；不是主动买卖成交或资金流。仅同档深度可比，不把一档称五档。'}


def vwap_metrics(bars):
    result={'vwap':None,'deviation_pct':None,'scope':'unavailable'}
    if not bars:return result
    rows=sorted(bars,key=lambda r:r['time']);last=rows[-1]
    rows=[r for r in rows if r['time'][:10]==last['time'][:10]]
    if any(r.get('amount') is None for r in rows):return result
    volume=sum(r['vol'] for r in rows);amount=sum(r['amount'] for r in rows)
    if volume<=0 or amount<=0:return result
    start=local_time(rows[0]['time']);end=local_time(last['time'])
    expected=[];slot=start.replace(hour=9,minute=35,second=0,microsecond=0)
    while slot<=end:
        if slot.hour*60+slot.minute<=690 or slot.hour*60+slot.minute>=785:expected.append(slot.isoformat())
        slot+=timedelta(minutes=5)
    vwap=amount/volume
    return {'vwap':vwap,'deviation_pct':(last['close']/vwap-1)*100,
            'scope':'session' if [r['time'] for r in rows]==expected else 'available_window',
            'start':rows[0]['time'],'end':last['time'],'bars':len(rows),
            'formula':'同源完整分钟成交额(元)合计 / 成交量(股)合计；偏离=末价/均价-1',
            'limitation':'仅覆盖实际取得时段；available_window 不代表全天均价。'}


def relative_strength(stock_bars,index_bars):
    missing={'status':'unavailable','relative_bar_pp':None,'relative_session_pp':None,
             'limitation':'缺少同一结束时点行情，不用旧指数补齐当前比较'}
    if not stock_bars or not index_bars:return missing
    stock=max(stock_bars,key=lambda r:r['time']);index=next((r for r in index_bars if r['time']==stock['time']),None)
    if index is None:return missing
    sr=(stock['close']/stock['open']-1)*100;ir=(index['close']/index['open']-1)*100
    result={'status':'available','time':stock['time'],'stock_bar_return_pct':sr,'index_bar_return_pct':ir,
            'relative_bar_pp':sr-ir,'relative_session_pp':None,'reference_time':None,
            'limitation':'相对强弱为收益率之差(百分点)，不是未来收益；日内比较要求同一天的前收盘基准。'}
    prior=[r for r in index_bars if r['time'][:10]<stock['time'][:10] and r['time'][11:16]=='15:00']
    if prior:
        match=max(prior,key=lambda r:r['time']);previous=next((r for r in stock_bars if r['time']==match['time']),None)
        if previous:
            sr=(stock['close']/previous['close']-1)*100;ir=(index['close']/match['close']-1)*100
            result.update(stock_session_return_pct=sr,index_session_return_pct=ir,
                          relative_session_pp=sr-ir,reference_time=previous['time'])
    return result


class BenchmarkProvider:
    def __init__(self,fetch=None):
        from src.research.tencent_minutes import TencentMinutes
        self.fetch=fetch or TencentMinutes._fetch
        self._guard=threading.Lock();self._locks={};self._cache={}

    def compare(self,symbol,bars,now):
        from src.research.tencent_minutes import parse_bars
        mapping={'SH':('000001.SH','上证指数'),'SZ':('399001.SZ','深证成指')}
        market=mapping.get(symbol.split('.')[-1])
        if market is None:return {'status':'unavailable','limitation':'暂无已验证的本市场指数分钟行情'}
        code,name=market;now=local_time(now);slot=now.replace(minute=now.minute//5*5,second=0,microsecond=0)
        with self._guard:lock=self._locks.setdefault(code,threading.Lock())
        with lock:
            cached,value=self._cache.get(code,(None,None))
            if cached!=slot:
                try:value=parse_bars(self.fetch(code),code,now,include_history=True)
                except Exception as exc:value=type(exc).__name__
                self._cache[code]=(slot,value)
            if isinstance(value,str):return {'status':'unavailable','benchmark':code,'name':name,'error':value}
            result=relative_strength(bars,value)
            return deepcopy(dict(result,benchmark=code,name=name,source='腾讯五分钟指数'))
