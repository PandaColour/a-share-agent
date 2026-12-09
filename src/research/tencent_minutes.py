"""Shared, bounded Tencent five-minute bars; never publish a forming candle."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime
import threading

import requests

from src.research.intraday_state import local_time, validate_bar
from src.utils.hold_stock_io import validate_stock_symbol

URL = 'https://ifzq.gtimg.cn/appstock/app/kline/mkline'


def parse_bars(payload, symbol, now, *, include_history=False):
    code, exchange = validate_stock_symbol(symbol).split('.')
    if payload.get('code') != 0:
        raise ValueError('腾讯五分钟行情返回失败')
    raw = payload.get('data', {}).get(exchange.lower()+code, {}).get('m5')
    if not isinstance(raw, list):
        raise ValueError('腾讯五分钟行情缺失')
    result = []
    for values in raw:
        stamp = local_time(datetime.strptime(str(values[0]), '%Y%m%d%H%M'))
        if (not include_history and stamp.date() != now.date()) or stamp > now:
            continue
        # Tencent volume is lots (100 shares); the trailing field is NOT turnover amount.
        row = dict(zip(('open','close','high','low'), values[1:5]))
        row.update(ts_code=symbol, time=stamp.isoformat(), vol=float(values[5])*100,
                   amount=None, source='腾讯五分钟行情', missing_fields=['分钟成交额：行情源未提供'])
        checked = validate_bar(row, symbol, stamp, stamp)
        result.append(checked | {'ts_code':symbol})
    return sorted(result, key=lambda r:r['time'])


class TencentMinutes:
    def __init__(self, fetch=None):
        self.fetch = fetch or self._fetch
        self._guard = threading.Lock()
        self._locks, self._cache = {}, {}

    @staticmethod
    def _fetch(symbol):
        code, exchange = symbol.split('.')
        response = requests.get(URL, params={'param':f'{exchange.lower()}{code},m5,,60'}, timeout=(5,15))
        response.raise_for_status()
        return response.json()

    def bars(self, symbol, now):
        symbol = validate_stock_symbol(symbol)
        now = local_time(now)
        slot = now.replace(minute=now.minute//5*5, second=0, microsecond=0)
        with self._guard:
            lock = self._locks.setdefault(symbol, threading.Lock())
        with lock:
            cached_slot, value = self._cache.get(symbol, (None, None))
            if cached_slot != slot:
                try:
                    value = parse_bars(self.fetch(symbol), symbol, now)
                except Exception as exc:
                    value = ValueError(f'{symbol} 腾讯五分钟行情不可用（{type(exc).__name__}）')
                self._cache[symbol] = (slot, value)
            if isinstance(value, Exception):
                raise value
            return deepcopy(value)

    def latest(self, symbols, now, *, kind='realtime', target=None):
        now = local_time(now)
        target = target or now.date()
        def one(symbol):
            try:
                # Closed-day requests must filter using the target trading date.
                fetch_time = now if target == now.date() else now.replace(
                    year=target.year, month=target.month, day=target.day, hour=15, minute=0, second=0)
                bars = self.bars(symbol, fetch_time)
                expected = '15:00' if kind == 'close' else '11:30' if kind == 'lunch' else now.strftime('%H:')+f'{now.minute//5*5:02d}'
                matches = [b for b in bars if local_time(b['time']).strftime('%H:%M') == expected]
                if not matches:
                    raise ValueError('本时段已完成五分钟行情缺失；可能停牌或行情延迟')
                return symbol, matches[-1]
            except Exception as exc:
                return symbol, exc
        symbols = list(dict.fromkeys(symbols))
        with ThreadPoolExecutor(max_workers=min(4,max(1,len(symbols))), thread_name_prefix='five-minute') as pool:
            return dict(pool.map(one, symbols))


SOURCE = TencentMinutes()
