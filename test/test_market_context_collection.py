import json

import pytest

from test_market_news import NOW, make_provider


def test_v5_collects_policy_only_context_and_prior_topics(tmp_path, monkeypatch):
    from src.research import market_news

    history_dir = tmp_path / 'history'
    original_run = tmp_path / 'original-run'
    original_run.mkdir()
    original_outcome = original_run / 'outcome.json'
    original_outcome.write_text('{}')
    topic_file = history_dir / 'attention' / '2026-11-17' / 'old-run' / 'topics.json'
    topic_file.parent.mkdir(parents=True)
    topic_file.write_text(json.dumps({
        'data_identity': 'real', 'as_of': '2026-11-17T18:00:00+08:00',
        'generated_at': '2026-11-17T18:05:00+08:00', 'available_at': '2026-11-17T18:05:01+08:00',
        'report_path': str(original_outcome), 'research_artifacts': str(original_run),
        'attention_topics': [{'name': '埃克森美孚'}],
    }))
    policy = {'id': 'policy:1', 'kind': 'policy', 'data_identity': 'real', 'title': '卡特彼勒',
              'published_at': '2026-11-18', 'available_at': NOW.isoformat(), 'time_precision': 'date'}

    def public(run_dir, **kwargs):
        return {'commentary': [], 'policies': [policy], 'context_sources': [
            {'source': 'policy_shanghai', 'status': 'unavailable', 'coverage_status': 'PARTIAL'}]}

    def us_market(run_dir, *, company_symbols, **kwargs):
        assert set(company_symbols) == {'CAT', 'XOM'}
        assert run_dir.name == 'us_market'
        return {'us_market_context': {'evidence_ids': ['overseas:1']},
                'overseas_market': [{'id': 'overseas:1'}], 'context_sources': []}

    monkeypatch.setattr(market_news, 'collect_public_context', public, raising=False)
    monkeypatch.setattr(market_news, 'collect_us_market', us_market, raising=False)
    original = make_provider(tmp_path, payload={'data': {'roll_data': []}})
    provider = market_news.MarketNewsProvider(tmp_path, client=original.client, http_get=original.http_get,
                                              clock=original.clock, history_root=history_dir)
    snapshot = provider.collect(NOW)
    assert snapshot['attention_version'] == 5
    assert snapshot['news'] == []
    assert snapshot['attention_calendar_comparable'] is True
    assert snapshot['policies'][0]['id'] == 'policy:1'
    assert {'policy:1', 'overseas:1'} <= set(snapshot['evidence_ids'])
    assert snapshot['us_market_context']['evidence_ids'] == ['overseas:1']
    assert any(row['source'] == 'policy_shanghai' for row in snapshot['context_sources'])
    assert snapshot['attention_history'][0]['attention_topics'][0]['name'] == '埃克森美孚'


@pytest.mark.parametrize(('calendar', 'expected'), [
    ([{'cal_date': '20261116', 'is_open': 0}, {'cal_date': '20261117', 'is_open': 1},
      {'cal_date': '20261118', 'is_open': 1}], False),
    ([{'cal_date': '20261117', 'is_open': 1}, {'cal_date': '20261118', 'is_open': 1}], False),
    ([{'cal_date': '20261116', 'is_open': 1}, {'cal_date': '20261117', 'is_open': 1},
      {'cal_date': '20261118', 'is_open': 1}], True),
])
def test_calendar_comparability_requires_matching_verified_window_regimes(calendar, expected):
    from src.research import market_news

    assert hasattr(market_news, '_attention_calendar_comparable')
    assert market_news._attention_calendar_comparable(NOW, calendar) is expected


def test_older_policy_is_background_and_does_not_replace_current_facts(tmp_path, monkeypatch):
    from src.research import market_news

    record = {'id': 'policy:prior', 'kind': 'policy', 'data_identity': 'real',
              'published_at': '2026-11-07', 'time_precision': 'date', 'available_at': NOW.isoformat()}
    monkeypatch.setattr(market_news, 'collect_public_context', lambda *args, **kwargs:
                        {'commentary': [], 'policies': [record], 'context_sources': []})
    snapshot = make_provider(tmp_path).collect(NOW)
    assert snapshot['policies'][0]['context_role'] == 'background'
    assert record['id'] in snapshot['evidence_ids']
    empty_news = make_provider(tmp_path, payload={'data': {'roll_data': []}})
    with pytest.raises(ValueError, match='no valid news or official policy'):
        empty_news.collect(NOW)


def test_verified_policy_archive_supplies_background_when_portal_is_unavailable(tmp_path, monkeypatch):
    from src.research import market_news

    prior_raw = tmp_path / 'official-document.html'
    prior_raw.write_text('<article>有效政策正文</article>')
    policy = {'id': 'policy:archive', 'kind': 'policy', 'data_identity': 'real',
              'time_precision': 'date', 'published_at': '2026-11-14', 'official_validity': '有效',
              'observed_at': NOW.isoformat(), 'available_at': NOW.isoformat(), 'artifact_path': str(prior_raw)}
    portal_rows = [policy]
    monkeypatch.setattr(market_news, 'collect_public_context', lambda *args, **kwargs:
                        {'commentary': [], 'policies': list(portal_rows), 'context_sources': []})
    provider = make_provider(tmp_path)
    provider.history_root = tmp_path / 'history'
    assert provider.collect(NOW)['policies'][0]['policy_background'] is True
    portal_rows.clear()
    snapshot = provider.collect(NOW)
    assert snapshot['policies'][0]['id'] == 'policy:archive'
    assert snapshot['policies'][0]['context_role'] == 'background'
    assert snapshot['policies'][0]['artifact_path'] == str(prior_raw)
