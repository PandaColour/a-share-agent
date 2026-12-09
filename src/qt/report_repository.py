"""Read successful dated reports without triggering analysis or changing the pool."""
from datetime import datetime
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from src.research.desktop_report import validate_report
from src.utils.hold_stock_io import validate_stock_symbol, holding_analysis_eligible


def report_kind(report):
    return report.get('report_kind') or ('selection' if report.get('mode') == 'select' else 'prediction')


def read_report(path):
    report = json.loads(Path(path).read_text(encoding='utf-8'))
    validate_report(report)
    return report


def _rank(path, report):
    try:
        value = datetime.fromisoformat(report.get('generated_at') or report.get('as_of'))
        # Older local reports omitted the timezone; execution dates are Shanghai dates.
        stamp = value.replace(tzinfo=ZoneInfo('Asia/Shanghai')).timestamp() if value.tzinfo is None else value.timestamp()
    except (ValueError, TypeError):
        stamp = 0
    return stamp, path.stat().st_mtime_ns


def latest_report(root, kind, symbol=None):
    root = Path(root)
    directory = None
    if kind == 'selection':
        directory = root / '大盘'
    elif symbol:
        directory = root / validate_stock_symbol(symbol)
    paths = [root/'full_analysis.json', *root.glob('history/*/full_analysis.json')]
    if directory is not None:
        paths.extend(directory.glob('????-??-??.json'))
    best = None
    for path in set(paths):
        try:
            report = read_report(path)
            if report_kind(report) != kind:
                continue
            if symbol and not any(row['symbol'] == symbol for row in report['stocks']):
                continue
            stamp, modified = _rank(path, report)
            # A daily report retains role details omitted from its aggregate copy.
            # Prefer it for the same generation, but never over a newer report.
            rank = (stamp, path.parent == directory, modified)
            if best is None or rank > best[0]:
                best = (rank, path, report)
        except (OSError, ValueError, TypeError, KeyError):
            continue
    if best is None:
        return None, None
    _, path, report = best
    return path, report


def pool_stocks(root, *, holding_only=False, as_of=None):
    path = Path(root)/'hold_stock.json'
    if path.exists():
        data = json.loads(path.read_text(encoding='utf-8'))
        rows = data.get('hold_stocks')
        if not isinstance(rows, list):
            raise ValueError('股票池 hold_stocks 格式无效')
    else:
        _, report = latest_report(root, 'prediction')
        rows = report['stocks'] if report else []
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('股票池条目必须为对象')
        if holding_only and not holding_analysis_eligible(row, as_of):
            continue
        symbol = validate_stock_symbol(row.get('symbol'))
        result[symbol] = dict(row, symbol=symbol, name=row.get('name') or symbol)
    return list(result.values())


def latest_holding_conclusion(root, symbol):
    """Read the same latest successful report used by the holding report page."""
    path, report = latest_report(root, 'prediction', symbol)
    if report is None:
        return '暂无结论', '尚无成功的个股分析报告'
    row = next(row for row in report['stocks'] if row['symbol'] == symbol)
    holding = row.get('holding_analysis') or {}
    conclusion = holding.get('final_conclusion') if isinstance(holding, dict) else None
    label = conclusion.get('label') if isinstance(conclusion, dict) else None
    if label not in {'下探等待', '上升买入', '高点卖出'}:
        return '暂无结论', f'最新报告未包含有效的最终结论：{path}'
    try:
        stamp = datetime.fromisoformat(report['generated_at'])
        stamp = stamp.replace(tzinfo=ZoneInfo('Asia/Shanghai')) if stamp.tzinfo is None else stamp.astimezone(ZoneInfo('Asia/Shanghai'))
        when = stamp.strftime('%Y-%m-%d %H:%M')
    except (KeyError,ValueError,TypeError):
        when = '报告时间未知'
    return f'{label}\n{when}', f"{label} · {when}\n{conclusion.get('reason', '')}\n报告：{path}"
