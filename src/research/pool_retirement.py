"""Archive inactive pool rows before removing them; no market or model calls."""
import json
from pathlib import Path
from uuid import uuid4

from src.research.report_retention import retention_dates
from src.utils.hold_stock_io import atomic_write_text, _shanghai_datetime, POOL_LOCK


def last_user_action(row, now):
    # Automatic last_selected_at must never renew the user tracking lease.
    fields = ('tracking_status_updated_at', 'watch_started_at', 'sold_at', 'purchase_date')
    values = [(key, row[key]) for key in fields if row.get(key)]
    if not values:
        origin = row.get('entry_origin') or {}
        values = [('first_selected_at', row.get('first_selected_at') or origin.get('entered_at'))]
    if not values[0][1]:
        raise ValueError('没有人工操作或首次入池时间，保留待核验')
    parsed = [(key, _shanghai_datetime(value)) for key, value in values]
    if any(stamp > now for _, stamp in parsed):
        raise ValueError('操作时间晚于复盘时点，保留待核验')
    return max(parsed, key=lambda item:item[1])


def retire_inactive_stocks(root, as_of):
    root = Path(root).resolve()
    now = _shanghai_datetime(as_of)
    cutoff, _ = retention_dates(now)
    result = dict(cutoff_date=cutoff.isoformat(), retired_symbols=[], skipped=[], manifest_path=None)
    path = root/'hold_stock.json'
    with POOL_LOCK:
        if not path.exists():
            return result
        before = path.read_bytes()
        pool = json.loads(before)
        kept, retired = [], []
        for row in pool['hold_stocks']:
            try:
                field, stamp = last_user_action(row, now)
            except (ValueError, TypeError, AttributeError) as exc:
                result['skipped'].append({'symbol':row.get('symbol'), 'reason':str(exc)})
                kept.append(row)
                continue
            if stamp.date() < cutoff:
                retired.append(dict(row=row, last_action_at=stamp.isoformat(), time_source=field))
            else:
                kept.append(row)
        if not retired:
            return result
        destination = root/'复盘/股票淘汰'/f'{now.strftime("%Y%m%dT%H%M%S")}-{uuid4().hex[:8]}.json'
        manifest = dict(version=1, retired_at=now.isoformat(), cutoff_date=cutoff.isoformat(), retired=retired,
                        rule='所有状态（含 buy）超过一个自然月无人工观察/买入/卖出操作；无操作回退首次入池。')
        # Fail closed: archive must exist before the authoritative pool changes.
        atomic_write_text(destination, json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False))
        if path.read_bytes() != before:
            raise ValueError('股票池在淘汰期间被其他进程修改，请重试；本次未覆盖股票池')
        pool.update(hold_stocks=kept, last_updated=now.date().isoformat())
        atomic_write_text(path, json.dumps(pool, ensure_ascii=False, indent=2, allow_nan=False))
        result.update(retired_symbols=[r['row']['symbol'] for r in retired], manifest_path=str(destination))
        return result
