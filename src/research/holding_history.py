"""Read-only, same-root history for comparing a holding with its admission thesis."""
from __future__ import annotations

import json
import os
from pathlib import Path

from src.research.industrial_evidence import cutoff_datetime
from src.research.holding_record import saved_selection_reason
from src.utils.hold_stock_io import validate_stock_symbol

ENTRY_REVIEW_SHAPE = {
    'status': 'ALIGNED/DIVERGED/PENDING/UNKNOWN',
    'original_logic': '首次入池逻辑及原始来源；缺档明确未知',
    'changes_since_entry': '入池后生产、消费、资金、情绪与价格变化，区分背景和缺口',
    'supporting_changes': ['支持原逻辑的新变化与日期'],
    'contradicting_changes': ['偏离原逻辑的新变化与日期'],
    'next_checks': ['下一步可核验事项与兑现条件'],
    'evidence_ids': [],
}
_EXCLUDED_DIRS = {'verification', 'validation', 'test', 'tests', 'demo', 'mock', '.git'}
HISTORY_PUBLICATION_LIMITATION = (
    '并发汇总的完成时间不是个股原始发布时间；只纳入可读取的原始个股报告，'
    '原始报告缺失的汇总条目已排除，不据汇总时间推算预测窗口。')


def _inside(root, path):
    resolved = path.resolve()
    return resolved if resolved.is_relative_to(root) else None


def _report_paths(root, symbol):
    # The run artifact survives same-day publication overwrites. Never scan arbitrary
    # output subtrees (especially validation fixtures), or follow directory symlinks.
    run_roots = [root / 'runs', *(day / 'runs' for day in sorted(root.glob('????-??-??'))
                                if day.is_dir() and not day.is_symlink())]
    for runs in run_roots:
        if not runs.is_dir() or runs.is_symlink():
            continue
        for current, directories, files in os.walk(runs, followlinks=False):
            directories[:] = sorted(name for name in directories
                if name.lower() not in _EXCLUDED_DIRS and not (Path(current)/name).is_symlink())
            if 'outcome.json' in files:
                yield Path(current) / 'outcome.json'
    yield from sorted((root / symbol).glob('????-??-??.json'))
    yield from sorted((root / 'history').glob('*/full_analysis.json'))
    yield root / 'full_analysis.json'


def _forecast_identity(root, report, row, path):
    """Identify an archived forecast, never infer identity from predicted values."""
    prediction_id = row.get('prediction_id')
    if isinstance(prediction_id, str) and prediction_id.strip():
        return ('prediction', prediction_id)
    artifacts = report.get('research_artifacts')
    if isinstance(artifacts, str) and artifacts.strip():
        directory = Path(artifacts)
        directory = _inside(root, directory if directory.is_absolute() else root / directory)
        if directory is not None:
            return ('artifacts', str(directory))
    task = report.get('task_id')
    if isinstance(task, str) and task.strip():
        return ('task', task)
    # Missing provenance must not merge independent research just because its
    # numeric forecast, null forecast or generation timestamp happens to match.
    return ('path', str(path))


def _original_report_rank(item, root):
    report, path = item['report'], Path(item['path'])
    artifacts = report.get('research_artifacts')
    canonical = False
    if isinstance(artifacts, str) and artifacts.strip():
        directory = Path(artifacts)
        directory = _inside(root, directory if directory.is_absolute() else root / directory)
        canonical = directory is not None and path == directory / 'outcome.json'
    return (not canonical, cutoff_datetime(report['generated_at']), str(path))


def read_holding_history(root, symbol, as_of):
    """Return valid real predictions as ``{report, row, path}``, oldest first.

    Missing/invalid generation times are not guessed from filenames. Deduplication
    follows the prediction ID or original run, with task fallback for old reports.
    Concurrent aggregates are excluded: their completion time cannot establish an
    individual prediction's publication. See HISTORY_PUBLICATION_LIMITATION.
    """
    from src.research.desktop_report import validate_report

    root = Path(root).resolve()
    validate_stock_symbol(symbol)
    cutoff = cutoff_datetime(as_of)
    found, visited = {}, set()
    for candidate in _report_paths(root, symbol):
        try:
            path = _inside(root, candidate)
            if path is None or path in visited or not path.is_file():
                continue
            if any(part.lower() in _EXCLUDED_DIRS for part in path.relative_to(root).parts[:-1]):
                continue
            visited.add(path)
            report = json.loads(path.read_text(encoding='utf-8'))
            validate_report(report)
            if report.get('report_kind') != 'prediction':
                continue
            if report.get('stock_runs') or str(report.get('task_id', '')).startswith('holding-'):
                continue
            generated = cutoff_datetime(report['generated_at'])
            if generated > cutoff:
                continue
            # as_of may contain a timestamp; date-only values denote a trading day,
            # not an assertion that the report used that day's final microsecond.
            research_date = report.get('as_of')
            if research_date:
                research_time = cutoff_datetime(research_date)
                if len(research_date) == 10:
                    research_time = research_time.replace(hour=0, minute=0, second=0, microsecond=0)
                if research_time > cutoff:
                    continue
            json.dumps(report, allow_nan=False)
            row = next((row for row in report['stocks'] if row['symbol'] == symbol), None)
            if row is None:
                continue
            key = (_forecast_identity(root, report, row, path), symbol)
            item = {'report': report, 'row': row, 'path': str(path)}
            previous = found.get(key)
            if previous is None or _original_report_rank(item, root) < _original_report_rank(previous, root):
                found[key] = item
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
    return sorted(found.values(), key=lambda item: (
        cutoff_datetime(item['report']['generated_at']), item['path']))


def _original_thesis(root, symbol, as_of, selected, limitations):
    origin = selected.get('entry_origin') or {}
    if origin.get('selection_source') == 'manual':
        limitations.append('用户主动选择入池，未提交原始产业假设；不能将缺少假设判定为假设失效。')
        return None, None
    reference = origin.get('thesis_ref') if isinstance(origin, dict) else None
    if not isinstance(reference, str) or not reference.strip():
        limitations.append('首次入池未保存原始假设引用；不以最新假设或当前选股原因补造历史。')
        return None, None
    try:
        path = Path(reference)
        path = _inside(root, path if path.is_absolute() else root / path)
        if path is None or not path.is_relative_to(root / 'theses'):
            raise ValueError('原始假设引用越出当前根目录的假设档案')
        thesis = json.loads(path.read_text(encoding='utf-8'))
        if (not isinstance(thesis, dict) or thesis.get('symbol') != symbol
                or not isinstance(thesis.get('hypothesis'), str) or not thesis['hypothesis'].strip()):
            raise ValueError('原始假设内容或股票身份无效')
        if thesis.get('as_of') and str(thesis['as_of'])[:10] > str(as_of)[:10]:
            raise ValueError('原始假设晚于研究截止日期')
        json.dumps(thesis, allow_nan=False)
        return thesis, str(path)
    except (OSError, ValueError, TypeError):
        limitations.append('首次入池假设档案缺失、不可读、超出当前根目录或身份/时点无效；原逻辑未知。')
        return None, None


def _summary(item):
    report, row = item['report'], item['row']
    holding = row.get('holding_analysis') or {}
    return {'source_path': item['path'], 'task_id': report.get('task_id'),
            'generated_at': report['generated_at'], 'as_of': report.get('as_of'),
            'anchor': {'date': row.get('last_bar_date'), 'price': row.get('reference_close')},
            'week': holding.get('week') or {
                'horizon_sessions': 5, 'predicted_return_pct': row.get('predicted_return_5d_pct'),
                'due_date': row.get('due_trading_day'),
                'range_pct': row.get('forecast_range_5d_pct'), 'reason': row.get('prediction_reason')},
            'month': holding.get('month'), 'final_conclusion': holding.get('final_conclusion'),
            'thesis': row.get('thesis'), 'thesis_assessment': row.get('thesis_assessment'),
            'entry_review': holding.get('entry_review')}


def _selection_record(root, selected, history, as_of):
    """Retain legacy prose as a dated research record, never fabricate admission."""
    origin = selected.get('entry_origin') or {}
    if origin.get('selection_source') == 'manual':
        return {'reason': origin.get('selection_reason') or '用户主动选择',
                'source_type': 'MANUAL', 'source_path': str(root/'hold_stock.json'),
                'source_field': 'entry_origin.selection_reason', 'recorded_at': origin.get('entered_at'),
                'is_original_admission': True}
    for item in history:
        reason = saved_selection_reason(item['row'].get('selection_reason'))
        if reason:
            return {'reason': reason, 'source_type': 'ARCHIVED_REPORT',
                    'source_path': item['path'], 'source_field': 'stocks[].selection_reason',
                    'recorded_at': item['report']['generated_at'], 'is_original_admission': False}
    reason = saved_selection_reason(selected.get('selection_reason'))
    # A current pool record is useful but cannot be backdated to an older cutoff.
    updated = selected.get('last_selected_at') or selected.get('first_selected_at')
    if updated:
        try:
            if cutoff_datetime(updated) > cutoff_datetime(as_of):
                return None
        except (ValueError, TypeError):
            return None
    if reason:
        return {'reason': reason, 'source_type': 'POOL_RECORD', 'source_path': str(root/'hold_stock.json'),
                'source_field': 'hold_stocks[].selection_reason', 'recorded_at': None,
                'is_original_admission': False}
    return None


def collect_holding_history(root, symbol, as_of, selected):
    """Preserve admission provenance; latest pool thesis is deliberately not a fallback."""
    root = Path(root).resolve()
    limitations = ['历史报告是当时的研究判断，不是已实现事实；须结合当前可得证据复核。',
                   HISTORY_PUBLICATION_LIMITATION]
    original, source = _original_thesis(root, symbol, as_of, selected, limitations)
    origin = selected.get('entry_origin') or {}
    entered = origin.get('entered_at') or selected.get('first_selected_at')
    tracked = selected.get('analysis_tracking_started_at')
    tracked_source = 'analysis_tracking_started_at' if tracked else 'first_selected_at_fallback'
    if not tracked:
        tracked = selected.get('first_selected_at')
        limitations.append('缺少独立开始跟踪时间，回退首次入池时间；不能认定此前已执行分析。')
    try:
        # A manual watch/buy action starts a return baseline, not research history.
        # Only admission to a new cycle (especially after sell) cuts off old reports.
        start = cutoff_datetime(entered) if entered else None
        # A legacy date-only admission has unknown intraday timing. Include that
        # day's reports, with the ambiguity disclosed, rather than assume 23:59.
        if entered and len(entered) == 10:
            start = start.replace(hour=0, minute=0, second=0, microsecond=0)
    except (ValueError, TypeError):
        start = None
        limitations.append('入池时间格式无效，无法界定历史对照范围。')
    if start is None and selected.get('tracking_history'):
        # Never merge a known closed cycle into a new cycle with missing provenance.
        limitations.append('存在已结束周期但本轮入池时间缺失，暂不合并历史报告。')
        history = []
    else:
        history = read_holding_history(root, symbol, as_of)
    history = [item for item in history
               if start is None or cutoff_datetime(item['report']['generated_at']) >= start]
    selection_record = _selection_record(root, selected, history, as_of) if not original else None
    summaries = [_summary(item) for item in history]
    if not summaries:
        limitations.append('截止本次研究时点没有可用的同股历史报告，无法比较前后预测变化。')
    return {'original_thesis': original, 'original_thesis_status': 'RECORDED' if original else 'UNKNOWN',
            'original_thesis_source_path': source, 'entered_at': entered,
            'selection_record': selection_record,
            'tracked_since': tracked, 'tracked_since_source': tracked_source,
            'history_scope': ('同一入池周期的已发表报告；观察/买入按钮时间不截断研究历史。' if start else
                              '首次入池时间未知：仅作已存同股报告的历史对照，不声称全部属于入池后。'),
            'previous_reports': summaries, 'limitations': limitations}


def after_entry_market(bars, entered_at):
    """Identify completed closing observations after admission, never pre-entry gains."""
    result = {'status': 'UNKNOWN', 'bar_count': 0, 'first_date': None, 'last_date': None,
              'note': '缺少有效入池时间，不能把历史行情标作入池后表现。'}
    try:
        entered = cutoff_datetime(entered_at)
    except (ValueError, TypeError):
        return result
    dates = [day for day in bars.dates if cutoff_datetime(day+'T15:00:00+08:00') >= entered]
    result.update(status='AVAILABLE' if dates else 'NO_POST_ENTRY_BARS', bar_count=len(dates),
                  first_date=dates[0] if dates else None, last_date=dates[-1] if dates else None,
                  note='仅列入池后已完成收盘，不能据此声称成交收益或完整入池收益。' if dates else
                       '入池后尚无完整收盘；已有K线全部属于入池前背景，不能据此判断入池后涨跌。')
    return result


def validate_entry_review(value, allowed, stock=None):
    """Validate a longitudinal EVENT result without turning research into evidence."""
    if not isinstance(value, dict):
        raise ValueError('持股研究缺少 entry_review')
    if value.get('status') not in {'ALIGNED', 'DIVERGED', 'PENDING', 'UNKNOWN'}:
        raise ValueError('入池逻辑核验状态无效')
    for key in ('original_logic', 'changes_since_entry'):
        if not isinstance(value.get(key), str) or not value[key].strip():
            raise ValueError(f'入池逻辑核验缺少 {key}')
    for key in ('supporting_changes', 'contradicting_changes', 'next_checks'):
        items = value.get(key)
        if (not isinstance(items, list) or any(not isinstance(v, str) or not v.strip() for v in items)
                or key == 'next_checks' and not items):
            raise ValueError(f'入池逻辑核验 {key} 必须为文本列表，next_checks 不可为空')
    refs = value.get('evidence_ids')
    if not isinstance(refs, list) or any(not isinstance(ref, str) or ref not in allowed for ref in refs):
        invalid = ([str(ref)[:100] for ref in refs if not isinstance(ref, str) or ref not in allowed][:5]
                   if isinstance(refs, list) else ['非列表'])
        raise ValueError('入池逻辑核验证据引用无效：' + ', '.join(invalid)
                         + '；须同时属于本股白名单及本股顶层 evidence_ids')
    if value['status'] in {'ALIGNED', 'DIVERGED'} and not refs:
        raise ValueError('入池逻辑符合或偏离判断缺少可追溯证据')
    if stock is not None:
        longitudinal = stock.get('longitudinal') or {}
        if not longitudinal.get('original_thesis') and value['status'] != 'UNKNOWN':
            raise ValueError('缺少原始入池假设时 entry_review 必须 UNKNOWN')
