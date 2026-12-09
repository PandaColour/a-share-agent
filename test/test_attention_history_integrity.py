from datetime import datetime, timedelta
import json

from src.research.attention_history import load_attention_history, save_attention_history
from src.research.attention_metrics import compare_attention

NOW = datetime.fromisoformat('2026-12-02T18:00:00+08:00')


def _compare(rows, members):
    source = {'source': 'sample', 'coverage_status': 'COMPLETE',
              'window_start': (NOW - timedelta(hours=48)).isoformat(), 'window_end': NOW.isoformat()}
    return compare_attention(members, rows, [source], NOW, calendar_comparable=True)


def _post(identifier, *, hours=1, **fields):
    time = (NOW - timedelta(hours=hours)).isoformat()
    return {'id': identifier, 'title': identifier, 'content': identifier, 'source': 'sample',
            'author': identifier, 'kind': 'commentary', 'data_identity': 'real', 'published_at': time,
            'observed_at': NOW.isoformat(), 'available_at': NOW.isoformat(), **fields}


def _baseline():
    return [_post(f'previous-{i}', hours=25) for i in range(25)] + [_post(f'current-{i}') for i in range(25)]


def test_after_cutoff_or_missing_observation_cannot_create_claimed_heat():
    rows = _baseline()
    rows.extend(_post(f'claim-{i}', observed_at=(NOW + timedelta(seconds=1)).isoformat()) for i in range(3))
    rows[-1].pop('available_at')
    result = _compare(rows, [r['id'] for r in rows[-3:]])
    assert result['status'] == 'NOT_COMPARABLE'
    assert result['sources'][0]['current']['topic_independent_views'] == 0


def test_reposts_linked_by_content_item_url_or_duplicate_id_count_as_one_view():
    rows = _baseline()
    rows.extend([
        _post('original', content='same content', source_item_id='remote1'),
        _post('content-copy', content='same content', source_item_id='remote2'),
        _post('item-copy', content='changed copy', source_item_id='remote2', url='https://example.com/a'),
        _post('url-copy', url='https://example.com/a#repost'),
        _post('explicit-copy', duplicate_of='url-copy'),
    ])
    result = _compare(rows, [r['id'] for r in rows[-5:]])
    assert result['status'] == 'NOT_COMPARABLE'
    assert result['sources'][0]['current']['topic_independent_views'] == 1


def test_rewritten_posts_by_one_author_cannot_inflate_topic_share():
    rows = _baseline()
    rows.extend(_post(f'claim-{i}', author='a') for i in range(30))
    result = _compare(rows, [r['id'] for r in rows[-30:]])
    current = result['sources'][0]['current']
    assert current['topic_unique_posts'] == 30
    assert current['topic_independent_views'] == 1
    assert current['share'] < 0.05


def test_replayed_outcome_is_visible_only_after_generation(tmp_path):
    work = tmp_path / 'run-1'
    work.mkdir()
    outcome = work / 'outcome.json'
    outcome.write_text('{}')
    daily = tmp_path / 'daily.json'
    report = {'ok': True, 'report_version': 5, 'data_identity': 'real', 'task_id': 'case',
              'as_of': (NOW - timedelta(days=2)).isoformat(), 'daily_report': str(daily),
              'research_artifacts': str(work), 'attention_topics': []}
    save_attention_history(tmp_path, report, clock=lambda: NOW)
    assert load_attention_history(tmp_path, NOW - timedelta(seconds=1)) == []
    entry, = load_attention_history(tmp_path, NOW)
    assert entry['report_path'] == str(outcome)
    assert entry['generated_at'] == entry['available_at'] == NOW.isoformat()


def test_legacy_history_without_observation_is_excluded(tmp_path):
    entry = tmp_path / 'attention' / NOW.date().isoformat() / 'old' / 'topics.json'
    entry.parent.mkdir(parents=True)
    entry.write_text(json.dumps({'data_identity': 'real', 'as_of': NOW.isoformat(), 'attention_topics': []}))
    assert load_attention_history(tmp_path, NOW) == []


def _save_with_frozen_catalog(root):
    work = root / 'run-with-evidence'
    work.mkdir()
    outcome = work / 'outcome.json'
    outcome.write_text('{}')
    catalog = work / 'evidence_catalog.json'
    catalog.write_text('[{"id":"policy:one"}]')
    report = {'ok': True, 'report_version': 5, 'data_identity': 'real', 'task_id': 'with-evidence',
              'as_of': (NOW - timedelta(days=1)).isoformat(), 'research_artifacts': str(work),
              'attention_topics': [{'name': '产业政策', 'topic_id': 'topic:continuity', 'evidence_ids': ['policy:one']}]}
    save_attention_history(root, report, clock=lambda: NOW)
    return outcome, catalog


def test_retained_frozen_evidence_preserves_history_after_outcome_cleanup(tmp_path):
    outcome, catalog = _save_with_frozen_catalog(tmp_path)
    outcome.unlink()
    entry, = load_attention_history(tmp_path, NOW)
    assert entry['evidence_catalog_path'] == str(catalog)
    assert entry['attention_topics'][0]['topic_id'] == 'topic:continuity'


def test_changed_frozen_evidence_invalidates_history(tmp_path):
    outcome, catalog = _save_with_frozen_catalog(tmp_path)
    catalog.write_text('[{"id":"policy:changed"}]')
    assert load_attention_history(tmp_path, NOW) == []
    outcome.unlink()
    assert load_attention_history(tmp_path, NOW) == []
