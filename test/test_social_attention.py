"""Network-boundary tests for public social lists; no production fallback data."""
from datetime import datetime, timedelta
import importlib.util
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

NOW = datetime(2026, 11, 18, 18, tzinfo=ZoneInfo('Asia/Shanghai'))


def provider(tmp_path, *, payload=None, clock=lambda: NOW):
    assert importlib.util.find_spec('src.research.social_attention'), 'social collector is missing'
    from src.research.social_attention import SocialAttentionProvider
    data = payload if payload is not None else {'code': 0, 'data': {'trending': {'list': [
        {'keyword': '工业机器人', 'show_name': '工业机器人产业讨论', 'heat_score': 1234},
        {'keyword': '国产游戏消费'}]}}}
    class Response:
        status_code = 200
        def raise_for_status(self): pass
        def json(self): return data
    def get(url, **kwargs):
        assert kwargs['timeout'] == (5, 15)
        if 'bilibili.com' in url: return Response()
        raise ConnectionError('private-body-must-not-appear')
    return SocialAttentionProvider(http_get=get, clock=clock)


def test_public_list_preserves_identity_raw_payload_and_actual_metrics(tmp_path):
    result = provider(tmp_path).collect(tmp_path)
    rows = result['social_attention']
    assert len(rows) == 2
    row = rows[0]
    assert row['data_identity'] == 'real'
    assert row['source'] == 'bilibili_hot_search'
    assert row['title'] == '工业机器人产业讨论'
    assert row['observed_at'] == row['available_at'] == NOW.isoformat()
    assert row['published_at'] is None
    assert row['rank'] is None
    assert row['heat'] == 1234 and row['heat_metric'] == 'heat_score'
    assert rows[1]['heat'] is None
    assert row['source_url'].startswith('https://api.bilibili.com/')
    assert row['url'].startswith('https://search.bilibili.com/all?keyword=')
    raw = json.loads(Path(row['raw_path']).read_text())
    assert raw['payload']['data']['trending']['list'][0]['heat_score'] == 1234
    assert any(s['status'] == 'unavailable' for s in result['attention_sources'])
    assert 'private-body-must-not-appear' not in json.dumps(result)


def test_dynamic_lists_after_explicit_cutoff_are_excluded_with_audit(tmp_path):
    result = provider(tmp_path).collect(tmp_path, as_of=NOW - timedelta(seconds=1))
    assert result['social_attention'] == []
    source = next(s for s in result['attention_sources'] if s['source'] == 'bilibili_hot_search')
    assert source['status'] == 'unavailable'
    assert source['error_type'] == 'ObservedAfterCutoff'
    assert source['rejected_future'] == 2
    assert Path(source['raw_path']).is_file()


@pytest.mark.parametrize('payload', [
    {'code': 0, 'mock': True, 'data': {'trending': {'list': [{'keyword': '虚假'}]}}},
    {'code': 0, 'data_identity': 'mock', 'data': {'trending': {'list': [{'keyword': '虚假'}]}}},
    {'code': 0, 'data': {'trending': {'list': []}}},
    {'code': -1, 'data': {'trending': {'list': [{'keyword': '不可接受'}]}}},
])
def test_unavailable_or_synthetic_source_never_claims_coverage(tmp_path, payload):
    result = provider(tmp_path, payload=payload).collect(tmp_path)
    assert result['social_attention'] == []
    assert all(s['status'] == 'unavailable' for s in result['attention_sources'])


def test_only_actual_weibo_platform_rank_is_preserved(tmp_path):
    assert importlib.util.find_spec('src.research.social_attention'), 'social collector is missing'
    from src.research.social_attention import SocialAttentionProvider
    class Response:
        status_code = 200
        def raise_for_status(self): pass
        def json(self): return {'ok': 1, 'data': {'realtime': [
            {'word': '产业话题', 'rank': 0, 'num': 1000}, {'word': '消费话题'}]}}
    def get(url, **kwargs):
        if 'weibo.com' in url: return Response()
        raise ConnectionError()
    result = SocialAttentionProvider(http_get=get, clock=lambda: NOW).collect(tmp_path)
    assert result['social_attention'][0]['rank'] == 0
    assert result['social_attention'][0]['heat_metric'] == 'num'
    assert result['social_attention'][1]['rank'] is None


def test_http_failure_preserves_public_raw_response_and_status_without_error_text(tmp_path):
    import requests
    from src.research.social_attention import SocialAttentionProvider
    class Response:
        status_code = 403
        def json(self): return {'error': 'Forbidden'}
        def raise_for_status(self): raise requests.HTTPError('private-error-detail')
    result = SocialAttentionProvider(http_get=lambda *a, **kw: Response(),
                                     clock=lambda: NOW).collect(tmp_path)
    assert result['social_attention'] == []
    for source in result['attention_sources']:
        assert source['http_status'] == 403
        assert source['error_type'] == 'HTTPError'
        assert json.loads(Path(source['raw_path']).read_text())['payload'] == {'error': 'Forbidden'}
    assert 'private-error-detail' not in json.dumps(result)


def test_invalid_rows_and_metrics_are_not_fabricated(tmp_path):
    payload = {'code': 0, 'data': {'trending': {'list': [
        {'keyword': '有效讨论', 'rank': -1, 'heat_score': 'unknown'},
        {'keyword': ''}, 'not-an-object']}}}
    result = provider(tmp_path, payload=payload).collect(tmp_path)
    assert len(result['social_attention']) == 1
    assert result['social_attention'][0]['rank'] is None
    assert result['social_attention'][0]['heat'] is None
    source = next(s for s in result['attention_sources'] if s['status'] == 'ok')
    assert source['rejected_invalid'] == 2


def test_successful_raw_audit_does_not_claim_the_source_was_unavailable(tmp_path):
    result = provider(tmp_path).collect(tmp_path)
    source = next(s for s in result['attention_sources'] if s['status'] == 'ok')
    raw = json.loads(Path(source['raw_path']).read_text())
    assert raw.get('status') != 'unavailable'
