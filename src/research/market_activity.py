"""Auditable multi-source activity inputs shared by daily research and intraday monitoring."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import timedelta
import hashlib
import json
import threading

from src.research.intraday_state import local_time
from src.research.market_activity_sources import request_source, parse_source
from src.utils.hold_stock_io import validate_stock_symbol


def ratio(value, baseline):
    return round(value/baseline,6) if baseline and baseline>0 else None


def activity_metrics(bars):
    result=dict(volume_vs_previous=None,amount_vs_previous=None,volume_vs_previous3_mean=None,
                same_slot_relative_volume=None,same_time_cumulative_relative_volume=None,comparison_sessions=0)
    if not bars:return result
    bars=sorted(bars,key=lambda r:r['time'])
    last=bars[-1];session=last['time'][:10];slot=last['time'][11:16]
    today=[r for r in bars if r['time'][:10]==session]
    result.update(session_date=session,bar_time=last['time'],bar_count=len(today),
                  volume_shares=last['vol'],amount_cny=last.get('amount'),
                  bar_return_pct=round((last['close']/last['open']-1)*100,4),
                  cumulative_volume_shares=sum(r['vol'] for r in today))
    prev=[r for r in today[:-1] if 0<(local_time(last['time'])-local_time(r['time'])).total_seconds()<=900]
    if prev and local_time(last['time'])-local_time(prev[-1]['time'])==timedelta(minutes=5):
        result['volume_vs_previous']=ratio(last['vol'],prev[-1]['vol'])
        if last.get('amount') is not None:
            result['amount_vs_previous']=ratio(last['amount'],prev[-1].get('amount'))
    if len(prev)==3:
        result['volume_vs_previous3_mean']=ratio(last['vol'],sum(r['vol'] for r in prev)/3)
    days=sorted({r['time'][:10] for r in bars if r['time'][:10]<session})[-5:]
    same=[r['vol'] for r in bars if r['time'][:10] in days and r['time'][11:16]==slot]
    if len(same)>=2:
        result['same_slot_relative_volume']=ratio(last['vol'],sum(same)/len(same))
    slots={r['time'][11:16] for r in today}
    historical=[]
    for day in days:
        matching={r['time'][11:16]:r['vol'] for r in bars if r['time'][:10]==day and r['time'][11:16] in slots}
        if set(matching)==slots:historical.append(sum(matching.values()))
    if len(historical)>=2:
        result['same_time_cumulative_relative_volume']=ratio(result['cumulative_volume_shares'],sum(historical)/len(historical))
    result.update(comparison_sessions=len(historical),same_slot_comparison_sessions=len(same),
                  limitation='仅用实际取得且时间匹配的历史样本，至少2个交易日才计算同期比；不足5天不称5日量比。累计量仅覆盖已取得时间段。')
    return result


class ActivityProvider:
    def __init__(self, fetch=request_source, clock=local_time, benchmark=None):
        self.fetch,self.clock=fetch,clock
        self.benchmark=benchmark
        self._guard=threading.Lock()
        self._locks,self._cache={},{}

    def _raw(self, symbol):
        now=self.clock();slot=now.replace(minute=now.minute//5*5,second=0,microsecond=0)
        with self._guard:lock=self._locks.setdefault(symbol,threading.Lock())
        with lock:
            cached_slot,value=self._cache.get(symbol,(None,None))
            if cached_slot!=slot:
                def one(source):
                    try:return source,self.fetch(source,symbol)
                    except Exception as exc:return source,ValueError(type(exc).__name__)
                with ThreadPoolExecutor(max_workers=3,thread_name_prefix='activity-source') as pool:
                    value=dict(pool.map(one,('tencent','sina','ths')))
                self._cache[symbol]=(slot,value)
            return deepcopy(value)

    def collect(self,symbol,as_of=None):
        symbol=validate_stock_symbol(symbol)
        raw=self._raw(symbol)
        observed=self.clock()
        cutoff=local_time(as_of) if as_of else observed
        if isinstance(as_of,str) and len(as_of)==10:
            cutoff=min(cutoff.replace(hour=23,minute=59,second=59),observed)
        sources={}
        for name,payload in raw.items():
            try:
                if isinstance(payload,Exception):raise payload
                sources[name]=parse_source(name,payload,symbol,cutoff)
            except Exception as exc:
                sources[name]={'source':name,'status':'unavailable','bars':[],'snapshot':None,'warnings':[str(exc)]}
        from src.research.market_microstructure import vwap_metrics
        for value in sources.values():
            value['metrics']=activity_metrics(value['bars'])
            value['metrics']['vwap']=vwap_metrics(value['bars'])
        comparisons=[]
        tx={r['time']:r for r in sources['tencent']['bars']}
        for row in sources['sina']['bars'][-1:]:
            if row['time'] in tx:
                other=tx[row['time']]
                comparisons.append({'time':row['time'],'sources':['sina','tencent'],
                    'close_difference_pct':round((row['close']/other['close']-1)*100,6),
                    'volume_difference_pct':round((row['vol']/other['vol']-1)*100,6) if other['vol'] else None,
                    'rule':'各源独立统计，不拼接为一根K线，不跨源计算变化'})
        value={'symbol':symbol,'as_of':cutoff.isoformat(),'observed_at':observed.isoformat(),'sources':sources,
               'cross_source_comparison':comparisons,'trade_count':None,
               'limitations':['真实成交笔数未确认；未知字段不解析为成交笔数。','盘口为采样时点累计值；五分钟量额来自已完成K线。'],
               'data_identity':'real'}
        if self.benchmark is not None:
            chosen='sina' if sources['sina']['bars'] else 'tencent'
            value['market_comparison']=dict(self.benchmark.compare(symbol,sources[chosen]['bars'],cutoff),stock_source=chosen)
        digest=hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()).hexdigest()[:16]
        value['id']=f'activity:{symbol}:{digest}'
        return value

    def latest(self,symbols,now,*,kind='realtime',target=None):
        now=local_time(now);target=target or now.date()
        expected='15:00' if kind=='close' else '11:30' if kind=='lunch' else now.strftime('%H:')+f'{now.minute//5*5:02d}'
        def one(symbol):
            try:
                activity=self.collect(symbol,now)
                for source in ('sina','tencent'):
                    matches=[b for b in activity['sources'][source]['bars'] if b['time'][:10]==target.isoformat() and b['time'][11:16]==expected]
                    if matches:
                        if self.benchmark is not None:
                            activity['market_comparison']=dict(self.benchmark.compare(
                                symbol,activity['sources'][source]['bars'],now),stock_source=source)
                            activity.pop('id',None)
                            digest=hashlib.sha256(json.dumps(activity,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()).hexdigest()[:16]
                            activity['id']=f'activity:{symbol}:{digest}'
                        return symbol,dict(matches[-1],activity=activity)
                return symbol,ValueError('腾讯/新浪均无当前完整五分钟行情；可能停牌或延迟')
            except Exception as exc:return symbol,exc
        symbols=list(dict.fromkeys(symbols))
        with ThreadPoolExecutor(max_workers=min(4,max(1,len(symbols))),thread_name_prefix='activity') as pool:
            return dict(pool.map(one,symbols))


def compact_activity(value, reference):
    result=deepcopy(value)
    for source in result['sources'].values():
        bars=source.pop('bars',[])
        source['bar_count']=len(bars)
        source['latest_bar']=bars[-1] if bars else None
    result['full_input_ref']=str(reference)
    return result


from src.research.market_microstructure import BenchmarkProvider
ACTIVITY=ActivityProvider(benchmark=BenchmarkProvider())
