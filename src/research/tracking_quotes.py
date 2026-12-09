"""On-demand current prices; daily closes are used only outside trading sessions."""
from datetime import date, timedelta
import math
import threading


from src.research.tushare_data import TushareResearchClient
from src.utils.hold_stock_io import _shanghai_datetime, validate_stock_symbol

_CALENDAR_LOCK = threading.RLock()
_CALENDAR = {}


def _calendar(client, stamp, *, cache):
    day = stamp.strftime('%Y%m%d')
    with _CALENDAR_LOCK:
        if cache and day in _CALENDAR:
            return _CALENDAR[day]
        rows = client.query('trade_cal', {'exchange':'SSE','start_date':day,'end_date':day},
                            'cal_date,is_open,pretrade_date')
        matches = [r for r in rows if str(r.get('cal_date')) == day and str(r.get('is_open')) in {'0','1'}]
        if len(matches) != 1:
            raise ValueError('无可用交易日历，不能确认实时/收盘行情口径')
        result = matches[0]
        if cache:
            _CALENDAR.clear()
            _CALENDAR[day] = result
        return result


def _price(value):
    price = float(value)
    if isinstance(value, bool) or not math.isfinite(price) or price <= 0:
        raise ValueError('行情价格无效')
    return price


def _daily_quote(client, symbol, target):
    rows = client.query('daily', {'ts_code':symbol, 'start_date':(target-timedelta(days=370)).strftime('%Y%m%d'),
                                 'end_date':target.strftime('%Y%m%d')}, 'ts_code,trade_date,close')
    valid = []
    for row in rows:
        try:
            day = date.fromisoformat(str(row['trade_date']))
            if row.get('ts_code') == symbol and day <= target:
                valid.append({'price':_price(row['close']), 'date':day.isoformat(),
                    'time':day.isoformat()+'T15:00:00+08:00', 'source':'tushare.daily',
                    'kind':'close', 'note':'闭市期间使用最近可得收盘价'})
        except (ValueError, TypeError, KeyError):
            continue
    if not valid:
        raise ValueError(f'{symbol} 无可用真实收盘行情')
    return max(valid, key=lambda r:r['date'])


def _bar_quote(bar, kind):
    if isinstance(bar, Exception):
        return bar
    return {'price':bar['close'], 'date':bar['time'][:10], 'time':bar['time'],
            'source':bar['source'], 'kind':kind,
            'note':{'close':'使用已完成的收盘五分钟价', 'lunch':'使用上午最后一根完整五分钟价',
                    'realtime':'最新已完成五分钟价格，与盯盘共用行情'}[kind]}


def fetch_tracking_quotes(symbols, *, as_of=None, client=None, minute_source=None):
    from src.research.market_activity import ACTIVITY
    symbols = list(dict.fromkeys(validate_stock_symbol(s) for s in symbols))
    if not symbols:
        return {}
    stamp = _shanghai_datetime(as_of)
    cache = client is None
    client = client if client is not None else TushareResearchClient()
    source = minute_source or ACTIVITY
    calendar = _calendar(client, stamp, cache=cache)
    minute = stamp.hour*60 + stamp.minute
    live = str(calendar['is_open']) == '1' and 570 <= minute < 900
    kind = ('lunch' if 690 <= minute < 780 else 'realtime') if live else 'close'
    target = stamp.date() if live or (str(calendar['is_open']) == '1' and minute >= 900) else date.fromisoformat(str(calendar['pretrade_date']))
    if live:
        return {s:_bar_quote(bar,kind) for s,bar in source.latest(symbols,stamp,kind=kind,target=target).items()}
    result, pending = {}, []
    for symbol in symbols:
        try: result[symbol] = _daily_quote(client, symbol, target)
        except Exception as exc: result[symbol] = exc
        if isinstance(result[symbol], Exception) or result[symbol]['date'] < target.isoformat():
            pending.append(symbol)
    if pending:
        for symbol, bar in source.latest(pending,stamp,kind='close',target=target).items():
            if not isinstance(bar,Exception):
                result[symbol] = _bar_quote(bar,'close')
            elif not isinstance(result[symbol],Exception):
                result[symbol]['note'] += '；最近交易日收盘尚未取得，请注意行情日期'
    return result
