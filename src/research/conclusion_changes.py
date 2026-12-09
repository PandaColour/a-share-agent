"""Durable, compact daily conclusions, independent of intraday judgments and report retention."""
import hashlib
import json
from pathlib import Path
from threading import RLock

from src.research.desktop_report import validate_report
from src.research.holding_history import _report_paths
from src.utils.hold_stock_io import _shanghai_datetime, atomic_write_text, validate_stock_symbol

LABELS = {'下探等待', '上升买入', '高点卖出'}
_BACKFILL_LOCK = RLock()
_BACKFILL_STAMPS = {}


def conclusion_records(report, root):
    """Return archive paths/content for validated original reports, never aggregates."""
    if (report.get('report_kind') != 'prediction' or report.get('stock_runs')
            or str(report.get('task_id', '')).startswith('holding-')):
        return {}
    validate_report(report)
    if not report.get('generated_at'):
        return {}
    stamp = _shanghai_datetime(report['generated_at']).isoformat()
    records = {}
    for row in report['stocks']:
        label = (row.get('holding_analysis', {}).get('final_conclusion') or {}).get('label')
        if label not in LABELS:
            continue
        symbol = validate_stock_symbol(row['symbol'])
        value = dict(symbol=symbol, generated_at=stamp, label=label,
                     task_id=report.get('task_id'), data_identity='real')
        content = json.dumps(value, ensure_ascii=False, sort_keys=True)
        key = hashlib.sha256(content.encode()).hexdigest()
        records[Path(root)/'conclusion_history'/symbol/f'{key}.json'] = content
    return records


def archive_conclusions(report, root):
    for path, content in conclusion_records(report, root).items():
        if not path.exists():
            atomic_write_text(path, content)


def _backfill(root, symbols):
    if not symbols:
        return
    # Scan original runs once for the whole page, not once per stock.
    paths = set(_report_paths(root, symbols[0]))
    for symbol in symbols[1:]:
        paths.update((root/symbol).glob('????-??-??.json'))
    with _BACKFILL_LOCK:
        cached = _BACKFILL_STAMPS.setdefault(root, {})
        for path in paths:
            try:
                if path.is_symlink() or not path.resolve().is_relative_to(root):
                    continue
                stat = path.stat()
                signature = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
                if cached.get(path) == signature:
                    continue
                report = json.loads(path.read_text(encoding='utf-8'))
                records = conclusion_records(report, root)
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                continue
            # A storage failure must not silently appear as an unchanged conclusion.
            for target, content in records.items():
                if not target.exists():
                    atomic_write_text(target, content)
            cached[path] = signature
        _BACKFILL_STAMPS[root] = {p: s for p, s in cached.items() if p in paths}


def _change(root, stock, now):
    start_value = stock.get('watch_started_at') or stock.get('purchase_date')
    missing = '缺少观察日期' if stock.get('buy_flag') == 'watch' else '缺少买入/观察日期'
    try:
        if not start_value:
            raise ValueError(missing)
        start = _shanghai_datetime(start_value)
    except (ValueError, TypeError):
        return f'—\n{missing}', '无法界定结论变更的比较起点，请补充买入/观察日期。'
    if start > now:
        return '—\n起点晚于当前时间', '请检查买入/观察日期。'
    # An earlier sold cycle must never become the baseline of a new admission.
    entered = (stock.get('entry_origin') or {}).get('entered_at') or stock.get('first_selected_at')
    try:
        cycle = _shanghai_datetime(entered) if entered else None
    except (ValueError, TypeError):
        cycle = None
    records = []
    for path in (root/'conclusion_history'/stock['symbol']).glob('*.json'):
        value = json.loads(path.read_text(encoding='utf-8'))
        stamp = _shanghai_datetime(value['generated_at'])
        if (value.get('symbol') == stock['symbol'] and value.get('data_identity') == 'real'
                and value.get('label') in LABELS and stamp <= now
                and (cycle is None or stamp >= cycle)):
            records.append((stamp, value['label']))
    records = sorted(set(records))
    previous = None
    change = None
    for stamp, label in records:
        if stamp >= start and previous is not None and previous != label:
            change = (stamp, previous, label)
        previous = label
    if change:
        stamp, old, new = change
        return (f'{stamp:%Y-%m-%d}\n{old} → {new}',
                f'最近一次日级结论变更：{stamp:%Y-%m-%d %H:%M:%S}\n{old} → {new}\n'
                f'比较起点：{start:%Y-%m-%d %H:%M:%S}；同结论重复发布不更新日期。')
    if previous is None:
        return f'{start:%Y-%m-%d}\n暂无有效日级结论', '未找到可比较的有效日级报告。'
    return (f'{start:%Y-%m-%d}\n未变更（{previous}）',
            '已保存的有效日级报告中未发现起点后的结论变化，沿用买入/观察日期。'
            '\n仅比较可追溯记录；此前已删除或缺失的历史无法还原，盘中判断不参与。')


def collect_conclusion_changes(root, stocks, *, as_of=None):
    root = Path(root).resolve()
    now = _shanghai_datetime(as_of)
    symbols = [validate_stock_symbol(s['symbol']) for s in stocks]
    _backfill(root, symbols)
    return {s['symbol']: _change(root, s, now) for s in stocks}


def latest_conclusion_change(root, stock, *, as_of=None):
    return collect_conclusion_changes(root, [stock], as_of=as_of)[stock['symbol']]
