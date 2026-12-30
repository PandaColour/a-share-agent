"""Selection v5 market background and expandable attention research."""
from html import escape

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QHBoxLayout, QSizePolicy, QToolButton, QVBoxLayout, QWidget

from src.qt.selection_process import paragraph
from src.research.report_attention_context import cited_evidence_ids
from src.research.report_narratives import screening_lines

RESEARCH_STATUS = {'DISCOVERED': '已发现', 'NEEDS_VERIFICATION': '待核验', 'RESEARCHABLE': '可研究'}
ATTENTION_STATUS = {'NEW_IN_SAMPLE': '样本中新出现', 'RISING': '样本关注升温', 'STABLE': '样本关注基本持平',
                    'FALLING': '样本关注下降', 'NOT_COMPARABLE': '样本不可比较', 'SOURCE_DIVERGENCE': '来源分歧'}
SOURCE_KINDS = {'news': '新闻', 'social': '社交讨论', 'commentary': '市场评论',
                'policy': '官方政策', 'overseas_market': '海外行情', 'market': '国内行情'}
SOURCE_REASONS = {
    'session_data_delayed': '行情延迟',
    'http_403': '访问被拒绝（403）',
    'http_429': '请求被限流（429）',
    'request_time_budget_reached': '达到请求时间上限',
    'response_size_budget_reached': '响应大小超出上限',
    'unexpected_detail_redirect': '原文链接重定向异常',
    'invalid_policy_list': '无法解析政策列表',
    'repeated_listing_page': '分页返回重复内容',
    'listing_page_budget_reached': '达到列表翻页上限',
    'detail_missing_title_body_or_publication': '原文缺少标题、正文或发布时间',
    'concept_labels_missing': '页面缺少概念名称',
    'full_publication_timestamp_unverified': '发布时间未精确到时刻',
    'public_adviser_posts_missing': '未取得公开投顾帖子',
    'frozen_historical_artifacts_required': '缺少截止时点已归档的原文',
    'no_eligible_listing_links': '未取得可用的原文链接',
    'detail_request_budget_reached': '达到原文请求上限',
    'sample_only_full_scope_not_verified': '仅有样本，完整覆盖待核验',
    'no_usable_in_scope_documents': '未取得范围内的可用文档',
    'no_usable_labels': '未取得可用标签',
}
COVERAGE_LABELS = {'COMPLETE': '完整覆盖', 'PARTIAL': '部分覆盖', 'UNAVAILABLE': '不可用', 'UNKNOWN': '未核验'}
SOURCE_LABELS = {'sina_7x24': '新浪快讯', 'ths_realtime': '同花顺快讯', 'cls_telegraph': '财联社快讯',
                 'ths_commentary': '同花顺复盘', 'ths_news_commentary': '同花顺市场评论',
                 'ths_concept_directory': '同花顺概念目录', 'ths_adviser': '同花顺公开投顾',
                 'policy_central': '中央政策', 'policy_beijing': '北京政策',
                 'policy_shanghai': '上海政策', 'policy_shenzhen': '深圳政策',
                 'weibo_hot_search': '微博热搜', 'bilibili_hot_search': 'B站热榜'}


def _coverage_label(record):
    status = _coverage(record)
    return COVERAGE_LABELS.get(status, status)



def _text(value):
    if isinstance(value, list):
        return '；'.join(filter(None, (_text(item) for item in value)))
    if isinstance(value, dict):
        if value.get('summary') or value.get('text'):
            return _text(value.get('summary') or value['text'])
        return '；'.join(_text(item) for key, item in value.items() if not key.endswith('evidence_ids'))
    return str(value) if value is not None else ''


def _escaped(value):
    return escape(_text(value)).replace('\n', '<br>')


def _items(values):
    return '<ul>' + ''.join(f'<li>{_escaped(value)}</li>' for value in values) + '</ul>'


def _source_label(record):
    name = record.get('source') or record.get('name') or record.get('kind') or '未注明来源'
    return SOURCE_LABELS.get(name, name)


def _coverage(record):
    return record.get('coverage_status') or record.get('status') or '未核验'


def background_html(report):
    context = report.get('market_context') or {}
    us = report.get('us_market_context') or {}
    date = us.get('session_date') if _coverage(us) != 'UNAVAILABLE' else None
    us_label = f'美股（实际交易日 {_text(date)}）' if date else '美股（实际交易日未核验）'
    coverage_counts = {}
    for row in report.get('context_sources', []):
        status = _coverage_label(row)
        coverage_counts[status] = coverage_counts.get(status, 0) + 1
    us_summary = context.get('us_summary')
    if date and us.get('no_new_session'):
        us_summary = '无新交易日 · ' + (_text(us_summary) or '已有行情可查')
    if _coverage(us) == 'UNAVAILABLE':
        us_summary = '未取得适用交易日行情'
        if us.get('session_date'):
            us_summary += f"（应核验交易日 {us['session_date']}）"
    unavailable = [label for key, label in (('after_hours_status', '盘后行情不可用'),
                                             ('company_events_status', '公司事件不可用'))
                   if us.get(key) == 'UNAVAILABLE']
    if unavailable:
        us_summary = ' · '.join(filter(None, [_text(us_summary), *unavailable]))
    summaries = [('国内盘面', context.get('domestic_summary') or report.get('market_summary')),
                 (us_label, us_summary),
                 ('政策增量', context.get('policy_summary')),
                 ('数据覆盖', ' · '.join(f'{status} {count}' for status, count in coverage_counts.items()))]
    return '<h3>市场背景</h3>' + '<br>'.join(
        f'<b>{_escaped(label)}</b>　{_escaped(value) or "资料不足"}' for label, value in summaries)


def evidence_details_html(ids, catalog):
    values = []
    for key in dict.fromkeys(ids):
        record = catalog.get(key)
        if not record:
            continue
        details = [SOURCE_KINDS.get(record.get('kind')), record.get('title') or record.get('name') or key,
                   record.get('issuer') or record.get('source'), record.get('stage') or record.get('policy_stage'),
                   record.get('published_at') or record.get('session_date'),
                   record.get('url') or record.get('source_url')]
        values.append(' · '.join(_text(value) for value in details if value))
    return _items(values) if values else '<p>未取得对应来源</p>'


def topic_html(topic, catalog):
    change = topic.get('attention_change') or {}
    status = RESEARCH_STATUS.get(topic.get('research_status'), '状态待核验')
    label = ATTENTION_STATUS.get(change.get('status'), '样本不可比较')
    sources = change.get('sources', [])
    html = f'<h3>{_escaped(topic.get("name"))}</h3><p>{_escaped(status)} · 24小时{_escaped(label)}</p>'
    if sources:
        html += _items(_sample_details(row) for row in sources)
    for field, title in (('aliases', '市场别名'), ('industry_themes', '产业子主题'),
                         ('summary', '线索摘要'), ('catalysts', '催化'),
                         ('bull_case', '看多论点'), ('bear_case', '看空论点'), ('neutral_case', '中性论点'),
                         ('overseas_transmission', '海外传导假设'), ('missing_information', '资料缺口')):
        if value := _text(topic.get(field)):
            html += paragraph(title, value)
    return html + evidence_details_html(cited_evidence_ids(topic), catalog)


def _sample_details(row):
    label = ATTENTION_STATUS.get(row.get('status'), '样本不可比较')
    parts = [_source_label(row), label]
    for key, window in (('current', '当前窗口'), ('previous', '对照窗口')):
        stats = row.get(key) or {}
        if 'topic_unique_posts' in stats and 'total_unique_posts' in stats:
            parts.append(f"{window} {stats['topic_unique_posts']}/{stats['total_unique_posts']} 条")
    if row.get('reason'):
        parts.append(row['reason'])
    return ' · '.join(parts)


class MarketAttentionView(QWidget):
    def __init__(self, make_browser):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        controls = QHBoxLayout()
        self.evidence_button, self.evidence = self._section(controls, layout, '背景证据与数据覆盖', make_browser)
        self.topics_button, self.topics = self._section(controls, layout, '市场关注线索', make_browser)
        controls.addStretch()
        layout.insertLayout(0, controls)
        self.hide()

    def _section(self, controls, layout, label, make_browser):
        button = QToolButton()
        button.setText(label)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        button.setCheckable(True)
        button.setArrowType(Qt.ArrowType.RightArrow)
        browser = make_browser()
        browser.setMinimumHeight(125)
        browser.setMaximumHeight(260)
        browser.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        browser.hide()
        button.toggled.connect(browser.setVisible)
        button.toggled.connect(lambda open_: button.setArrowType(
            Qt.ArrowType.DownArrow if open_ else Qt.ArrowType.RightArrow))
        controls.addWidget(button)
        layout.addWidget(browser)
        return button, browser

    def render(self, report, catalog):
        self.evidence_button.setChecked(False)
        self.topics_button.setChecked(False)
        coverage = []
        for row in report.get('context_sources', []):
            reason = row.get('reason') or row.get('stop_reason')
            gaps = row.get('gaps')
            reasons = [_text(reason), *([_text(gap) for gap in gaps] if isinstance(gaps, list) else [])]
            details = [SOURCE_REASONS.get(value, value) for value in dict.fromkeys(reasons) if value]
            last_session = row.get('latest_observed_session_date')
            coverage.append(' · '.join(_text(value) for value in (
                _source_label(row), row.get('symbol'), _coverage_label(row),
                row.get('coverage_start') or row.get('window_start'), row.get('coverage_end') or row.get('window_end'),
                f'最近返回交易日 {last_session}' if last_session else None,
                details or row.get('missing_information')) if value))
        evidence_html = evidence_details_html(cited_evidence_ids(report.get('market_context', {})), catalog)
        self.evidence.setHtml('<h3>背景证据</h3>' + evidence_html +
                              ('<h3>来源覆盖</h3>' + _items(coverage) if coverage else ''))
        topics = report.get('attention_topics', [])
        self.topics_button.setText(f'市场关注线索（{len(topics)}）')
        sections = []
        for topic in topics:
            sections.append(topic_html(topic, catalog))
            for hotspot in report.get('hotspots', []):
                if hotspot.get('topic_id') == topic.get('topic_id') and (lines := screening_lines(hotspot)):
                    sections.append(f"<h4>{_escaped(hotspot['name'])} · 上市公司核查</h4>" + _items(lines))
        self.topics.setHtml(''.join(sections) or '<p>本轮尚无可展示线索</p>')
        self.show()
