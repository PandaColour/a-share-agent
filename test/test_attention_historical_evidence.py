from datetime import timedelta
import json

from src.research.attention_history import load_attention_history, save_attention_history
from test_market_news import NOW, make_provider


def test_frozen_history_carries_original_content_and_references_past_current_id(tmp_path, monkeypatch):
    from src.research import market_news

    archived_run = tmp_path / 'previous-run'
    archived_run.mkdir()
    (archived_run / 'outcome.json').write_text('{}')
    as_of = NOW - timedelta(days=1)
    known = (as_of - timedelta(minutes=1)).isoformat()
    old = {'id': 'policy:same', 'kind': 'policy', 'source': 'policy_central', 'data_identity': 'real',
           'published_at': known, 'available_at': known, 'observed_at': known, 'content': '原始旧政策原文'}
    unavailable = dict(old, id='policy:later', observed_at=NOW.isoformat())
    unrelated = dict(old, id='policy:unrelated')
    (archived_run / 'evidence_catalog.json').write_text(json.dumps([old, unavailable, unrelated]))
    topic = {'name': '旧主题', 'topic_id': 'topic:old', 'evidence_ids': ['policy:same', 'policy:later'],
             'bull_case': [{'claim': '旧观点', 'evidence_ids': ['policy:same']}],
             'neutral_case': [{'claim': '待核实', 'evidence_ids': ['policy:later']}],
             'catalysts': [{'claim': '触发条件', 'evidence_ids': ['policy:same']}],
             'industry_themes': ['设备升级']}
    report = {'ok': True, 'report_version': 5, 'data_identity': 'real', 'task_id': 'old-run',
              'as_of': as_of.isoformat(), 'research_artifacts': str(archived_run), 'attention_topics': [topic]}
    save_attention_history(tmp_path, report, clock=lambda: as_of + timedelta(minutes=2))
    entry, = load_attention_history(tmp_path, NOW)
    historical, = entry['evidence_catalog']
    reference = historical['id']
    assert reference.startswith('history:') and reference != old['id']
    assert historical['original_evidence_id'] == old['id']
    assert historical['content'] == old['content']
    assert historic_source_times(historical) == historic_source_times(old)
    archived_topic, = entry['attention_topics']
    assert archived_topic['evidence_ids'] == [reference]
    assert archived_topic['bull_case'][0]['evidence_ids'] == [reference]
    assert archived_topic['neutral_case'][0]['evidence_ids'] == []
    assert archived_topic['catalysts'][0]['evidence_ids'] == [reference]
    assert archived_topic['industry_themes'] == ['设备升级']

    current = dict(old, published_at=NOW.isoformat(), available_at=NOW.isoformat(),
                   observed_at=NOW.isoformat(), content='当期政策修订')
    monkeypatch.setattr(market_news, 'collect_public_context', lambda *args, **kwargs:
                        {'commentary': [], 'policies': [current], 'context_sources': []})
    provider = make_provider(tmp_path)
    provider.history_root = tmp_path
    snapshot = provider.collect(NOW)
    # The inline snapshot can be consumed with the old run unavailable to the agent.
    (archived_run / 'evidence_catalog.json').unlink()
    persisted = json.loads(next((tmp_path / 'market_news').glob('*/snapshot.json')).read_text())
    assert persisted['historical_evidence'] == [historical]
    assert persisted['policies'][0]['id'] == current['id']
    assert persisted['policies'][0]['content'] == current['content']
    assert {reference, current['id']} <= set(snapshot['evidence_ids'])


def historic_source_times(record):
    return {key: record[key] for key in ('published_at', 'available_at', 'observed_at')}
