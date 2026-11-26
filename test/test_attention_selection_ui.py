import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PyQt6.QtWidgets import QApplication
from src.qt.report_pages import SelectionReportPage
from test_industrial_selection import payloads,run_selector
from test_attention_selection import scenario


def test_selection_shows_three_columns_then_stock_side_reason_and_quarter(tmp_path):
    app=QApplication.instance() or QApplication([])
    values=payloads();scenario(values)
    result,_=run_selector(tmp_path/'run',values)
    report=dict(result,ok=True,data_identity='real',report_kind='selection',stocks=result['selected_stocks'],
                as_of='2026-11-20',generated_at='2026-11-20T18:00:00+08:00',
                news=[{'id':'news:1','title':'终端扩产报道','source':'财经来源','published_at':'2026-11-20T10:00:00+08:00'}])
    page=SelectionReportPage(tmp_path)
    try:
        page.render_report(report)
        assert '本轮观察结果' not in page.market_text.toPlainText()
        assert '本轮入选' not in page.market_text.toPlainText()
        view=page.hotspot_tabs.widget(0)
        process=view.analysis_text.toPlainText()
        assert all(label in process for label in ('生产输入','当前热点','消费输出','下一阶段热点推演','预算落地','终端扩产报道'))
        cards=view.candidates_text.toPlainText()
        assert '终端扩产 · 生产端' in cards
        assert cards.index('终端扩产 · 生产端') < cards.index('为什么选择')
        assert '未来一个季度' in cards and '2027-02-20' in cards
        assert '8.33' in cards and '12.25' in cards
    finally:page.close()


def test_legacy_selection_does_not_invent_new_attention_or_quarter(tmp_path):
    app=QApplication.instance() or QApplication([])
    from test_research_report_pages import selection
    page=SelectionReportPage(tmp_path)
    try:
        page.render_report(selection())
        body=page.hotspot_tabs.widget(0).candidates_text.toPlainText()
        assert '旧报告未提供季度情景' in body
        assert '旧报告未提供热点端归属' in body
        assert '本轮观察结果' not in page.market_text.toPlainText()
    finally:page.close()
