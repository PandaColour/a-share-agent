import importlib
from datetime import datetime, timedelta
from pathlib import Path

import pytest


def collect(*args, **kwargs):
    assert importlib.util.find_spec('src.research.attention_sources.us_market'), 'US market collector is missing'
    return importlib.import_module('src.research.attention_sources.us_market').collect_us_market(*args, **kwargs)


class QuoteResponse:
    def __init__(self, rows):
        self.rows = rows

    def raise_for_status(self):
        pass

    def json(self):
        return {'data': {'tradesTable': {'rows': self.rows}}, 'status': {'rCode': 200}}


class Quotes:
    def __init__(self, date, previous, *, missing=(), failed=(), empty=False):
        self.date, self.previous = date, previous
        self.missing, self.failed, self.empty = missing, failed, empty

    def __call__(self, url, **kwargs):
        symbol = url.split('/')[-2]
        if symbol in self.failed:
            raise TimeoutError('connection failed')
        if self.empty:
            return QuoteResponse([])
        rows = [{'date': self.previous, 'close': '100.00'}]
        if symbol not in self.missing:
            rows.append({'date': self.date, 'close': '105.00'})
        return QuoteResponse(rows)


class UnavailableTushare:
    def query(self, *args):
        raise RuntimeError('Tushare unavailable')


class IndexQuotes:
    def __init__(self, date, previous):
        self.date, self.previous = date, previous

    def query(self, api, params, fields):
        symbol = params['ts_code']
        if symbol not in {'SPX', 'DJI'}:
            raise RuntimeError('No Tushare quote')
        return [{'ts_code': symbol, 'trade_date': datetime.strptime(day, '%m/%d/%Y').strftime('%Y%m%d'), 'close': price}
                for day, price in ((self.date, 105), (self.previous, 100))]


@pytest.mark.parametrize(('now', 'day', 'previous', 'close_at'), [
    ('2026-11-26T23:00:00+00:00', '11/25/2026', '11/24/2026', '2026-11-25T16:00:00-05:00'),
    ('2026-11-27T17:59:00+00:00', '11/25/2026', '11/24/2026', '2026-11-25T16:00:00-05:00'),
    ('2026-11-27T18:01:00+00:00', '11/27/2026', '11/25/2026', '2026-11-27T13:00:00-05:00'),
    ('2026-03-09T20:01:00+00:00', '03/09/2026', '03/06/2026', '2026-03-09T16:00:00-04:00'),
])
def test_completed_session_calendar(tmp_path, now, day, previous, close_at):
    result = collect(tmp_path, http_get=Quotes(day, previous), clock=lambda: datetime.fromisoformat(now),
                     tushare_client=IndexQuotes(day, previous))
    context = result['us_market_context']
    assert context['close_at'] == close_at
    assert context['session_date'] == close_at[:10]
    assert context['coverage_status'] == 'COMPLETE'
    assert context['after_hours'] == []
    assert {row['symbol'] for row in context['indices']} == {'SPX', 'IXIC', 'DJI'}
    assert all(row['asset_type'] == 'sector_etf_proxy' for row in context['sectors'])
    for evidence in result['overseas_market']:
        assert evidence['kind'] == 'overseas_market'
        assert evidence['data_identity'] == 'real'
        assert evidence['change_pct'] == pytest.approx(5)
        assert evidence['available_at'] == evidence['observed_at']
        assert Path(evidence['artifact_path']).is_file()


def test_delayed_quote_preserves_expected_and_latest_observed_dates(tmp_path):
    now = datetime.fromisoformat('2026-12-02T02:00:00+00:00')
    result = collect(tmp_path, http_get=Quotes('12/01/2026', '11/30/2026', missing=('COMP',), failed=('XLB',)),
                     clock=lambda: now, tushare_client=UnavailableTushare())
    context = result['us_market_context']
    assert context['coverage_status'] == 'PARTIAL'
    assert context['session_date'] == '2026-12-01'
    assert 'IXIC' not in {row['symbol'] for row in result['overseas_market']}
    missing = next(row for row in result['context_sources'] if row['symbol'] == 'IXIC' and row['source'] == 'nasdaq')
    assert missing['latest_observed_session_date'] == '2026-11-30'
    assert missing['reason'] == 'session_data_delayed'
    assert any(row['status'] == 'unavailable' for row in result['context_sources'])


def test_empty_response_has_no_quote_evidence(tmp_path):
    result = collect(tmp_path, http_get=Quotes('', '', empty=True),
                     clock=lambda: datetime.fromisoformat('2026-12-02T02:00:00+00:00'),
                     tushare_client=UnavailableTushare())
    assert result['overseas_market'] == []
    assert result['us_market_context']['coverage_status'] == 'UNAVAILABLE'


def test_historical_cutoff_requires_point_in_time_observation(tmp_path):
    now = datetime.fromisoformat('2026-12-02T02:00:00+00:00')
    result = collect(tmp_path, http_get=Quotes('12/01/2026', '11/30/2026'), clock=lambda: now,
                     cutoff=now - timedelta(minutes=1), tushare_client=UnavailableTushare())
    assert result['overseas_market'] == []
    assert result['us_market_context']['coverage_status'] == 'UNAVAILABLE'


def test_company_symbols_require_company_mentions():
    collector = importlib.import_module('src.research.attention_sources.us_market')
    assert hasattr(collector, 'derive_company_symbols'), 'company mention selector is missing'
    symbols = collector.derive_company_symbols([
        {'title': '埃克森美孚、英伟达发布财报', 'content': 'CAT scan counts changed'},
        {'title': 'JPMorgan Chase and $CAT reported results'},
    ], previous_topics=[{'title': 'Walmart expands its supplier program'}])
    assert list(symbols) == ['XOM', 'NVDA', 'JPM', 'CAT', 'WMT']
    assert collector.derive_company_symbols([{'title': 'CAT scan and energy sector news'}]) == {}
