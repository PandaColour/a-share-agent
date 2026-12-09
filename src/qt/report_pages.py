"""Report-first navigation: market hotspots and per-stock business/forecast views."""
from html import escape
import json
from datetime import datetime
import math
import re
from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal, QDate, QTimer
from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QTabWidget, QTextBrowser, QGroupBox, QListWidget, QListWidgetItem, QSplitter,
    QDialog, QDialogButtonBox, QFormLayout, QLineEdit, QDateEdit, QMessageBox, QStyledItemDelegate)

from src.qt.report_repository import latest_report, pool_stocks
from src.qt.holding_report import HoldingBrowser, holding_html, safe_chart_path, pool_category, LABELS
from src.qt.research_results_widget import DECISION_LABELS
from src.research.desktop_report import validate_report
from src.qt.selection_process import attention_table_html, selection_card_html
from src.qt.market_attention_view import MarketAttentionView, background_html, evidence_details_html, topic_html
from src.research.report_attention_context import attention_evidence_catalog, attention_topics_by_id, cited_evidence_ids
from src.utils.app_config import get_output_dir
from src.utils.hold_stock_io import set_stock_tracking_status, normalize_buy_flag, add_manual_stock, _shanghai_datetime
from src.qt.watch_point import record_watch_point
from src.qt.manual_stock import StockLookupDialog


def text(value):
    return escape(str(value or '资料不足')).replace('\n', '<br>')


def section(title, value):
    return f'<h3>{text(title)}</h3><p>{text(value)}</p>'


def business_html(model):
    if not isinstance(model, dict) or not model:
        return '<p>历史报告未包含结构化商业模式，请重新运行分析。</p>'
    return ''.join(section(title, model.get(key)) for key, title in (
        ('production','生产与核心能力'), ('upstream','上游生产与供应'),
        ('downstream','下游消费与需求'), ('profit_model','收入与利润逻辑')))


RESEARCH_FIELD_LABELS = {
    'status': '状态', 'analysis': '分析依据', 'summary': '摘要', 'basis': '测算依据',
    'revenue_pct': '收入占比（%）', 'profit_pct': '利润占比（%）',
    'revenue_share': '收入占比', 'profit_share': '利润占比',
    'evidence_ids': '证据引用', 'price_evidence_ids': '价格证据',
    'business_evidence_ids': '业务证据', 'indicator': '观测指标',
    'expected_change': '预期变化与阈值', 'check_after_days': '复核等待天数',
    'id': '编号', 'claim_id': '主张编号', 'claim': '主张', 'kind': '类型',
    'critical': '关键主张', 'reason': '依据', 'value': '数值', 'unit': '单位',
    'confidence': '证据把握程度', 'observables': '验证指标', 'constraints': '传导约束',
    'missing_information': '资料缺口', 'required_followup': '待补充核验',
    'gate_reasons': '待验证的原因', 'requested_verdict': '模型审核意见',
    'verdict': '最终审核结果', 'business_link': '公司业务关联',
    'transmission': '供需传导', 'expectation_gap': '预期差', 'timing': '证据时序',
    'tracking_priority': '观察优先级', 'observation_notes': '观察中的待验证事项',
    'company_roles': '公司所处环节', 'evidence_quality': '证据质量',
    'published_at': '公开时间', 'available_at': '可得时间', 'source': '来源',
    'source_url': '来源地址', 'catalyst_horizon_days': '催化兑现天数',
    'transmission_days': '传导天数', 'hypothesis': '投资假设',
}
RESEARCH_ENUM_LABELS = {
    'ACTIVE': '审核通过', 'PENDING': '待验证', 'REJECTED': '未通过',
    'SUPPORTED': '证据支持', 'INVALIDATED': '已触发失效', 'UNAVAILABLE': '资料不足，无法验证',
    'UNKNOWN': '未知', 'UNVERIFIED': '尚未核实', 'CONTRADICTED': '存在反证',
    'UNDERPRICED': '尚未充分定价', 'PARTLY_PRICED': '部分已定价', 'PRICED_IN': '已充分定价',
    'FACT': '事实', 'INFERENCE': '推断', 'HYPOTHESIS': '待验证假设',
    'APPROVE': '审核通过', 'REJECT': '未通过', 'PASS': '通过', 'FAIL': '未通过',
    'REAL_DEMAND': '实际需求', 'SUPPLY_CHANGE': '供给变化', 'CAPEX': '资本开支',
    'POLICY': '政策变化', 'FINANCIAL_EVENT': '财务事件', 'SPECULATION': '交易炒作',
    'DEMAND': '需求', 'PRODUCTION': '生产', 'INPUT': '投入', 'CONSUMPTION': '消费',
    'producer': '生产者', 'consumer': '消费者', 'service_provider': '服务提供者',
    'low': '低', 'medium': '中', 'high': '高',
    'NORMAL': '常规', 'LOW': '较低',
}
_ENUM_PATTERN = re.compile(r'(?<![\w:./-])(?:' + '|'.join(RESEARCH_ENUM_LABELS) + r')(?![\w:./-])')


def research_value(value, field=None):
    if value is None:
        return '未知'
    # IDs and source URLs retain their exact spelling for audit/retrieval.
    if field in {'id', 'claim_id', 'symbol', 'source_url'} or (field or '').endswith('evidence_ids'):
        return '、'.join(map(str, value)) if isinstance(value, list) else str(value)
    if isinstance(value, dict):
        return '；'.join(f'{RESEARCH_FIELD_LABELS.get(key, key)}：{research_value(item, key)}'
                        for key, item in value.items()) or '未提供'
    if isinstance(value, list):
        if field in {'catalyst_horizon_days', 'transmission_days'} and len(value) == 2:
            return '～'.join(research_value(item) for item in value)
        return '；'.join(research_value(item, field) for item in value) or '未提供'
    if isinstance(value, bool):
        return '是' if value else '否'
    rendered = str(value)
    for key in ('business_link', 'transmission', 'expectation_gap', 'timing'):
        rendered = rendered.replace(f'{key} 检查为 ', f'{RESEARCH_FIELD_LABELS[key]}检查为 ')
    return _ENUM_PATTERN.sub(lambda match: RESEARCH_ENUM_LABELS[match.group()], rendered)


def thesis_html(thesis, assessment=None):
    if not isinstance(thesis, dict):
        return section('长期投资假设', '旧股票池缺少原始投资假设，长期有效性未知。')
    state = (assessment or {}).get('status', thesis.get('status', 'UNKNOWN'))
    labels = {'ACTIVE': '审核通过', 'PENDING': '待验证', 'REJECTED': '未通过',
              'SUPPORTED': '证据支持', 'INVALIDATED': '已触发失效',
              'UNAVAILABLE': '资料不足，无法验证', 'UNKNOWN': '未知'}
    html = section('原始投资假设', thesis.get('hypothesis'))
    if thesis.get('tracking_priority'):
        html += section('观察优先级', research_value(thesis['tracking_priority']))
    if thesis.get('observation_notes'):
        html += section('观察中的待验证事项', research_value(thesis['observation_notes']))
    if thesis.get('status') == 'ACTIVE':
        html += section('观察资格', '允许持续观察，不代表买入，也不保证五日上涨。')
    html += section('业务收入与利润暴露度', research_value(thesis.get('business_exposure')))
    html += section('预期差', research_value(thesis.get('expectation_gap')))
    horizon = thesis.get('catalyst_horizon_days')
    html += section('催化兑现周期', research_value(horizon, 'catalyst_horizon_days') + ' 天' if horizon is not None
                    else '日期范围未知，按验证计划跟踪')
    html += section('验证条件与计划', research_value(thesis.get('verification_plan')))
    html += section('假设失效条件', research_value(thesis.get('invalidation_conditions')))
    claims = thesis.get('key_claims')
    if isinstance(claims, list) and claims:
        html += '<h3>关键事实与推断</h3><ul>' + ''.join(
            f'<li>{text(research_value(claim))}</li>' for claim in claims) + '</ul>'
    else:
        html += section('关键事实与推断', '未提供结构化主张')
    review = thesis.get('review') or {}
    for title, key in (('逐条反证审核', 'claim_reviews'), ('反向证据与风险', 'counter_evidence')):
        records = review.get(key)
        if isinstance(records, list) and records:
            html += f'<h3>{text(title)}</h3><ul>' + ''.join(
                f'<li>{text(research_value(record))}</li>' for record in records) + '</ul>'
        else:
            html += section(title, '未提供结构化记录')
    html += section('长期假设验证状态', labels.get(state, state))
    if assessment:
        html += section('验证依据', assessment.get('reason'))
        html += section('验证证据', '、'.join(assessment.get('evidence_ids', [])))
    return html


def supply_chain_html(graphs):
    html = ('<p>产业推演，部分关系待核验；图中“证据支持”（SUPPORTED）为产业角色判断，'
            '最终入池以反证及校验为准。</p>') if graphs else ''
    for graph in graphs:
        names = {node.get('id'): node.get('name') or node.get('id') for node in graph.get('nodes', [])}
        for edge in graph.get('edges', []):
            path = f"{names.get(edge.get('from_node'), edge.get('from_node'))} → {names.get(edge.get('to_node'), edge.get('to_node'))}"
            html += section('供需传导关键路径：' + path, edge.get('mechanism'))
            html += section('传导时滞 / 弹性 / 约束',
                f"{research_value(edge.get('transmission_days'), 'transmission_days')} 天 / {research_value(edge.get('demand_elasticity'))} / {research_value(edge.get('constraints'))}")
            html += section('路径状态与证据', f"{research_value(edge.get('status'))} / {'、'.join(edge.get('evidence_ids', []))}")
    return html


def candidate_html(row, label):
    thesis = row.get('thesis') or {}
    review = row.get('review') or thesis.get('review') or {}
    verdict = review.get('verdict') or thesis.get('status', 'UNKNOWN')
    html = section(f"{label}：{row['symbol']} {row.get('name', '')}",
                   review.get('reason') or row.get('selection_reason'))
    html += section('最终准入结论', research_value(verdict))
    if review.get('requested_verdict') and review['requested_verdict'] != verdict:
        html += section('智能体原建议', research_value(review['requested_verdict']))
    if review.get('gate_reasons'):
        title = '未通过的原因' if verdict in {'REJECT', 'REJECTED'} else '待验证的原因'
        html += section(title, research_value(review['gate_reasons']))
    if review.get('required_followup'):
        html += section('待补充核验', research_value(review['required_followup']))
    html += thesis_html(thesis or None)
    return html


def candidate_hotspot_ids(row):
    return row.get('hotspot_ids') or [item.get('id') for item in
            (row.get('thesis') or {}).get('hotspot_context', [])]


def browser():
    widget = QTextBrowser()
    widget.setOpenExternalLinks(False)
    widget.setOpenLinks(False)
    widget.setStyleSheet('QTextBrowser {background:white;border:1px solid #dce3ea;border-radius:6px;padding:12px;font-size:14px;}')
    return widget


def group(title, content):
    box = QGroupBox(title)
    box.setStyleSheet('QGroupBox {font-size:15px;font-weight:600;margin-top:12px;padding-top:12px;}')
    QVBoxLayout(box).addWidget(content)
    return box


class ReportPage(QWidget):
    start_requested = pyqtSignal(str)
    stop_requested = pyqtSignal()

    def __init__(self, output_dir, mode, title):
        super().__init__()
        self.output_dir = get_output_dir(output_dir)
        self.mode = mode
        self.current_report = None
        self.current_report_path = None
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(18, 16, 18, 12)
        top = QHBoxLayout()
        heading = QLabel(title)
        heading.setStyleSheet('font-size:22px;font-weight:bold;color:#213547;')
        top.addWidget(heading)
        top.addStretch()
        self.refresh_button = QPushButton('刷新报告')
        self.refresh_button.clicked.connect(self.load_latest)
        self.start_button = QPushButton('开始'+title)
        self.start_button.setMinimumHeight(38)
        color = '#169952' if mode == 'select' else '#1688d4'
        self.start_button.setStyleSheet(f'QPushButton {{background:{color};color:white;border:0;border-radius:5px;padding:8px 20px;}} QPushButton:disabled {{background:#aab5bc;}}')
        self.start_button.clicked.connect(lambda:self.start_requested.emit(mode))
        self.stop_button = QPushButton('停止分析')
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.stop_requested.emit)
        top.addWidget(self.refresh_button)
        top.addWidget(self.start_button)
        top.addWidget(self.stop_button)
        self.layout.addLayout(top)
        self.source_label = QLabel('暂无成功报告；点击开始分析获取真实研究结果。')
        self.source_label.setWordWrap(True)
        self.source_label.setStyleSheet('color:#536778;padding:6px 0;')
        self.layout.addWidget(self.source_label)
        self.run_label = QLabel('')
        self.run_label.setWordWrap(True)
        self.run_label.setStyleSheet('color:#176aa0;')
        self.layout.addWidget(self.run_label)
        self.status_label = QLabel('')
        self.status_label.setWordWrap(True)

    def set_running(self, running):
        self.start_button.setEnabled(not running)
        self.stop_button.setEnabled(running)
        self.run_label.setText('分析运行中；当前展示上次成功报告，进度见左侧「运行日志」。' if running else '')

    def set_source(self, report, path=None):
        self.current_report = report
        self.current_report_path = Path(path) if path else None
        self.source_label.setText(f"真实数据 · 研究日期 {report.get('as_of', '未提供')} · 生成 {str(report.get('generated_at', '未提供')).replace('T', ' ')[:19]}")
        self.status_label.setText(f'报告：{path}' if path else '已加载研究报告')


class SelectionReportPage(ReportPage):
    def __init__(self, output_dir=None):
        super().__init__(output_dir, 'select', '选股分析')
        self.market_text = browser()
        self.market_text.setMaximumHeight(95)
        self.layout.addWidget(self.market_text)
        self.market_attention = MarketAttentionView(browser)
        self.layout.addWidget(self.market_attention)
        self.empty_label = QLabel('暂无热点报告')
        self.empty_label.setWordWrap(True)
        self.layout.addWidget(self.empty_label)
        self.hotspot_tabs = QTabWidget()
        self.hotspot_tabs.setUsesScrollButtons(True)
        self.hotspot_tabs.hide()
        self.layout.addWidget(self.hotspot_tabs, 1)
        self.legacy_text = browser()
        self.legacy_text.hide()
        self.layout.addWidget(self.legacy_text, 1)
        self.layout.addWidget(self.status_label)

    def _clear_details(self):
        while self.hotspot_tabs.count():
            widget = self.hotspot_tabs.widget(0)
            self.hotspot_tabs.removeTab(0)
            widget.deleteLater()
        self.hotspot_tabs.hide()
        self.legacy_text.clear()
        self.legacy_text.hide()

    def load_latest(self):
        path, report = latest_report(self.output_dir, 'selection')
        if report is None:
            self._clear_details()
            self.current_report = self.current_report_path = None
            self.market_text.clear()
            self.market_text.setMaximumHeight(95)
            self.market_attention.hide()
            self.source_label.setText('暂无成功的选股报告')
            self.status_label.clear()
            self.empty_label.setText('暂无成功的选股报告，请开始选股分析。')
            self.empty_label.show()
            return False
        return self.render_report(report, path)

    def render_report(self, report, path=None):
        validate_report(report)
        self.set_source(report, path)
        contextual = report.get('report_version', 1) >= 5
        self.market_text.setMaximumHeight(150 if contextual else 95)
        self.market_text.setHtml(background_html(report) if contextual else
                                 section('当前注意力概览', report.get('market_summary')))
        if contextual:
            evidence_catalog = attention_evidence_catalog(report)
            topics = attention_topics_by_id(report)
            self.market_attention.render(report, evidence_catalog)
        else:
            self.market_attention.hide()
        self._clear_details()
        hotspots = report.get('hotspots')
        if not isinstance(hotspots, list) or (not hotspots and report.get('report_version', 1) < 2):
            self.empty_label.setText('历史报告未包含热点分组及上下游商业模式，请重新运行选股分析。')
            legacy = ''.join(selection_card_html(r, {}) for r in report['stocks'])
            self.legacy_text.setHtml('<h2>历史入选记录</h2>' + (legacy or '<p>无入选股票</p>'))
            self.legacy_text.show()
            self.empty_label.show()
            return True
        pending = report.get('pending_candidates', [])
        rejected = report.get('rejected_candidates', [])
        stocks = {row['symbol']:row for row in report['stocks']}
        linked_ids = {key for row in [*stocks.values(), *pending, *rejected]
                      for key in candidate_hotspot_ids(row)}
        hotspots = [hotspot for hotspot in hotspots if hotspot['id'] in linked_ids
                    or any(symbol in stocks for symbol in hotspot.get('selected_symbols', []))]
        self.empty_label.setText('本轮没有关联股票的热点。' if not hotspots else '')
        if not hotspots and (pending or rejected):
            self.empty_label.setText('本次保留待验证或未通过候选，尚无可发布的入选股票。')
            self.legacy_text.setHtml(''.join(candidate_html(row, '待验证') for row in pending)
                                     + ''.join(candidate_html(row, '未通过') for row in rejected))
            self.legacy_text.show()
        self.empty_label.setVisible(not hotspots)
        self.hotspot_tabs.setVisible(bool(hotspots))
        names = {hotspot['id']:hotspot['name'] for hotspot in hotspots}
        if not contextual:
            evidence_catalog = {item['id']:item for item in report.get('news', []) + report.get('social_attention', [])}
            for records in report.get('supplemental_evidence', {}).values():
                evidence_catalog.update({item['id']:item for item in records})
        for hotspot in hotspots:
            page = QWidget()
            layout = QVBoxLayout(page)
            page.analysis_text = browser()
            graphs = [graph for graph in report.get('supply_chains', []) if graph.get('hotspot_id') == hotspot.get('id')]
            process_html = attention_table_html(hotspot, graphs, evidence_catalog, contextual=contextual)
            if contextual:
                topic = topics.get(hotspot.get('topic_id'))
                if topic:
                    process_html += '<h3>主题研究背景</h3>' + topic_html(topic, evidence_catalog)
                process_html += '<h3>热点事实来源</h3>' + evidence_details_html(cited_evidence_ids(hotspot), evidence_catalog)
            if hotspot.get('attention'):
                process_html += '<h3>产业传导约束与时滞</h3>' + supply_chain_html(graphs)
            if not hotspot.get('attention'):
                process_html += '<h3>历史商业模式与产业路径原文</h3>' + business_html(hotspot.get('business_model'))
                process_html += supply_chain_html(graphs)
            page.analysis_text.setHtml(process_html)
            page.candidates_text = browser()
            candidates = [stocks[s] for s in hotspot.get('selected_symbols', []) if s in stocks]
            content = '<p>以下为有条件的研究候选，是否兑现取决于催化与需求传导。新入选股票当天参与分析；在持股分析页点击「观察」或登记「买入」后持续跟踪。</p>'
            if not candidates:
                content += '<p>该热点目前没有通过审核的候选股票。</p>'
            for row in candidates:
                content += selection_card_html(row, names, '今日新增 · 待验证' if row.get('selection_status') == 'PENDING' else '本轮入选')
                if row.get('selection_status') == 'PENDING':
                    content += section('尚待核验，是否持续跟踪由用户决定', research_value((row.get('review') or {}).get('gate_reasons') or row.get('missing_information')))
                content += section('失效条件', '；'.join(row.get('invalidation_conditions', [])))
                content += section('观察中的待验证事项', research_value(row.get('observation_notes', [])))
            for label, candidate_group in (('待验证', pending), ('未通过', rejected)):
                for row in candidate_group:
                    refs = candidate_hotspot_ids(row)
                    if hotspot.get('id') in refs and row['symbol'] not in stocks:
                        content += selection_card_html(row, names, label)
                        content += candidate_html(row, label)
            page.candidates_text.setHtml(content)
            heading = '市场证据 → 生产／消费传导' if contextual else '新闻与社交注意力 → 生产／消费传导'
            layout.addWidget(group(heading, page.analysis_text), 3)
            layout.addWidget(group('关联股票 · 端归属、选择理由与季度情景', page.candidates_text), 2)
            self.hotspot_tabs.addTab(page, hotspot.get('name') or hotspot.get('id', '热点'))
        return True


class PurchaseDialog(QDialog):
    def __init__(self, symbol, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f'登记实际买入 · {symbol}')
        layout = QFormLayout(self)
        self.cost_input = QLineEdit()
        self.cost_input.setPlaceholderText('填写实际每股成本')
        self.date_input = QDateEdit(QDate.currentDate())
        self.date_input.setMaximumDate(QDate.currentDate())
        self.date_input.setDisplayFormat('yyyy-MM-dd')
        self.date_input.setCalendarPopup(True)
        layout.addRow('实际成本（元/股）', self.cost_input)
        layout.addRow('实际买入日期', self.date_input)
        self.error_label = QLabel('')
        layout.addRow(self.error_label)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def values(self):
        cost = float(self.cost_input.text())
        if not math.isfinite(cost) or cost <= 0:
            raise ValueError('实际成本必须为大于零的有限数值')
        return cost, self.date_input.date().toString('yyyy-MM-dd')

    def accept(self):
        try:
            self.values()
        except ValueError:
            self.error_label.setText('请输入大于零的有限实际成本。')
            return
        super().accept()


class StockRowDelegate(QStyledItemDelegate):
    """Keep native selection painting while the row widget renders its own text."""
    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        option.text = ''


def newest_admissions_first(rows):
    """Sort by this admission's time; preserve reverse insertion order for ties."""
    def key(indexed_row):
        index, row = indexed_row
        origin = row.get('entry_origin') or {}
        for value in (row.get('first_selected_at'), origin.get('entered_at')):
            if value:
                try:
                    return _shanghai_datetime(value).timestamp(), index
                except (ValueError, TypeError, OverflowError):
                    continue
        return float('-inf'), index
    return [row for _, row in sorted(enumerate(rows), key=key, reverse=True)]


class HoldingReportPage(ReportPage):
    pool_changed = pyqtSignal()
    single_analysis_requested = pyqtSignal(str)

    def __init__(self, output_dir=None):
        super().__init__(output_dir, 'hold', '持股分析')
        self._running = False
        self.row_actions = {}
        self.analysis_buttons = {}
        self._running_stocks = set()
        manual = QHBoxLayout()
        self.stock_input = QLineEdit()
        self.stock_input.setPlaceholderText('输入股票代码或完整名称，例如 300274 / 阳光电源')
        self.stock_input.setClearButtonEnabled(True)
        self.add_stock_button = QPushButton('加入分析')
        self.add_stock_button.clicked.connect(self._add_manual_stock)
        self.stock_input.returnPressed.connect(self._add_manual_stock)
        manual.addWidget(self.stock_input, 1)
        manual.addWidget(self.add_stock_button)
        self.layout.insertLayout(1, manual)
        self.admission_label = QLabel('手动加入按今日新增处理；持续跟踪请点击观察或买入。')
        self.admission_label.setWordWrap(True)
        self.layout.insertWidget(2, self.admission_label)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.stock_list = QListWidget()
        self.stock_list.setItemDelegate(StockRowDelegate(self.stock_list))
        self.stock_list.setMinimumWidth(285)
        self.stock_list.setStyleSheet('QListWidget {background:white;border:1px solid #dce3ea;font-size:14px;} QListWidget::item {padding:0;} QListWidget::item:selected {background:#e1f0fc;color:#155c8c;}')
        self.stock_list.currentItemChanged.connect(self._select_stock)
        splitter.addWidget(self.stock_list)
        right = QWidget()
        layout = QVBoxLayout(right)
        layout.setContentsMargins(10, 0, 0, 0)
        self.stock_title = QLabel('选择股票查看最新报告')
        self.stock_title.setStyleSheet('font-size:18px;font-weight:bold;')
        layout.addWidget(self.stock_title)
        self.monitor_panel = browser()
        self.monitor_panel.setMaximumHeight(210)
        self.monitor_panel.setMinimumHeight(120)
        layout.addWidget(self.monitor_panel)
        self._intraday_results = {}
        self._monitor_timer = QTimer(self)
        self._monitor_timer.timeout.connect(self._refresh_intraday)
        self._monitor_timer.start(30000)
        self.business_text = HoldingBrowser()
        self.prediction_text = browser()
        self.business_group = group('持股研究报告', self.business_text)
        self.prediction_group = group('未来五个交易日预测与理由', self.prediction_text)
        layout.addWidget(self.business_group, 1)
        layout.addWidget(self.prediction_group, 1)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([285, 850])
        self.layout.addWidget(splitter, 1)
        self.layout.addWidget(self.status_label)

    def load_latest(self):
        previous = self.stock_list.currentItem()
        symbol = previous.data(Qt.ItemDataRole.UserRole) if previous else None
        try:
            rows = newest_admissions_first(pool_stocks(self.output_dir, holding_only=True))
        except (OSError, ValueError, TypeError, KeyError) as exc:
            self.status_label.setText(f'股票池读取失败：{exc}')
            return False
        self.stock_list.blockSignals(True)
        self.stock_list.clear()
        self.row_actions = {}
        self.analysis_buttons = {}
        selected = 0
        for index, row in enumerate(rows):
            badge = " · 待验证" if row.get("selection_status") == "PENDING" else ""
            item = QListWidgetItem(f"{row['symbol']}  {LABELS[pool_category(row)]}{badge}\n{row['name']}")
            item.setData(Qt.ItemDataRole.UserRole, row['symbol'])
            self.stock_list.addItem(item)
            widget = QWidget()
            row_layout = QVBoxLayout(widget)
            row_layout.setContentsMargins(12, 10, 12, 10)
            label = QLabel(item.text())
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            heading = QHBoxLayout()
            heading.addWidget(label, 1)
            analyze = QPushButton('立刻分析')
            analyze.setToolTip('仅重新生成这只股票的持股报告、结论及一周／一月预测')
            analyze.clicked.connect(lambda checked=False, s=row['symbol']: self.single_analysis_requested.emit(s))
            heading.addWidget(analyze, 0, Qt.AlignmentFlag.AlignTop)
            self.analysis_buttons[row['symbol']] = analyze
            self._update_analysis_button(row['symbol'])
            row_layout.addLayout(heading)
            actions = QHBoxLayout()
            buttons = {}
            for status, caption in (('watch', '观察'), ('buy', '买入')):
                current_status = normalize_buy_flag(row.get('buy_flag'))
                if current_status == 'buy' or (current_status == 'watch' and status == 'watch'):
                    continue
                button = QPushButton(caption)
                button.setEnabled(not self._running)
                button.clicked.connect(lambda checked=False, s=row['symbol'], value=status: self._change_tracking(s, value))
                buttons[status] = button
                actions.addWidget(button)
            if buttons:
                row_layout.addLayout(actions)
            self.row_actions[row['symbol']] = buttons
            self.stock_list.setItemWidget(item, widget)
            widget.ensurePolished()
            label.ensurePolished()
            label.setMinimumHeight(label.sizeHint().height())
            item.setSizeHint(widget.sizeHint())
            if row['symbol'] == symbol:
                selected = index
        self.stock_list.blockSignals(False)
        if rows:
            self.stock_list.setCurrentRow(selected)
        else:
            self._select_stock(None)
            self.source_label.setText('股票池为空，请先选股或维护持股名单。')
        return bool(rows)

    def set_running(self, running):
        super().set_running(running)
        self._running = running
        self.stock_input.setEnabled(not running)
        self.add_stock_button.setEnabled(not running)
        for actions in self.row_actions.values():
            for button in actions.values():
                button.setEnabled(not running)
        for symbol in self.analysis_buttons:
            self._update_analysis_button(symbol)

    def set_stock_running(self, symbol, running):
        if running:
            self._running_stocks.add(symbol)
        else:
            self._running_stocks.discard(symbol)
        self._update_analysis_button(symbol)

    def _update_analysis_button(self, symbol):
        button = self.analysis_buttons.get(symbol)
        if button is not None:
            busy = symbol in self._running_stocks
            button.setText('分析中…' if busy else '立刻分析')
            button.setEnabled(not busy and not self._running)

    def _add_manual_stock(self):
        if self._running:
            return
        query = self.stock_input.text().strip()
        if not query:
            self.admission_label.setText('请输入股票代码或完整股票名称。')
            return
        dialog = StockLookupDialog(query, self)
        result = dialog.exec()
        if dialog.error:
            self.admission_label.setText(dialog.error)
            return
        if result != QDialog.DialogCode.Accepted or self._running:
            return
        try:
            row = add_manual_stock(dialog.stock, output_dir=self.output_dir)
        except (OSError, ValueError, TypeError) as exc:
            self.admission_label.setText(f'加入失败：{exc}')
            return
        self.load_latest()
        for index in range(self.stock_list.count()):
            if self.stock_list.item(index).data(Qt.ItemDataRole.UserRole) == row['symbol']:
                self.stock_list.setCurrentRow(index)
                break
        active = normalize_buy_flag(row.get('buy_flag')) in {'watch', 'buy'}
        note = '已在持续跟踪名单，保留原状态及入池理由。' if active else '已纳入今日分析；点击“开始持股分析”生成报告。'
        self.admission_label.setText(f"{row['symbol']} {row['name']}：{note}")
        self.stock_input.clear()
        self.pool_changed.emit()

    def _change_tracking(self, symbol, status):
        if self._running:
            return
        for index in range(self.stock_list.count()):
            if self.stock_list.item(index).data(Qt.ItemDataRole.UserRole) == symbol:
                self.stock_list.setCurrentRow(index)
                break
        try:
            row = next(row for row in pool_stocks(self.output_dir) if row['symbol'] == symbol)
            cost, purchase_date = None, None
            if status == 'buy':
                dialog = PurchaseDialog(symbol, self)
                if dialog.exec() != QDialog.DialogCode.Accepted:
                    return
                cost, purchase_date = dialog.values()
            elif row.get('buy_flag') is True or str(row.get('buy_flag')).lower().strip() == 'buy':
                response = QMessageBox.question(self, '转为观察',
                    f'{symbol} 将转为观察：实际成本会重置为 0，买入日期会清空。是否继续？',
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No)
                if response != QMessageBox.StandardButton.Yes:
                    return
            # A modal dialog runs a nested event loop; recheck before writing.
            if self._running:
                return
            if status == 'watch':
                if not record_watch_point(self,symbol,self.output_dir/'hold_stock.json',
                                           can_save=lambda:not self._running): return
            else:
                set_stock_tracking_status(symbol, status, cost=cost, purchase_date=purchase_date,
                                          hold_stock_path=self.output_dir / 'hold_stock.json')
        except (OSError, ValueError, TypeError, StopIteration) as exc:
            self.status_label.setText(f'状态保存失败：{exc}')
            return
        self.load_latest()
        self.pool_changed.emit()

    def update_intraday(self, result):
        self._intraday_results[result['symbol']] = result
        item = self.stock_list.currentItem()
        if item and item.data(Qt.ItemDataRole.UserRole) == result['symbol']:
            selected = next((r for r in pool_stocks(self.output_dir) if r['symbol'] == result['symbol']), {})
            self._show_intraday(selected)

    def _show_intraday(self, selected):
        from src.research.intraday_state import MonitorStore, episode_key, local_time
        from src.qt.intraday_view import monitor_html
        active = normalize_buy_flag(selected.get('buy_flag')) in {'watch','buy'}
        self.monitor_panel.setVisible(active)
        if not active:
            return
        store = MonitorStore(self.output_dir)
        candidates = [self._intraday_results.get(selected['symbol'], {}), store.latest(selected)]
        value = max((v for v in candidates if v.get('episode') == episode_key(selected)),
                    key=lambda v:v.get('completed_at',''), default={})
        history = store.history(selected, value.get('as_of', local_time().isoformat())[:10])
        self.monitor_panel.setHtml(monitor_html(value, history))

    def _refresh_intraday(self):
        if not self.isVisible():
            return
        item = self.stock_list.currentItem()
        if item:
            try:
                selected = next((r for r in pool_stocks(self.output_dir) if r['symbol'] == item.data(Qt.ItemDataRole.UserRole)), {})
                self._show_intraday(selected)
            except (OSError, ValueError, TypeError):
                self.monitor_panel.setPlainText('股票池更新中，暂不刷新盘中信息')

    def _select_stock(self, item, _previous=None):
        self.business_text.clear()
        self.monitor_panel.clear()
        self.prediction_text.clear()
        self.prediction_group.show()
        self.current_report = self.current_report_path = None
        self.status_label.clear()
        if item is None:
            self.monitor_panel.hide()
            self.stock_title.setText('暂无股票')
            return
        symbol = item.data(Qt.ItemDataRole.UserRole)
        self.stock_title.setText(item.text().replace('\n', '  '))
        path, report = latest_report(self.output_dir, 'prediction', symbol)
        selected = next((row for row in pool_stocks(self.output_dir) if row['symbol'] == symbol), {})
        self._show_intraday(selected)
        origin = selected.get('entry_origin') or {}
        manual = origin.get('selection_source') == 'manual'
        if manual and report:
            try:
                if _shanghai_datetime(report.get('generated_at')) < _shanghai_datetime(origin['entered_at']):
                    path, report = None, None
            except (ValueError, TypeError, KeyError):
                path, report = None, None
        if report is None:
            self.source_label.setText(f'{symbol} 暂无成功的个股报告')
            self._show_progress_warning(symbol)
            introduction = f"入池理由：用户主动选择\n本轮入池：{origin.get('entered_at')}\n未指定热点或产业假设。\n\n" if manual else ''
            self.business_text.setPlainText(introduction + '本轮暂无商业模式报告，请开始持股分析。')
            self.prediction_text.setPlainText('暂无五日预测报告，请开始持股分析。')
            return
        self.set_source(report, path)
        self._show_progress_warning(symbol, report)
        stock = next(row for row in report['stocks'] if row['symbol'] == symbol)
        if isinstance(stock.get('holding_analysis'), dict) and stock['holding_analysis'].get('version') in {2,3,4,5}:
            self.prediction_group.hide()
            self.business_text.show_report(holding_html(stock), safe_chart_path(stock['holding_analysis'].get('chart_path'), self.output_dir))
            return
        self.business_text.setHtml(business_html(stock.get('business_model'))
                                  + thesis_html(stock.get('thesis'), stock.get('thesis_assessment')))
        point, band = stock.get('predicted_return_5d_pct'), stock.get('forecast_range_5d_pct')
        heading = f'{point:+.2f}%' if point is not None else '信息不足，未给出数值预测'
        html = f'<p><b>五日预测涨跌幅：</b>{text(heading)}</p>'
        if band:
            html += f'<p><b>情景区间：</b>{band[0]:+.2f}% ～ {band[1]:+.2f}%（未经统计校准）</p>'
        close = stock.get('reference_close')
        if (isinstance(close, (int, float)) and not isinstance(close, bool)
                and math.isfinite(close) and close > 0 and point is not None):
            html += f'<p><b>五日目标价（按基准收盘价折算）：</b>{close * (1 + point / 100):.2f} 元'
            if band:
                html += f'；对应情景价格 {close * (1 + band[0] / 100):.2f} ～ {close * (1 + band[1] / 100):.2f} 元'
            html += '</p>'
        html += '<p><b>预测基准：</b>'+text(f"{stock.get('last_bar_date','未提供')} 收盘价 {stock.get('reference_close','未提供')}；到期交易日 {stock.get('due_trading_day','未提供')}")+'</p>'
        role = report.get('role_reports', {}).get('PRICE', {}).get(symbol, {})
        reason = stock.get('prediction_reason') or role.get('prediction_reason') or role.get('conclusion')
        html += section('预测理由', reason or '历史报告未保存预测理由，请重新运行持股分析。')
        html += section('研究状态', DECISION_LABELS.get(stock.get('decision'), stock.get('decision') or '未提供'))
        if stock.get('conflicts'):
            html += section('角色分歧', '；'.join(stock['conflicts']))
        html += '<p>预测是研究估计，不是已实现收益；情景区间也不是统计置信区间。</p>'
        self.prediction_text.setHtml(html)

    def _show_progress_warning(self, symbol, report=None):
        try:
            progress = json.loads((self.output_dir / 'holding_progress.json').read_text(encoding='utf-8'))
            if symbol not in progress.get('requested_symbols', []):
                return
            run = progress.get('stock_runs', {}).get(symbol, {})
            started = datetime.fromisoformat(progress.get('started_at', ''))
            generated = datetime.fromisoformat((report or {}).get('generated_at', '')) if report else None
            if generated:
                if generated.tzinfo is None:
                    generated = generated.replace(tzinfo=started.tzinfo)
                if started.tzinfo is None:
                    started = started.replace(tzinfo=generated.tzinfo)
                if generated >= started:
                    return
            if run.get('ok') is False:
                warning = '最新分析失败；当前显示此前成功报告，不能视为本轮成功。' if report else '最新分析失败，尚无成功报告。'
            elif progress.get('status') == 'RUNNING' and not run:
                warning = '本轮仍在分析；当前显示此前成功报告。' if report else '本轮仍在分析，尚无成功报告。'
            else:
                return
            self.source_label.setText(self.source_label.text() + ' · ' + warning)
        except (OSError, ValueError, TypeError, AttributeError):
            return
