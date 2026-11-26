"""Tushare 2000-point research adapter: bounded HTTPS, no Qlib or quant engine."""
from __future__ import annotations

import json
import logging
import math
import os
import time
import threading
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

API_URL = 'https://api.tushare.pro'
logger = logging.getLogger(__name__)
_PACE_LOCK = threading.Lock()
_LAST_REQUEST = 0.0


class TushareTransportError(RuntimeError):
    """Safe transport diagnostics, without response bodies or credentials."""

    def __init__(self, api, *, http_status, error_type, attempts):
        self.http_status = http_status
        self.error_type = error_type
        self.attempts = attempts
        detail = f'HTTP {http_status}' if http_status is not None else error_type
        super().__init__(f'Tushare {api} unavailable: {detail}; attempts={attempts}')


def adjusted_rows(daily, factors):
    by_date = {r['trade_date']:float(r['adj_factor']) for r in factors}
    ordered = sorted(daily, key=lambda r:r['trade_date'])
    if not ordered or any(r['trade_date'] not in by_date for r in ordered):
        raise ValueError('Tushare daily/adj_factor dates do not match')
    if any(not math.isfinite(v) or v <= 0 for v in by_date.values()):
        raise ValueError('Invalid adjustment factor')
    latest = by_date[ordered[-1]['trade_date']]
    return [[datetime.strptime(r['trade_date'], '%Y%m%d').date().isoformat(),
             *[float(r[k])*by_date[r['trade_date']]/latest for k in ('open','close','high','low')],
             float(r['vol'])] for r in ordered]


class TushareResearchClient:
    def __init__(self, token=None, *, clock=None):
        if token is None:
            cfg = json.loads((Path(__file__).resolve().parents[2] / 'config/unified_config.json').read_text())
            token = os.environ.get('TUSHARE_TOKEN') or cfg.get('system_settings', {}).get('data_sources', {}).get('tushare', {}).get('token')
        self._token = token
        self._last_call = 0.0
        self._clock = clock or (lambda: datetime.now(ZoneInfo('Asia/Shanghai')))

    def query(self, api, params, fields):
        if not self._token:
            raise RuntimeError('Tushare token missing; configure TUSHARE_TOKEN')
        response = self._request(api, params, fields)
        data = response.json()
        if data.get('code') != 0:
            # Server messages can echo credentials: never persist or print them.
            code = data.get('code')
            safe_code = code if type(code) is int else 'unknown'
            raise RuntimeError(f'Tushare {api} unavailable code={safe_code}')
        table = data.get('data') or {}
        cols, rows = table.get('fields'), table.get('items')
        if not isinstance(cols, list) or not isinstance(rows, list):
            raise ValueError(f'Tushare {api}: invalid tabular response')
        if any(not isinstance(r, list) or len(r) != len(cols) for r in rows):
            raise ValueError(f'Tushare {api}: invalid row shape')
        return [dict(zip(cols,r)) for r in rows]

    def _pace_request(self):
        # Share the budget across stock threads and host skill services.
        global _LAST_REQUEST
        with _PACE_LOCK:
            wait = .4 - (time.monotonic() - _LAST_REQUEST)
            if wait > 0:
                time.sleep(wait)
            _LAST_REQUEST = self._last_call = time.monotonic()

    def _request(self, api, params, fields):
        # These are read-only market queries. Retry temporary transport failures,
        # never authentication/permission errors or invalid data. Agent deadlines
        # are unrelated and remain disabled.
        for attempt in range(1, 4):
            self._pace_request()
            try:
                response = requests.post(API_URL, json={'api_name': api, 'token': self._token,
                                         'params': params, 'fields': fields}, timeout=(5, 15))
                response.raise_for_status()
                return response
            except requests.RequestException as exc:
                status = exc.response.status_code if exc.response is not None else None
                transient = (status in {429, 502, 503, 504} or
                             (isinstance(exc, (requests.ConnectionError, requests.Timeout))
                              and not isinstance(exc, requests.exceptions.SSLError)))
                error = TushareTransportError(api, http_status=status,
                                             error_type=type(exc).__name__, attempts=attempt)
                if not transient or attempt == 3:
                    raise error from None
                logger.warning('%s; 正在重试（最多 3 次请求）', error)
                time.sleep(2 ** (attempt - 1))

    def bars(self, symbol, cutoff, raw):
        params = {'ts_code':symbol, 'start_date':(cutoff-timedelta(days=180)).strftime('%Y%m%d'),
                  'end_date':cutoff.strftime('%Y%m%d')}
        daily = self.query('daily', params, 'ts_code,trade_date,open,high,low,close,vol,amount')
        factors = self.query('adj_factor', params, 'ts_code,trade_date,adj_factor')
        if any(r.get('ts_code') != symbol for r in daily+factors):
            raise ValueError('Tushare symbol mismatch')
        raw.update(tushare_daily=daily, tushare_adj_factor=factors)
        rows = adjusted_rows(daily, factors)
        code, exchange = symbol.split('.')
        return {'code':0, 'data':{exchange.lower()+code:{'qfqday':rows}}}

    def company(self, symbol, as_of, cutoff, raw, missing):
        rows = self.query('stock_basic', {'ts_code':symbol}, 'ts_code,name,industry,list_date,market')
        if not rows or rows[0].get('ts_code') != symbol:
            raise ValueError('Tushare company profile missing')
        company = dict(rows[0], source='tushare_stock_basic', source_url=API_URL, point_in_time=False)
        raw['tushare_stock_basic'] = rows
        optional = [
            ('stock_company', {'ts_code':symbol}, 'ts_code,main_business,business_scope,introduction'),
            ('daily_basic', {'ts_code':symbol,'trade_date':cutoff.strftime('%Y%m%d')},
             'ts_code,trade_date,turnover_rate,volume_ratio,pe_ttm,pb,ps_ttm,total_mv'),
            ('fina_indicator', {'ts_code':symbol,'start_date':(cutoff-timedelta(days=400)).strftime('%Y%m%d'),
                                'end_date':cutoff.strftime('%Y%m%d')},
             'ts_code,ann_date,end_date,roe,netprofit_yoy,or_yoy,debt_to_assets,ocfps')]
        for api, params, fields in optional:
            try:
                records = self.query(api, params, fields)
                if any(row.get('ts_code') != symbol for row in records):
                    raise ValueError('company evidence symbol mismatch')
                if api == 'fina_indicator':
                    # Announcement day without time is only available from next day.
                    records = [r for r in records if r.get('ann_date') and r['ann_date'] < as_of.strftime('%Y%m%d')]
                    records.sort(key=lambda r:(r['ann_date'],r.get('end_date','')), reverse=True)
                raw['tushare_'+api] = records
                company[api] = records[:3]
                if not records:
                    missing.append(api+'_empty')
            except (requests.RequestException, ValueError, RuntimeError) as exc:
                missing.append(f'{api}_unavailable:{type(exc).__name__}')
        # Current profiles have no historical publication timestamp. Stamp the
        # completed collection with the actual clock, never the requested cutoff.
        company['observed_at'] = self._clock().isoformat()
        return company


class TusharePriceSeriesPort:
    """Settlement prices use a fixed adjustment scale, even across separate reads.

    raw * adj_factor yields the same return ratios as one consistently anchored
    qfq series; normalizing each requested day independently would lose splits.
    Missing prices stay missing and settlement remains awaiting_data.
    """
    def __init__(self, client=None):
        self.client = client or TushareResearchClient()
        self.cache = {}

    def get_bars(self, symbol, start, end):
        from src.research.evaluation.price_port import OhlcBar
        params = {'ts_code':symbol, 'start_date':start.replace('-',''), 'end_date':end.replace('-','')}
        try:
            daily = self.client.query('daily', params, 'ts_code,trade_date,open,high,low,close,vol')
            factors = self.client.query('adj_factor', params, 'ts_code,trade_date,adj_factor')
            factor_map = {r['trade_date']:float(r['adj_factor']) for r in factors}
            result = []
            for row in sorted(daily, key=lambda r:r['trade_date']):
                stamp = row['trade_date']
                day = datetime.strptime(stamp, '%Y%m%d').date().isoformat()
                factor = factor_map[stamp]
                values = {k:float(row[k])*factor for k in ('open','high','low','close')}
                if (not start <= day <= end or row.get('ts_code',symbol) != symbol
                        or not math.isfinite(factor) or factor <= 0
                        or any(not math.isfinite(v) or v <= 0 for v in values.values())):
                    raise ValueError('Invalid settlement bar')
                bar = OhlcBar(date=day, **values, volume=float(row['vol'])*100)
                result.append(bar)
            for bar in result:
                self.cache[(symbol,bar.date)] = bar
            return result
        except (requests.RequestException, ValueError, KeyError, TypeError, RuntimeError):
            return []

    def get_bar(self, symbol, date):
        if (symbol,date) not in self.cache:
            self.get_bars(symbol,date,date)
        return self.cache.get((symbol,date))
