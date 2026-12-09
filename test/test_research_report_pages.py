import json
import os
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import pytest
from PyQt6.QtWidgets import QApplication, QPushButton


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def business():
    return dict(production='生产产品', upstream='上游原料', downstream='下游需求', profit_model='盈利来源')


def selection():
    return dict(ok=True, data_identity='real', report_kind='selection', task_id='select',
        as_of='2026-11-20', generated_at='2026-11-20T16:00:00+08:00', market_summary='大盘观察',
        hotspots=[dict(id=f'h{i}',name=f'热点{i}',heat_reason='需求催化',business_model=business(),
                       evidence_ids=['news:1'],selected_symbols=['000001.SZ'] if i==0 else []) for i in range(3)],
        stocks=[dict(symbol='000001.SZ',name='平安银行',selection_reason='入选原因',next_stage_catalyst='下一阶段催化')])


def prediction(day, reason):
    return dict(ok=True,data_identity='real',report_kind='prediction',task_id=f'p{day}',
        generated_at=f'2026-11-{day}T16:00:00+08:00',as_of=f'2026-11-{day}',
        stocks=[dict(symbol='000001.SZ',name='平安银行',business_model=business(),
            predicted_return_5d_pct=-1,forecast_range_5d_pct=[-4,3],prediction_reason=reason,
            last_bar_date=f'2026-11-{day}',reference_close=10,decision='REVIEW_REQUIRED')])


def test_navigation_opens_reports_without_launch_and_no_full_button(app,tmp_path):
    from src.qt.main_window import MainWindow
    window=MainWindow(output_dir=tmp_path,settings_path=tmp_path/'agents.json')
    try:
        assert '股票分析' not in window.PAGE_NAMES
        assert {'选股分析','持股分析','运行日志'} <= set(window.PAGE_NAMES)
        assert all('全分析' not in button.text() for button in window.findChildren(QPushButton))
        with patch.object(window.analysis_widget.controller,'start') as start:
            for label in ('选股分析','持股分析','运行日志'):
                index=window.PAGE_NAMES.index(label)
                window.nav_buttons[index].click()
                assert window.stacked_widget.currentIndex()==index
            start.assert_not_called()
            window.selection_page.start_button.click()
            assert start.call_args.args[0]=='select'
            window.hold_analysis_page.start_button.click()
            assert start.call_args.args[0]=='hold'
        window.analysis_widget.append_output('实际运行日志\n')
        assert '实际运行日志' in window.analysis_widget.output_text.toPlainText()
    finally:window.close()


def test_selection_hides_hotspots_without_associated_stocks(app,tmp_path):
    from src.qt.report_pages import SelectionReportPage
    page=SelectionReportPage(tmp_path)
    try:
        page.render_report(selection())
        assert page.hotspot_tabs.count()==1
        for i in range(1):
            widget=page.hotspot_tabs.widget(i)
            assert '上游原料' in widget.analysis_text.toPlainText()
            assert '下游需求' in widget.analysis_text.toPlainText()
        assert '下一阶段催化' in page.hotspot_tabs.widget(0).candidates_text.toPlainText()
        legacy=selection();legacy.pop('hotspots')
        page.render_report(legacy)
        assert page.hotspot_tabs.count()==0
        assert '未包含热点分组' in page.empty_label.text()
        assert '入选原因' in page.legacy_text.toPlainText()
    finally:page.close()


def test_holding_selects_latest_per_stock_and_separates_two_sections(app,tmp_path):
    from src.qt.report_pages import HoldingReportPage
    (tmp_path/'hold_stock.json').write_text(json.dumps({'hold_stocks':[
        {'symbol':'000001.SZ','name':'平安银行','buy_flag':'watch'},{'symbol':'600519.SH','name':'贵州茅台','buy_flag':'watch'}]}))
    directory=tmp_path/'000001.SZ';directory.mkdir()
    for day in ('19','20'):(directory/f'2026-11-{day}.json').write_text(json.dumps(prediction(day,f'理由{day}')))
    # Aggregate mtime must not outrank the newer per-stock report.
    (tmp_path/'full_analysis.json').write_text(json.dumps(prediction('19','旧理由')))
    page=HoldingReportPage(tmp_path)
    try:
        page.load_latest()
        assert page.stock_list.count()==2
        assert page.stock_list.item(0).text().startswith('600519.SH')
        page.stock_list.setCurrentRow(1)
        assert '上游原料' in page.business_text.toPlainText()
        assert '理由20' in page.prediction_text.toPlainText()
        assert '9.90 元' in page.prediction_text.toPlainText()
        assert '9.60 ～ 10.30 元' in page.prediction_text.toPlainText()
        assert '旧理由' not in page.prediction_text.toPlainText()
        page.stock_list.setCurrentRow(0)
        assert '暂无' in page.prediction_text.toPlainText()
        assert '理由20' not in page.prediction_text.toPlainText()
    finally:page.close()


def test_report_text_is_escaped_and_never_executed_as_html(app,tmp_path):
    from src.qt.report_pages import SelectionReportPage
    report=selection();report['hotspots'][0]['heat_reason']='<img src="file:///secret">'
    page=SelectionReportPage(tmp_path)
    try:
        page.render_report(report)
        assert '<img src="file:///secret">' in page.hotspot_tabs.widget(0).analysis_text.toPlainText()
    finally:page.close()


def test_invalid_latest_hotspot_report_is_skipped(app, tmp_path):
    from src.qt.report_pages import SelectionReportPage
    directory = tmp_path/'大盘'
    directory.mkdir()
    valid = selection()
    (directory/'2026-11-19.json').write_text(json.dumps(valid))
    broken = selection()
    broken['generated_at'] = '2026-11-20T17:00:00+08:00'
    broken['hotspots'] = [None]
    (directory/'2026-11-20.json').write_text(json.dumps(broken))
    page = SelectionReportPage(tmp_path)
    try:
        assert page.load_latest()
        assert page.current_report_path.name == '2026-11-19.json'
        assert page.hotspot_tabs.count() == 1
    finally:
        page.close()


def test_same_run_prefers_stock_daily_report_with_role_details(app, tmp_path):
    from src.qt.report_pages import HoldingReportPage
    (tmp_path/'hold_stock.json').write_text(json.dumps({'hold_stocks':[{'symbol':'000001.SZ','buy_flag':'watch'}]}))
    report = prediction('20', '')
    report['role_reports'] = {'PRICE':{'000001.SZ':{'conclusion':'原始价格研究理由'}}}
    directory = tmp_path/'000001.SZ'; directory.mkdir()
    (directory/'2026-11-20.json').write_text(json.dumps(report))
    report.pop('role_reports')
    (tmp_path/'full_analysis.json').write_text(json.dumps(report))
    page = HoldingReportPage(tmp_path)
    try:
        page.load_latest()
        assert page.current_report_path.parent == directory
        assert '原始价格研究理由' in page.prediction_text.toPlainText()
    finally:
        page.close()


def test_latest_report_treats_legacy_naive_timestamp_as_shanghai(tmp_path):
    from src.qt.report_repository import latest_report
    older = prediction('20', 'older')
    older['generated_at'] = '2026-11-20T14:00:00'
    newer = prediction('20', 'newer')
    newer['generated_at'] = '2026-11-20T15:00:00+08:00'
    directory = tmp_path/'000001.SZ'; directory.mkdir()
    (directory/'2026-11-20.json').write_text(json.dumps(newer))
    (tmp_path/'full_analysis.json').write_text(json.dumps(older))
    _, report = latest_report(tmp_path, 'prediction', '000001.SZ')
    assert report['stocks'][0]['prediction_reason'] == 'newer'


def test_pending_candidates_show_host_gate_reasons_even_after_model_approval(app, tmp_path):
    from src.qt.report_pages import SelectionReportPage
    report = selection()
    report['report_version'] = 3
    report['stocks'] = []
    for hotspot in report['hotspots']:
        hotspot['selected_symbols'] = []
    report['pending_candidates'] = [{
        'symbol': '000001.SZ', 'name': '平安银行', 'hotspot_ids': ['h0'],
        'review': {'reason': '模型判断可以通过', 'verdict': 'PENDING', 'requested_verdict': 'APPROVE',
                   'gate_reasons': ['缺少多期价格与业务证据对比', 'timing 检查为 UNKNOWN']},
    }]
    page = SelectionReportPage(tmp_path)
    try:
        page.render_report(report)
        content = page.hotspot_tabs.widget(0).candidates_text.toPlainText()
        assert '待验证的原因' in content
        assert '缺少多期价格与业务证据对比' in content
        assert '证据时序检查为 未知' in content
    finally:
        page.close()


def test_thesis_display_names_exposure_claim_kinds_and_verification_fields_in_chinese(app):
    from src.qt.report_pages import browser, thesis_html
    record = {
        'hypothesis': '订单传导到利润', 'status': 'PENDING',
        'business_exposure': {'revenue_pct': 25, 'profit_pct': None, 'basis': '2025年分部披露',
                              'evidence_ids': ['filing:PARTLY_PRICED']},
        'expectation_gap': {'status': 'PARTLY_PRICED', 'analysis': '部分价格反应',
                            'price_evidence_ids': ['daily:1'], 'business_evidence_ids': ['filing:1']},
        'catalyst_horizon_days': [30, 90],
        'verification_plan': [{'indicator': '新增订单', 'expected_change': '同比上升',
                               'check_after_days': 30, 'evidence_ids': ['filing:1']}],
        'key_claims': [{'id': 'claim:1', 'claim': '分部已披露收入', 'kind': 'FACT',
                        'critical': True, 'evidence_ids': ['filing:1']},
                       {'id': 'claim:2', 'claim': '订单增长有望推动利润', 'kind': 'INFERENCE',
                        'critical': True, 'evidence_ids': ['filing:1']}],
        'invalidation_conditions': ['订单取消'],
    }
    view = browser()
    try:
        view.setHtml(thesis_html(record))
        content = view.toPlainText()
        for label in ('业务收入与利润暴露度', '收入占比（%）：25', '利润占比（%）：未知',
                      '关键事实与推断', '类型：事实', '类型：推断', '部分已定价',
                      '复核等待天数：30', '30～90 天', 'filing:PARTLY_PRICED', 'claim:1', 'daily:1'):
            assert label in content
        for field in ('revenue_pct', 'profit_pct', 'PARTLY_PRICED；', 'check_after_days', 'INFERENCE', 'critical'):
            assert field not in content
    finally:
        view.close()


def test_thesis_keeps_original_claim_with_contradiction_review_and_counter_evidence(app):
    from src.qt.report_pages import browser, thesis_html
    original = {'hypothesis': '需求改善有望带动利润', 'status': 'REJECTED',
        'key_claims': [{'id': 'claim:1', 'claim': '新订单已全面放量', 'kind': 'FACT',
                        'critical': True, 'evidence_ids': ['filing:original']}],
        'review': {'verdict': 'REJECT', 'claim_reviews': [
            {'claim_id': 'claim:1', 'status': 'CONTRADICTED', 'reason': '公司披露仅试点订单，尚未规模放量',
             'evidence_ids': ['filing:counter']},
            {'claim_id': 'claim:2', 'status': 'UNVERIFIED', 'reason': '缺少新增订单金额', 'evidence_ids': []}],
            'counter_evidence': [{'claim': '试点尚未形成稳定收入，利润兑现仍有风险',
                                  'evidence_ids': ['filing:counter']}]}}
    view = browser()
    try:
        view.setHtml(thesis_html(original))
        content = view.toPlainText()
        for expected in ('新订单已全面放量', '逐条反证审核', '主张编号：claim:1', '状态：存在反证',
                         '公司披露仅试点订单，尚未规模放量', '状态：尚未核实', '缺少新增订单金额',
                         '反向证据与风险', '试点尚未形成稳定收入，利润兑现仍有风险',
                         'filing:original', 'filing:counter'):
            assert expected in content
        assert 'CONTRADICTED' not in content
        assert 'UNVERIFIED' not in content
    finally:
        view.close()


def test_host_rejection_is_distinct_from_original_agent_pending_and_graph_is_provisional(app):
    from src.qt.report_pages import browser, candidate_html, supply_chain_html
    row = {'symbol': '688005.SH', 'name': '容百科技', 'review': {
        'verdict': 'REJECT', 'requested_verdict': 'PENDING', 'reason': '整体 PENDING，等待补充验证',
        'gate_reasons': ['关键主张 c5 为 CONTRADICTED']}}
    view = browser()
    try:
        view.setHtml(candidate_html(row, '未通过'))
        content = view.toPlainText()
        assert '最终准入结论\n未通过' in content
        assert '智能体原建议\n待验证' in content
        assert '未通过的原因' in content
        assert '关键主张 c5 为 存在反证' in content
        assert '整体 PENDING，等待补充验证' in content
        assert '暂缓入池的原因' not in content
        row['review']['requested_verdict'] = 'REJECT'
        view.setHtml(candidate_html(row, '未通过'))
        assert '智能体原建议' not in view.toPlainText()
        view.setHtml(supply_chain_html([{'nodes': [], 'edges': []}]))
        content = view.toPlainText()
        assert '产业推演，部分关系待核验' in content
        assert '为产业角色判断，最终入池以反证及校验为准' in content
    finally:
        view.close()


def test_observation_priority_and_uncertainty_display_without_buy_signal(app):
    from src.qt.report_pages import browser, thesis_html
    record = {'hypothesis': '设备需求可能传导', 'status': 'ACTIVE',
              'tracking_priority': 'LOW',
              'observation_notes': ['市场预期差尚未核实', '催化兑现窗口未知，按验证计划持续观察'],
              'catalyst_horizon_days': None}
    view = browser()
    try:
        view.setHtml(thesis_html(record))
        content=view.toPlainText()
        assert '观察优先级' in content and '较低' in content
        assert '市场预期差尚未核实' in content
        assert '催化兑现窗口未知' in content
        assert '允许持续观察，不代表买入' in content
        assert '未知 天' not in content
    finally:
        view.close()


def test_selection_markdown_preserves_observation_notes():
    from src.research.report_narratives import narrative_markdown
    report=selection()
    report['stocks'][0].update(tracking_priority='LOW',observation_notes=['市场预期差尚未核实'])
    content='\n'.join(narrative_markdown(report))
    assert '观察优先级：较低' in content
    assert '市场预期差尚未核实' in content
    assert '不代表买入' in content


def test_selection_page_omits_pool_counts_from_research_process(app,tmp_path):
    from src.qt.report_pages import SelectionReportPage
    report=selection()
    report.update(stocks=[],tracking_pool_count=2,newly_added_count=0,reselected_count=0,retained_count=2)
    for hotspot in report['hotspots']:
        hotspot['selected_symbols']=[]
    page=SelectionReportPage(tmp_path)
    try:
        page.render_report(report)
        content=page.market_text.toPlainText()
        assert '本轮观察结果' not in content
        assert '本轮入选' not in content
        assert '持续跟踪池' not in content
        assert '当前注意力概览' in content
    finally:
        page.close()


def test_pending_admission_shows_once_with_gaps_and_holding_badge(app, tmp_path):
    from src.qt.report_pages import SelectionReportPage, HoldingReportPage
    report = selection()
    row = report['stocks'][0]
    row.update(selection_status='PENDING', buy_flag='watch', hotspot_ids=['h0'],
               review={'verdict':'PENDING', 'gate_reasons':['业务占比尚待核验']})
    report['pending_candidates'] = [dict(row)]
    page = SelectionReportPage(tmp_path)
    holding = None
    try:
        page.render_report(report)
        content = page.hotspot_tabs.widget(0).candidates_text.toPlainText()
        assert '今日新增 · 待验证' in content
        assert '业务占比尚待核验' in content
        assert content.count('为什么选择') == 1
        (tmp_path/'hold_stock.json').write_text(json.dumps({'hold_stocks':[row]}))
        holding = HoldingReportPage(tmp_path)
        holding.load_latest()
        assert '待验证' in holding.stock_list.item(0).text()
        assert set(holding.row_actions[row['symbol']]) == {'buy'}
    finally:
        page.close()
        if holding: holding.close()
