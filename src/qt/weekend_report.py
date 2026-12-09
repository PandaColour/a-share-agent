"""Readable review tables with escaped model/file content and no embedded resources."""
from html import escape

STATUSES = {'MATURED':'已到期核验','PENDING':'未到期','DATA_UNAVAILABLE':'真实行情不足',
    'CALENDAR_MISMATCH':'交易日不一致','PUBLICATION_UNKNOWN':'发布时间未知','POSTHOC_EXCLUDED':'事后生成，排除',
    'PUBLICATION_AFTER_CUTOFF':'晚于截止时点','ANCHOR_NOT_AVAILABLE':'基准尚未可得',
    'NO_FORECAST':'原报告未预测','INVALID_FORECAST':'原预测无效'}


def text(value):
    if value is None:
        return '—'
    if isinstance(value,list):
        return '；'.join(text(item) for item in value)
    return escape(str(value)).replace('\n','<br>')


def number(value, suffix=''):
    return f'{value:+.2f}{suffix}' if type(value) in (int,float) else '—'


def weekend_review_html(report, *, include_background=False):
    from src.research.review_scope import LEVEL_LABELS
    names = {symbol: stock.get('name') for symbol, stock in (report.get('history') or {}).items()}
    for row in [*(report.get('stocks') or []), *(report.get('evaluations') or [])]:
        if row.get('name') and not names.get(row.get('symbol')):
            names[row.get('symbol')] = row['name']

    def stock_label(symbol):
        name = names.get(symbol)
        return text(f'{name}（{symbol}）' if name and name != symbol else symbol)

    def visible(row):
        return include_background or row.get('review_role') not in {'BACKGROUND'}
    metrics = report.get('metrics') or {}
    html = '<h2>周末复盘</h2><p>'+text(report.get('as_of'))+' · '+text(report.get('generated_at'))+'</p>'
    cleanup = report.get('cleanup')
    if cleanup:
        html += '<p>清理完成：删除 '+text(cleanup.get('deleted_count'))+' 个报告文件；保留起点 '+text(cleanup.get('cutoff_date'))+'。<br>清单：'+text(cleanup.get('manifest_path'))+'</p>'
    html += '<p>'+ ' · '.join(label+' '+text(metrics.get(key,0)) for key,label in (
        ('matured_count','已到期'),('pending_count','待验证'),('unavailable_count','资料不足'),('excluded_count','排除')))+'</p>'
    window = report.get('review_window') or {}
    if window:
        html += '<p>本周范围：'+text(window.get('start'))+' 至 '+text(window.get('end'))+'；旧结算仅作历史背景。</p>'
    retirement = report.get('pool_retirement') or {}
    if retirement:
        html += '<p>无操作超过一自然月淘汰：'+'；'.join(stock_label(s) for s in retirement.get('retired_symbols',[]))+'；淘汰不删除历史经验，未到期预测继续结算。</p>'
    html += '<p>'+text(report.get('summary'))+'</p>'
    for key, label, identity in (('stock_reviews','个股复盘','symbol'),('hotspot_reviews','热点复盘','hotspot')):
        if report.get(key):
            html += '<h2>'+label+'</h2>'
        for item in report.get(key,[]):
            title = stock_label(item[identity]) if identity == 'symbol' else text(item[identity])
            html += '<h3>'+title+'</h3><p>'+text(item['summary'])+'<br>证据：'+text(item['evidence_ids'])+'</p>'
    html += '<h3>原预测与到期表现</h3>'
    html += '<table width="100%" border="1" cellspacing="0" cellpadding="7"><tr>'
    html += ''.join('<th>'+label+'</th>' for label in ('股票 / 周期','原预测 / 区间','实际收益','误差','核验状态'))+'</tr>'
    for row in report.get('evaluations', []):
        if not visible(row):
            continue
        band = row.get('range_pct')
        interval = ' ～ '.join(number(v,'%') for v in band) if isinstance(band,list) else '—'
        cells = [stock_label(row.get('symbol'))+' / '+('一周' if row.get('horizon')=='week' else '一月'),
                 number(row.get('predicted_return_pct'),'%')+'<br>'+interval,
                 number(row.get('actual_return_pct'),'%'),number(row.get('error_pp'),' 个百分点'),
                 text(STATUSES.get(row.get('status'),row.get('status')))]
        html += '<tr>'+''.join('<td>'+cell+'</td>' for cell in cells)+'</tr>'
    html += '</table><p>仅核对到期收盘收益，不是实际成交收益。重叠预测不是独立样本；原预测区间保留原值。</p>'
    for symbol, stock in (report.get('history') or {}).items():
        if not include_background and report.get('scope_version') == 2 and symbol not in report.get('focus_symbols',[]):
            continue
        history = stock.get('history') or {}
        html += '<h3>'+stock_label(symbol)+' · 原始逻辑与变化</h3>'
        visible_cycles = {r.get('cycle_id') for r in history.get('previous_reports', []) if visible(r)}
        for cycle in history.get('cycles') or [history]:
            if cycle.get('cycle_id') and cycle['cycle_id'] not in visible_cycles:
                continue
            original = cycle.get('original_thesis') or {}
            html += '<p>入池周期：'+text(cycle.get('entered_at') or cycle.get('tracked_since'))
            html += '<br>'+text(original.get('hypothesis') or '首次入池逻辑缺档，不能补造。')+'</p>'
        for previous in history.get('previous_reports', []):
            if not visible(previous):
                continue
            review = previous.get('entry_review') or {}
            html += '<p><b>'+text(previous.get('generated_at'))+'</b><br>'+text(review.get('changes_since_entry') or '当时报告未记录逻辑变化')+'</p>'
    html += '<h3>经验与下一轮调整</h3>'
    for lesson in report.get('lessons', []):
        html += '<p><b>'+text(LEVEL_LABELS.get(lesson.get('level'),'历史未分层'))+' · '+text(lesson.get('topic'))+'</b><br>'+text(lesson.get('observation'))
        html += '<br>调整：'+text(lesson.get('adjustment'))+'<br>验证：'+text(lesson.get('verification'))
        html += '<br>证据：'+text(lesson.get('evidence_ids'))+'</p>'
    if not report.get('lessons'):
        html += '<p>本轮没有新增经验；已有经验的验证与状态见下方，原记录保留。</p>'
    from src.research.review_lessons import LABELS
    if report.get('lesson_registry'):
        html += '<h3>累计经验与验证历史</h3><p>新经验待验证；默认 28 天复核。到期暂停使用，失效不删除。</p>'
    for lesson in report.get('lesson_registry', []):
        html += '<h4>'+text(LEVEL_LABELS.get(lesson.get('level'),'历史未分层'))+' · '+text(lesson['topic'])+' · '+text(LABELS[lesson['status']])+'</h4>'
        html += '<p>归属：'+'；'.join([*(stock_label(s) for s in lesson.get('symbols',[])), *(text(h) for h in lesson.get('hotspots',[]))])+'</p>'
        html += '<p>编号：'+text(lesson['id'])+'<br>原始观察：'+text(lesson['observation'])
        html += '<br>原始建议：'+text(lesson['adjustment'])+'<br>适用条件：'+text(lesson['applicability'])
        html += '<br>验证计划：'+text(lesson['verification'])+'<br>复核到期：'+text(lesson['review_due_at'])
        html += '<br>来源：'+text(lesson['source_report'])+'</p>'
        if lesson.get('replacement_id'):
            html += '<p>替代经验：'+text(lesson['replacement_id'])+'</p>'
        for event in lesson['history']:
            html += '<p>'+text(event['at'])+' · '+text(LABELS[event['status']])+'：'+text(event['reason'])
            html += '<br>证据：'+text(event['evidence_ids'])+'<br>来源：'+text(event.get('source_report') or '系统到期检查')+'</p>'
    html += '<h3>局限与核验依据</h3><p>'+text(report.get('limitations',[]))+'</p>'
    for row in report.get('evaluations', []):
        if not visible(row):
            continue
        html += '<p>'+text(row.get('id'))+'<br>'+text(row.get('reason'))+'<br>原报告：'+text(row.get('source_report'))+'</p>'
    return html
