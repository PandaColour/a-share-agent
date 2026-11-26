"""Shared report sections: show recorded reasons and explain missing origin once."""
from src.research.holding_record import saved_selection_reason


def origin_sections(stock):
    analysis = stock.get('holding_analysis') or {}
    origin = analysis.get('provenance') or {}
    longitudinal = analysis.get('longitudinal') or {}
    original = longitudinal.get('original_thesis') or {}
    record = longitudinal.get('selection_record') or {}
    manual = origin.get('selection_source') == 'manual' or record.get('source_type') == 'MANUAL'
    sections, gaps = [], []
    if origin.get('entered_at'):
        sections.append(('首次入池', origin['entered_at']))
    else:
        gaps.append('首次入池时间未记录，开始跟踪时间不能代替首次选股时间')
    if origin.get('purchase_date'):
        sections.append(('买入日期', origin['purchase_date']))
    roles = origin.get('hotspot_roles') or []
    if roles:
        sections.append(('入池热点与端归属', roles))
    elif not manual:
        gaps.append('首次热点及生产/消费端归属未记录')
    if longitudinal.get('tracked_since'):
        sections.append(('开始跟踪', longitudinal['tracked_since']))
    if original.get('hypothesis'):
        sections.append(('原始入池逻辑', original['hypothesis']))
        if longitudinal.get('original_thesis_source_path'):
            sections.append(('原始逻辑来源', longitudinal['original_thesis_source_path']))
    elif manual:
        sections.append(('入池理由', record.get('reason') or origin.get('selection_reason') or '用户主动选择'))
        gaps.append('手动加入未指定产业假设，由持股分析独立研究；不将未指定假设判为失效')
    else:
        # Old reports already carry selection_reason; render it even before rerun.
        reason = saved_selection_reason(record.get('reason')) or saved_selection_reason(stock.get('selection_reason'))
        if reason:
            sections.append(('已保存的选股理由', reason))
            source = record.get('source_path') or '当前报告内保存的 selection_reason 字段'
            if record.get('recorded_at'):
                source += '；记录时间：' + record['recorded_at']
            sections.append(('选股理由来源', source))
            gaps.append('缺少原始假设档案引用；以上为可追溯的选股理由，未确认就是首次入池版本')
        else:
            gaps.append('原始假设档案和已保存的选股理由均未找到')
    if analysis.get('entry_review'):
        title = '入池以来的变化' if original else '已保存理由与后续变化对照'
        review = dict(analysis['entry_review'])
        if not original and (manual or record.get('reason') or saved_selection_reason(stock.get('selection_reason'))):
            # The saved reason and source are shown above; do not repeat the
            # model's missing-origin preamble in the changes section.
            review.pop('original_logic', None)
            if review.get('status') == 'UNKNOWN':
                review.pop('status', None)
        sections.append((title, _known_values(review)))
    market = longitudinal.get('after_entry_market')
    if market and market.get('status') != 'UNKNOWN':
        sections.append(('入池后行情覆盖', market))
    history = longitudinal.get('previous_reports') or []
    if history:
        sections.append(('历史研究对照', _history_overview(history)))
    else:
        gaps.append('本报告未接入可用的历史研究对照')
    if gaps:
        sections.append(('历史记录说明', '；'.join(gaps) + '。'))
    # Detailed collection limitations remain in the JSON, not repeated as empty
    # origin fields throughout the visible report.
    if history and longitudinal.get('history_scope'):
        sections.append(('历史对照范围', longitudinal['history_scope']))
    return sections


def _history_overview(history):
    """Show prior forecasts and their provenance without nesting entire old reports."""
    result = []
    for report in history:
        entry = {key: report.get(key) for key in ('generated_at', 'source_path', 'anchor')}
        conclusion = report.get('final_conclusion') or {}
        if conclusion.get('label'):
            entry['final_conclusion'] = conclusion['label']
        for horizon in ('week', 'month'):
            forecast = report.get(horizon)
            if not isinstance(forecast, dict):
                continue
            entry[horizon] = {key: forecast.get(key) for key in (
                'predicted_return_pct', 'range_pct', 'due_date')}
            if forecast.get('predicted_return_pct') is None:
                entry[horizon]['note'] = '当时未给出数值预测'
        result.append(_known_values(entry))
    return result


def _known_values(value):
    if isinstance(value, dict):
        return {key: _known_values(item) for key, item in value.items()
                if item is not None and item != '' and item != [] and item != {}}
    if isinstance(value, list):
        return [_known_values(item) for item in value]
    return value
