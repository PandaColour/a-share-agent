from copy import deepcopy

import pytest

from src.research.attention_topics import assemble_attention, validate_saved_attention
from src.research.selection_contracts import validate_hotspots
from src.research.selection_evidence import add_supplements, base_catalog
from test_industrial_selection import payloads


STAMP = '2026-11-20T16:00:00+08:00'


def official_policy(tmp_path):
    raw = tmp_path/'official.html'
    raw.write_text('<p>政府采购文件原文</p>')
    return {'id': 'policy:1', 'kind': 'policy', 'data_identity': 'real', 'ok': True,
            'url': 'https://www.gov.cn/zhengce/example.htm', 'available_at': STAMP,
            'observed_at': STAMP, 'artifact_path': str(raw)}


def policy_hotspot():
    payload = payloads()['HOTSPOT']
    group = payload['hotspots'][0]
    group.update(name='采购主题', evidence_ids=['policy:1'])
    group['observations'][0]['evidence_ids'] = ['policy:1']
    group['attention'].update(news_evidence_ids=[], policy_evidence_ids=['policy:1'])
    return payload


def test_observed_date_only_policy_is_available_before_end_of_day(tmp_path):
    from src.research.evidence_scope import evidence_available_at
    policy = dict(official_policy(tmp_path), published_at='2026-11-20', time_precision='date')
    assert evidence_available_at(policy, STAMP)
    validate_hotspots(policy_hotspot(), {'policy:1': policy}, as_of=STAMP, version=5)


@pytest.mark.parametrize('change', [
    {'observed_at': None}, {'available_at': None},
    {'observed_at': '2026-11-20T16:01:00+08:00'},
    {'available_at': '2026-11-20T16:01:00+08:00'},
    {'published_at': '2026-11-21'},
    {'published_at': '2026-11-20T17:00:00+08:00'},
    {'observed_at': '2026-11-20'},
    {'kind': 'financial', 'ann_date': '2026-11-20'},
    {'published_at': '2026-11-19', 'observed_at': '2026-11-20T16:01:00+08:00'},
])
def test_policy_observation_does_not_admit_future_or_unobserved_data(tmp_path, change):
    from src.research.evidence_scope import evidence_available_at
    policy = dict(official_policy(tmp_path), published_at='2026-11-20', time_precision='date')
    policy.update(change)
    assert not evidence_available_at(policy, STAMP)


@pytest.mark.parametrize('change', [{'kind': 'commentary'}, {'data_identity': 'mock'},
                                    {'url': 'https://gov.cn.evil.invalid/'}, {'artifact_path': '/not/collected'}])
def test_baseline_catalog_rejects_invalid_policy_provenance(tmp_path, change):
    record = dict(official_policy(tmp_path), **change)
    with pytest.raises(ValueError):
        base_catalog({'attention_version': 5, 'news': [], 'policies': [record],
                      'market': {}, 'evidence_ids': [], 'as_of': STAMP})


def test_model_cannot_introduce_policy_record_even_with_self_declared_real_identity(tmp_path):
    catalog = {}
    news = {'id': 'news:1', 'kind': 'news', 'data_identity': 'real', 'ok': True}
    with pytest.raises(ValueError):
        add_supplements(catalog, [news, official_policy(tmp_path)])
    assert not catalog


def test_hotspot_rejects_unknown_explicit_topic_id(tmp_path):
    payload = policy_hotspot()
    payload['hotspots'][0]['attention_topic_id'] = 'unknown'
    payload['attention_topics'] = [{'id': 'known', 'name': '采购主题'}]
    with pytest.raises(ValueError, match='attention_topic_id'):
        validate_hotspots(payload, {'policy:1': official_policy(tmp_path)}, as_of=STAMP, version=5)


def test_formal_hotspot_adds_fact_anchor_to_discussion_only_topic(tmp_path):
    payload = policy_hotspot()
    payload['hotspots'][0]['attention_topic_id'] = 'known'
    payload.update(market_context={'domestic_summary': '盘面', 'policy_summary': '政策',
                                   'us_summary': '美股', 'evidence_ids': []},
                   attention_topics=[{'id': 'known', 'name': '采购主题', 'summary': '讨论线索',
                                      'research_status': 'DISCOVERED', 'evidence_ids': ['c1']}])
    catalog = {'policy:1': official_policy(tmp_path),
               'c1': {'kind': 'commentary', 'data_identity': 'real', 'published_at': STAMP}}
    _, hotspots = validate_hotspots(payload, catalog, as_of=STAMP, version=5)
    result = assemble_attention(payload, hotspots, {'as_of': STAMP}, catalog, STAMP)
    validate_saved_attention(dict(result, hotspots=hotspots, as_of=STAMP), catalog)
    assert result['attention_topics'][0]['evidence_ids'] == ['c1', 'policy:1']
    assert result['attention_topics'][0]['research_status'] == 'RESEARCHABLE'
    report = dict(deepcopy(result), hotspots=[dict(hotspots[0], topic_id='topic:unlinked')], as_of=STAMP)
    with pytest.raises(ValueError, match='topic_id'):
        validate_saved_attention(report, catalog)


def test_aliases_with_same_stable_id_preserve_evidence_and_hotspot_link(tmp_path):
    payload = policy_hotspot()
    payload['hotspots'][0]['attention_topic_id'] = 'new'
    payload.update(market_context={'domestic_summary': '盘面', 'policy_summary': '政策',
                                   'us_summary': '美股', 'evidence_ids': []},
                   attention_topics=[
                       {'id': 'old', 'name': '政企设备', 'summary': '早期讨论',
                        'research_status': 'DISCOVERED', 'evidence_ids': ['c1']},
                       {'id': 'new', 'name': '采购主题', 'summary': '新文件',
                        'research_status': 'RESEARCHABLE', 'evidence_ids': ['policy:1']},
                   ])
    history = [{'attention_topics': [{'topic_id': 'topic:old', 'name': '政企设备', 'aliases': ['采购主题']}]}]
    catalog = {'policy:1': official_policy(tmp_path),
               'c1': {'kind': 'commentary', 'data_identity': 'real', 'published_at': STAMP}}
    _, hotspots = validate_hotspots(payload, catalog, as_of=STAMP, version=5)
    result = assemble_attention(payload, hotspots, {'as_of': STAMP, 'attention_history': history}, catalog, STAMP)
    assert len(result['attention_topics']) == 1
    assert result['attention_topics'][0]['evidence_ids'] == ['c1', 'policy:1']
    assert hotspots[0]['attention_topic_id'] == 'old'
    validate_saved_attention(dict(result, hotspots=hotspots, as_of=STAMP), catalog)
