"""Escaped, evidence-linked holding research and local-only chart rendering."""
from html import escape
import math
from pathlib import Path

from PyQt6.QtCore import QUrl
from PyQt6.QtGui import QDesktopServices, QImage, QTextDocument
from PyQt6.QtWidgets import QTextBrowser

LABELS = {'BOUGHT':'已买入', 'NEW_TODAY':'今日新增', 'WATCHING':'历史观察',
          'ALIGNED':'符合原逻辑', 'DIVERGED':'偏离原逻辑', 'PENDING':'待验证',
          'NO_POST_ENTRY_BARS':'入池后尚无完整收盘', 'AVAILABLE':'已有入池后收盘',
          'LOW':'相对低位', 'HIGH':'相对高位', 'OTHER':'尚非高低位', 'RISING':'出现上升信号',
          'NO_UPTREND':'尚无上升趋势', 'PEAK_REVERSAL':'见顶回落',
          'PRODUCTION':'生产端', 'CONSUMPTION':'消费端', 'NOT_STARTED':'尚未启动',
          'STARTING':'正在启动', 'ACTIVE':'已启动', 'COOLING':'降温', 'UNKNOWN':'未知',
          'DESCRIPTIVE':'样本描述', 'INSUFFICIENT':'资料不足', 'available':'可用',
          'unavailable':'不可用', 'empty':'无符合条件记录', 'RECORDED':'已记录原始来源',
          'SAME_DAY_THESIS':'同日假设存档', 'OK':'可用', 'REVIEW_REQUIRED':'需要复核', 'ENTER':'可参与研究', 'WAIT':'等待验证', 'EXIT':'退出观察', 'financial':'财务与交易事件', 'news':'新闻', 'social':'社交帖子', 'SUPPORTED':'证据支持', 'UNAVAILABLE':'资料不足'}
FIELDS = {'status':'状态', 'reason':'依据', 'attention_state':'关注热度', 'industry_state':'产业兑现',
          'predicted_return_pct':'相对当时基准的预测涨跌（%）',
          'hotspot_id':'热点编号', 'hotspot_name':'热点名称', 'side':'端归属', 'business_link':'业务关联',
          'original_logic':'原始逻辑', 'changes_since_entry':'入池以来变化',
          'supporting_changes':'支持原逻辑的变化', 'contradicting_changes':'偏离原逻辑的变化',
          'next_checks':'后续核验', 'source_path':'历史报告路径', 'generated_at':'生成时间',
          'anchor':'行情基准', 'week':'一周预测', 'month':'一月预测', 'final_conclusion':'最终结论',
          'thesis':'当时研究假设', 'thesis_assessment':'当时假设核验', 'entry_review':'当时入池核验',
          'bar_count':'入池后收盘数', 'first_date':'首个日期', 'last_date':'最近日期',
          'label':'最终结论', 'price_position':'价格位置', 'position_reason':'位置依据',
          'trend_signal':'趋势信号', 'trend_reason':'趋势依据', 'risk_reason':'风险与反证',
          'change_conditions':'改变结论的条件',
          'price_state':'量价响应', 'evidence_ids':'证据引用', 'optimism':'乐观观点', 'pessimism':'悲观观点',
          'relationship':'情绪与价格关系', 'source':'来源', 'count':'记录数', 'error':'采集问题',
          'from':'覆盖起点', 'to':'覆盖终点', 'limitations':'资料局限', 'entry_known':'入池日期已知',
          'truncated_history':'历史已截断', 'history_start':'历史起点', 'history_end':'历史终点',
          'entry_return_pct':'入池后观察收益（%）', 'reference_close':'最新收盘价', 'note':'说明',
          'entry_anchor_date':'观察基准日期', 'entry_anchor_close':'观察基准收盘价',
          'production':'生产与核心能力', 'upstream':'上游供应', 'downstream':'下游需求', 'profit_model':'盈利逻辑',
          'date':'日期', 'price':'价格', 'conclusion':'结论', 'decision':'研究决策', 'risk_level':'风险级别', 'invalidation_conditions':'失效条件', 'point_return_pct':'模型中位涨跌幅（%）', 'range_pct':'示意区间（%）', 'target_price':'模型中位价格', 'target_range':'模型示意价格范围', 'due_date':'到期交易日', 'horizon_sessions':'交易日数', 'interval_kind':'区间口径', 'scope':'范围', 'observed_at':'采集时间', 'limit_warning':'可能触及条数上限'}


def value(item):
    if item is None or item == '':
        return '资料不足'
    if isinstance(item, dict):
        return '<br>'.join(f'{escape(FIELDS.get(str(k), str(k)))}：{value(v)}' for k,v in item.items()) or '未提供'
    if isinstance(item, (list, tuple)):
        return '；'.join(value(v) for v in item) or '未提供'
    if isinstance(item, bool):
        return '是' if item else '否'
    return escape(LABELS.get(str(item), str(item))).replace('\n','<br>')


def section(title, item):
    return f'<h3>{escape(title)}</h3><p>{value(item)}</p>'


def pool_category(row, as_of=None):
    from src.research.holding_inputs import holding_category
    return holding_category(row, as_of)


def safe_chart_path(path, output_dir):
    if not isinstance(path, str) or not path or not Path(path).is_absolute():
        return None
    resolved = Path(path).resolve()
    if not resolved.is_relative_to(Path(output_dir).resolve()) or resolved.suffix.lower() != '.png' or not resolved.is_file():
        return None
    return resolved


class HoldingBrowser(QTextBrowser):
    """Never fetch embedded remote or arbitrary local resources from report HTML."""
    def __init__(self):
        super().__init__()
        self.setOpenExternalLinks(False)
        self.setOpenLinks(False)
        self._report_html = ''
        self._chart = QImage()
        self._rendering = False
        self.anchorClicked.connect(self._open_source)
        self.setStyleSheet('QTextBrowser {background:white;border:1px solid #dce3ea;padding:12px;font-size:14px;}')

    def _open_source(self, url):
        if url.scheme().lower() in {'http', 'https'}:
            QDesktopServices.openUrl(url)

    def loadResource(self, resource_type, name):
        if resource_type == QTextDocument.ResourceType.ImageResource and name.toString() == 'holding-chart':
            return self._chart
        return None

    def show_report(self, html, chart=None):
        self._report_html = html
        self._chart = QImage(str(chart)) if chart else QImage()
        self._render()

    def _render(self):
        if self._rendering:
            return
        self._rendering = True
        try:
            self._render_document()
        finally:
            self._rendering = False

    def _render_document(self):
        html = self._report_html
        chart_html = '<h3>历史K线与未来模型情景K线</h3><p>暂无可用图表；未补造未来行情。</p>'
        if not self._chart.isNull():
            width = max(160, self.viewport().width() - 35)
            chart_html = f'<h3>历史K线与未来模型情景K线</h3><p>历史真实K线：红涨绿跌，收盘价与开盘价比较，平盘为灰色。蓝色虚线为量化基线情景，非真实行情；其他标记为 Agent 周月目标与区间。未来K线为零对数漂移的独立模型基线，中位点为0%；Agent标记对应上表判断。基准之后的模型路径可能包含报告前已经开始的交易日，不代表从当前时点出发的未来路径。未来图形与标记均为情景，非已实现行情。</p><img src="holding-chart" width="{width}">'
            self.document().addResource(QTextDocument.ResourceType.ImageResource, QUrl('holding-chart'), self._chart)
        html = html.replace('<!--HOLDING_CHART-->', chart_html) if '<!--HOLDING_CHART-->' in html else html + chart_html
        self.setHtml(html)

    def resizeEvent(self, event):
        position = self.verticalScrollBar().value()
        super().resizeEvent(event)
        if self._report_html:
            self._render()
            self.verticalScrollBar().setValue(position)

    def clear(self):
        self._report_html = ''
        self._chart = QImage()
        super().clear()


def forecast(item, *, compact=False):
    item = item if isinstance(item, dict) else {}
    point = item.get('predicted_return_pct')
    valid = type(point) in (int,float) and math.isfinite(point)
    html = '<b>' + (f'相对基准收盘：{point:+.2f}%' if valid else '资料不足，未给出数值预测') + '</b>'
    if item.get('reference'):
        ref = item['reference']
        html += '<br>基准：'+value(ref.get('date'))+' · '+value(ref.get('price'))+' 元'
        target = item.get('target_price')
        if target is not None:
            html += f'<br>期末目标价：{target:.2f} 元'
        html += '<br>从分析时点起剩余涨幅：无法计算（缺少当前行情）'
    band = item.get('range_pct')
    if valid and isinstance(band, list) and len(band) == 2:
        html += f'<br>情景区间：{band[0]:+.2f}% ～ {band[1]:+.2f}%（未经统计校准）'
    reason = item.get('reason')
    if compact and isinstance(reason, str) and len(reason) > 90:
        reason = reason[:90] + '…（完整理由见下文）'
    return html + '<br>到期交易日：' + value(item.get('due_date')) + '<br>预测理由：' + value(reason)


def holding_html(stock):
    analysis = stock['holding_analysis']
    origin = analysis.get('provenance') or {}
    roles = analysis.get('research') or {}
    event, flow = roles.get('EVENT', {}), roles.get('FLOW', {})
    conclusion = analysis.get('final_conclusion')
    if conclusion:
        color = {'下探等待':'#896319', '上升买入':'#007c59', '高点卖出':'#b13c35'}[conclusion['label']]
        html = f'<h2 style="color:{color}">最终结论：{escape(conclusion["label"])}</h2>'
        html += '<p>'+value(conclusion['reason'])+'</p>'
    else:
        html = '<p>历史报告未生成三态结论，请重新分析。</p>'
    from src.research.forecast_reference import reference_description
    html += '<p style="color:#896319"><b>'+escape(reference_description(stock))+'</b></p>'
    if analysis.get('version', 2) < 4:
        from src.research.forecast_policy import validate_interval_width
        try:
            for horizon in ('week','month'):
                prediction = analysis.get(horizon) or {}
                validate_interval_width(prediction.get('predicted_return_pct'), prediction.get('range_pct'), horizon)
        except ValueError:
            html += '<p style="color:#896319">历史预测按原值保留；当前区间总宽度要求为一周≤5个百分点、一月≤12个百分点，请重新分析应用新规则。</p>'
    html += '<p><b>'+value(origin.get('category'))+'</b></p>'
    from src.research.holding_origin_view import origin_sections
    for title, detail in origin_sections(stock):
        html += section(title, detail)
    html += '<h3>表现与展望</h3><table border="1" cellpadding="10" cellspacing="0" width="100%"><tr>'
    html += ''.join('<th width="25%">'+s+'</th>' for s in ('过去表现','当下状态','一周预测','一月预测'))+'</tr><tr>'
    activation = event.get('hotspot_activation') or {}
    current = {key:activation.get(key) for key in ('status','attention_state','industry_state','price_state')}
    for key, item in current.items():
        if isinstance(item, str) and len(item) > 45:
            current[key] = item[:45]+'…'
    html += '<td>'+value(analysis.get('past_performance'))+'</td><td>'+value(current)+'</td><td>'+forecast(analysis.get('week'),compact=True)+'</td><td>'+forecast(analysis.get('month'),compact=True)+'</td></tr></table><!--HOLDING_CHART-->'
    if conclusion:
        html += section('最终结论的判断依据', {key:conclusion[key] for key in (
            'price_position','position_reason','trend_signal','trend_reason','risk_reason','evidence_ids')})
        html += section('改变结论的条件', conclusion['change_conditions'])
    html += section('商业模式', stock.get('business_model'))
    html += section('生产端现状', event.get('production_state')) + section('消费端现状', event.get('consumption_state'))
    html += section('热点启动判断', event.get('hotspot_activation'))
    html += section('入池后财务与交易事件', flow.get('financial_events_analysis'))
    html += section('新闻、乐观悲观观点与价格', flow.get('sentiment_price'))
    html += '<h3>一周预测完整理由</h3>'+forecast(analysis.get('week'))+'<h3>一月预测完整理由</h3>'+forecast(analysis.get('month'))
    html += section('独立风险核验', (roles.get('RISK') or {}).get('conclusion'))
    html += section('量化模型基线与局限', (analysis.get('quantitative') or {}).get('limitations'))
    html += section('基线价格与日期', (analysis.get('quantitative') or {}).get('anchor'))
    for key, title in (('week','一周独立模型基线'), ('month','一月独立模型基线')):
        html += section(title, (analysis.get('quantitative') or {}).get('horizons', {}).get(key))
    html += section('资料覆盖与局限', analysis.get('coverage')) + section('数据源状态', analysis.get('sources'))
    html += '<h3>新闻与事件原始证据</h3>'
    for evidence in analysis.get('evidence_catalog') or []:
        html += '<p><b>'+value(evidence.get('id'))+'</b> · '+value(evidence.get('kind'))+' · '+value(evidence.get('source'))+' · '+value(evidence.get('published_at') or evidence.get('available_at'))+'<br>'+value(evidence.get('title') or evidence.get('scope'))
        url = evidence.get('url') or evidence.get('source_url')
        if isinstance(url,str) and QUrl(url).isValid() and QUrl(url).scheme().lower() in {'https','http'} and QUrl(url).host():
            html += ' · <a href="'+escape(url, quote=True)+'">原始来源</a>'
        if evidence.get('rows'):
            html += '<br>原始记录：'+value(evidence['rows'])
        html += '</p>'
    if not analysis.get('evidence_catalog'):
        html += '<p>没有可展示的证据记录，缺失不等于没有事件。</p>'
    return html
