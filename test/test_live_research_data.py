"""Offline boundary tests; all HTTP responses here are test fixtures."""
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from src.research.live_data import LiveSnapshotProvider, load_research_symbols


def test_symbol_union_and_explicit_override(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / 'config').mkdir()
    (tmp_path / 'config/dynamic_stock.json').write_text(json.dumps({'stocks': [
        {'symbol': '600396.SH'}, {'symbol': '000977.SZ'}]}))
    (tmp_path / 'config/hold_stock.json').write_text(json.dumps({'hold_stocks': [
        {'symbol': '600396.SH', 'buy_flag': 'sell'},
        {'symbol': '000938.SZ', 'buy_flag': 'buy'},
        {'symbol': '002396.SZ', 'buy_flag': False}]}))
    assert load_research_symbols() == ['600396.SH', '000977.SZ', '000938.SZ']
    assert load_research_symbols('002396.sz,002396.SZ') == ['002396.SZ']
    with pytest.raises(ValueError):
        load_research_symbols('bad-symbol')


def fixture_payload(last='2026-11-18'):
    end = datetime.fromisoformat(last)
    dates = [end - timedelta(days=i) for i in range(120)]
    rows = [[d.date().isoformat(), '10', '11', '12', '9', '100']
            for d in reversed(dates) if d.weekday() < 5]
    return {'code': 0, 'data': {'sz000977': {'qfqday': rows}}}


def provider(tmp_path, monkeypatch, payload):
    p = LiveSnapshotProvider(tmp_path, primary="tencent")
    monkeypatch.setattr(p, '_now', lambda: datetime(2026, 11, 18, 9, 30, tzinfo=ZoneInfo('Asia/Shanghai')))
    def get(url, params):
        if 'fqkline' in url:
            return payload
        raise RuntimeError('fixture supplementary source unavailable')
    monkeypatch.setattr(p, '_get_json', get)
    return p


def test_closed_bars_only_provenance_and_stable_digest(tmp_path, monkeypatch):
    p = provider(tmp_path, monkeypatch, fixture_payload())
    snap, metadata = p.collect(['000977.SZ'], '2026-11-18')
    assert snap.bars['000977.SZ'].dates[-1] == '2026-11-17'
    assert snap.bars['000977.SZ'].trading_days == 60
    assert snap.bars['000977.SZ'].volume[-1] == 10000
    assert metadata['000977.SZ']['adjustment'] == 'qfq'
    assert metadata['000977.SZ']['missing_information']
    assert snap.data_identity == 'real'
    assert p.collect(['000977.SZ'], '2026-11-18')[0].snapshot_id == snap.snapshot_id
    persisted = json.loads((tmp_path / 'snapshot.json').read_text())
    assert persisted['snapshot_id'] == snap.snapshot_id
    assert '2026-11-18' not in persisted['bars']['000977.SZ']['dates']


@pytest.mark.parametrize('hour,latest,invalid,success', [
    (15, '2026-11-18', False, True),
    (17, '2026-11-18', False, False),
    (15, '2026-11-17', False, False),
    (15, '2026-11-18', True, False),
])
def test_publication_window_uses_one_verified_previous_session_for_entire_pool(
        tmp_path, monkeypatch, hour, latest, invalid, success):
    from types import SimpleNamespace
    monkeypatch.setattr('src.research.tushare_data.TushareResearchClient', SimpleNamespace)
    p = LiveSnapshotProvider(tmp_path)
    monkeypatch.setattr(p, '_now', lambda: datetime(2026, 11, 19, hour, 20, tzinfo=ZoneInfo('Asia/Shanghai')))
    calls = []
    def bars(symbol, cutoff, raw):
        calls.append((symbol, cutoff.date().isoformat()))
        # The first stock has today's data; the second is still awaiting publication.
        last = min('2026-11-19' if symbol == '000977.SZ' else latest, cutoff.date().isoformat())
        payload = fixture_payload(last)
        rows = payload['data']['sz000977']['qfqday']
        if invalid and symbol != '000977.SZ':
            rows[-1][2] = '-1'
        return {'code':0, 'data':{'sz'+symbol[:6]:{'qfqday':rows}}}
    p.tushare = SimpleNamespace(bars=bars, company=lambda *args: {'name':'test company'})
    monkeypatch.setattr(p, '_events', lambda *args: [])
    def no_supplement(*args):
        raise ValueError('supplementary data unavailable')
    monkeypatch.setattr(p, '_get_json', no_supplement)
    if not success:
        with pytest.raises(ValueError):
            p.collect(['000977.SZ', '000001.SZ'], '2026-11-19')
        assert not (tmp_path/'snapshot.json').exists()
        return
    snapshot, metadata = p.collect(['000977.SZ', '000001.SZ'], '2026-11-19')
    assert {b.dates[-1] for b in snapshot.bars.values()} == {'2026-11-18'}
    assert snapshot.market['last_closed_session'] == '2026-11-18'
    assert snapshot.market['publication_note'] == 'current_daily_not_yet_published'
    assert ('000977.SZ', '2026-11-18') in calls
    for info in metadata.values():
        assert info['source'] == 'tushare_daily_adj_factor'
        assert info['publication_note'] == 'current_daily_not_yet_published'


@pytest.mark.parametrize('mutation', ['negative', 'nan', 'malformed', 'stale', 'empty'])
def test_invalid_market_data_fails_closed(tmp_path, monkeypatch, mutation):
    payload = fixture_payload('2026-11-16' if mutation == 'stale' else '2026-11-18')
    rows = payload['data']['sz000977']['qfqday']
    if mutation == 'negative':
        rows[-2][2] = '-1'
    elif mutation == 'nan':
        rows[-2][5] = 'nan'
    elif mutation == 'malformed':
        rows[-2] = ['2026-11-17', '10']
    elif mutation == 'empty':
        rows.clear()
    p = provider(tmp_path, monkeypatch, payload)
    with pytest.raises(ValueError):
        p.collect(['000977.SZ'], '2026-11-18')
    assert not (tmp_path / 'snapshot.json').exists()


def test_future_as_of_rejected_before_fetch(tmp_path, monkeypatch):
    p = provider(tmp_path, monkeypatch, fixture_payload())
    with pytest.raises(ValueError, match='future'):
        p.collect(['000977.SZ'], '2026-11-19')


def test_announcements_after_cutoff_are_excluded(tmp_path, monkeypatch):
    p = provider(tmp_path, monkeypatch, fixture_payload())
    def get(url, params):
        if 'fqkline' in url:
            return fixture_payload()
        if 'stock/get' in url:
            return {'data': {'f57': '000977', 'f58': '浪潮信息', 'f127': '计算机设备', 'f189': 20000608}}
        return {'data': {'list': [
            {'notice_date': '2026-11-18 10:00:00', 'title': 'future', 'art_code': 'A1'},
            {'notice_date': '2026-11-17 18:00:00', 'title': 'past', 'art_code': 'A2'}]}}
    monkeypatch.setattr(p, '_get_json', get)
    snapshot, metadata = p.collect(['000977.SZ'], '2026-11-18')
    assert [e['title'] for e in snapshot.events] == ['past']
    assert metadata['000977.SZ']['name'] == '浪潮信息'


def test_source_error_payload_is_not_accepted(tmp_path, monkeypatch):
    payload = fixture_payload()
    payload['code'] = 1
    with pytest.raises(ValueError, match='source error'):
        provider(tmp_path, monkeypatch, payload).collect(['000977.SZ'], '2026-11-18')


@pytest.mark.parametrize('kind', ['duplicate', 'short'])
def test_incomplete_or_duplicate_history_rejected(tmp_path, monkeypatch, kind):
    payload = fixture_payload()
    rows = payload['data']['sz000977']['qfqday']
    if kind == 'duplicate':
        rows.insert(-2, rows[-2])
    else:
        del rows[:-20]
    with pytest.raises(ValueError):
        provider(tmp_path, monkeypatch, payload).collect(['000977.SZ'], '2026-11-18')


def test_calendar_uses_closed_session_across_holiday(tmp_path, monkeypatch):
    p = provider(tmp_path, monkeypatch, fixture_payload())
    cutoff, _ = p._cutoff('2026-10-07')
    assert cutoff.date().isoformat() == '2026-09-30'


def test_network_failure_is_not_replaced_by_fabricated_bars(tmp_path, monkeypatch):
    import requests
    p = provider(tmp_path, monkeypatch, fixture_payload())
    def unavailable(*args, **kwargs):
        raise requests.Timeout('fixture timeout')
    monkeypatch.setattr(p, '_get_json', unavailable)
    with pytest.raises(requests.Timeout):
        p.collect(['000977.SZ'], '2026-11-18')
    assert not (tmp_path / 'snapshot.json').exists()
