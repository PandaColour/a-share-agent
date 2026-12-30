import json
import os

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtWidgets import QApplication

from src.qt.report_pages import SelectionReportPage
from src.research.wechat_article import collect_article_inputs
from test_wechat_article import DAY, STAMP, fixture_reports, save


def attention_fields(tmp_path, stamp=STAMP):
    artifact = tmp_path/'policy.html'
    artifact.write_text('<p>官方采购通知</p>')
    return {
        'market_context': {'domestic_summary': '国内盘面', 'policy_summary': '政策环境',
                           'us_summary': '半导体走强', 'evidence_ids': ['p1']},
        'us_market_context': {'session_date': '2026-11-24'},
        'attention_topics': [
            {'id': 't1', 'topic_id': 'topic:t1', 'name': '政策主题', 'summary': '政策原文线索',
             'research_status': 'RESEARCHABLE', 'evidence_ids': ['p1'],
             'attention_change': {'status': 'NOT_COMPARABLE', 'sources': []}},
            {'id': 't2', 'topic_id': 'topic:t2', 'name': '评论线索 <b>芯片</b>',
             'summary': '尚未核验的市场讨论', 'research_status': 'NEEDS_VERIFICATION',
             'bull_case': [{'claim': '采购增长', 'evidence_ids': ['c1']}],
             'bear_case': [{'claim': '交期偏长', 'evidence_ids': ['c1']}], 'evidence_ids': ['c1'],
             'attention_change': {'status': 'NOT_COMPARABLE', 'sources': []}},
        ],
        'policies': [{'id': 'p1', 'kind': 'policy', 'title': '官方采购通知',
                      'url': 'https://www.gov.cn/zhengce/p1.htm', 'stage': '招标', 'artifact_path': str(artifact),
                      'available_at': stamp, 'observed_at': stamp, 'data_identity': 'real'}],
        'commentary': [{'id': 'c1', 'kind': 'commentary', 'title': '投顾观点',
                       'available_at': stamp, 'data_identity': 'real'}],
        'overseas_market': [],
        'context_sources': [{'source': '财经评论', 'status': 'ok', 'coverage_status': 'PARTIAL', 'reason': '仅取得首页'}],
    }


def test_selection_displays_market_clues_without_opening_candidate_tabs(tmp_path):
    app = QApplication.instance() or QApplication([])
    page = SelectionReportPage(tmp_path)
    report = dict(attention_fields(tmp_path), ok=True, data_identity='real', as_of=DAY, generated_at=STAMP,
                  report_version=5, report_kind='selection', hotspots=[], supply_chains=[], stocks=[])
    page.render_report(report)
    assert '2026-11-24' in page.market_text.toPlainText()
    assert '部分覆盖' in page.market_text.toPlainText()
    assert page.hotspot_tabs.count() == 0
    assert page.market_attention.topics.isHidden()
    page.market_attention.topics_button.click()
    assert not page.market_attention.topics.isHidden()
    body = page.market_attention.topics.toPlainText()
    assert '评论线索 <b>芯片</b>' in body
    assert '待核验' in body and '采购增长' in body and '交期偏长' in body
    assert '官方采购通知' in body and '招标' in body
    page.render_report(dict(report, report_version=4, market_summary='旧版概览'))
    assert page.market_attention.isHidden()
    assert '旧版概览' in page.market_text.toPlainText()
    page.close()


def test_background_does_not_present_expected_session_as_observed(tmp_path):
    app = QApplication.instance() or QApplication([])
    page = SelectionReportPage(tmp_path)
    report = dict(attention_fields(tmp_path), ok=True, data_identity='real', as_of=DAY, generated_at=STAMP,
                  report_version=5, report_kind='selection', hotspots=[], supply_chains=[], stocks=[])
    report['us_market_context'] = {'session_date': '2026-11-24', 'coverage_status': 'UNAVAILABLE'}
    report['context_sources'].append({'source': 'nasdaq', 'symbol': 'IXIC', 'coverage_status': 'UNAVAILABLE',
                                      'latest_observed_session_date': '2026-11-23', 'reason': 'session_data_delayed'})
    page.render_report(report)
    assert '实际交易日未核验' in page.market_text.toPlainText()
    page.market_attention.evidence_button.click()
    source_details = page.market_attention.evidence.toPlainText()
    assert 'IXIC' in source_details and '2026-11-23' in source_details and '行情延迟' in source_details
    page.close()


def test_market_clues_explain_screening_even_without_candidates(tmp_path):
    app = QApplication.instance() or QApplication([])
    page = SelectionReportPage(tmp_path)
    report = attention_fields(tmp_path)
    report['hotspots'] = [dict(topic_id='topic:t1', name='安全服务', company_screening=dict(
        excluded=[dict(name='测试企业', symbol='000001.SZ', reason='尚未核实<业务关联>')]))]
    page.market_attention.render(report, {})
    body = page.market_attention.topics.toPlainText()
    assert '安全服务 · 上市公司核查' in body
    assert '测试企业（000001.SZ）' in body and '尚未核实<业务关联>' in body
    page.close()


def test_background_explains_public_source_gaps_and_missing_us_subsections(tmp_path):
    app = QApplication.instance() or QApplication([])
    page = SelectionReportPage(tmp_path)
    report = dict(attention_fields(tmp_path), ok=True, data_identity='real', as_of=DAY, generated_at=STAMP,
                  report_version=5, report_kind='selection', hotspots=[], supply_chains=[], stocks=[])
    report['us_market_context'].update(coverage_status='COMPLETE', after_hours_status='UNAVAILABLE',
                                       company_events_status='UNAVAILABLE')
    report['context_sources'].append({'source': 'policy_beijing', 'coverage_status': 'PARTIAL',
                                      'gaps': ['http_403', 'sample_only_full_scope_not_verified']})
    page.render_report(report)
    background = page.market_text.toPlainText()
    assert '盘后行情不可用' in background and '公司事件不可用' in background
    page.market_attention.evidence_button.click()
    details = page.market_attention.evidence.toPlainText()
    assert '北京政策' in details and '访问被拒绝（403）' in details and '仅有样本' in details
    page.close()


def test_article_carries_policy_evidence_and_excludes_commentary_only_topics(tmp_path, monkeypatch):
    monkeypatch.setattr('src.research.wechat_article.validate_report', lambda report: report)
    fixture_reports(tmp_path)
    path = tmp_path/'大盘'/f'{DAY}.json'
    report = json.loads(path.read_text())
    report.update(attention_fields(tmp_path), report_version=5)
    report['hotspots'][1].update(topic_id='topic:t1', evidence_ids=['p1'])
    report['hotspots'][1]['attention'] = {'policy_evidence_ids': ['p1']}
    save(tmp_path, f'大盘/{DAY}.json', report)
    context = collect_article_inputs(tmp_path, DAY)
    policy_topic = context['hotspots'][1]
    assert policy_topic['attention_topic']['topic_id'] == 'topic:t1'
    assert policy_topic['evidence'][0]['kind'] == 'policy'
    assert policy_topic['evidence'][0]['url'] == 'https://www.gov.cn/zhengce/p1.htm'
    assert '评论线索' not in json.dumps(context, ensure_ascii=False)
    assert context['us_market_context']['session_date'] == '2026-11-24'
    assert context['tracking_signals'][0]['symbol'] == '000977.SZ'
    assert 'tracking_performance' in context['tracking_signals'][0]


def test_article_rejects_v5_when_only_unverified_clues_exist(tmp_path, monkeypatch):
    monkeypatch.setattr('src.research.wechat_article.validate_report', lambda report: report)
    fixture_reports(tmp_path, empty=True)
    path = tmp_path/'大盘'/f'{DAY}.json'
    report = json.loads(path.read_text())
    report.update(attention_fields(tmp_path), report_version=5)
    save(tmp_path, f'大盘/{DAY}.json', report)
    with pytest.raises(ValueError, match='没有可用于公众号的已核验热点'):
        collect_article_inputs(tmp_path, DAY)


def test_published_v5_policy_only_report_loads_in_qt_and_article(tmp_path, monkeypatch):
    from datetime import datetime, timedelta
    from types import SimpleNamespace
    from zoneinfo import ZoneInfo
    from src.research import market_news
    from src.research.attention_history import load_attention_history
    from src.research.wechat_article import today
    from src.research.workflow import run_research_workflow

    app = QApplication.instance() or QApplication([])
    day = today()
    zone = ZoneInfo('Asia/Shanghai')
    stamp = (datetime.now(zone) - timedelta(seconds=1)).isoformat()
    fields = attention_fields(tmp_path, stamp)
    snapshot = {**fields, 'attention_version': 5, 'snapshot_id': 'market-v5', 'as_of': stamp,
                'data_identity': 'real', 'market': {'indices': []}, 'news': []}

    class FrozenProvider:
        def __init__(self, output_dir, *, history_root):
            assert history_root == tmp_path.resolve()

        def collect(self, as_of):
            assert as_of == day
            return snapshot

    class Researcher:
        role_backends = {}

        def select(self, inputs):
            assert inputs == snapshot
            return {'report_version': 5, 'market_summary': '真实政策先行', 'selected_stocks': [],
                    'market_context': fields['market_context'], 'attention_topics': fields['attention_topics'],
                    'hotspots': [{'id': 'h1', 'topic_id': 'topic:t1', 'name': '政策主题',
                                  'heat_reason': '政策原文线索', 'evidence_ids': ['p1'],
                                  'business_model': {'production': '设备', 'upstream': '配件',
                                                     'downstream': '政企采购', 'profit_model': '交付'},
                                  'attention': {'summary': '采购项目', 'why_now': '发布招标',
                                                'coverage': 'POLICY_ONLY', 'news_evidence_ids': [],
                                                'policy_evidence_ids': ['p1'], 'social_evidence_ids': []}}],
                    'supply_chains': [{'hotspot_id': 'h1', 'production_inputs': [], 'consumption_outputs': [],
                                       'next_hotspots': [], 'missing_information': ['待核对采购结果']}]}

    monkeypatch.setattr(market_news, 'MarketNewsProvider', FrozenProvider)
    report = run_research_workflow(SimpleNamespace(mode='select', output_dir=str(tmp_path), as_of=day),
                                   selector=Researcher())
    assert report['ok'], report['errors']
    history = load_attention_history(tmp_path, datetime.now(zone).isoformat())
    assert history[0]['report_path'] == str(tmp_path / report['research_artifacts'] / 'outcome.json')
    page = SelectionReportPage(tmp_path)
    assert page.load_latest()
    assert page.hotspot_tabs.count() == 0
    assert '政策主题' in page.market_attention.topics.toPlainText()
    page.close()
    article = collect_article_inputs(tmp_path, day)
    assert [row['name'] for row in article['hotspots']] == ['政策主题']
    assert [row['kind'] for row in article['hotspots'][0]['evidence']] == ['policy']
