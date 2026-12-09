"""Network-boundary fixtures exercise real collection/validation, never live fallback."""
from copy import deepcopy
from datetime import datetime, timedelta
import importlib.util
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

SH = ZoneInfo('Asia/Shanghai')
NOW = datetime(2026, 11, 18, 18, 0, tzinfo=SH)


def provider_class():
    assert importlib.util.find_spec('src.research.market_news'), 'MarketNewsProvider must be implemented'
    from src.research.market_news import MarketNewsProvider
    return MarketNewsProvider


class Client:
    def __init__(self, empty=None, quote_date='20261118'):
        self.empty = empty
        self.quote_date = quote_date
        self.calls = []

    def query(self, api, params, fields):
        self.calls.append((api, params))
        if api == self.empty:
            return []
        if api == 'trade_cal':
            return [{'cal_date': f'202611{day}', 'is_open': 1} for day in (16, 17, 18)]
        if api == 'stock_basic':
            return [{'ts_code': code, 'name': name, 'industry': '银行', 'list_date': '20000101', 'market': '主板'}
                    for code, name in [('000001.SZ', '平安银行'), ('600000.SH', '浦发银行')]]
        if api == 'index_daily':
            return [{'ts_code': params['ts_code'], 'trade_date': self.quote_date, 'close': 4000.0,
                     'pct_chg': 1.2, 'vol': 100, 'amount': 5000}]
        if api == 'daily':
            return [{'ts_code': code, 'trade_date': self.quote_date, 'close': 12.0, 'pct_chg': pct,
                     'vol': 20, 'amount': 240} for code, pct in [('000001.SZ', 1), ('600000.SH', -1)]]
        raise AssertionError(api)


class Response:
    def __init__(self, payload):
        self.payload = payload
    def raise_for_status(self):
        pass
    def json(self):
        return deepcopy(self.payload)


def test_safe_tushare_error_code_is_visible_but_arbitrary_error_body_is_not(tmp_path):
    class Unavailable:
        def __init__(self, message):self.message=message
        def query(self, *args):raise RuntimeError(self.message)
    for message, expected in [('Tushare trade_cal unavailable code=50101','code=50101'),
                               ('upstream echoes private-token-value','(RuntimeError)')]:
        with pytest.raises(RuntimeError) as error:
            provider_class()(tmp_path, client=Unavailable(message), clock=lambda:NOW).collect(NOW)
        assert expected in str(error.value)
        assert 'private-token-value' not in str(error.value)
    assert 'private-token-value' not in ''.join(p.read_text() for p in tmp_path.rglob('*.json'))


def test_http_failure_details_reach_market_report_without_response_body(tmp_path):
    from unittest.mock import patch
    import requests
    from src.research.tushare_data import TushareResearchClient
    response = requests.Response()
    response.status_code = 502
    error = requests.HTTPError('private-token-value', response=response)
    with patch('src.research.tushare_data.requests.post', side_effect=error), \
            patch('src.research.tushare_data.time.sleep'):
        with pytest.raises(RuntimeError, match='HTTP 502.*attempts=3'):
            provider_class()(tmp_path, client=TushareResearchClient(token='private-token-value'),
                             clock=lambda: NOW).collect(NOW)
    saved = list(tmp_path.rglob('sources.json'))
    assert saved
    records = json.loads(saved[0].read_text())
    assert records[0]['http_status'] == 502
    assert records[0]['attempts'] == 3
    assert 'private-token-value' not in saved[0].read_text()


def news_payload(stamp=NOW - timedelta(minutes=10)):
    return {'data': {'roll_data': [{'id': 123, 'title': '行业政策发布', 'content': '部门发布行业政策详情',
                                   'ctime': int(stamp.timestamp())}]}}


def make_provider(tmp_path, *, client=None, payload=None, clock=lambda: NOW):
    data = news_payload() if payload is None else payload
    def get(url, **kwargs):
        assert kwargs['timeout'] == (5, 15)
        if 'cls.cn' in url:
            return Response(data)
        raise ConnectionError('supplement unavailable')
    return provider_class()(tmp_path, client=client or Client(), http_get=get, clock=clock)


def test_collect_real_market_news_snapshot_and_raw_provenance(tmp_path):
    snapshot = make_provider(tmp_path).collect(NOW)
    assert snapshot['data_identity'] == 'real'
    assert snapshot['market']['trade_date'] == '2026-11-18'
    assert snapshot['market']['breadth']['total'] == 2
    assert snapshot['market']['breadth']['advancing'] == 1
    assert snapshot['market']['breadth']['declining'] == 1
    assert snapshot['universe'][0]['daily_quote']['close'] == 12
    assert snapshot['news'][0]['published_at'] == (NOW - timedelta(minutes=10)).isoformat()
    assert snapshot['news'][0]['url'] == 'https://www.cls.cn/detail/123'
    assert snapshot['news'][0]['id'] in snapshot['evidence_ids']
    assert snapshot['sources']
    for source in snapshot['sources']:
        assert source['fetched_at'] == NOW.isoformat()
        if source['status'] == 'ok':
            assert Path(source['raw_path']).is_file()
    assert any(s['status'] == 'unavailable' for s in snapshot['sources'])
    persisted = tmp_path / 'market_news' / snapshot['snapshot_id'] / 'snapshot.json'
    assert json.loads(persisted.read_text()) == snapshot


@pytest.mark.parametrize('api', ['trade_cal', 'stock_basic', 'index_daily', 'daily'])
def test_missing_mandatory_market_category_fails_without_snapshot(tmp_path, api):
    with pytest.raises(ValueError, match='missing|empty|calendar'):
        make_provider(tmp_path, client=Client(empty=api)).collect(NOW)
    assert not list(tmp_path.rglob('snapshot.json'))


@pytest.mark.parametrize('kind', ['empty', 'stale', 'future', 'mock'])
def test_invalid_news_cannot_become_real_evidence(tmp_path, kind):
    payload = news_payload()
    if kind == 'empty':
        payload['data']['roll_data'] = []
    elif kind == 'stale':
        payload = news_payload(NOW - timedelta(days=4))
    elif kind == 'future':
        payload = news_payload(NOW + timedelta(minutes=1))
    else:
        payload['data_identity'] = 'mock'
    with pytest.raises(ValueError, match='news'):
        make_provider(tmp_path, payload=payload).collect(NOW)
    assert not list(tmp_path.rglob('snapshot.json'))


@pytest.mark.parametrize('date', ['20261117', '20261119'])
def test_stale_or_future_market_quotes_rejected(tmp_path, date):
    with pytest.raises(ValueError, match='date'):
        make_provider(tmp_path, client=Client(quote_date=date)).collect(NOW)


def test_intraday_uses_previous_completed_published_session(tmp_path):
    morning = NOW.replace(hour=10)
    provider = make_provider(tmp_path, client=Client(quote_date='20261117'),
                             payload=news_payload(morning - timedelta(minutes=10)), clock=lambda: morning)
    snapshot = provider.collect(morning)
    assert snapshot['market']['trade_date'] == '2026-11-17'


def test_news_fetch_happening_after_cutoff_does_not_add_future_articles(tmp_path):
    payload = news_payload()
    payload['data']['roll_data'].append({'id': 124, 'title': '刚发布', 'content': '晚于决策时间',
                                         'ctime': int((NOW + timedelta(seconds=1)).timestamp())})
    snapshot = make_provider(tmp_path, payload=payload).collect(NOW)
    assert len(snapshot['news']) == 1
    cls = next(s for s in snapshot['sources'] if s['source'] == 'cls_telegraph')
    assert cls['rejected_future'] == 1


@pytest.mark.parametrize('feed', ['sina', 'ths'])
def test_live_news_adapters_preserve_published_timestamp_and_url(tmp_path, feed):
    stamp = NOW - timedelta(minutes=3)
    def get(url, **kwargs):
        if feed == 'sina' and 'sina.com.cn' in url:
            return Response({'result': {'data': {'feed': {'list': [
                {'id': 5222410, 'create_time': stamp.strftime('%Y-%m-%d %H:%M:%S'),
                 'rich_text': '【银行业消息】监管部门发布政策。'}]}}}})
        if feed == 'ths' and '10jqka.com.cn' in url:
            return Response({'data': {'list': [
                {'id': '5698535', 'title': '行业消息', 'digest': '上市公司发布公告',
                 'rtime': str(int(stamp.timestamp())), 'url': 'https://news.10jqka.com.cn/20261118/c681954050.shtml'}]}})
        raise ConnectionError('unavailable')
    result = provider_class()(tmp_path, client=Client(), http_get=get, clock=lambda: NOW).collect(NOW)
    assert result['news'][0]['published_at'] == stamp.isoformat()
    assert result['news'][0]['url'] == ('https://wap.cj.sina.cn/pc/7x24/5222410' if feed == 'sina'
                                      else 'https://news.10jqka.com.cn/20261118/c681954050.shtml')
    assert result['news'][0]['content']


def test_incomplete_market_coverage_fails(tmp_path):
    class PartialClient(Client):
        def query(self, api, params, fields):
            rows = super().query(api, params, fields)
            return rows[:1] if api == 'daily' else rows
    with pytest.raises(ValueError, match='coverage'):
        make_provider(tmp_path, client=PartialClient()).collect(NOW)


def test_synthetic_market_data_rejected(tmp_path):
    class SyntheticClient(Client):
        def query(self, api, params, fields):
            rows = super().query(api, params, fields)
            if api == 'index_daily':
                rows[0]['data_identity'] = 'mock'
            return rows
    with pytest.raises(ValueError, match='non-real'):
        make_provider(tmp_path, client=SyntheticClient()).collect(NOW)


def test_after_close_prefers_current_completed_session_if_available(tmp_path):
    after_close = NOW.replace(hour=16)
    snapshot = make_provider(tmp_path, clock=lambda: after_close,
                             payload=news_payload(after_close-timedelta(minutes=1))).collect(after_close)
    assert snapshot['market']['trade_date'] == '2026-11-18'


def test_publication_window_uses_previous_session_only_when_today_empty(tmp_path):
    class PublishingClient(Client):
        def query(self, api, params, fields):
            if api == 'index_daily' and params['trade_date'] == '20261118':
                return []
            return super().query(api, params, fields)
    after_close = NOW.replace(hour=16)
    snapshot = make_provider(tmp_path, client=PublishingClient(quote_date='20261117'),
                             clock=lambda: after_close,
                             payload=news_payload(after_close-timedelta(minutes=1))).collect(after_close)
    assert snapshot['market']['trade_date'] == '2026-11-17'
    assert any(s.get('error_type') == 'DailyNotPublished' for s in snapshot['sources'])


def test_date_only_today_uses_collection_time_for_latest_news_and_session(tmp_path):
    after_close = NOW.replace(hour=16)
    provider = make_provider(tmp_path, clock=lambda: after_close,
                             payload=news_payload(after_close - timedelta(minutes=1)))
    snapshot = provider.collect('2026-11-18')
    assert snapshot['as_of'] == after_close.isoformat()
    assert snapshot['market']['trade_date'] == '2026-11-18'
    assert snapshot['news'][0]['published_at'] == (after_close - timedelta(minutes=1)).isoformat()


def test_explicit_timestamp_remains_strict_cutoff(tmp_path):
    cutoff = NOW.replace(hour=16)
    payload = news_payload(cutoff - timedelta(minutes=1))
    payload['data']['roll_data'].append({'id': 125, 'title': '较晚新闻', 'content': '采集之前截止之后',
                                         'ctime': int((cutoff + timedelta(minutes=1)).timestamp())})
    snapshot = make_provider(tmp_path, payload=payload).collect(cutoff.isoformat())
    assert snapshot['as_of'] == cutoff.isoformat()
    assert len(snapshot['news']) == 1


@pytest.mark.parametrize('api,field', [('daily', 'vol'), ('daily', 'amount'),
                                      ('index_daily', 'vol'), ('index_daily', 'amount')])
def test_negative_trading_volume_or_amount_rejected(tmp_path, api, field):
    class InvalidClient(Client):
        def query(self, requested, params, fields):
            rows = super().query(requested, params, fields)
            if requested == api:
                rows[0][field] = -1
            return rows
    with pytest.raises(ValueError, match='volume|amount'):
        make_provider(tmp_path, client=InvalidClient()).collect(NOW)


def test_invalid_provided_ohlc_rejected(tmp_path):
    class InvalidClient(Client):
        def query(self, api, params, fields):
            rows = super().query(api, params, fields)
            if api == 'daily':
                rows[0].update(open=12, high=11, low=10)
            return rows
    with pytest.raises(ValueError, match='OHLC'):
        make_provider(tmp_path, client=InvalidClient()).collect(NOW)


def test_live_date_freezes_cutoff_after_social_observations_and_keeps_raw_reference(tmp_path):
    current = [NOW]
    def get(url, **kwargs):
        current[0] += timedelta(seconds=1)
        if 'cls.cn' in url:
            return Response(news_payload(current[0]))
        if 'bilibili.com' in url:
            return Response({'code': 0, 'data': {'trending': {'list': [
                {'keyword': '产业讨论', 'heat_score': 1200}]}}})
        raise ConnectionError('unavailable')
    snapshot = provider_class()(tmp_path, client=Client(), http_get=get,
                                clock=lambda: current[0]).collect('2026-11-18')
    assert snapshot['as_of'] == snapshot['collected_at'] == current[0].isoformat()
    assert snapshot['as_of'] > NOW.isoformat()
    assert snapshot['news'][0]['published_at'] > NOW.isoformat()
    social = snapshot['social_attention'][0]
    assert social['observed_at'] <= snapshot['as_of']
    assert social['available_at'] <= snapshot['as_of']
    assert social['id'] in snapshot['evidence_ids']
    assert Path(social['raw_path']).is_file()
    assert any(s['source'] == social['source'] for s in snapshot['sources'])
    persisted = tmp_path / 'market_news' / snapshot['snapshot_id'] / 'snapshot.json'
    assert json.loads(persisted.read_text()) == snapshot


def test_explicit_cutoff_excludes_later_social_list_but_preserves_news(tmp_path):
    def get(url, **kwargs):
        if 'cls.cn' in url: return Response(news_payload())
        if 'bilibili.com' in url:
            return Response({'code': 0, 'data': {'trending': {'list': [{'keyword': '今日讨论'}]}}})
        raise ConnectionError('unavailable')
    snapshot = provider_class()(tmp_path, client=Client(), http_get=get,
                                clock=lambda: NOW).collect(NOW - timedelta(seconds=1))
    assert snapshot['social_attention'] == []
    assert snapshot['news']
    assert snapshot['as_of'] == (NOW - timedelta(seconds=1)).isoformat()
    assert any(s.get('error_type') == 'ObservedAfterCutoff' for s in snapshot['attention_sources'])


def test_missing_social_remains_optional_and_explicit(tmp_path):
    snapshot = make_provider(tmp_path).collect(NOW)
    assert snapshot['social_attention'] == []
    assert len(snapshot['attention_sources']) == 2
    assert all(s['status'] == 'unavailable' for s in snapshot['attention_sources'])


def test_public_evidence_keeps_native_transport_for_shenzhen_tls_fallback(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from urllib.parse import urlsplit

    import requests
    from curl_cffi import requests as curl_requests
    from src.research import market_news

    def native_get(url, **options):
        if urlsplit(url).hostname == 'search.gd.gov.cn':
            raise requests.exceptions.ProxyError('OpenSSL proxy TLS error')
        return SimpleNamespace(url=url, content=b'', status_code=403)

    fallback_calls = []

    def fallback_get(url, **options):
        fallback_calls.append(url)
        return SimpleNamespace(url=url, content=b'attentionCallback({"results":[]})', status_code=200)

    real_collect = market_news.collect_public_context
    collector_options = {}

    def capture_collect(*args, **kwargs):
        collector_options.update(kwargs)
        return real_collect(*args, **kwargs)

    monkeypatch.setattr(requests, 'get', native_get)
    monkeypatch.setattr(curl_requests, 'get', fallback_get)
    monkeypatch.setattr(market_news, 'collect_public_context', capture_collect)
    provider = market_news.MarketNewsProvider(tmp_path, client=Client(), clock=lambda: NOW)
    monkeypatch.setattr(provider, '_news', lambda *args, **kwargs: [])
    monkeypatch.setattr(market_news.SocialAttentionProvider, 'collect',
                        lambda *args, **kwargs: {'attention_sources': []})

    _, _, public = provider._public_evidence(tmp_path, [], None)

    assert collector_options['http_get'] is native_get
    assert collector_options['max_workers'] == 2
    assert len(fallback_calls) == 3
    shenzhen = next(item for item in public['context_sources'] if item['source'] == 'policy_shenzhen')
    assert shenzhen['pages'] == 3
    assert 'transport_ProxyError' not in shenzhen['gaps']
