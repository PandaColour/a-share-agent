"""Collect completed US regular-session prices with point-in-time evidence."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from hashlib import sha256
import json
import math
from pathlib import Path
import re
from zoneinfo import ZoneInfo

from src.research.tushare_data import API_URL, TushareResearchClient


NEW_YORK = ZoneInfo('America/New_York')
SHANGHAI = ZoneInfo('Asia/Shanghai')
METHOD = 'us_regular_session_v1'
NASDAQ = 'https://api.nasdaq.com/api/quote'
NASDAQ_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36',
    'Accept': 'application/json',
    'Referer': 'https://www.nasdaq.com/',
}
INDICES = {
    'SPX': ('标普500指数', None),
    'IXIC': ('纳斯达克综合指数', 'COMP'),
    'DJI': ('道琼斯工业平均指数', None),
}
SECTORS = {
    'XLB': '材料', 'XLC': '通信服务', 'XLE': '能源', 'XLF': '金融', 'XLI': '工业',
    'XLK': '信息技术', 'XLP': '必需消费', 'XLRE': '房地产', 'XLU': '公用事业',
    'XLV': '医疗保健', 'XLY': '可选消费', 'SOXX': '半导体', 'IGV': '软件',
}
COMPANY_ALIASES = {
    'AAPL': ('苹果', '苹果公司', 'Apple Inc'),
    'MSFT': ('微软', 'Microsoft'),
    'NVDA': ('英伟达', 'NVIDIA'),
    'AMD': ('超威半导体', 'Advanced Micro Devices'),
    'AVGO': ('博通', 'Broadcom'),
    'AMZN': ('亚马逊', 'Amazon'),
    'GOOGL': ('谷歌', 'Google', 'Alphabet Inc'),
    'TSLA': ('特斯拉', 'Tesla'),
    'MU': ('美光科技', 'Micron Technology'),
    'CAT': ('卡特彼勒', 'Caterpillar'),
    'GE': ('通用电气航空', 'GE Aerospace'),
    'BA': ('波音', 'Boeing'),
    'JPM': ('摩根大通', 'JPMorgan Chase'),
    'GS': ('高盛', 'Goldman Sachs'),
    'XOM': ('埃克森美孚', 'Exxon Mobil', 'ExxonMobil'),
    'CVX': ('雪佛龙', 'Chevron'),
    'LLY': ('礼来', 'Eli Lilly'),
    'PFE': ('辉瑞', 'Pfizer'),
    'WMT': ('沃尔玛', 'Walmart'),
    'COST': ('开市客', 'Costco'),
    'NEM': ('纽蒙特', 'Newmont'),
    'NEE': ('新纪元能源', 'NextEra Energy'),
}


def derive_company_symbols(records, *, previous_topics=()):
    """Pick at most eight companies explicitly named in evidence or tracked topics."""
    companies = {}
    for record in (*records, *previous_topics):
        if not isinstance(record, dict):
            continue
        content = ' '.join(str(record.get(field) or '')
                           for field in ('title', 'name', 'topic', 'topic_name', 'summary', 'content'))
        matches = []
        for symbol, names in COMPANY_ALIASES.items():
            aliases = [re.escape(name) if not name.isascii() else rf'\b{re.escape(name)}\b' for name in names[1:]]
            if symbol != 'AAPL':
                aliases.append(re.escape(names[0]))
            aliases.append(rf'(?:\$|(?:NASDAQ|NYSE):\s*){symbol}\b')
            match = re.search('|'.join(aliases), content, re.IGNORECASE)
            if match:
                matches.append((match.start(), symbol, names[0]))
        for _, symbol, name in sorted(matches):
            companies.setdefault(symbol, name)
            if len(companies) == 8:
                return companies
    return companies


def _timestamp(value):
    value = datetime.fromisoformat(value) if isinstance(value, str) else value
    return value if value.tzinfo is not None else value.replace(tzinfo=SHANGHAI)


def _session(cutoff):
    from exchange_calendars import get_calendar

    calendar = get_calendar('XNYS')
    local_day = cutoff.astimezone(NEW_YORK).date()
    session = calendar.date_to_session(local_day, direction='previous')
    close = calendar.session_close(session).to_pydatetime().astimezone(NEW_YORK)
    if close > cutoff:
        session = calendar.previous_session(session)
        close = calendar.session_close(session).to_pydatetime().astimezone(NEW_YORK)
    previous = calendar.previous_session(session).date()
    return session.date(), previous, close, not calendar.is_session(local_day)


def _bars_tushare(client, symbol, asset_type, start, end):
    api = 'index_global' if asset_type == 'index' else 'us_daily'
    params = {'ts_code': symbol, 'start_date': start.strftime('%Y%m%d'), 'end_date': end.strftime('%Y%m%d')}
    return client.query(api, params, 'ts_code,trade_date,close')


def _bars_nasdaq(http_get, url, asset_type, start, end):
    nasdaq_asset = {'index': 'index', 'sector_etf_proxy': 'etf', 'company': 'stocks'}[asset_type]
    params = {'assetclass': nasdaq_asset, 'fromdate': start.isoformat(), 'todate': end.isoformat()}
    response = http_get(url, params=params, headers=NASDAQ_HEADERS, timeout=(3, 6))
    response.raise_for_status()
    return response.json()


def _parse_bars(source, payload, symbol):
    if source == 'tushare':
        if any(row['ts_code'] != symbol for row in payload):
            raise ValueError('mismatched quote symbol')
        raw_rows = [(row['trade_date'], row.get('close')) for row in payload]
        date_format = '%Y%m%d'
    else:
        if payload['status']['rCode'] != 200:
            raise ValueError('provider quote error')
        data = payload['data'] or {}
        if data.get('symbol', symbol) != symbol:
            raise ValueError('mismatched quote symbol')
        table = data.get('tradesTable') or {}
        raw_rows = [(row['date'], row.get('close')) for row in table.get('rows') or []]
        date_format = '%m/%d/%Y'
    prices = {}
    for raw_day, raw_price in raw_rows:
        day = datetime.strptime(raw_day, date_format).date()
        try:
            price = float(str(raw_price).replace(',', '').replace('$', ''))
        except (TypeError, ValueError):
            continue
        if math.isfinite(price) and price > 0:
            if day in prices and prices[day] != price:
                raise ValueError('conflicting closes for one trading date')
            prices[day] = price
    return prices


def _attempt(source, symbol, vendor_symbol, url, fetch, run_dir, clock, cutoff, session):
    day, previous, close_at, _ = session
    record = {'source': source, 'kind': 'overseas_market', 'url': url, 'symbol': symbol,
              'expected_session_date': day.isoformat(), 'coverage_status': 'UNAVAILABLE',
              'status': 'unavailable', 'method_version': METHOD, 'count': 0, 'pages': 0}
    try:
        payload = fetch()
    except Exception as exc:
        record.update(reason='request_failed', error_type=type(exc).__name__,
                      fetched_at=_timestamp(clock()).isoformat())
        return record, None

    observed = _timestamp(clock())
    raw_path = run_dir / f'us_{source}_{symbol}.json'
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    raw_path.write_text(json.dumps({'source': source, 'url': url, 'symbol': vendor_symbol,
                                    'fetched_at': observed.isoformat(), 'payload': payload},
                                   ensure_ascii=False, indent=2), encoding='utf-8')
    record.update(raw_path=str(raw_path), fetched_at=observed.isoformat(), pages=1)
    try:
        prices = _parse_bars(source, payload, vendor_symbol)
    except (TypeError, ValueError, KeyError) as exc:
        record.update(reason='invalid_response', error_type=type(exc).__name__)
        return record, None

    dates = sorted(d for d in prices if d <= day)
    if dates:
        record.update(latest_observed_session_date=dates[-1].isoformat(),
                      coverage_start=dates[0].isoformat(), coverage_end=dates[-1].isoformat())
    if not dates:
        record['reason'] = 'empty_quotes'
    elif day not in prices:
        record.update(reason='session_data_delayed', coverage_status='PARTIAL', count=len(dates))
    elif previous not in prices:
        record.update(reason='missing_reference_close', coverage_status='PARTIAL', count=len(dates))
    elif cutoff is not None and observed > cutoff:
        record['reason'] = 'first_observed_after_cutoff'
    else:
        record.update(status='ok', coverage_status='COMPLETE', count=len(dates))
        return record, (prices[day], prices[previous], close_at, observed, sha256(raw.encode()).hexdigest())
    return record, None


def _evidence(symbol, name, asset_type, day, previous, quote, record):
    price, reference, close_at, observed, content_hash = quote
    change_pct = round((price / reference - 1) * 100, 6)
    record_id = f'overseas_market:{symbol}:{day.isoformat()}:regular'
    unit = 'index_points' if asset_type == 'index' else 'USD'
    title = f'{name}收盘' if asset_type != 'sector_etf_proxy' else f'{name} ETF代理收盘'
    return {
        'id': record_id, 'kind': 'overseas_market', 'source': record['source'],
        'source_item_id': f'{symbol}:{day.isoformat()}', 'url': record['url'], 'title': title,
        'content': f'{day.isoformat()} 美股常规时段收盘 {price:g}，较上一交易日 {change_pct:+.2f}%',
        'artifact_path': record['raw_path'], 'author': None, 'issuer': None,
        'published_at': None, 'time_precision': 'session', 'observed_at': observed.isoformat(),
        'fetched_at': observed.isoformat(), 'available_at': observed.isoformat(),
        'content_hash': content_hash, 'event_cluster_id': None, 'duplicate_of': None,
        'scope': 'us_regular_session', 'data_identity': 'real', 'session_type': 'regular',
        'symbol': symbol, 'name': name, 'asset_type': asset_type, 'currency': 'USD', 'price_unit': unit,
        'session_date': day.isoformat(), 'close_at': close_at.isoformat(),
        'reference_session_date': previous.isoformat(), 'close': price, 'price': price,
        'reference_close': reference, 'change_pct': change_pct, 'pct_change': change_pct,
        'price_basis': 'provider_daily_close_and_previous_regular_session_close',
    }


def collect_us_market(run_dir, *, http_get, clock, cutoff=None, company_symbols=None, tushare_client=None):
    """Collect index, ETF proxy and caller-selected equity quotes.

    Live collection freezes the target session at start. Explicit historical
    cutoffs require a quote observation by the cutoff.
    """
    started = _timestamp(clock())
    cutoff = _timestamp(cutoff) if cutoff is not None else None
    context = {'indices': [], 'sectors': [], 'companies': [], 'after_hours': [], 'evidence_ids': [],
               'coverage_status': 'UNAVAILABLE', 'timezone': NEW_YORK.key, 'status': 'unavailable',
               'company_scope': 'selected_symbols_from_context_mentions',
               'after_hours_status': 'UNAVAILABLE', 'company_events_status': 'UNAVAILABLE',
               'after_hours_reason': 'verified_extended_hours_source_unavailable'}
    result = {'overseas_market': [], 'us_market_context': context, 'context_sources': []}
    try:
        session = _session(min(started, cutoff) if cutoff is not None else started)
    except (ImportError, ValueError) as exc:
        context['reason'] = 'exchange_calendar_unavailable'
        result['context_sources'].append({'source': 'exchange_calendars', 'kind': 'overseas_market',
                                          'status': 'unavailable', 'coverage_status': 'UNAVAILABLE',
                                          'reason': context['reason'], 'error_type': type(exc).__name__,
                                          'method_version': METHOD, 'count': 0, 'pages': 0})
        return result

    day, previous, close_at, no_new_session = session
    context.update(session_date=day.isoformat(), close_at=close_at.isoformat(),
                   reference_session_date=previous.isoformat(), no_new_session=no_new_session)
    if cutoff is not None and started > cutoff:
        context['reason'] = 'no_quote_observation_by_cutoff'
        result['context_sources'].append({'source': 'us_market', 'kind': 'overseas_market',
                                          'status': 'unavailable', 'coverage_status': 'UNAVAILABLE',
                                          'expected_session_date': day.isoformat(), 'reason': context['reason'],
                                          'method_version': METHOD, 'count': 0, 'pages': 0})
        return result
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    client = tushare_client if tushare_client is not None else TushareResearchClient()
    companies = {symbol: name for symbol, name in (company_symbols or {}).items()
                 if re.fullmatch(r'[A-Z][A-Z0-9.\-]{0,11}', symbol) and symbol not in INDICES and symbol not in SECTORS}
    specs = [(symbol, name, vendor, 'index', 'indices') for symbol, (name, vendor) in INDICES.items()]
    specs.extend((symbol, name, symbol, 'sector_etf_proxy', 'sectors') for symbol, name in SECTORS.items())
    specs.extend((symbol, name, symbol, 'company', 'companies') for symbol, name in list(companies.items())[:8])
    start = previous - timedelta(days=7)

    def collect_quote(spec):
        symbol, name, vendor, asset_type, group = spec
        tushare = ('tushare', symbol, API_URL, lambda: _bars_tushare(client, symbol, asset_type, start, day))
        attempts = (tushare,)
        if vendor:
            url = f'{NASDAQ}/{vendor}/historical'
            nasdaq = ('nasdaq', vendor, url, lambda: _bars_nasdaq(http_get, url, asset_type, start, day))
            attempts = (tushare, nasdaq) if asset_type == 'index' else (nasdaq, tushare)
        records = []
        for source, vendor_symbol, url, fetch in attempts:
            record, quote = _attempt(source, symbol, vendor_symbol, url, fetch, run_dir, clock, cutoff, session)
            records.append(record)
            if quote:
                return group, records, _evidence(symbol, name, asset_type, day, previous, quote, record)
            if record['reason'] == 'first_observed_after_cutoff':
                break
        return group, records, None

    with ThreadPoolExecutor(max_workers=4) as pool:
        for group, records, evidence in pool.map(collect_quote, specs):
            result['context_sources'].extend(records)
            if evidence:
                context[group].append(evidence)
                context['evidence_ids'].append(evidence['id'])
                result['overseas_market'].append(evidence)
    count = len(result['overseas_market'])
    context.update(coverage_status='COMPLETE' if count == len(specs) else 'PARTIAL' if count else 'UNAVAILABLE',
                   status='ok' if count else 'unavailable', requested_count=len(specs), count=count)
    if count != len(specs):
        found = {row['symbol'] for row in result['overseas_market']}
        context['missing_symbols'] = [symbol for symbol, *_ in specs if symbol not in found]
    return result
