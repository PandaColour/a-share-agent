"""Bounded, read-only public-market collection for the real research path.

No selector, factor engine, broker, Qlib sync, or configuration writer is used.
Network failures and stale prices fail closed; optional evidence remains missing.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import asdict
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Sequence
from zoneinfo import ZoneInfo

import requests

from src.research.tracking.snapshot_view import SymbolBarsView, TrackingSnapshotView
from src.utils.hold_stock_io import is_sell_status
from src.utils.trading_calendar import TradingCalendar

CHINA = ZoneInfo('Asia/Shanghai')
BAR_URL = 'https://web.ifzq.gtimg.cn/appstock/app/fqkline/get'
COMPANY_URL = 'https://push2.eastmoney.com/api/qt/stock/get'
EVENT_URL = 'https://np-anotice-stock.eastmoney.com/api/security/ann'


class _DailyPublicationPending(ValueError):
    def __init__(self, previous_session):
        self.previous_session = previous_session
        super().__init__('current daily data not yet published')


def _symbol(value: str) -> str:
    symbol = value.strip().upper()
    if not re.fullmatch(r'\d{6}\.(SH|SZ|BJ)', symbol):
        raise ValueError(f'Invalid A-share symbol: {symbol}')
    return symbol


def load_research_symbols(explicit: str | None = None) -> list[str]:
    """Union configured candidates and unsold holdings; explicit list overrides."""
    if explicit is not None:
        symbols = [_symbol(s) for s in explicit.split(',') if s.strip()]
    else:
        symbols = []
        for filename, key in [('dynamic_stock.json', 'stocks'), ('hold_stock.json', 'hold_stocks')]:
            path = Path('config') / filename
            if not path.exists():
                continue
            records = json.loads(path.read_text(encoding='utf-8')).get(key, [])
            if not isinstance(records, list):
                raise ValueError(f'{path}: {key} must be a list')
            for record in records:
                if key == 'hold_stocks' and is_sell_status(record.get('buy_flag')):
                    continue
                symbols.append(_symbol(record['symbol']))
    result = list(dict.fromkeys(symbols))
    if not result:
        raise ValueError('No configured research symbols')
    return result


class LiveSnapshotProvider:
    """Collect 60 complete daily bars with verifiable source provenance."""

    def __init__(self, output_dir: Path, *, primary="tushare", operating_collector=None):
        from src.research.ths_operating import collect_operating
        self.operating_collector = operating_collector or collect_operating
        self.primary = primary
        self.tushare = None
        if primary == "tushare":
            from src.research.tushare_data import TushareResearchClient
            self.tushare = TushareResearchClient()
        self.output_dir = Path(output_dir)
        self.calendar = TradingCalendar()

    def _now(self) -> datetime:
        return datetime.now(CHINA)

    def _collect_operating(self, symbol, as_of):
        from src.research.ths_operating import collect_operating_for_holding
        return collect_operating_for_holding(symbol, self.output_dir/'holding'/symbol, as_of, self._now(),
                                             self.operating_collector)

    def collect_holdings(self, metadata, pool, as_of):
        # Collect operating pages before freezing each stock's evidence coverage.
        operating = {symbol: self._collect_operating(symbol, as_of) for symbol in metadata}
        return {symbol: self.collect_holding(symbol, info['name'], pool[symbol], as_of, operating=operating[symbol])
                for symbol, info in metadata.items()}

    def collect_holding(self, symbol, name, selected, as_of, *, operating=None):
        from src.research.evidence_scope import evidence_available_at, is_business_evidence
        from src.research.holding_inputs import HoldingEvidenceProvider
        from src.utils.hold_stock_io import atomic_write_text

        record, source = operating if operating is not None else self._collect_operating(symbol, as_of)
        directory = self.output_dir / 'holding' / symbol
        result = HoldingEvidenceProvider(client=self.tushare).collect(symbol, name, selected, as_of, directory)
        cutoff = result.get('coverage', {}).get('to') or as_of
        if record and is_business_evidence(record, symbol) and evidence_available_at(record, cutoff):
            result['records'].append(record)
        elif record:
            source = dict(source, status='outside_cutoff', count=0)
        result['sources'].append(source)
        atomic_write_text(directory/'holding_evidence.json', json.dumps(result, ensure_ascii=False, indent=2))
        from src.research.market_activity import ACTIVITY, compact_activity
        # Freeze to the same evidence cutoff, including date-only analysis requests.
        activity = ACTIVITY.collect(symbol, cutoff)
        target = directory / 'market_activity.json'
        atomic_write_text(target, json.dumps(activity, ensure_ascii=False, indent=2, allow_nan=False))
        result['activity'] = compact_activity(activity, target.resolve())
        return result

    def _get_json(self, url: str, params: dict) -> dict:
        response = requests.get(url, params=params, timeout=(5, 12),
                                headers={'User-Agent': 'Mozilla/5.0'})
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError('Market source returned a non-object payload')
        return payload

    def _cutoff(self, as_of: str) -> tuple[datetime, datetime]:
        now = self._now()
        parsed = datetime.fromisoformat(as_of)
        if len(as_of) == 10:
            parsed = datetime.combine(parsed.date(), time.max, CHINA)
            if parsed.date() == now.date():
                parsed = now
        elif parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=CHINA)
        parsed = parsed.astimezone(CHINA)
        if parsed > now:
            raise ValueError('future as_of is not available from a live source')
        if parsed.year not in self.calendar.get_available_years():
            raise ValueError(f'Trading calendar unavailable for {parsed.year}')
        cutoff = datetime.combine(parsed.date(), time.min)
        if parsed.time() < time(15, 10):
            cutoff -= timedelta(days=1)
        while not self.calendar.is_trading_day(cutoff):
            cutoff -= timedelta(days=1)
        return cutoff, parsed

    def _bars(self, symbol: str, payload: dict, cutoff: datetime) -> SymbolBarsView:
        if payload.get('code') != 0:
            raise ValueError(f'{symbol}: daily source error')
        code, market = symbol.split('.')
        rows = payload.get('data', {}).get(market.lower() + code, {}).get('qfqday')
        if not rows:
            raise ValueError(f'{symbol}: empty/missing qfq daily bars')
        parsed = []
        for row in rows:
            if not isinstance(row, list) or len(row) < 6:
                raise ValueError(f'{symbol}: malformed daily bar')
            day = datetime.strptime(str(row[0]), '%Y-%m-%d')
            if day > cutoff:
                continue
            values = [float(v) for v in row[1:6]]
            opening, close, high, low, volume = values
            if (not all(math.isfinite(v) for v in values)
                    or min(opening, close, high, low) <= 0 or volume < 0
                    or low > min(opening, close) or high < max(opening, close)
                    or low > high):
                raise ValueError(f'{symbol}: invalid OHLCV on {row[0]}')
            parsed.append((row[0], opening, high, low, close, volume * 100))
        if len(parsed) < 60:
            raise ValueError(f'{symbol}: only {len(parsed)} complete daily bars; require 60')
        dates = [r[0] for r in parsed]
        if dates != sorted(set(dates)):
            raise ValueError(f'{symbol}: duplicate or unordered daily dates')
        if dates[-1] != cutoff.date().isoformat():
            raise ValueError(f'{symbol}: stale data, last_bar_date={dates[-1]}, expected={cutoff.date()}')
        rows = parsed[-60:]
        return SymbolBarsView(symbol=symbol, dates=tuple(r[0] for r in rows),
                              open=tuple(r[1] for r in rows), high=tuple(r[2] for r in rows),
                              low=tuple(r[3] for r in rows), close=tuple(r[4] for r in rows),
                              volume=tuple(r[5] for r in rows))

    def _company(self, symbol: str, as_of: datetime, raw: dict, missing: list[str]) -> dict:
        # The quote API provides current profile fields, not point-in-time history.
        if as_of.date() != self._now().date():
            missing.append('historical_company_profile_unavailable')
            return {}
        code, market = symbol.split('.')
        try:
            payload = self._get_json(COMPANY_URL, {
                'secid': f'{1 if market == "SH" else 0}.{code}',
                'fields': 'f57,f58,f127,f189'})
            raw['company'] = payload
            data = payload.get('data')
            if not data or str(data.get('f57')) != code:
                raise ValueError('company code mismatch or empty profile')
            return {'name': data.get('f58'), 'industry': data.get('f127'),
                    'listing_date': data.get('f189'), 'source': 'eastmoney_company_profile',
                    'source_url': COMPANY_URL, 'observed_at': self._now().isoformat(),
                    'point_in_time': False}
        except (requests.RequestException, ValueError, TypeError, KeyError, RuntimeError) as exc:
            missing.append(f'company_profile_unavailable:{type(exc).__name__}')
            return {}

    def _events(self, symbol: str, as_of: datetime, raw: dict, missing: list[str]) -> list[dict]:
        try:
            payload = self._get_json(EVENT_URL, {'sr': '-1', 'page_size': '30',
                'page_index': '1', 'ann_type': 'A', 'client_source': 'web',
                'stock_list': symbol.split('.')[0]})
            raw['announcements'] = payload
            rows = payload.get('data', {}).get('list')
            if not isinstance(rows, list):
                raise ValueError('missing announcement list')
            result = []
            for row in rows:
                stamp = str(row.get('notice_date') or '')
                if not stamp:
                    continue
                published = datetime.fromisoformat(stamp).replace(tzinfo=CHINA)
                # A date without a verified publication time is usable only next day.
                if len(stamp) == 10 or published.time() == time.min:
                    published = datetime.combine(published.date(), time.max, CHINA)
                if published > as_of:
                    continue
                article = str(row.get('art_code') or '')
                result.append({'symbol': symbol, 'title': str(row.get('title') or ''),
                    'published_at': published.isoformat(), 'as_of':published.date().isoformat(),
                    'available_at':published.isoformat(), 'category':'announcement', 'source': 'eastmoney_announcements',
                    'url': f'https://data.eastmoney.com/notices/detail/{symbol[:6]}/{article}.html',
                    'evidence_scope': 'announcement_title_only'})
            if not result:
                missing.append('no_verified_announcements_before_cutoff')
            return result
        except (requests.RequestException, ValueError, TypeError, KeyError, RuntimeError, AttributeError) as exc:
            missing.append(f'announcements_unavailable:{type(exc).__name__}')
            return []

    def collect(self, symbols: Sequence[str], as_of: str) -> tuple[TrackingSnapshotView, dict]:
        cutoff, as_of_time = self._cutoff(as_of)
        normalized = list(dict.fromkeys(_symbol(s) for s in symbols))
        if not normalized:
            raise ValueError('No research symbols requested')
        try:
            return self._collect_at_cutoff(normalized, as_of, cutoff, as_of_time)
        except _DailyPublicationPending as exc:
            # Match the market collector's pre-17:00 publication window. Restart
            # the whole pool so earlier stocks cannot retain a different anchor.
            print(f'当日日线尚未发布，统一使用 {exc.previous_session.date()} 的真实完整日线', flush=True)
            return self._collect_at_cutoff(normalized, as_of, exc.previous_session, as_of_time,
                                           publication_note='current_daily_not_yet_published')

    def _pending_daily_cutoff(self, symbol, payload, cutoff, as_of_time):
        if (cutoff.date() != self._now().date() or cutoff.date() != as_of_time.date()
                or as_of_time.time() >= time(17)):
            return None
        code, market = symbol.split('.')
        rows = payload.get('data', {}).get(market.lower()+code, {}).get('qfqday') or []
        if not rows or any(not isinstance(row, list) or not row for row in rows):
            return None
        previous = cutoff - timedelta(days=1)
        while not self.calendar.is_trading_day(previous):
            previous -= timedelta(days=1)
        if max(str(row[0]) for row in rows) != previous.date().isoformat():
            return None
        # Missing/corrupt history never qualifies as publication delay.
        self._bars(symbol, payload, previous)
        return previous

    def _collect_at_cutoff(self, normalized, as_of, cutoff, as_of_time, *, publication_note=''):
        bars, metadata, raw, events, missing_all = {}, {}, {}, [], []
        for symbol in normalized:
            code, market = symbol.split('.')
            params = {'param': f'{market.lower()}{code},day,,{cutoff.date()},160,qfq'}
            raw[symbol] = {}
            source, source_url = 'tushare_daily_adj_factor', 'https://api.tushare.pro'
            fallback_reasons = []
            try:
                if self.tushare is None:
                    raise RuntimeError('supplementary_source_selected')
                payload = self.tushare.bars(symbol, cutoff, raw[symbol])
                pending = self._pending_daily_cutoff(symbol, payload, cutoff, as_of_time)
                if pending is not None:
                    raise _DailyPublicationPending(pending)
                bars[symbol] = self._bars(symbol, payload, cutoff)
            except _DailyPublicationPending:
                raise
            except (requests.RequestException, ValueError, RuntimeError) as exc:
                fallback_reasons.append(f'tushare_bars_unavailable:{type(exc).__name__}')
                payload = self._get_json(BAR_URL, params)
                raw[symbol]['tencent_daily'] = payload
                bars[symbol] = self._bars(symbol, payload, cutoff)
                source, source_url = 'tencent_daily_qfq', BAR_URL
            missing = ['tick_data_unavailable', 'verified_fund_flow_unavailable',
                       'financial_statements_unavailable', 'independent_news_unavailable',
                       'announcement_full_text_unavailable', 'industry_benchmark_unavailable']
            company = {}
            if self.tushare is not None and as_of_time.date() == self._now().date():
                try:
                    company = self.tushare.company(symbol, as_of_time, cutoff, raw[symbol], missing)
                except (requests.RequestException, ValueError, RuntimeError) as exc:
                    fallback_reasons.append(f'tushare_company_unavailable:{type(exc).__name__}')
            if not company:
                company = self._company(symbol, as_of_time, raw[symbol], missing)
            if company.get('fina_indicator'):
                missing.remove('financial_statements_unavailable')
                missing.append('full_financial_statements_unavailable_indicators_only')
            print(f'行情 {symbol}: {source}, {bars[symbol].dates[-1]}', flush=True)
            symbol_events = self._events(symbol, as_of_time, raw[symbol], missing)
            events.extend(symbol_events)
            metadata[symbol] = {'name': company.get('name') or symbol,
                'source': source, 'source_url': source_url, 'primary_source': self.primary,
                'fallback_reasons': fallback_reasons,
                'publication_note': publication_note,
                'last_bar_date': bars[symbol].dates[-1], 'adjustment': 'qfq',
                'adjustment_note': 'Vendor forward-adjusted series at retrieval time; not archived point-in-time factors',
                'volume_unit': 'shares', 'company': company, 'events': symbol_events,
                'missing_information': missing}
            missing_all.extend(f'{symbol}:{item}' for item in missing)
        digest_payload = {'as_of': as_of, 'bars': {s: asdict(b) for s, b in bars.items()},
                          'events': events, 'metadata':metadata}
        digest = hashlib.sha256(json.dumps(digest_payload, sort_keys=True,
                                          ensure_ascii=False).encode()).hexdigest()[:24]
        snapshot = TrackingSnapshotView(snapshot_id=f'live-{digest}', as_of=as_of,
            bars=bars, events=tuple(events), missing_information=tuple(missing_all),
            data_identity='real', has_tick_data=False,
            market={'last_closed_session': cutoff.date().isoformat(),
                    'publication_note': publication_note,
                    'status':'missing', 'primary_source':self.primary, 'fetched_at': self._now().isoformat()})
        self.output_dir.mkdir(parents=True, exist_ok=True)
        for filename, value in [('snapshot.json', asdict(snapshot)),
                                ('metadata.json', metadata), ('raw_market_responses.json', raw)]:
            (self.output_dir / filename).write_text(json.dumps(value, ensure_ascii=False,
                                                  indent=2, allow_nan=False), encoding='utf-8')
        return snapshot, metadata
