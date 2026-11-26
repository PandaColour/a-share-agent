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


def weekend_review_html(report):
    metrics = report.get('metrics') or {}
    html = '<h2>周末复盘</h2><p>'+text(report.get('as_of'))+' · '+text(report.get('generated_at'))+'</p>'
    cleanup = report.get('cleanup')
    if cleanup:
        html += '<p>清理完成：删除 '+text(cleanup.get('deleted_count'))+' 个报告文件；保留起点 '+text(cleanup.get('cutoff_date'))+'。<br>清单：'+text(cleanup.get('manifest_path'))+'</p>'
    html += '<p>'+ ' · '.join(label+' '+text(metrics.get(key,0)) for key,label in (
        ('matured_count','已到期'),('pending_count','待验证'),('unavailable_count','资料不足'),('excluded_count','排除')))+'</p>'
    html += '<p>'+text(report.get('summary'))+'</p><h3>原预测与到期表现</h3>'
    html += '<table width="100%" border="1" cellspacing="0" cellpadding="7"><tr>'
    html += ''.join('<th>'+label+'</th>' for label in ('股票 / 周期','原预测 / 区间','实际收益','误差','核验状态'))+'</tr>'
    for row in report.get('evaluations', []):
        band = row.get('range_pct')
        interval = ' ～ '.join(number(v,'%') for v in band) if isinstance(band,list) else '—'
        cells = [text(row.get('symbol'))+' / '+('一周' if row.get('horizon')=='week' else '一月'),
                 number(row.get('predicted_return_pct'),'%')+'<br>'+interval,
                 number(row.get('actual_return_pct'),'%'),number(row.get('error_pp'),' 个百分点'),
                 text(STATUSES.get(row.get('status'),row.get('status')))]
        html += '<tr>'+''.join('<td>'+cell+'</td>' for cell in cells)+'</tr>'
    html += '</table><p>仅核对到期收盘收益，不是实际成交收益。重叠预测不是独立样本；原预测区间保留原值。</p>'
    for symbol, stock in (report.get('history') or {}).items():
        history = stock.get('history') or {}
        original = history.get('original_thesis') or {}
        html += '<h3>'+text(symbol)+' · 原始逻辑与变化</h3><p>'+text(original.get('hypothesis') or '首次入池逻辑缺档，不能补造。')+'</p>'
        html += '<p>开始跟踪：'+text(history.get('tracked_since'))+'</p>'
        for previous in history.get('previous_reports', []):
            review = previous.get('entry_review') or {}
            html += '<p><b>'+text(previous.get('generated_at'))+'</b><br>'+text(review.get('changes_since_entry') or '当时报告未记录逻辑变化')+'</p>'
    html += '<h3>经验与下一轮调整</h3>'
    for lesson in report.get('lessons', []):
        html += '<p><b>'+text(lesson.get('topic'))+'</b><br>'+text(lesson.get('observation'))
        html += '<br>调整：'+text(lesson.get('adjustment'))+'<br>验证：'+text(lesson.get('verification'))
        html += '<br>证据：'+text(lesson.get('evidence_ids'))+'</p>'
    if not report.get('lessons'):
        html += '<p>暂未形成可核验经验，不覆盖已有学习记录。</p>'
    html += '<h3>局限与核验依据</h3><p>'+text(report.get('limitations',[]))+'</p>'
    for row in report.get('evaluations', []):
        html += '<p>'+text(row.get('id'))+'<br>'+text(row.get('reason'))+'<br>原报告：'+text(row.get('source_report'))+'</p>'
    return html
