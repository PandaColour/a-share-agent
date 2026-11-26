import json
import os
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import pytest
from PyQt6.QtWidgets import QApplication
from PyQt6.QtGui import QImage
from PyQt6.QtCore import Qt
from src.qt.holding_report import holding_html, safe_chart_path, pool_category, HoldingBrowser


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def stock():
    return {'symbol':'000001.SZ', 'name':'银行', 'decision':'REVIEW_REQUIRED',
            'predicted_return_5d_pct':1, 'last_bar_date':'2026-11-20', 'reference_close':10,
            'business_model':{'production':'金融服务', 'profit_model':'息差'},
            'holding_analysis':{'version':2, 'provenance':{'category':'BOUGHT', 'entered_at':'2026-11-19',
                'hotspot_roles':[{'hotspot_name':'金融', 'side':'PRODUCTION'}]},
            'past_performance':{}, 'coverage':{}, 'quantitative':{'anchor':{'date':'2026-11-20','price':10}},
            'research':{'EVENT':{'production_state':'供给状态', 'consumption_state':'需求状态',
                    'hotspot_activation':{'status':'STARTING','reason':'需求证据','evidence_ids':['news:1']}},
                'FLOW':{'financial_events_analysis':'大宗成交待核验', 'sentiment_price':{
                    'status':'INSUFFICIENT','optimism':'乐观样本','pessimism':'悲观样本','relationship':'无法认定因果'}},
                'PRICE':{}, 'RISK':{}},
            'week':{'horizon_sessions':5,'predicted_return_pct':1,'range_pct':[-2,3], 'reason':'一周理由'},
            'month':{'horizon_sessions':20,'predicted_return_pct':None,'range_pct':None,'reason':'月度证据不足'},
            'evidence_catalog':[{'id':'news:1','kind':'news', 'title':'<img src="file:///secret">',
                    'url':'https://example.org/news'}, {'id':'evil','url':'file:///secret'}]}}


def test_render_contract_has_four_columns_and_evidence_without_html_execution(app):
    browser = HoldingBrowser()
    browser.show_report(holding_html(stock()))
    plain = browser.toPlainText()
    for phrase in ('已买入','2026-11-19','金融','生产端','供给状态','需求状态','正在启动',
                   '大宗成交待核验','乐观样本','悲观样本','过去表现','当下状态','一周预测','一月预测',
                   '+1.00%','月度证据不足','news:1','<img src="file:///secret">'):
        assert phrase in plain
    html = holding_html(stock())
    assert 'href="https://example.org/news"' in html
    assert 'href="file:' not in html
    assert "{'" not in plain


def test_chart_paths_block_external_arbitrary_and_symlink_files(app,tmp_path):
    root = tmp_path/'out'; root.mkdir()
    inside = root/'chart.png'
    image = QImage(20,10,QImage.Format.Format_RGB32); image.fill(0); image.save(str(inside))
    outside = tmp_path/'outside.png'; image.save(str(outside))
    (root/'link.png').symlink_to(outside)
    assert safe_chart_path(str(inside),root) == inside
    for invalid in (str(outside),str(root/'link.png'),'https://example.org/x.png','chart.png'):
        assert safe_chart_path(invalid,root) is None
    browser = HoldingBrowser(); browser.resize(600,400)
    browser.show_report('first',inside)
    assert not browser._chart.isNull()
    assert '未来模型情景' in browser.toPlainText()
    browser.clear(); browser.show_report('next')
    assert browser._chart.isNull()
    assert 'first' not in browser.toPlainText()
    assert 'holding-chart' not in browser.toHtml()


def test_pool_category_preserves_observing_and_buy_priority(tmp_path):
    from src.qt.report_repository import pool_stocks
    row = {'symbol':'000001.SZ','buy_flag':'buy','first_selected_at':'2026-11-21','entry_origin':{'thesis_ref':'first'}}
    (tmp_path/'hold_stock.json').write_text(json.dumps({'hold_stocks':[row]}))
    assert pool_stocks(tmp_path)[0]['entry_origin'] == row['entry_origin']
    assert pool_category(row,'2026-11-21') == 'BOUGHT'
    assert pool_category({'buy_flag':'watch','first_selected_at':'2026-11-21'},'2026-11-21') == 'NEW_TODAY'
    assert pool_category({'buy_flag':'watch','first_selected_at':'2026-11-20'},'2026-11-21') == 'WATCHING'


def test_page_structured_legacy_empty_and_new_failure(app,tmp_path):
    from src.qt.report_pages import HoldingReportPage
    report = {'ok':True,'data_identity':'real','report_kind':'prediction','task_id':'p1',
              'generated_at':'2026-11-20T16:00:00+08:00','as_of':'2026-11-20', 'stocks':[stock()]}
    (tmp_path/'hold_stock.json').write_text(json.dumps({'hold_stocks':[{'symbol':'000001.SZ','buy_flag':'watch'},{'symbol':'600519.SH','buy_flag':'watch'}]}))
    directory = tmp_path/'000001.SZ'; directory.mkdir()
    file = directory/'2026-11-20.json'; file.write_text(json.dumps(report))
    (tmp_path/'holding_progress.json').write_text(json.dumps({'status':'PARTIAL',
        'started_at':'2026-11-21T16:00:00+08:00','requested_symbols':['000001.SZ'],
        'stock_runs':{'000001.SZ':{'ok':False,'errors':['failure']}}}))
    page = HoldingReportPage(tmp_path)
    def select(symbol):
        for index in range(page.stock_list.count()):
            if page.stock_list.item(index).data(Qt.ItemDataRole.UserRole) == symbol:
                page.stock_list.setCurrentRow(index)
                return
        raise AssertionError(f'missing stock: {symbol}')
    try:
        assert page.load_latest()
        select('000001.SZ')
        assert page.prediction_group.isHidden()
        assert '最新分析失败' in page.source_label.text()
        assert '一月预测' in page.business_text.toPlainText()
        select('600519.SH')
        assert '暂无' in page.business_text.toPlainText()
        assert '一月预测' not in page.business_text.toPlainText()
        report['stocks'][0].pop('holding_analysis')
        report['stocks'][0].update(predicted_return_5d_pct=2,forecast_range_5d_pct=[-1,4],prediction_reason='历史理由')
        file.write_text(json.dumps(report))
        select('000001.SZ')
        assert not page.prediction_group.isHidden()
        assert '历史理由' in page.prediction_text.toPlainText()
        assert '金融服务' in page.business_text.toPlainText()
    finally:
        page.close()


def test_render_guard_prevents_nested_qt_resize_document_duplication(app):
    browser = HoldingBrowser()
    calls = []
    original = browser._render_document
    def nested():
        calls.append(1)
        browser._render()  # Qt can resize the viewport while laying out the document.
        original()
    browser._render_document = nested
    browser.show_report(holding_html(stock()))
    assert len(calls) == 1
    assert browser.toPlainText().count('表现与展望') == 1


def stock_with_conclusion(label='下探等待', position='LOW', trend='NO_UPTREND'):
    row = stock()
    final = {'label':label, 'reason':'综合生产消费与价格信号 <script>测试</script>',
             'price_position':position, 'position_reason':'相对60日价格区间',
             'trend_signal':trend, 'trend_reason':'量价信号与时间依据',
             'risk_reason':'订单兑现仍有不确定性', 'evidence_ids':['bars:000001.SZ'],
             'change_conditions':['确认突破后复核']}
    row['holding_analysis'].update(version=3, final_conclusion=final, chart_path='')
    row['holding_analysis']['research']['PRICE'].update(final_conclusion=final,
                                                        evidence_ids=final['evidence_ids'])
    return row


@pytest.mark.parametrize('label,position,trend', [
    ('下探等待','LOW','NO_UPTREND'), ('上升买入','LOW','RISING'), ('高点卖出','HIGH','PEAK_REVERSAL')])
def test_new_conclusion_published_and_displayed_without_mapping_return_sign(app,tmp_path,label,position,trend):
    from src.research.desktop_report import validate_report
    from src.research.run_summary import write_summary
    from src.qt.report_pages import HoldingReportPage
    row = stock_with_conclusion(label,position,trend)
    row.update(monitor=True)
    # All three cases deliberately have the same positive weekly point forecast.
    report = {'ok':True,'data_identity':'real','report_kind':'prediction',
              'generated_at':'2026-11-21T16:00:00+08:00','as_of':'2026-11-21','stocks':[row]}
    validate_report(report)
    write_summary(report,tmp_path)
    markdown = (tmp_path/'full_analysis.md').read_text()
    assert f'### 最终结论：{label}' in markdown
    assert '改变结论的条件：确认突破后复核' in markdown
    directory = tmp_path/'000001.SZ'; directory.mkdir()
    (directory/'2026-11-21.json').write_text(json.dumps(report))
    (tmp_path/'hold_stock.json').write_text(json.dumps({'hold_stocks':[{'symbol':'000001.SZ','buy_flag':'watch'}]}))
    page = HoldingReportPage(tmp_path)
    try:
        assert page.load_latest()
        text = page.business_text.toPlainText()
        assert text.count('最终结论：'+label) == 1
        assert '确认突破后复核' in text and '量价信号与时间依据' in text
        assert text.index('最终结论：'+label) < text.index('表现与展望')
        assert '<script>测试</script>' in text
        assert '<script>测试</script>' not in page.business_text.toHtml()
        assert page.prediction_group.isHidden()
    finally:
        page.close()


def test_new_report_requires_consistent_final_conclusion_but_old_report_stays_readable(app):
    from copy import deepcopy
    from src.research.holding_contracts import validate_holding_result
    row = stock_with_conclusion()
    row['holding_analysis'].pop('final_conclusion')
    with pytest.raises(ValueError, match='final_conclusion'):
        validate_holding_result(row)
    row = stock_with_conclusion()
    row['holding_analysis']['final_conclusion'] = deepcopy(row['holding_analysis']['final_conclusion'])
    row['holding_analysis']['final_conclusion']['reason'] = '另一个未经审核的理由'
    with pytest.raises(ValueError, match='不一致'):
        validate_holding_result(row)
    old = stock()
    validate_holding_result(old)
    html = holding_html(old)
    assert '历史报告未生成三态结论，请重新分析' in html
    assert '最终结论：' not in html
