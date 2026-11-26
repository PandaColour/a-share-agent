"""Real broad-market and current-news evidence, with auditable raw responses.

Tushare's basic, calendar, daily and index_daily APIs fit the 2000-point tier.
News comes from the public Sina/THS/CLS feeds also used by AkShare; no news
subscription or synthetic replacement is assumed. A snapshot is published only
when market, universe and recent news have all passed validation.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta
import hashlib
import html
import json
import math
from pathlib import Path
import re
from uuid import uuid4
from zoneinfo import ZoneInfo

import requests

from src.research.social_attention import SocialAttentionProvider
from src.research.tushare_data import API_URL, TushareResearchClient, TushareTransportError

SHANGHAI = ZoneInfo('Asia/Shanghai')
CLS_URL = 'https://www.cls.cn/nodeapi/telegraphList'
SINA_URL = 'https://zhibo.sina.com.cn/api/zhibo/feed'
THS_URL = 'https://news.10jqka.com.cn/tapp/news/push/stock'
INDICES = {'000001.SH': '上证指数', '399001.SZ': '深证成指',
           '399006.SZ': '创业板指', '000300.SH': '沪深300'}
PAGE_SIZE = 5000


def _datetime(value):
    stamp = datetime.fromisoformat(value) if isinstance(value, str) else value
    if not isinstance(stamp, datetime):
        raise ValueError('as_of must be an ISO datetime')
    return stamp.replace(tzinfo=SHANGHAI) if stamp.tzinfo is None else stamp.astimezone(SHANGHAI)


def _reject_synthetic(value):
    if isinstance(value, dict):
        if value.get('data_identity', 'real') != 'real' or value.get('is_mock') is True or value.get('synthetic') is True:
            raise ValueError('non-real source payload rejected')
        for item in value.values():
            _reject_synthetic(item)
    elif isinstance(value, list):
        for item in value:
            _reject_synthetic(item)


def _number(value, label, *, positive=False, nonnegative=False):
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f'invalid {label}') from None
    if (not math.isfinite(number) or (positive and number <= 0)
            or (nonnegative and number < 0)):
        raise ValueError(f'invalid {label}')
    return number


def _text(value):
    return html.unescape(re.sub(r'<[^>]*>', '', str(value or ''))).strip()


class _MarketNotPublished(ValueError):
    pass


class MarketNewsProvider:
    def __init__(self, output_dir, *, client=None, http_get=None, clock=None):
        self.output_dir = Path(output_dir)
        self.client = client if client is not None else TushareResearchClient()
        self.http_get = http_get or requests.get
        self.clock = clock or (lambda: datetime.now(SHANGHAI))

    def collect(self, as_of):
        started = _datetime(self.clock())
        cutoff = _datetime(as_of)
        live_date = False
        # The CLI accepts a research date. Today's date means collect now, not
        # midnight; explicit timestamps retain their point-in-time cutoff.
        if isinstance(as_of, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}', as_of):
            if cutoff.date() == started.date():
                cutoff = started
                live_date = True
        if cutoff > started:
            raise ValueError('as_of is in the future')
        # The listing directory is current, not a point-in-time historical API.
        if cutoff.date() != started.date():
            raise ValueError('market selection requires today as_of; historical universe unavailable')
        snapshot_id = f'market-{started:%Y%m%dT%H%M%S}-{uuid4().hex[:12]}'
        run_dir = (self.output_dir / 'market_news' / snapshot_id).resolve()
        run_dir.mkdir(parents=True, exist_ok=False)
        sources = []
        try:
            day = self._trade_day(cutoff, run_dir, sources)
            universe = self._universe(cutoff, run_dir, sources)
            try:
                market = self._market(day, universe, run_dir, sources)
            except _MarketNotPublished:
                if day != cutoff.strftime('%Y%m%d') or cutoff.time() >= time(17):
                    raise
                previous = self._trade_day(cutoff, run_dir, sources, previous=True)
                sources.append({'source': 'market_publication', 'url': API_URL,
                                'fetched_at': _datetime(self.clock()).isoformat(), 'status': 'unavailable',
                                'error_type': 'DailyNotPublished', 'trade_date': day,
                                'fallback_trade_date': previous})
                market = self._market(previous, universe, run_dir, sources)
            news = self._news(None if live_date else cutoff, run_dir, sources)
            attention = SocialAttentionProvider(http_get=self.http_get, clock=self.clock).collect(
                run_dir, as_of=None if live_date else cutoff)
            sources.extend(attention['attention_sources'])
            completed = _datetime(self.clock())
            if live_date:
                cutoff = completed
            snapshot = {'data_identity': 'real', 'snapshot_id': snapshot_id,
                        'collection_mode': 'live' if live_date else 'fixed',
                        'as_of': cutoff.isoformat(), 'collected_at': completed.isoformat(),
                        'market': market, 'news': news, 'universe': universe,
                        **attention,
                        'evidence_ids': [r['id'] for r in market['indices']] +
                                        [market['breadth']['id']] + [r['id'] for r in news] +
                                        [r['id'] for r in attention['social_attention']],
                        'sources': sources}
            self._write(run_dir / 'snapshot.json', snapshot)
            return snapshot
        finally:
            self._write(run_dir / 'sources.json', sources)

    @staticmethod
    def _write(path, value):
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')

    def _save_raw(self, run_dir, sources, source, url, payload, **metadata):
        path = run_dir / f'{len(sources):02d}_{source}.json'
        record = {'source': source, 'url': url, 'fetched_at': _datetime(self.clock()).isoformat(),
                  'status': 'ok', 'raw_path': str(path), **metadata}
        self._write(path, {'source': source, 'url': url, 'fetched_at': record['fetched_at'],
                           'payload': payload, **metadata})
        sources.append(record)
        _reject_synthetic(payload)
        return record

    def _query(self, api, params, fields, run_dir, sources):
        try:
            rows = self.client.query(api, params, fields)
        except Exception as exc:
            # Our Tushare client emits a sanitized numeric code. Preserve that
            # diagnostic, but never forward arbitrary HTTP/vendor error bodies.
            safe_code = re.fullmatch(r'Tushare [a-z_]+ unavailable code=(-?\d+)', str(exc))
            diagnostic = f'Tushare {api} unavailable'
            error_code = int(safe_code.group(1)) if isinstance(exc, RuntimeError) and safe_code else None
            transport = isinstance(exc, TushareTransportError)
            if transport:
                diagnostic = str(exc)
            elif error_code is not None:
                diagnostic += f' code={error_code}'
            elif isinstance(exc, RuntimeError) and str(exc).startswith('Tushare token missing;'):
                diagnostic += ': token missing'
            else:
                diagnostic += f' ({type(exc).__name__})'
            sources.append({'source': f'tushare_{api}', 'url': API_URL,
                            'fetched_at': _datetime(self.clock()).isoformat(), 'status': 'unavailable',
                            'error_type': type(exc).__name__, 'error_code': error_code,
                            'http_status': exc.http_status if transport else None,
                            'attempts': exc.attempts if transport else None, 'params': params})
            # Third-party errors may echo credentials, so retain only their type.
            raise RuntimeError(diagnostic) from None
        self._save_raw(run_dir, sources, f'tushare_{api}', API_URL, rows, params=params)
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise ValueError(f'Tushare {api} invalid rows')
        return rows

    def _paged(self, api, params, fields, run_dir, sources):
        rows = []
        seen = set()
        for offset in range(0, 50000, PAGE_SIZE):
            batch = self._query(api, dict(params, limit=PAGE_SIZE, offset=offset), fields, run_dir, sources)
            for row in batch:
                code = row.get('ts_code')
                if code in seen:
                    raise ValueError(f'Tushare {api} duplicate or truncated pagination')
                seen.add(code)
            rows.extend(batch)
            if len(batch) < PAGE_SIZE:
                return rows
        raise ValueError(f'Tushare {api} pagination exceeded bound')

    def _trade_day(self, cutoff, run_dir, sources, *, previous=False):
        # Prefer today's completed session after close; a missing publication can
        # use yesterday only during the documented 15:00-17:00 update window.
        last_day = (cutoff.date() if cutoff.time() >= time(15) and not previous
                    else cutoff.date() - timedelta(days=1))
        start = cutoff.date() - timedelta(days=35)
        rows = self._query('trade_cal', {'exchange': 'SSE', 'start_date': start.strftime('%Y%m%d'),
                                       'end_date': cutoff.strftime('%Y%m%d')},
                           'exchange,cal_date,is_open', run_dir, sources)
        dates = [r['cal_date'] for r in rows if str(r.get('is_open')) == '1'
                 and start.strftime('%Y%m%d') <= r.get('cal_date', '') <= last_day.strftime('%Y%m%d')]
        # A calendar ending before today cannot prove latest-session freshness.
        if not rows or max(r.get('cal_date', '') for r in rows) != cutoff.strftime('%Y%m%d') or not dates:
            raise ValueError('missing or stale trading calendar')
        return max(dates)

    def _universe(self, cutoff, run_dir, sources):
        rows = self._paged('stock_basic', {'exchange': '', 'list_status': 'L'},
                           'ts_code,name,industry,list_date,market', run_dir, sources)
        if not rows:
            raise ValueError('stock universe missing')
        universe = []
        for row in rows:
            if (not re.fullmatch(r'\d{6}\.(SH|SZ|BJ)', str(row.get('ts_code', '')))
                    or not row.get('name') or not re.fullmatch(r'\d{8}', str(row.get('list_date', '')))):
                raise ValueError('invalid stock universe row')
            # stock_basic can announce listings that have not begun trading yet.
            if row['list_date'] <= cutoff.strftime('%Y%m%d'):
                universe.append(dict(row, industry=row.get('industry') or '未分类'))
        if not universe:
            raise ValueError('listed stock universe empty')
        return universe

    def _market(self, day, universe, run_dir, sources):
        iso_day = datetime.strptime(day, '%Y%m%d').date().isoformat()
        indices = []
        for code, name in INDICES.items():
            rows = self._query('index_daily', {'ts_code': code, 'trade_date': day},
                               'ts_code,trade_date,close,pct_chg,vol,amount', run_dir, sources)
            if not rows:
                raise _MarketNotPublished('index daily missing')
            if len(rows) != 1 or rows[0].get('trade_date') != day or rows[0].get('ts_code') != code:
                raise ValueError('index date/symbol mismatch')
            row = rows[0]
            indices.append(dict(row, id=f'index:{code}:{day}', name=name, trade_date=iso_day,
                                close=_number(row.get('close'), 'index close', positive=True),
                                pct_chg=_number(row.get('pct_chg'), 'index change'),
                                vol=_number(row.get('vol'), 'index volume', nonnegative=True),
                                amount=_number(row.get('amount'), 'index amount', nonnegative=True),
                                source='tushare_index_daily', url=API_URL))
        quotes = self._paged('daily', {'trade_date': day},
                             'ts_code,trade_date,open,high,low,close,pre_close,pct_chg,vol,amount', run_dir, sources)
        if not quotes:
            raise _MarketNotPublished('market daily missing')
        listing = {r['ts_code']: r for r in universe}
        changes, amount = [], 0.0
        for row in quotes:
            if row.get('trade_date') != day:
                raise ValueError('market daily date mismatch')
            if row.get('ts_code') not in listing:
                raise ValueError('market quote absent from listed universe')
            close = _number(row.get('close'), 'stock close', positive=True)
            _number(row.get('vol'), 'stock volume', nonnegative=True)
            if any(key in row for key in ('open', 'high', 'low')):
                opening, high, low = [_number(row.get(key), 'stock OHLC', positive=True)
                                      for key in ('open', 'high', 'low')]
                if not low <= min(opening, close) <= max(opening, close) <= high:
                    raise ValueError('invalid stock OHLC range')
            changes.append(_number(row.get('pct_chg'), 'stock change'))
            amount += _number(row.get('amount'), 'stock amount', nonnegative=True)
            listing[row['ts_code']]['daily_quote'] = row
        eligible = sum(r['list_date'] <= day for r in universe)
        if eligible == 0 or len(quotes) / eligible < .8:
            raise ValueError('market daily coverage incomplete (under 80% of listed universe)')
        breadth = {'id': f'breadth:{day}', 'trade_date': iso_day, 'total': len(quotes),
                   'listed_total': eligible, 'coverage_ratio': len(quotes) / eligible,
                   'advancing': sum(v > 0 for v in changes), 'declining': sum(v < 0 for v in changes),
                   'unchanged': sum(v == 0 for v in changes), 'amount': amount, 'amount_unit': '千元',
                   'source': 'tushare_daily', 'url': API_URL,
                   'scope': 'listed A-shares with published daily bars; suspensions may be absent'}
        return {'trade_date': iso_day, 'indices': indices, 'breadth': breadth,
                'price_basis': 'latest published completed session; publication window 15:00-17:00 Asia/Shanghai'}

    def _news(self, cutoff, run_dir, sources):
        articles = []
        feeds = [('sina_7x24', SINA_URL,
                  {'page': 1, 'page_size': 100, 'zhibo_id': 152, 'tag_id': 0,
                   'dire': 'f', 'dpc': 1, 'pagesize': 100, 'type': 1}),
                 ('ths_realtime', THS_URL, {'page': 1, 'tag': '', 'track': 'website'}),
                 ('cls_telegraph', CLS_URL, {})]
        for source, url, params in feeds:
            record = None
            try:
                response = self.http_get(url, params=params, timeout=(5, 15),
                                         headers={'User-Agent': 'Mozilla/5.0', 'Referer': url})
                response.raise_for_status()
                payload = response.json()
                record = self._save_raw(run_dir, sources, source, url, payload)
                # Live date runs freeze as_of after collection. Validate every
                # article against its own fetch time before that final freeze.
                news_cutoff = cutoff if cutoff is not None else _datetime(record['fetched_at'])
                if source == 'sina_7x24':
                    records = payload['result']['data']['feed']['list']
                else:
                    records = payload['data']['roll_data' if source == 'cls_telegraph' else 'list']
                accepted, stale, future, invalid = [], 0, 0, 0
                for row in records:
                    try:
                        article = self._article(row, source)
                        published = _datetime(article['published_at'])
                        if published > news_cutoff:
                            future += 1
                        elif news_cutoff - published > timedelta(hours=48):
                            stale += 1
                        else:
                            accepted.append(article)
                    except (ValueError, KeyError, TypeError, OverflowError, OSError):
                        invalid += 1
                record.update(accepted=len(accepted), rejected_stale=stale, rejected_future=future,
                              rejected_invalid=invalid)
                if not accepted:
                    record.update(status='unavailable', error_type='NoFreshNews')
                articles.extend(accepted)
            except Exception as exc:
                if record is None:
                    sources.append({'source': source, 'url': url, 'fetched_at': _datetime(self.clock()).isoformat(),
                                    'status': 'unavailable', 'error_type': type(exc).__name__})
                else:
                    record.update(status='unavailable', error_type=type(exc).__name__)
        unique = {row['id']: row for row in articles}
        if not unique:
            raise ValueError('mandatory news missing: no valid news published within 48 hours of as_of')
        return sorted(unique.values(), key=lambda row: row['published_at'], reverse=True)

    @staticmethod
    def _article(row, source):
        _reject_synthetic(row)
        if source == 'cls_telegraph':
            published = datetime.fromtimestamp(float(row['ctime']), SHANGHAI)
            content = _text(row.get('content'))
            url = f'https://www.cls.cn/detail/{row["id"]}'
            remote_id = str(row['id'])
        elif source == 'sina_7x24':
            published = _datetime(row['create_time'])
            content = _text(row.get('rich_text'))
            remote_id = str(row['id'])
            url = f'https://wap.cj.sina.cn/pc/7x24/{remote_id}'
        else:
            published = datetime.fromtimestamp(float(row['rtime']), SHANGHAI)
            content = _text(row.get('digest'))
            remote_id = str(row['id'])
            url = row['url']
            if not url.startswith('https://news.10jqka.com.cn/'):
                raise ValueError('invalid news URL')
        title = _text(row.get('title')) or content[:100]
        if not title or not content or not re.fullmatch(r'\d+', remote_id):
            raise ValueError('invalid news content/id')
        evidence_id = 'news:' + hashlib.sha256(f'{source}:{remote_id}'.encode()).hexdigest()[:20]
        return {'id': evidence_id, 'title': title, 'content': content, 'published_at': published.isoformat(),
                'source': source, 'url': url}
