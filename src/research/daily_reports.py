"""Validated real research reports, grouped by Shanghai execution day."""
import json
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from src.utils.app_config import get_output_dir
from zoneinfo import ZoneInfo

from src.research.desktop_report import validate_report
from src.research.report_narratives import narrative_markdown
from src.utils.hold_stock_io import (
    atomic_write_text, validate_selected_stocks, validate_stock_symbol,
)


def _validate_daily_report(report, symbol=None):
    validate_report(report)
    if report.get('data_identity') != 'real':
        raise ValueError('按日报告只接受真实数据')
    kind = report.get('report_kind')
    if kind not in {'selection', 'prediction'}:
        raise ValueError('按日报告类型必须为 selection 或 prediction')
    if symbol is None:
        if kind != 'selection':
            raise ValueError('大盘目录只接受选股报告')
        validate_selected_stocks(report['stocks'])
    else:
        validate_stock_symbol(symbol)
        if kind != 'prediction' or len(report['stocks']) != 1 or report['stocks'][0]['symbol'] != symbol:
            raise ValueError('个股目录只接受对应股票的单股预测报告')
    json.dumps(report, ensure_ascii=False, allow_nan=False)


def _markdown_report(report, day, symbol):
    title = f'{symbol} 预测报告' if symbol else '大盘选股报告'
    lines = [f'# {title}', '', f'运行日期：{day}（上海）', '', '数据身份：真实数据', '']
    if report.get('as_of'):
        lines.extend([f"数据日期：{report['as_of']}", ''])
    process_report = report.get('report_kind') == 'selection' and report.get('report_version', 1) >= 4
    if report.get('report_kind') == 'selection' and 'tracking_pool_count' in report and not process_report:
        lines.extend([f"本轮入选：{len(report['stocks'])} 只；持续跟踪池：{report['tracking_pool_count']} 只。",
                      f"新增：{report['newly_added_count']} 只；再次入选：{report['reselected_count']} 只；"
                      f"保留旧任务：{report['retained_count']} 只。", '',
                      '入选表示具备持续观察资格，不代表买入建议。', ''])
    for row in ([] if process_report else report['stocks']):
        lines.extend([f"## {row['symbol']} {row.get('name', '')}", ''])
        if row.get('selection_reason'):
            lines.extend([row['selection_reason'], ''])
        if row.get('evidence_ids'):
            lines.extend(['证据：' + '、'.join(row['evidence_ids']), ''])
        if row.get('predicted_return_5d_pct') is not None:
            lines.extend([f"五日预测涨跌幅：{row['predicted_return_5d_pct']}%", ''])
    if not report['stocks']:
        lines.extend(['本次未选出符合证据要求的股票。', ''])
    lines.extend(narrative_markdown(report))
    lines.extend(['## 完整研究结果', '', '```json',
                  json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), '```', ''])
    return '\n'.join(lines)


def daily_report_path(output_dir, *, symbol=None):
    if symbol is not None:
        validate_stock_symbol(symbol)
    day = datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()
    root = Path(output_dir)
    directory = root / (symbol if symbol else '大盘')
    if not directory.resolve().is_relative_to(root.resolve()):
        raise ValueError('报告路径不得越出输出目录')
    return directory / f'{day}.json'


def write_daily_report(report, output_dir, *, symbol=None) -> Path:
    """Write successful JSON/Markdown for today's real execution, overwriting today."""
    _validate_daily_report(report, symbol)
    path = daily_report_path(output_dir, symbol=symbol)
    day = path.stem
    content = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    markdown = _markdown_report(report, day, symbol)
    from src.research.conclusion_changes import conclusion_records
    conclusions = conclusion_records(report, output_dir) if symbol else {}
    # JSON is the discovery marker: publish only once the human-readable file exists.
    markdown_path = path.with_suffix('.md')
    previous_markdown = markdown_path.read_text(encoding='utf-8') if markdown_path.exists() else None
    atomic_write_text(markdown_path, markdown)
    try:
        with _restore_files_on_error([path, *conclusions]):
            atomic_write_text(path, content)
            for target, value in conclusions.items():
                atomic_write_text(target, value)
    except BaseException:
        if previous_markdown is None:
            markdown_path.unlink(missing_ok=True)
        else:
            atomic_write_text(markdown_path, previous_markdown)
        raise
    return path


@contextmanager
def _restore_files_on_error(paths):
    previous = {path: path.read_text(encoding='utf-8') if path.exists() else None for path in paths}
    try:
        yield
    except BaseException:
        for path, original in previous.items():
            if original is None:
                path.unlink(missing_ok=True)
            elif not path.exists() or path.read_text(encoding='utf-8') != original:
                atomic_write_text(path, original)
        raise


def _summary_paths(root, outcome_path):
    return [root / 'full_analysis.json', root / 'full_analysis.md', Path(outcome_path)]


def _publish_summary(report, root, outcome_path):
    from src.research.run_summary import write_summary
    write_summary(report, root)
    atomic_write_text(outcome_path, json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))


def commit_selection_report(report, output_dir, *, outcome_path):
    """Publish the pool and its daily report together, restoring prior files on error."""
    from src.utils.hold_stock_io import replace_selected_stocks
    _validate_daily_report(report)
    from src.research.thesis_store import archive_report_theses, publish_thesis_refs, reconcile_report_publication
    root = Path(output_dir)
    # Immutable leftovers are explicitly unpublished until this transaction succeeds.
    try:
        theses = archive_report_theses(report, root)
    except BaseException:
        reconcile_report_publication(report, root)
        raise
    daily_path = daily_report_path(root)
    pool_path = root / 'hold_stock.json'
    paths = [pool_path, daily_path, daily_path.with_suffix('.md'), root / 'theses/published.json',
             *_summary_paths(root, outcome_path)]
    report.update(daily_report=str(daily_path), hold_stock_path=str(pool_path))
    report.setdefault('generated_at', datetime.now(ZoneInfo('Asia/Shanghai')).isoformat())
    try:
        with _restore_files_on_error(paths):
            replace_selected_stocks(report['stocks'], output_dir=root, selection_metadata={
                'ok': True, 'data_identity': 'real', 'task_id': report['task_id'],
                'snapshot_id': report['snapshot_id'], 'as_of': report['as_of'],
                'report_path': str(daily_path), 'selected_at': report['generated_at']})
            pool_metadata = json.loads(pool_path.read_text(encoding='utf-8'))['selection_metadata']
            publication_report = dict(report)
            publication_report.update({key: pool_metadata[key] for key in
                                       ('tracking_pool_count', 'newly_added_count', 'reselected_count', 'retained_count')})
            if report.get('mode') == 'both' and not publication_report['tracking_pool_count']:
                publication_report.update(stage_status='NO_STOCKS_SELECTED',
                                          prediction_note='本轮未选中股票，持续跟踪池为空，无个股预测任务。')
            write_daily_report(publication_report, root)
            _publish_summary(publication_report, root, outcome_path)
            publish_thesis_refs(theses, root)
    except BaseException:
        reconcile_report_publication(report, root)
        raise
    report.update(publication_report)
    return pool_path, daily_path


def commit_prediction_reports(report, individual_reports, output_dir, *, outcome_path):
    from src.research.conclusion_changes import conclusion_records
    root = Path(output_dir)
    daily_paths = [daily_report_path(root, symbol=single['stocks'][0]['symbol']) for single in individual_reports]
    paths = [path for daily in daily_paths for path in (daily, daily.with_suffix('.md'))]
    paths.extend(_summary_paths(root, outcome_path))
    for single in individual_reports:
        paths.extend(conclusion_records(single, root))
    with _restore_files_on_error(paths):
        report['daily_reports'] = [str(path) for path in daily_paths]
        for single in individual_reports:
            write_daily_report(single, root, symbol=single['stocks'][0]['symbol'])
        _publish_summary(report, root, outcome_path)


def load_latest_market_selection(output_dir=None):
    """Return the latest valid market selection, skipping invalid historical files."""
    root = get_output_dir(output_dir)
    directory = root / '大盘'
    for path in sorted(directory.glob('????-??-??.json'), reverse=True):
        try:
            datetime.strptime(path.stem, '%Y-%m-%d')
            report = json.loads(path.read_text(encoding='utf-8'))
            _validate_daily_report(report)
        except (OSError, ValueError, TypeError, KeyError):
            continue
        return report
    return None
