"""Public market activity sources. Units and timestamps are explicit, no guessed tick counts."""
from datetime import datetime
import json
import math
import re

import requests

from src.research.intraday_state import local_time, validate_bar
from src.research.tencent_minutes import parse_bars as tencent_bars, TencentMinutes
from src.utils.hold_stock_io import validate_stock_symbol


def number(value, *, positive=False):
    if isinstance(value, bool):
        raise ValueError('布尔值不是行情数值')
    result = float(value)
    if not math.isfinite(result) or result < 0 or (positive and result == 0):
        raise ValueError('行情数值无效')
    return result


def optional_number(value):
    try:
        return number(value)
    except (ValueError, TypeError):
        return None


def request_source(source, symbol):
    code, exchange = validate_stock_symbol(symbol).split('.')
    if source == 'tencent':
        return TencentMinutes._fetch(symbol)
    if source == 'sina':
        url = 'https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData'
        response = requests.get(url, params={'symbol':exchange.lower()+code,'scale':5,'ma':'no','datalen':300},
                                headers={'Referer':'https://finance.sina.com.cn'}, timeout=(5,12))
        response.raise_for_status()
        return response.json()
    if source == 'ths':
        response = requests.get(f'https://d.10jqka.com.cn/v2/realhead/hs_{code}/last.js',
                                headers={'Referer':f'https://stockpage.10jqka.com.cn/{code}/',
                                         'User-Agent':'Mozilla/5.0'}, timeout=(5,12))
        response.raise_for_status()
        match = re.fullmatch(r'\s*quotebridge_v2_realhead_hs_'+code+r'_last\((.*)\)\s*;?\s*', response.text, re.S)
        if not match:
            raise ValueError('同花顺响应不是预期的行情 JSONP')
        return json.loads(match.group(1))
    raise ValueError('未知活跃度源')


def sina_bars(raw, symbol, cutoff):
    if not isinstance(raw, list):
        raise ValueError('新浪分钟行情格式无效')
    result = []
    for value in raw:
        stamp = local_time(value['day'])
        if stamp > cutoff:
            continue
        # Session opening is not a completed five-minute interval.
        if stamp.strftime('%H:%M') in {'09:30','13:00'}:
            continue
        row = {k:number(value[k],positive=True) for k in ('open','close','high','low')}
        amount = value.get('amount')
        row.update(ts_code=symbol,time=stamp.isoformat(),vol=number(value['volume']),
                   amount=number(amount) if amount is not None else None,source='新浪五分钟行情',
                   missing_fields=[] if amount is not None else ['分钟成交额：新浪本次未提供'])
        result.append(validate_bar(row,symbol,stamp,stamp) | {'ts_code':symbol})
    return sorted({r['time']:r for r in result}.values(),key=lambda r:r['time'])


def _snapshot(symbol, source, stamp, cutoff, price, volume, amount):
    if stamp > cutoff:
        raise ValueError('盘口时间晚于分析截止时点，已排除')
    vwap=number(amount)/number(volume) if number(volume)>0 and number(amount)>0 else None
    return {'symbol':symbol,'source':source,'time':stamp.isoformat(),'price':number(price,positive=True),
            'session_vwap':vwap, 'vwap_deviation_pct':(number(price,positive=True)/vwap-1)*100 if vwap else None,
            'vwap_basis':'同源当日累计成交额(元)/成交量(股)，与盘口 time 对齐；非五分钟均价',
            'volume_shares':number(volume),'amount_cny':number(amount), 'trade_count':None,
            'trade_count_status':'未确认真实成交笔数；不使用明细条数或未知字段替代',
            'status':'current' if stamp.date()==cutoff.date() and (cutoff-stamp).total_seconds()<=300 else 'historical',
            'scope':'当日累计成交量/成交额；不是五分钟合计'}


def ths_snapshot(raw, symbol, cutoff):
    row=raw.get('items',{})
    if row.get('5') != symbol.split('.')[0]:
        raise ValueError('同花顺股票代码不匹配')
    stamp=local_time(str(row.get('time',''))[:19])
    result=_snapshot(symbol,'同花顺盘口',stamp,cutoff,row['10'],row['13'],row['19'])
    from src.research.market_microstructure import order_book
    result['order_book']=order_book([(row.get('24'),row.get('25'))],[(row.get('30'),row.get('31'))])
    shares=optional_number(row.get('407'))
    result.update(volume_ratio=optional_number(row.get('1771976')),
                  turnover_float_pct=result['volume_shares']/shares*100 if shares else None,
                  turnover_basis='成交量/流通股数(407)×100%，宿主计算；不是自由流通股换手率',
                  float_shares=shares)
    return result


def tencent_snapshot(raw, symbol, cutoff):
    code,exchange=symbol.split('.')
    row=raw['data'][exchange.lower()+code]['qt'][exchange.lower()+code]
    if row[2] != code:
        raise ValueError('腾讯股票代码不匹配')
    stamp=local_time(datetime.strptime(row[30],'%Y%m%d%H%M%S'))
    result=_snapshot(symbol,'腾讯盘口',stamp,cutoff,row[3],number(row[6])*100,number(row[37])*10000)
    from src.research.market_microstructure import order_book
    result['order_book']=order_book([(row[i],row[i+1]) for i in range(9,19,2)],
                                    [(row[i],row[i+1]) for i in range(19,29,2)],volume_scale=100)
    result.update(turnover_float_pct=optional_number(row[38]),volume_ratio=optional_number(row[49]),
                  turnover_basis='腾讯盘口换手率，单位%；不得与同花顺自由流通股换手混用')
    return result


def parse_source(source, raw, symbol, cutoff):
    result={'source':source,'bars':[],'snapshot':None,'warnings':[]}
    if source=='sina':
        result['bars']=sina_bars(raw,symbol,cutoff)
    elif source=='tencent':
        result['bars']=tencent_bars(raw,symbol,cutoff,include_history=True)
        try: result['snapshot']=tencent_snapshot(raw,symbol,cutoff)
        except (KeyError,IndexError,TypeError,ValueError) as exc:result['warnings'].append(str(exc))
    else:
        result['snapshot']=ths_snapshot(raw,symbol,cutoff)
    result['status']='available' if result['bars'] or result['snapshot'] else 'unavailable'
    return result
