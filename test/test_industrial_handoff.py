"""Offline contracts for immutable selection theses and holding handoff."""
import copy
import json
from types import SimpleNamespace

import pytest

SYMBOL = '000001.SZ'


def thesis(status='ACTIVE'):
    return {'symbol': SYMBOL, 'hypothesis': '新增订单经产能传导为利润',
            'hotspot_context': [{'id': 'unstable-run-id', 'name': '需求增长'}],
            'supply_chains': [{'hotspot_id': 'unstable-run-id', 'nodes': [
                {'id': 'product', 'name': '产品', 'role': 'producer'}], 'edges': []}],
            'business_exposure': {'revenue_share': None}, 'expectation_gap': {'summary': '订单尚未体现'},
            'catalyst_horizon_days': 90, 'verification_plan': ['核验新增订单'],
            'invalidation_conditions': ['订单取消'], 'key_claims': [],
            'review': {'verdict': {'ACTIVE': 'APPROVE', 'PENDING': 'PENDING', 'REJECTED': 'REJECT'}[status]},
            'evidence_catalog': [{'id': 'filing:1', 'symbol': SYMBOL, 'kind': 'filing', 'data_identity': 'real',
                                  'available_at': '2026-11-18', 'source': 'official', 'content': '订单披露'}],
            'status': status}


def test_thesis_identity_is_stable_and_versions_are_immutable(tmp_path):
    from src.research.thesis_store import archive_thesis
    first = archive_thesis(thesis(), tmp_path)
    changed = thesis()
    changed['hotspot_context'][0]['id'] = 'another-run'
    changed['supply_chains'][0]['hotspot_id'] = 'another-run'
    second = archive_thesis(changed, tmp_path)
    assert first['thesis_id'] == second['thesis_id']
    assert first['version'] != second['version']
    assert first['thesis_ref'] != second['thesis_ref']
    first_bytes = open(first['thesis_ref'], 'rb').read()
    assert archive_thesis(thesis(), tmp_path) == first
    assert open(first['thesis_ref'], 'rb').read() == first_bytes
    # A preexisting conflicting file must never be silently overwritten.
    open(first['thesis_ref'], 'w').write('{}')
    with pytest.raises(ValueError, match='不可变'):
        archive_thesis(thesis(), tmp_path)


def test_selection_publication_archives_all_statuses_and_rolls_back_registry(tmp_path, monkeypatch):
    from src.research.daily_reports import commit_selection_report
    from src.research import daily_reports
    selected = {'symbol': SYMBOL, 'name': '公司', 'selection_reason': '业务证据',
                'evidence_ids': ['filing:1'], 'thesis': thesis()}
    report = {'ok': True, 'data_identity': 'real', 'report_kind': 'selection', 'report_version': 3,
              'task_id': 't', 'snapshot_id': 's', 'as_of': '2026-11-20', 'stocks': [selected],
              'research_theses': [thesis(), thesis('PENDING'), thesis('REJECTED')],
              'pending_candidates': [{'symbol': SYMBOL, 'thesis': thesis('PENDING')}],
              'rejected_candidates': [{'symbol': SYMBOL, 'thesis': thesis('REJECTED')}]}
    before = json.dumps({'hold_stocks': [{'symbol': '600519.SH', 'name': 'old'}]})
    (tmp_path/'hold_stock.json').write_text(before)
    monkeypatch.setattr(daily_reports, '_publish_summary', lambda *a: (_ for _ in ()).throw(OSError('publish failure')))
    failed_report = copy.deepcopy(report)
    with pytest.raises(OSError):
        commit_selection_report(failed_report, tmp_path, outcome_path=tmp_path/'outcome.json')
    assert failed_report['stocks'][0]['thesis']['publication_state'] == 'ARCHIVED_NOT_PUBLISHED'
    assert (tmp_path/'hold_stock.json').read_text() == before
    assert not (tmp_path/'theses/published.json').exists()
    archived = list((tmp_path/'theses').glob('*/*.json'))
    assert len(archived) == 3
    assert all(json.loads(p.read_text())['publication_state'] == 'ARCHIVED_NOT_PUBLISHED' for p in archived)
    monkeypatch.setattr(daily_reports, '_publish_summary', lambda *a: None)
    commit_selection_report(report, tmp_path, outcome_path=tmp_path/'outcome.json')
    pool = json.loads((tmp_path/'hold_stock.json').read_text())['hold_stocks']
    assert len(pool) == 2
    approved = next(row for row in pool if row['symbol'] == SYMBOL)
    assert approved['thesis'] == report['stocks'][0]['thesis']
    assert approved['thesis']['publication_state'] == 'PUBLISHED'
    assert report['pending_candidates'][0]['thesis']['thesis_ref']
    registry_before = json.loads((tmp_path/'theses/published.json').read_text())
    empty = dict(report, task_id='next', stocks=[], research_theses=[], pending_candidates=[], rejected_candidates=[])
    commit_selection_report(empty, tmp_path, outcome_path=tmp_path/'outcome.json')
    assert json.loads((tmp_path/'theses/published.json').read_text()) == registry_before
    assert json.loads((tmp_path/'hold_stock.json').read_text())['hold_stocks'] == pool
    rejected_thesis = thesis('REJECTED')
    rejected_thesis['hypothesis'] = '另一条新提案已被事实反驳'
    rejected = dict(empty, task_id='rejected-new-proposal',
                    rejected_candidates=[{'symbol': SYMBOL, 'thesis': rejected_thesis}])
    commit_selection_report(rejected, tmp_path, outcome_path=tmp_path/'outcome.json')
    retained = json.loads((tmp_path/'hold_stock.json').read_text())['hold_stocks']
    assert retained == pool
    assert next(row for row in retained if row['symbol'] == SYMBOL)['thesis']['status'] == 'ACTIVE'


def test_tracking_context_preserves_full_thesis_and_original_evidence():
    from src.research.live_analysis import _build_context
    from src.research.assembly import MockMarketRepository
    snapshot = MockMarketRepository().tracking_snapshot(as_of='2026-11-20', symbols=[SYMBOL], snapshot_id='s')
    metadata = {SYMBOL: {'name': '公司', 'company': {}, 'events': [], 'last_bar_date': '2026-11-19', 'missing_information': []}}
    original = thesis()
    context, evidence = _build_context(snapshot, metadata, {SYMBOL: {'thesis': original}})
    assert context['stocks'][SYMBOL]['thesis'] == original
    assert context['stocks'][SYMBOL]['thesis_evidence_catalog'] == original['evidence_catalog']
    assert 'filing:1' in evidence[SYMBOL]
    legacy, _ = _build_context(snapshot, metadata, {SYMBOL: {}})
    assert legacy['stocks'][SYMBOL]['thesis_status'] == 'UNKNOWN'
    assert legacy['stocks'][SYMBOL]['thesis'] is None


def test_tracking_assessments_require_real_refs_and_never_default_legacy_to_valid():
    from src.research.thesis_store import assess_thesis
    from src.research.live_agents import validate_role_rows
    row = {'symbol': SYMBOL, 'conclusion': '待核验', 'direction': 'UNCERTAIN', 'evidence_ids': [],
           'thesis_assessment': {'status': 'SUPPORTED', 'reason': '业务仍支持', 'evidence_ids': ['invented']}}
    with pytest.raises(ValueError, match='假设|证据'):
        validate_role_rows([row], 'EVENT', [SYMBOL], {SYMBOL: {'bars:'+SYMBOL}})
    supported = {'status': 'SUPPORTED', 'reason': '订单已披露', 'evidence_ids': ['filing:1']}
    roles = {role: {'thesis_assessment': supported} for role in ('EVENT', 'RISK')}
    assert assess_thesis(None, roles)['status'] == 'UNAVAILABLE'
    assert assess_thesis(thesis(), roles)['status'] == 'SUPPORTED'
    roles['RISK']['thesis_assessment'] = {'status': 'PENDING', 'reason': '缺新订单', 'evidence_ids': []}
    assert assess_thesis(thesis(), roles)['status'] == 'PENDING'
    roles['RISK']['thesis_assessment'] = {'status': 'INVALIDATED', 'reason': '订单取消', 'evidence_ids': ['filing:1']}
    assert assess_thesis(thesis(), roles)['status'] == 'INVALIDATED'
    row['thesis_assessment']['evidence_ids'] = ['bars:'+SYMBOL]
    with pytest.raises(ValueError, match='长期|行情'):
        validate_role_rows([row], 'EVENT', [SYMBOL], {SYMBOL: {'bars:'+SYMBOL}})


def test_report_page_shows_graph_pending_reasons_and_holding_thesis(tmp_path, monkeypatch):
    import os
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from PyQt6.QtWidgets import QApplication
    from src.qt.report_pages import SelectionReportPage, HoldingReportPage
    from src.qt import report_pages
    from src.research.report_narratives import BUSINESS_MODEL_SHAPE
    app = QApplication.instance() or QApplication([])
    original = thesis()
    original['supply_chains'][0]['nodes'].append({'id': 'profit', 'name': '利润', 'role': 'profit'})
    original['supply_chains'][0]['edges'] = [{'from_node': 'product', 'to_node': 'profit',
        'mechanism': '订单放量带来利润', 'transmission_days': 90, 'constraints': ['产能约束']}]
    hotspot = dict(original['hotspot_context'][0], heat_reason='新增需求', selected_symbols=[],
                   evidence_ids=['filing:1'], business_model=dict.fromkeys(BUSINESS_MODEL_SHAPE, '业务'))
    pending = {'symbol': SYMBOL, 'name': '公司', 'hotspot_ids': [hotspot['id']],
               'review': {'reason': '缺少订单确认'}, 'thesis': original}
    report = {'ok': True, 'data_identity': 'real', 'report_kind': 'selection', 'report_version': 3,
              'stocks': [], 'hotspots': [hotspot], 'supply_chains': original['supply_chains'],
              'pending_candidates': [pending], 'rejected_candidates': []}
    selection = SelectionReportPage(tmp_path)
    assert selection.render_report(report)
    page = selection.hotspot_tabs.widget(0)
    assert '订单放量带来利润' in page.analysis_text.toPlainText()
    assert '缺少订单确认' in page.candidates_text.toPlainText()
    assert '订单尚未体现' in page.candidates_text.toPlainText()
    row = {'symbol': SYMBOL, 'name': '公司', 'thesis': original,
           'thesis_assessment': {'status': 'PENDING', 'reason': '新订单待核实', 'evidence_ids': []}}
    prediction = {'ok': True, 'data_identity': 'real', 'stocks': [row]}
    monkeypatch.setattr(report_pages, 'pool_stocks', lambda *a, **kw: [row])
    monkeypatch.setattr(report_pages, 'latest_report', lambda *a: (tmp_path/'prediction.json', prediction))
    holding = HoldingReportPage(tmp_path)
    assert holding.load_latest()
    assert '订单尚未体现' in holding.business_text.toPlainText()
    assert '90' in holding.business_text.toPlainText()
    assert '核验新增订单' in holding.business_text.toPlainText()
    assert '新订单待核实' in holding.business_text.toPlainText()
    selection.close()
    holding.close()


@pytest.mark.parametrize('assessment_status', ['SUPPORTED', 'PENDING', 'INVALIDATED', 'LEGACY'])
def test_holding_report_and_forecast_archive_retain_original_hypothesis(tmp_path, monkeypatch, assessment_status):
    from dataclasses import replace
    from src.research import live_analysis
    from src.research.assembly import MockMarketRepository
    from src.research.evaluation.store import ForecastArchiveStore
    from src.research.thesis_store import archive_thesis
    snapshot = replace(MockMarketRepository().tracking_snapshot(
        as_of='2026-11-18', symbols=[SYMBOL], snapshot_id='fixture'), data_identity='real')
    info = {SYMBOL: {'name': '公司', 'company': {'name': '公司'}, 'events': [],
                    'last_bar_date': snapshot.bars[SYMBOL].dates[-1], 'missing_information': [], 'source': 'fixture'}}
    original = dict(archive_thesis(thesis(), tmp_path), publication_state='PUBLISHED')
    pool_row = {'symbol': SYMBOL, 'name': '公司', 'selection_reason': '业务证据', 'buy_flag':'watch'}
    if assessment_status != 'LEGACY':
        pool_row['thesis'] = original
    (tmp_path/'hold_stock.json').write_text(json.dumps({'hold_stocks': [pool_row]}))
    common = {'symbol': SYMBOL, 'conclusion': '研究', 'direction': 'NEUTRAL',
              'evidence_ids': ['company:'+SYMBOL], 'missing_information': []}
    roles = {role: {SYMBOL: dict(common)} for role in ('PRICE', 'EVENT', 'FLOW', 'RISK')}
    roles['PRICE'][SYMBOL].update(predicted_return_5d_pct=-3.0, forecast_range_5d_pct=[-5, 1],
        scenarios={'bull': [0, 1], 'base': [-3, 0], 'bear': [-5, -3]})
    for role in ('EVENT', 'RISK'):
        roles[role][SYMBOL]['thesis_assessment'] = {'status': assessment_status,
                'reason': '核验长期订单', 'evidence_ids': ['filing:1']}
    seen = []
    def research(agents, context, symbols, evidence_ids, mode):
        seen.append(context)
        return roles, []
    monkeypatch.setattr(live_analysis, '_research_roles', research)
    decision_inputs = []
    actual_engine = live_analysis.DecisionEngine()
    def decide(value):
        decision_inputs.append(value)
        return actual_engine.decide(value)
    monkeypatch.setattr(live_analysis, 'DecisionEngine', lambda: SimpleNamespace(decide=decide))
    report = live_analysis.run_live_analysis(SimpleNamespace(output_dir=str(tmp_path), as_of='2026-11-18',
        mode='hold', data_identity='real'), provider=SimpleNamespace(collect=lambda *a: (snapshot, info)),
        agents=SimpleNamespace(role_backends={}))
    assert report['ok'], report['errors']
    row = report['stocks'][0]
    record = ForecastArchiveStore(report['archive_db']).get(row['prediction_id'])
    assert decision_inputs[0].thesis.thesis_valid == (assessment_status == 'SUPPORTED')
    assert decision_inputs[0].thesis.invalidation_triggered == (assessment_status == 'INVALIDATED')
    if assessment_status == 'LEGACY':
        assert row['thesis'] is None
        assert row['thesis_assessment']['status'] == 'UNAVAILABLE'
        assert record.industry_thesis_ref == 'missing:industry-thesis:'+SYMBOL
        assert record.meta['industry_thesis_missing'] is True
    else:
        assert seen[0]['stocks'][SYMBOL]['thesis'] == original
        assert row['thesis'] == original
        assert row['thesis_assessment']['status'] == assessment_status
        assert record.industry_thesis_ref == original['thesis_ref']
        assert record.meta['industry_thesis_status'] == assessment_status
        daily = json.loads(next((tmp_path/SYMBOL).glob('*.json')).read_text())
        assert daily['stocks'][0]['thesis'] == original


def test_partial_archive_failure_never_claims_publication(tmp_path):
    from src.research.daily_reports import commit_selection_report
    selected = {'symbol': SYMBOL, 'name': '公司', 'selection_reason': '业务证据',
                'evidence_ids': ['filing:1'], 'thesis': thesis()}
    broken = thesis('PENDING')
    broken.pop('hypothesis')
    report = {'ok': True, 'data_identity': 'real', 'report_kind': 'selection', 'report_version': 3,
              'task_id': 't', 'snapshot_id': 's', 'as_of': '2026-11-20', 'stocks': [selected],
              'pending_candidates': [{'symbol': SYMBOL, 'thesis': broken}]}
    with pytest.raises(ValueError):
        commit_selection_report(report, tmp_path, outcome_path=tmp_path/'outcome.json')
    assert report['stocks'][0]['thesis']['publication_state'] == 'ARCHIVED_NOT_PUBLISHED'
    assert not (tmp_path/'hold_stock.json').exists()


def test_active_status_alone_cannot_bypass_review(tmp_path):
    from src.research.daily_reports import commit_selection_report
    unapproved = thesis()
    unapproved['review']['verdict'] = 'PENDING'
    report = {'ok': True, 'data_identity': 'real', 'report_kind': 'selection', 'report_version': 3,
              'task_id': 't', 'snapshot_id': 's', 'as_of': '2026-11-20',
              'stocks': [{'symbol': SYMBOL, 'name': '公司', 'selection_reason': '业务证据',
                          'evidence_ids': ['filing:1'], 'thesis': unapproved}]}
    with pytest.raises(ValueError, match='审核'):
        commit_selection_report(report, tmp_path, outcome_path=tmp_path/'outcome.json')
    assert not (tmp_path/'hold_stock.json').exists()


def test_selection_workflow_keeps_all_four_stage_outputs(tmp_path):
    from src.research.workflow import run_research_workflow
    candidate = {'symbol': SYMBOL, 'name': '公司', 'selection_reason': '业务证据',
                 'evidence_ids': ['filing:1'], 'thesis': thesis()}
    pending = dict(candidate, symbol='000002.SZ', thesis=dict(thesis('PENDING'), symbol='000002.SZ'))
    rejected = dict(candidate, symbol='000003.SZ', thesis=dict(thesis('REJECTED'), symbol='000003.SZ'))
    result = {'report_version': 3, 'selected_stocks': [candidate], 'hotspots': [],
              'supply_chains': candidate['thesis']['supply_chains'],
              'pending_candidates': [pending],
              'rejected_candidates': [rejected],
              'research_theses': [candidate['thesis'], pending['thesis'], rejected['thesis']],
              'market_summary': '真实供需研究', 'reviews': []}
    snapshot = {'data_identity': 'real', 'snapshot_id': 's', 'as_of': '2026-11-20',
                'market': {}, 'news': [], 'sources': []}
    report = run_research_workflow(SimpleNamespace(output_dir=str(tmp_path), mode='select',
        as_of='2026-11-20', data_identity='real'),
        market_provider=SimpleNamespace(collect=lambda *a: snapshot),
        selector=SimpleNamespace(select=lambda *a: result, role_backends={}))
    assert report['ok'], report['errors']
    assert report['completed_roles'] == ['HOTSPOT', 'INDUSTRY', 'COMPANY', 'SKEPTIC']
    assert report['selected_stocks'] == report['stocks']
    assert len(report['research_theses']) == 3
    assert report['pending_candidates'][0]['thesis']['thesis_ref']
    assert report['rejected_candidates'][0]['thesis']['thesis_ref']
    assert report['supply_chains'] == result['supply_chains']

    pool = json.loads((tmp_path/'hold_stock.json').read_text())['hold_stocks']
    assert {r['symbol'] for r in pool} == {SYMBOL, '000002.SZ'}
    added = next(r for r in pool if r['symbol'] == '000002.SZ')
    assert added['buy_flag'] == '' and added['selection_status'] == 'PENDING'
    assert added['thesis']['status'] == added['thesis']['review']['verdict'] == 'PENDING'
    assert added['selection_reason'] == '业务证据'
    from src.utils.hold_stock_io import holding_analysis_eligible
    from datetime import datetime, timedelta
    admitted_day = datetime.fromisoformat(added['first_selected_at']).date()
    next_day = admitted_day + timedelta(days=1)
    assert holding_analysis_eligible(added, admitted_day)
    assert not holding_analysis_eligible(added, next_day)
    assert holding_analysis_eligible(dict(added, buy_flag='watch'), next_day)


@pytest.mark.parametrize('api', ['daily', 'index_daily', 'adj_factor', 'daily_basic', 'base_stock'])
@pytest.mark.parametrize('status', ['SUPPORTED', 'INVALIDATED'])
def test_opaque_tushare_price_records_cannot_validate_business_thesis(tmp_path, api, status):
    from src.research.live_agents import LiveResearchAgents
    record = {'id': 'tushare:price-only', 'api': api, 'params': {'ts_code': SYMBOL},
              'ok': True, 'data_identity': 'real', 'as_of': '2026-11-20',
              'rows': [{'ts_code': SYMBOL, 'trade_date': '20261120', 'close': 10}]}
    row = {'symbol': SYMBOL, 'conclusion': '价格变化', 'direction': 'NEUTRAL',
           'evidence_ids': [record['id']], 'thesis_assessment': {
               'status': status, 'reason': '引用日线价格', 'evidence_ids': [record['id']]}}
    runtime = SimpleNamespace(execute=lambda *a, **kw: SimpleNamespace(
        status=SimpleNamespace(value='SUCCESS'), payload={'stocks': [row], 'supplemental_evidence': [record]}))
    agents = LiveResearchAgents(tmp_path, runtime=runtime)
    with pytest.raises(ValueError, match='业务|长期'):
        agents.run_role('RISK', context={'snapshot_id': 's', 'as_of': '2026-11-20',
            'stocks': {SYMBOL: {'thesis': thesis()}}}, symbols=[SYMBOL], evidence_ids={SYMBOL: set()})


def test_original_catalog_is_preserved_but_citations_are_company_and_cutoff_scoped():
    from src.research.live_analysis import _build_context
    from src.research.assembly import MockMarketRepository
    snapshot = MockMarketRepository().tracking_snapshot(as_of='2026-11-20', symbols=[SYMBOL], snapshot_id='s')
    snapshot = SimpleNamespace(snapshot_id='s', as_of='2026-11-20T12:00:00+08:00', bars=snapshot.bars)
    records = [
        {'id': 'own', 'api': 'announcement_text', 'params': {'ts_code': SYMBOL},
         'available_at': '2026-11-20T11:00:00+08:00', 'data_identity': 'real', 'ok': True},
        {'id': 'other', 'api': 'announcement_text', 'params': {'ts_code': '600519.SH'},
         'available_at': '2026-11-20T11:00:00+08:00', 'data_identity': 'real', 'ok': True},
        {'id': 'future', 'api': 'announcement_text', 'params': {'ts_code': SYMBOL},
         'available_at': '2026-11-20T13:00:00+08:00', 'data_identity': 'real', 'ok': True},
        {'id': 'future-row', 'api': 'announcement_text', 'params': {'ts_code': SYMBOL},
         'available_at': '2026-11-20T11:00:00+08:00', 'data_identity': 'real', 'ok': True,
         'rows': [{'ts_code': SYMBOL, 'published_at': '2026-11-21T09:00:00+08:00'}]},
        {'id': 'wrong-row', 'api': 'stock_company', 'params': {'ts_code': SYMBOL},
         'available_at': '2026-11-20T11:00:00+08:00', 'data_identity': 'real', 'ok': True,
         'rows': [{'ts_code': '600519.SH', 'main_business': 'other company'}]},
        {'id': 'unknown-time', 'api': 'stock_company', 'params': {'ts_code': SYMBOL},
         'data_identity': 'real', 'ok': True},
    ]
    original = dict(thesis(), evidence_catalog=records)
    context, allowed = _build_context(snapshot, {SYMBOL: {'name': '公司', 'company': {}, 'events': [],
        'last_bar_date': '2026-11-19', 'missing_information': []}}, {SYMBOL: {'thesis': original}})
    assert context['stocks'][SYMBOL]['thesis_evidence_catalog'] == records
    assert set(allowed[SYMBOL]) == {'bars:'+SYMBOL, 'own'}
    assert context['stocks'][SYMBOL]['business_evidence_ids'] == ['own']


def test_valid_scoped_business_disclosure_can_validate_thesis(tmp_path):
    from src.research.live_agents import LiveResearchAgents
    record = {'id': 'tushare:official-disclosure', 'api': 'announcement_text', 'params': {'ts_code': SYMBOL},
              'ok': True, 'data_identity': 'real', 'available_at': '2026-11-20T11:00:00+08:00',
              'rows': [{'ts_code': SYMBOL, 'text': '订单取消'}]}
    row = {'symbol': SYMBOL, 'conclusion': '订单取消', 'direction': 'NEUTRAL',
           'evidence_ids': [record['id']], 'thesis_assessment': {
               'status': 'INVALIDATED', 'reason': '订单取消披露', 'evidence_ids': [record['id']]}}
    agents = LiveResearchAgents(tmp_path, runtime=SimpleNamespace(execute=lambda *a, **kw: SimpleNamespace(
        status=SimpleNamespace(value='SUCCESS'), payload={'stocks': [row], 'supplemental_evidence': [record]})))
    result = agents.run_role('RISK', context={'snapshot_id': 's', 'as_of': '2026-11-20T12:00:00+08:00',
        'stocks': {SYMBOL: {'thesis': thesis()}}}, symbols=[SYMBOL], evidence_ids={SYMBOL: set()})
    assert result[SYMBOL]['thesis_assessment']['status'] == 'INVALIDATED'


def test_shared_evidence_scope_handles_non_pit_precision_and_relationship_sources():
    from src.research.evidence_scope import (evidence_available_at, filter_evidence_records,
                                             is_business_evidence)
    record = {'id': 'source', 'api': 'stock_company', 'params': {'ts_code': SYMBOL},
              'data_identity': 'real', 'ok': True, 'point_in_time': False,
              'available_at': '2026-11-20T11:00:00+08:00', 'collected_at': '2026-11-20T15:00:00+08:00'}
    assert not evidence_available_at(record, '2026-11-20T12:00:00+08:00')
    assert evidence_available_at(record, '2026-11-20')
    historic_disclosure = dict(record, api='announcement_text', point_in_time=True)
    assert evidence_available_at(historic_disclosure, '2026-11-20T12:00:00+08:00')
    other = dict(record, params={'ts_code': '600519.SH'})
    assert filter_evidence_records([other], SYMBOL, '2026-11-20') == []
    assert filter_evidence_records([other], SYMBOL, '2026-11-20', allow_cross_company=True) == [other]
    assert not is_business_evidence(other, SYMBOL)


@pytest.mark.parametrize('bad_company', [
    {'symbol': '600519.SH', 'main_business': '其他公司业务'},
    {'symbol': SYMBOL, 'main_business': '未来可得资料', 'available_at': '2026-11-21'},
])
def test_host_context_business_ids_also_respect_scope_and_cutoff(bad_company):
    from src.research.live_analysis import _build_context
    from src.research.assembly import MockMarketRepository
    snapshot = MockMarketRepository().tracking_snapshot(as_of='2026-11-20', symbols=[SYMBOL], snapshot_id='s')
    metadata = {SYMBOL: {'name': '公司', 'company': bad_company,
        'events': [{'symbol': '600519.SH', 'available_at': '2026-11-19', 'title': '别家公告'}],
        'last_bar_date': '2026-11-19', 'missing_information': []}}
    context, allowed = _build_context(snapshot, metadata)
    assert allowed[SYMBOL] == {'bars:'+SYMBOL}
    assert context['stocks'][SYMBOL]['business_evidence_ids'] == []


def test_shared_evidence_scope_accepts_closed_daily_at_exact_after_market_cutoff():
    from src.research.evidence_scope import evidence_available_at
    record = {'id': 'daily', 'api': 'daily', 'params': {'ts_code': SYMBOL}, 'data_identity': 'real',
              'as_of': '2026-11-20', 'collected_at': '2026-11-20T17:50:00+08:00',
              'rows': [{'ts_code': SYMBOL, 'trade_date': '20261120', 'close': 10}]}
    assert evidence_available_at(record, '2026-11-20T17:46:10+08:00')
    assert not evidence_available_at(record, '2026-11-20T14:59:59+08:00')
    financial = dict(record, api='fina_indicator', rows=[{'ts_code': SYMBOL, 'ann_date': '20261119'}])
    assert evidence_available_at(financial, '2026-11-20T17:46:10+08:00')
    company = dict(record, api='stock_company', rows=[{'ts_code': SYMBOL, 'main_business': 'current profile'}])
    assert not evidence_available_at(company, '2026-11-20T17:46:10+08:00')


@pytest.mark.parametrize('observation_fields', [
    {'observed_at': '2026-11-20T15:00:00+08:00'},
    {'observed_at': '2026-11-20T15:00:00+08:00', 'collected_at': '2026-11-20T11:00:00+08:00'},
    {'observed_at': '2026-11-20T11:00:00+08:00', 'collected_at': '2026-11-20T15:00:00+08:00'},
])
def test_current_profile_requires_both_actual_observation_times_before_cutoff(observation_fields):
    from src.research.evidence_scope import tracking_context_records
    company = dict(symbol=SYMBOL, main_business='当前资料', point_in_time=False, **observation_fields)
    assert tracking_context_records({'company': company}, SYMBOL, '2026-11-20T12:00:00+08:00') == []
    assert len(tracking_context_records({'company': company}, SYMBOL, '2026-11-20')) == 1


def test_tushare_company_observed_at_is_collection_clock_not_requested_as_of(monkeypatch):
    from datetime import datetime
    from src.research.tushare_data import TushareResearchClient
    from src.research.evidence_scope import tracking_context_records
    requested = datetime.fromisoformat('2026-11-20T12:00:00+08:00')
    observed = datetime.fromisoformat('2026-11-20T15:00:00+08:00')
    client = TushareResearchClient(token='fixture', clock=lambda: observed)
    monkeypatch.setattr(client, 'query', lambda api, *a: [{'ts_code': SYMBOL, 'name': '公司'}]
                        if api == 'stock_basic' else [])
    company = client.company(SYMBOL, requested, requested, {}, [])
    assert company['observed_at'] == observed.isoformat()
    assert company['observed_at'] != requested.isoformat()
    assert tracking_context_records({'company': company}, SYMBOL, requested.isoformat()) == []
