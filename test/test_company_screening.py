"""Offline tests for directory searches, mandatory coverage and event observations."""
import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from src.research.company_screening import company_search, validate_screening
from src.research.daily_reports import commit_selection_report
from src.research.market_selection import MarketSelectionAgents
from src.research.report_narratives import screening_lines
from src.research.selection_admissions import selection_admissions
from test_industrial_selection import financial_fixture, payloads, snapshot


def inputs():
    data = dict(snapshot(), attention_version=5)
    data['news'][0]['content'] = '测试企业客户启动应急询价，尚未签约'
    values = payloads()
    values['HOTSPOT'].update(
        market_context=dict(domestic_summary='谨慎', policy_summary='无新增政策',
                            us_summary='行情缺失', evidence_ids=['news:1']),
        attention_topics=[])
    values['COMPANY']['candidates'][0]['event_watch'] = dict(
        hotspot_id='h1', demand_signal='客户已询价', pending_confirmation='等待合同公告',
        evidence_ids=['news:1'])
    return data, values


def select(tmp_path, data, values, calls=None):
    class Runtime:
        def execute(self, task, **kwargs):
            if calls is not None:
                calls.append(task.role)
            result = values[task.role]
            if isinstance(result, list):
                result = result.pop(0)
            return SimpleNamespace(status=SimpleNamespace(value='SUCCESS'), payload=result)
    selector = MarketSelectionAgents(tmp_path, settings={'default_backend':'dsh','role_backends':{}},
                                     runtime=Runtime(), financial_collector=financial_fixture)
    return selector.select(data)


def test_cross_industry_name_code_and_aliases_are_search_leads():
    universe = {'601360.SH': dict(name='三六零', industry='互联网'),
                '688561.SH': dict(name='奇安信-U', industry='软件')}
    catalog = {key: dict(kind='news', content=value, published_at='2026-11-19',
                        data_identity='real') for key, value in [
        ('a','三六零发布方案'), ('b','360集团说明情况'), ('c','奇安信及601360.SH'),
        ('d','成交360万元，涨幅1.360，数字16013601')]}
    catalog['future'] = dict(catalog['a'], published_at='2026-11-22')
    h = dict(id='h1', name='网络安全', evidence_ids=list(catalog))
    plan = company_search([h], [dict(hotspot_id='h1')], [], universe, catalog, '2026-11-20')
    leads = {c['symbol']:c['evidence_ids'] for c in plan['h1']['named_companies']}
    assert leads == {'601360.SH':['a','b','c'], '688561.SH':['c']}


def test_omission_triggers_repair_and_zero_picks_remain_auditable(tmp_path):
    data, values = inputs()
    exclusion = dict(symbol='000001.SZ', category='UNVERIFIED_BUSINESS',
                     reason='无法核实该企业主营是否覆盖应急场景', evidence_ids=['news:1'])
    values['COMPANY'] = [dict(candidates=[]), dict(candidates=[], company_screening=[
        dict(hotspot_id='h1', excluded=[exclusion])])]
    values['SKEPTIC']['reviews'] = []
    calls = []
    result = select(tmp_path, data, values, calls)
    assert calls == ['HOTSPOT','INDUSTRY','COMPANY','COMPANY','SKEPTIC']
    context = json.loads((tmp_path/'agents/company-repair-1/inputs/context_full.json').read_text())
    assert '000001.SZ' in context['validation_feedback']['error']
    assert not selection_admissions(result)[0]
    line, = screening_lines(result['hotspots'][0])
    assert '测试企业' in line and exclusion['reason'] in line


def test_event_observation_enters_today_without_changing_tracking(tmp_path):
    data, values = inputs()
    result = select(tmp_path/'run', data, values)
    assert not result['selected_stocks']
    rows, hotspots = selection_admissions(result)
    assert rows[0]['selection_status'] == 'PENDING'
    assert rows[0]['thesis']['event_watch']['demand_signal'] == '客户已询价'
    assert hotspots[0]['selected_symbols'] == ['000001.SZ']
    assert '等待合同公告' in screening_lines(hotspots[0])[0]
    report = dict(result, report_kind='selection', ok=True, stocks=rows, selected_stocks=rows,
                  hotspots=hotspots, data_identity='real', market=data['market'], news=data['news'],
                  as_of=data['as_of'], snapshot_id=data['snapshot_id'], task_id='test')
    pool, path = commit_selection_report(report, tmp_path, outcome_path=tmp_path/'run/outcome.json')
    stock, = json.loads(pool.read_text())['hold_stocks']
    assert stock['buy_flag'] == '' and stock['selection_status'] == 'PENDING'
    assert '事件驱动 · 待验证' in path.with_suffix('.md').read_text()


def test_event_does_not_override_contradiction(tmp_path):
    data, values = inputs()
    values['SKEPTIC']['reviews'][0]['checks']['business_link'] = 'FAIL'
    result = select(tmp_path, data, values)
    assert not selection_admissions(result)[0]
    assert result['rejected_candidates'][0]['review']['verdict'] == 'REJECT'
    assert '审核未通过' in screening_lines(result['hotspots'][0])[0]


@pytest.mark.parametrize('fault', ['foreign_hotspot', 'price_only', 'no_business', 'late_business'])
def test_event_requires_targeted_available_business_and_news(tmp_path, fault):
    data, values = inputs()
    company = values['COMPANY']
    event = company['candidates'][0]['event_watch']
    if fault == 'foreign_hotspot':
        event['hotspot_id'] = 'h2'
    if fault == 'price_only':
        event['evidence_ids'] = ['market:1']
    if fault == 'no_business':
        company['supplemental_evidence'][0]['rows'] = []
    if fault == 'late_business':
        company['supplemental_evidence'][0]['available_at'] = '2026-11-25'
    with pytest.raises(ValueError, match='事件观察|event_watch'):
        select(tmp_path, data, values)


def test_uncovered_hotspot_needs_real_search_and_cannot_claim_false_no_match():
    plan = dict(h1=dict(named_companies=[], other_mentions=[], evidence_ids=['news:1']))
    universe = {'000001.SZ': dict(name='测试企业', industry='设备')}
    screen = dict(hotspot_id='h1', search_terms=['设备'], no_match_reason='未发现上市主体')
    payload = dict(company_screening=[screen])
    with pytest.raises(ValueError, match='目录命中'):
        validate_screening(payload, [], plan, universe, {}, None)
    screen['search_terms'] = ['卫星制造']
    audit = validate_screening(payload, [], plan, universe, {}, None)
    assert audit['h1']['no_match_reason'] == screen['no_match_reason']
    plan['h2'] = deepcopy(plan['h1'])
    with pytest.raises(ValueError, match='h2'):
        validate_screening(payload, [], plan, universe, {}, None)


def test_mixed_market_recap_keeps_issuer_news_separate_from_price_list():
    universe = {f'00000{i}.SZ': dict(name=name) for i,name in enumerate(
        ['甲方科技','乙方科技','丙方科技','丁方科技','戊方科技'], 1)}
    record = dict(kind='news', content='甲方科技推出新服务。乙方科技、丙方科技、丁方科技、戊方科技涨停。',
                  data_identity='real', published_at='2026-11-19')
    plan = company_search([dict(id='h1', name='软件', evidence_ids=['n'])],
                          [dict(hotspot_id='h1')], [], universe, {'n':record}, '2026-11-20')
    assert [r['symbol'] for r in plan['h1']['named_companies']] == ['000001.SZ']
    assert len(plan['h1']['other_mentions']) == 4


def test_proposal_for_another_company_does_not_cover_named_company(tmp_path):
    data, values = inputs()
    data['universe'].append(dict(name='三六零', ts_code='601360.SH', industry='互联网'))
    data['news'][0]['content'] += '。三六零发布应急服务。'
    with pytest.raises(ValueError, match='601360.SH'):
        select(tmp_path, data, values)


@pytest.mark.parametrize('fault', ['duplicate', 'unknown', 'other_evidence', 'empty_reason'])
def test_exclusions_require_unique_symbols_and_related_evidence(fault):
    plan = {'h1':dict(named_companies=[dict(symbol='601360.SH', evidence_ids=['n'])],
                      evidence_ids=['n','other'], other_mentions=[])}
    universe = {'601360.SH':dict(name='三六零')}
    catalog = {k:dict(kind='news', data_identity='real', published_at='2026-11-19') for k in ('n','other')}
    exclusion = dict(symbol='601360.SH', category='NO_DEMAND_SIGNAL', reason='只提及股价', evidence_ids=['n'])
    excluded = [exclusion]
    if fault == 'duplicate':
        excluded.append(exclusion)
    elif fault == 'unknown':
        exclusion['symbol'] = '000000.SH'
    elif fault == 'other_evidence':
        exclusion['evidence_ids'] = ['other']
    else:
        exclusion['reason'] = ' '
    with pytest.raises(ValueError):
        validate_screening(dict(company_screening=[dict(hotspot_id='h1', excluded=excluded)]),
                           [], plan, universe, catalog, '2026-11-20')
