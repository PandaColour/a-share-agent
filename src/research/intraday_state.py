"""Intraday time, evidence and publication rules; no network or GUI work."""
from copy import deepcopy
from datetime import datetime
import hashlib
import json
import math
import re
from pathlib import Path
import threading
from uuid import uuid4
from zoneinfo import ZoneInfo

from src.utils.hold_stock_io import atomic_write_text, normalize_buy_flag, validate_stock_symbol

TZ = ZoneInfo('Asia/Shanghai')
LABELS = {'下跌等待', '上升买入', '高点卖出'}


def local_time(value=None):
    if value is None:
        return datetime.now(TZ)
    stamp = datetime.fromisoformat(value) if isinstance(value, str) else value
    return stamp.replace(tzinfo=TZ) if stamp.tzinfo is None else stamp.astimezone(TZ)


def monitor_slot(now):
    now = local_time(now)
    minute = now.hour * 60 + now.minute
    if not (570 <= minute <= 690 or 780 <= minute <= 900):
        return None
    return now.replace(minute=now.minute // 5 * 5, second=0, microsecond=0)


def collection_hours(now):
    now = local_time(now)
    return 560 <= now.hour * 60 + now.minute <= 900


def active_stocks(rows):
    return [row for row in rows if normalize_buy_flag(row.get('buy_flag')) in {'watch', 'buy'}]


def episode_key(row):
    fields = {key: row.get(key) for key in ('symbol', 'buy_flag', 'watch_started_at', 'purchase_date', 'cost', 'tracking_status_updated_at')}
    return hashlib.sha256(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:20]


def is_suspended(symbol, records, now):
    for row in records:
        if row.get('ts_code') != symbol or row.get('suspend_type') != 'S':
            continue
        timing = row.get('suspend_timing')
        if not timing:
            return True
        intervals = re.findall(r'(\d{2}:\d{2})\s*[-~至]\s*(\d{2}:\d{2})', str(timing))
        if not intervals or any(a <= local_time(now).strftime('%H:%M') <= b for a, b in intervals):
            return True
    return False


def validate_bar(row, symbol, slot, now):
    if not row.get('time'):
        raise ValueError('分钟行情缺少时间')
    stamp, slot, now = local_time(row['time']), local_time(slot), local_time(now)
    if row.get('ts_code') != symbol or stamp != slot or stamp > now or (now-stamp).total_seconds() > 300:
        raise ValueError('分钟行情不是本轮已完成的交易时点')
    if monitor_slot(stamp) != stamp:
        raise ValueError('分钟行情不在交易时段')
    result = {key: float(row[key]) for key in ('open', 'close', 'high', 'low', 'vol')}
    if any(isinstance(row[key], bool) or not math.isfinite(value) for key, value in result.items()):
        raise ValueError('分钟行情数值无效')
    if min(result[k] for k in ('open', 'close', 'high', 'low')) <= 0 or result['vol'] < 0:
        raise ValueError('分钟行情价格或成交量无效')
    if result['high'] < max(result['open'], result['close']) or result['low'] > min(result['open'], result['close']):
        raise ValueError('分钟行情 OHLC 不一致')
    amount = row.get('amount')
    if amount is None and not row.get('missing_fields'):
        raise ValueError('分钟成交额缺失且未说明')
    if amount is not None and (isinstance(amount, bool) or not math.isfinite(float(amount)) or float(amount) < 0):
        raise ValueError('分钟成交额无效')
    result['amount'] = float(amount) if amount is not None else None
    return result | {'symbol': symbol, 'time': stamp.isoformat(), 'source': row.get('source', 'tushare.rt_min'),
                     'missing_fields': row.get('missing_fields', []),
                     'frequency': '5MIN', 'period_minutes': 5, 'volume_unit': '股', 'amount_unit': '元',
                     'id': f'quote:{symbol}:{stamp.isoformat()}', 'data_identity': 'real'}


def validate_decision(value, evidence_ids):
    if not isinstance(value, dict) or value.get('label') not in LABELS:
        raise ValueError('盯盘结论必须三选一')
    for key, limit in (('reason', 500), ('change', 500)):
        if not isinstance(value.get(key), str) or not value[key].strip() or len(value[key]) > limit:
            raise ValueError(f'盯盘 {key} 缺失或过长')
    refs = value.get('evidence_ids')
    if not isinstance(refs, list) or not refs or any(not isinstance(ref, str) or ref not in evidence_ids for ref in refs):
        raise ValueError('盯盘依据必须引用本轮输入')
    required = ('label', 'reason', 'change', 'evidence_ids')
    optional = ('transition', 'price_claims', 'event_assessments')
    return {key: value[key] for key in (*required, *optional) if key in value}


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return deepcopy(default)


def write_json(path, value):
    atomic_write_text(path, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))


class MonitorStore:
    def __init__(self, root):
        self.root = Path(root).resolve() / '盯盘'
        self.lock = threading.RLock()
        self._feeds = {}

    def publish_feed(self, kind, items, sources, completed_at, *, error=None):
        completed_at = local_time(completed_at)
        with self.lock:
            versions = self._feeds.setdefault(kind, [])
            previous = versions[-1] if versions else {}
            same_day = previous.get('published_at', '')[:10] == completed_at.date().isoformat()
            if error and same_day:
                items = previous.get('items', [])
            value = {'snapshot_id': f'{kind}-{uuid4().hex[:12]}', 'kind': kind, 'data_identity': 'real',
                     'items': deepcopy(items), 'sources': deepcopy(sources), 'last_error': error,
                     'completed_at': previous.get('completed_at') if error and same_day else completed_at.isoformat(),
                     'published_at': completed_at.isoformat()}
            path = self.root/completed_at.date().isoformat()/'feeds'/f"{value['snapshot_id']}.json"
            write_json(path, value)
            versions.append(value)
            self._feeds[kind] = versions[-4:]
            return deepcopy(value)

    def feeds(self, cutoff):
        cutoff = local_time(cutoff)
        with self.lock:
            result = {}
            for kind, versions in self._feeds.items():
                allowed = [v for v in versions if local_time(v['published_at']) <= cutoff and v['published_at'][:10] == cutoff.date().isoformat()]
                if allowed:
                    result[kind] = deepcopy(allowed[-1])
            return result

    def publish_result(self, row):
        symbol = validate_stock_symbol(row['symbol'])
        day = row['as_of'][:10]
        with self.lock:
            path = self.root/day/symbol/'history.json'
            history = read_json(path, [])
            history.append(deepcopy(row))
            write_json(path, history)
            write_json(self.root/'latest'/f'{symbol}.json', row)

    def latest(self, row):
        symbol = validate_stock_symbol(row['symbol'])
        value = read_json(self.root/'latest'/f'{symbol}.json', {})
        return value if value.get('episode') == episode_key(row) and normalize_buy_flag(row.get('buy_flag')) in {'watch', 'buy'} else {}

    def history(self, row, day, limit=8):
        value = read_json(self.root/day/validate_stock_symbol(row['symbol'])/'history.json', [])
        return [v for v in value if v.get('episode') == episode_key(row)][-limit:]
