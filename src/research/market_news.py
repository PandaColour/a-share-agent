"""Real broad-market and current-news evidence, with auditable raw responses.

Tushare provides the A-share calendar, market and universe. A snapshot also
requires recent factual evidence from public news or official policy documents.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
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

from src.research.attention_history import load_attention_history
from src.research.attention_policy_history import update_policy_history
from src.research.attention_sources.public_context import collect_public_context
from src.research.attention_sources.us_market import collect_us_market, derive_company_symbols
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


def _attention_calendar_comparable(cutoff, calendar):
    """Require each part of the two adjacent windows to share its SSE regime."""
    regimes = {}
    for row in calendar:
        if row.get('exchange', 'SSE') != 'SSE':
            continue
        status = str(row.get('is_open'))
        day = row.get('cal_date')
        if status not in {'0', '1'} or (day in regimes and regimes[day] != status):
            regimes[day] = None
        else:
            regimes[day] = status
    last = cutoff.date() - timedelta(days=int(cutoff.time() == time.min))
    count = 2 if cutoff.time() == time.min else 3
    statuses = [regimes.get((last - timedelta(days=i)).strftime('%Y%m%d')) for i in range(count)]
    return None not in statuses and len(set(statuses)) == 1


def _policy_context_role(record, cutoff):
    start = cutoff - timedelta(hours=48)
    try:
        published = _datetime(record['published_at'])
        observed = _datetime(record['available_at'])
    except (KeyError, TypeError, ValueError):
        return 'background'
    if record.get('data_identity') != 'real' or observed > cutoff:
        return 'background'
    if record.get('time_precision') == 'date':
        return 'recent' if start.date() < published.date() <= cutoff.date() else 'background'
    return 'recent' if start < published <= cutoff else 'background'


class MarketNewsProvider:
    def __init__(self, output_dir, *, client=None, http_get=None, clock=None, history_root=None):
        self.output_dir = Path(output_dir)
        self.client = client if client is not None else TushareResearchClient()
        self.http_get = http_get or requests.get
        self.clock = clock or (lambda: datetime.now(SHANGHAI))
        self.history_root = history_root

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
            calendar = self._calendar(cutoff, run_dir, sources)
            day = self._trade_day(cutoff, calendar)
            universe = self._universe(cutoff, run_dir, sources)
            try:
                market = self._market(day, universe, run_dir, sources)
            except _MarketNotPublished:
                if day != cutoff.strftime('%Y%m%d') or cutoff.time() >= time(17):
                    raise
                previous = self._trade_day(cutoff, calendar, previous=True)
                sources.append({'source': 'market_publication', 'url': API_URL,
                                'fetched_at': _datetime(self.clock()).isoformat(), 'status': 'unavailable',
                                'error_type': 'DailyNotPublished', 'trade_date': day,
                                'fallback_trade_date': previous})
                market = self._market(previous, universe, run_dir, sources)
            collection_cutoff = None if live_date else cutoff
            news, attention, public = self._public_evidence(run_dir, sources, collection_cutoff)
            history = load_attention_history(self.history_root, cutoff)
            historical_evidence = list({record['id']: record for entry in history
                                        for record in entry['evidence_catalog']}.values())
            topics = [topic for entry in history for topic in entry.get('attention_topics', [])]
            company_symbols = derive_company_symbols([*news, *public['commentary'], *public['policies']],
                                                     previous_topics=topics)
            us = collect_us_market(run_dir / 'us_market', http_get=self.http_get, clock=self.clock,
                                   cutoff=collection_cutoff, tushare_client=self.client,
                                   company_symbols=company_symbols)
            completed = _datetime(self.clock())
            if live_date:
                cutoff = completed
            context_sources = [row for row in sources if 'coverage_status' in row] + us['context_sources']
            for row in context_sources:
                row.setdefault('fetched_at', completed.isoformat())
            sources.extend(us['context_sources'])
            policies = {record['id']: dict(record, context_role=_policy_context_role(record, cutoff))
                        for record in public['policies']}
            if self.history_root is not None:
                baseline = update_policy_history(Path(self.history_root) / 'attention-policy',
                                                 public['policies'], cutoff=cutoff)
                for record in baseline:
                    policies[record['id']] = dict(record, context_role='background')
            policies = list(policies.values())
            if not news and not any(row['context_role'] == 'recent' for row in policies):
                raise ValueError('mandatory news missing: no valid news or official policy within 48 hours of as_of')
            evidence = [*market['indices'], market['breadth'], *news, *attention['social_attention'],
                        *public['commentary'], *policies, *us['overseas_market'], *historical_evidence]
            snapshot = {'data_identity': 'real', 'snapshot_id': snapshot_id, 'attention_version': 5,
                        'collection_mode': 'live' if live_date else 'fixed',
                        'as_of': cutoff.isoformat(), 'collected_at': completed.isoformat(),
                        'market': market, 'news': news, 'universe': universe,
                        **attention, 'commentary': public['commentary'], 'policies': policies,
                        'concept_directory': public.get('concept_directory', []),
                        'overseas_market': us['overseas_market'], 'us_market_context': us['us_market_context'],
                        'attention_history': history, 'context_sources': context_sources,
                        'historical_evidence': historical_evidence,
                        'attention_calendar_comparable': _attention_calendar_comparable(cutoff, calendar),
                        'evidence_ids': list(dict.fromkeys(row['id'] for row in evidence)),
                        'sources': sources}
            self._write(run_dir / 'snapshot.json', snapshot)
            return snapshot
        finally:
            self._write(run_dir / 'sources.json', sources)

    def _public_evidence(self, run_dir, sources, cutoff):
        news_dir = run_dir / 'news'
        news_dir.mkdir()
        news_sources = []
        # News and social each issue one request at a time. Reserve the other
        # two connections for the public-context workers.
        social = SocialAttentionProvider(http_get=self.http_get, clock=self.clock)
        with ThreadPoolExecutor(max_workers=3) as pool:
            news_job = pool.submit(self._news, cutoff, news_dir, news_sources, required=False)
            social_job = pool.submit(social.collect, run_dir / 'social_attention', as_of=cutoff)
            context_job = pool.submit(collect_public_context, run_dir, http_get=self.http_get,
                                      clock=self.clock, cutoff=cutoff, max_workers=2)
            news, attention, public = news_job.result(), social_job.result(), context_job.result()
        for row in attention['attention_sources']:
            row.update(kind='social', coverage_status='PARTIAL' if row['status'] == 'ok' else 'UNAVAILABLE')
        sources.extend(news_sources)
        sources.extend(attention['attention_sources'])
        sources.extend(public['context_sources'])
        return news, attention, public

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

    def _calendar(self, cutoff, run_dir, sources):
        start = cutoff.date() - timedelta(days=35)
        rows = self._query('trade_cal', {'exchange': 'SSE', 'start_date': start.strftime('%Y%m%d'),
                                       'end_date': cutoff.strftime('%Y%m%d')},
                           'exchange,cal_date,is_open', run_dir, sources)
        if not rows or max(r.get('cal_date', '') for r in rows) != cutoff.strftime('%Y%m%d'):
            raise ValueError('missing or stale trading calendar')
        return rows

    @staticmethod
    def _trade_day(cutoff, rows, *, previous=False):
        # Prefer today's completed session after close; a missing publication can
        # use yesterday only during the documented 15:00-17:00 update window.
        last_day = (cutoff.date() if cutoff.time() >= time(15) and not previous
                    else cutoff.date() - timedelta(days=1))
        start = cutoff.date() - timedelta(days=35)
        dates = [r['cal_date'] for r in rows if str(r.get('is_open')) == '1'
                 and start.strftime('%Y%m%d') <= r.get('cal_date', '') <= last_day.strftime('%Y%m%d')]
        if not dates:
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

    def _news(self, cutoff, run_dir, sources, *, required=True):
        from src.research.news_window import collect_news_window
        articles = collect_news_window(self, cutoff, run_dir, sources)
        if required and not articles:
            raise ValueError('mandatory news missing: no valid news published within 48 hours of as_of')
        return articles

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
