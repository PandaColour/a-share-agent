"""Shared host-side evidence scope, availability and business-type checks.

Relationship research may explicitly allow other companies. A company's own
business facts must pass the stricter default company scope.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta

from src.research.industrial_evidence import cutoff_datetime

BUSINESS_APIS = frozenset({'stock_company', 'fina_mainbz', 'fina_indicator', 'announcement_text', 'ths_operating'})
BUSINESS_KINDS = frozenset({'company', 'business', 'financial', 'filing', 'announcement'})
MARKET_APIS = frozenset({'index_daily', 'trade_cal'})
_TIME_KEYS = ('available_at', 'published_at', 'as_of', 'ann_date', 'trade_date')


def source_timestamp(value, key=None):
    if not isinstance(value, str):
        raise ValueError('evidence timestamp must be text')
    if len(value) == 8 and value.isdigit():
        value = datetime.strptime(value, '%Y%m%d').date().isoformat()
    stamp = cutoff_datetime(value)
    if len(value) == 10 and key == 'financial_trade_date':
        # Match the host holding collector: daily moneyflow/block-trade totals
        # have no reliable intraday publication stamp; admit from the next day.
        return datetime.combine(stamp.date() + timedelta(days=1), time.min, stamp.tzinfo)
    if len(value) == 10 and key == 'trade_date':
        return datetime.combine(stamp.date(), time(15), stamp.tzinfo)
    if len(value) == 10 and key == 'as_of':
        # Request/snapshot date is metadata, not a future end-of-day publication.
        return datetime.combine(stamp.date(), time.min, stamp.tzinfo)
    return stamp


def _policy_date_observed_by(record, cutoff):
    """A frozen policy page observed intraday need not wait for midnight.

    Keep the publisher's coarse date intact. Both host availability and actual
    observation must be precise and precede the cutoff; never backdate a page.
    """
    published = record.get('published_at')
    if (record.get('kind') != 'policy' or record.get('time_precision') != 'date'
            or not isinstance(published, str) or len(published) != 10):
        return False
    times = [record.get(key) for key in ('available_at', 'observed_at')]
    if any(not isinstance(value, str) or len(value) <= 10 for value in times):
        return False
    available, observed = map(source_timestamp, times)
    return source_timestamp(published).date() <= observed.date() and max(available, observed) <= cutoff


def evidence_available_at(record, as_of):
    """Require known availability and reject future metadata or future source rows.

    Explicit non-PIT/current profiles must also be collected and observed by the cutoff. A date-only
    cutoff means Shanghai end of day, consistent with the data host.
    """
    if (not isinstance(record, dict) or record.get('ok', True) is not True
            or record.get('data_identity') != 'real'):
        return False
    try:
        cutoff = cutoff_datetime(as_of)
        observed_policy_date = _policy_date_observed_by(record, cutoff)
        known = False
        has_source_date = False
        for item in [record, *record.get('rows', [])]:
            if not isinstance(item, dict):
                return False
            for key in _TIME_KEYS:
                value = item.get(key)
                if value is not None:
                    known = True
                    has_source_date = has_source_date or key != 'as_of'
                    if item is record and key == 'published_at' and observed_policy_date:
                        continue
                    if source_timestamp(value, key) > cutoff:
                        return False
        current_profile = record.get('api') in {'stock_company', 'fina_mainbz'} or record.get('kind') == 'company'
        check_collected = (record.get('kind') == 'policy' or record.get('point_in_time') is False
                           or (record.get('point_in_time') is not True and (current_profile or not has_source_date)))
        if check_collected:
            for item in [record, *record.get('rows', [])]:
                for key in ('collected_at', 'observed_at'):
                    value = item.get(key)
                    if value is not None:
                        known = True
                        if source_timestamp(value) > cutoff:
                            return False
        return known
    except (ValueError, TypeError, OverflowError):
        return False


def evidence_matches_symbol(record, symbol):
    """Require all declared company scope to match, including returned source rows."""
    scopes = []
    for item in [record, record.get('params', {}), *record.get('rows', [])]:
        if not isinstance(item, dict):
            return False
        scopes.extend(item[key] for key in ('ts_code', 'symbol') if item.get(key))
    return bool(scopes) and all(value == symbol for value in scopes)


def filter_evidence_records(records, symbol, as_of, *, allow_cross_company=False):
    """Return available same-company or global-context records, preserving sources."""
    result = []
    for record in records:
        if not evidence_available_at(record, as_of) or not isinstance(record.get('id'), str):
            continue
        scoped = evidence_matches_symbol(record, symbol)
        declares_company = any(item.get(key) for item in
            [record, record.get('params', {}), *record.get('rows', [])] if isinstance(item, dict)
            for key in ('ts_code', 'symbol'))
        global_context = (record.get('api') in MARKET_APIS or record.get('kind') == 'overseas_market'
                          or (not declares_company and record.get('kind') in
                              {'news', 'market', 'policy', 'commentary'}))
        if allow_cross_company or scoped or global_context:
            result.append(record)
    return result


def is_business_evidence(record, symbol):
    """Use an explicit data-type allowlist, never an opaque ID or ID prefix."""
    if not evidence_matches_symbol(record, symbol):
        return False
    api = record.get('api')
    return api in BUSINESS_APIS if api is not None else record.get('kind') in BUSINESS_KINDS


def tracking_context_records(stock, symbol, as_of):
    """Describe host company/events without replacing declared scope or timestamps."""
    records = []
    company = stock.get('company')
    if isinstance(company, dict) and company:
        record = dict(company, id=f'company:{symbol}')
        for key, value in {'symbol': symbol, 'kind': 'company', 'as_of': as_of,
                           'data_identity': 'real'}.items():
            record.setdefault(key, value)
        records.append(record)
    for index, event in enumerate(stock.get('events', [])):
        if not isinstance(event, dict):
            continue
        record = dict(event, id=event.get('evidence_id') or f'event:{symbol}:{index}')
        for key, value in {'symbol': symbol, 'kind': 'announcement', 'data_identity': 'real'}.items():
            record.setdefault(key, value)
        records.append(record)
    return filter_evidence_records(records, symbol, as_of)
