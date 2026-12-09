# -*- coding: utf-8 -*-
"""
持仓配置文件 I/O 工具
"""
import os
import json
import re
import tempfile
import math
import threading
from functools import wraps
from datetime import datetime, date
from pathlib import Path
from src.utils.app_config import get_output_dir
from typing import Dict, List, Optional, Union
from zoneinfo import ZoneInfo

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_HOLD_STOCK_PATH = PROJECT_ROOT / "outputs" / "hold_stock.json"
HOLD_STOCK_PATH = DEFAULT_HOLD_STOCK_PATH
LEGACY_HOLD_STOCK_PATH = PROJECT_ROOT / "config" / "hold_stock.json"
STOCK_SYMBOL_PATTERN = re.compile(r"[0-9]{6}\.(?:SH|SZ|BJ)")
BUY_STATUS = "buy"
SELL_STATUS = "sell"
WATCH_STATUS = "watch"
NEW_STATUS = "new"
VALID_BUY_STATUSES = {BUY_STATUS, SELL_STATUS, WATCH_STATUS, NEW_STATUS}


POOL_LOCK = threading.RLock()


def serialized_pool_write(function):
    @wraps(function)
    def locked(*args, **kwargs):
        with POOL_LOCK:
            return function(*args, **kwargs)
    return locked


def _shanghai_datetime(value=None):
    zone = ZoneInfo('Asia/Shanghai')
    if value is None:
        return datetime.now(zone)
    if isinstance(value, date) and not isinstance(value, datetime):
        value = datetime.combine(value, datetime.min.time())
    elif isinstance(value, str):
        value = datetime.fromisoformat(value)
    if not isinstance(value, datetime):
        raise ValueError('日期格式无效')
    return value.replace(tzinfo=zone) if value.tzinfo is None else value.astimezone(zone)


def holding_analysis_eligible(row, as_of=None):
    """Only explicit holdings/watch rows or first selections on this Shanghai day."""
    status = row.get('buy_flag')
    if status is True or (isinstance(status, str) and status.strip().lower() in {BUY_STATUS, WATCH_STATUS}):
        return True
    if status is False or (isinstance(status, str) and status.strip().lower() not in {'', NEW_STATUS}):
        return False
    if not row.get('first_selected_at'):
        return False
    try:
        return _shanghai_datetime(row['first_selected_at']).date() == _shanghai_datetime(as_of).date()
    except (ValueError, TypeError):
        return False


@serialized_pool_write
def set_stock_tracking_status(symbol, status, *, cost=None, purchase_date=None,
                              hold_stock_path=None, as_of=None, watch_quote=None, expected_row=None):
    """Save a deliberate tracking choice without rewriting origin or other entries."""
    validate_stock_symbol(symbol)
    stamp = _shanghai_datetime(as_of)
    if status not in {BUY_STATUS, WATCH_STATUS, SELL_STATUS}:
        raise ValueError('跟踪状态必须为 buy、watch 或 sell')
    if status == BUY_STATUS:
        if isinstance(cost, bool) or not isinstance(cost, (int, float)) or not math.isfinite(cost) or cost <= 0:
            raise ValueError('实际成本必须为大于零的有限数值')
        if not isinstance(purchase_date, str):
            raise ValueError('请填写实际买入日期')
        if date.fromisoformat(purchase_date) > stamp.date():
            raise ValueError('实际买入日期不能晚于今天')
    else:
        cost, purchase_date = 0, ''
    if status == WATCH_STATUS:
        if not isinstance(watch_quote, dict):
            raise ValueError('观察必须先获取并保存真实行情价格')
        price = watch_quote.get('price')
        if isinstance(price, bool) or not isinstance(price, (int, float)) or not math.isfinite(price) or price <= 0:
            raise ValueError('观察价格必须为大于零的有限数值')
        quote_day = date.fromisoformat(watch_quote.get('date', ''))
        if quote_day > stamp.date() or not isinstance(watch_quote.get('source'), str) or not watch_quote['source'].strip():
            raise ValueError('观察行情日期或来源无效')
    path = Path(hold_stock_path) if hold_stock_path is not None else ensure_hold_stock_file()
    config = _read_config(path)
    for row in config.get('hold_stocks', []):
        if row.get('symbol') == symbol:
            if expected_row is not None and row != expected_row:
                raise ValueError('股票记录在获取行情期间已变化，请重新操作')
            if status == SELL_STATUS:
                row.update(buy_flag=status, sold_at=stamp.isoformat())
            else:
                row.update(cost=cost, purchase_date=purchase_date, buy_flag=status)
            if status == WATCH_STATUS:
                row.update(watch_started_at=stamp.isoformat(), watch_price=price,
                           watch_quote_date=quote_day.isoformat(), watch_quote_source=watch_quote['source'])
            if status != SELL_STATUS and not row.get('analysis_tracking_started_at'):
                try:
                    started = _shanghai_datetime(row['first_selected_at']) if row.get('first_selected_at') else stamp
                except (ValueError, TypeError):
                    started = stamp
                row['analysis_tracking_started_at'] = started.isoformat()
            row['tracking_status_updated_at'] = stamp.isoformat()
            config['last_updated'] = stamp.date().isoformat()
            atomic_write_text(path, json.dumps(config, ensure_ascii=False, indent=2, allow_nan=False))
            return
    raise ValueError(f'未找到股票 {symbol}')


def atomic_write_text(path: Union[str, Path], content: str) -> Path:
    """Stage a complete UTF-8 file next to its target, then atomically replace it."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=target.parent,
                                         prefix=f'.{target.name}.', suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return target


def ensure_hold_stock_file(output_dir=None) -> Path:
    """Create the shared research pool; migrate legacy data only at the default root."""
    # Preserve callers that explicitly override the legacy constant.
    default = Path(HOLD_STOCK_PATH) if HOLD_STOCK_PATH != DEFAULT_HOLD_STOCK_PATH else get_output_dir() / 'hold_stock.json'
    target = default if output_dir is None else Path(output_dir) / 'hold_stock.json'
    if target.exists():
        return target
    legacy = Path(LEGACY_HOLD_STOCK_PATH)
    is_default = target.resolve() == Path(HOLD_STOCK_PATH).resolve()
    if is_default and legacy.is_file():
        content = legacy.read_text(encoding='utf-8')
        config = json.loads(content)
        if not isinstance(config, dict) or not isinstance(config.get('hold_stocks'), list):
            raise ValueError('旧股票池格式无效，无法迁移')
    else:
        content = json.dumps({'hold_stocks': []}, ensure_ascii=False, indent=2)
    return atomic_write_text(target, content)


def validate_stock_symbol(symbol) -> str:
    if not isinstance(symbol, str) or not STOCK_SYMBOL_PATTERN.fullmatch(symbol):
        raise ValueError('股票代码必须为六位代码及 SH/SZ/BJ 后缀')
    return symbol


@serialized_pool_write
def add_manual_stock(stock, *, output_dir=None, as_of=None):
    """Admit a resolved identity for today without inventing an approved thesis."""
    symbol = validate_stock_symbol(stock.get('symbol'))
    name = stock.get('name')
    if not isinstance(name, str) or not name.strip():
        raise ValueError('股票名称不能为空')
    stamp = _shanghai_datetime(as_of)
    path = ensure_hold_stock_file(output_dir)
    config = _read_config(path)
    rows = config.get('hold_stocks', [])
    previous = next((row for row in rows if row.get('symbol') == symbol), None)
    # An active choice or today's existing admission is idempotent. Preserve its
    # true origin, actual cost and observation anchor, including legacy booleans.
    if previous and holding_analysis_eligible(previous, stamp):
        return previous
    entry = {'symbol': symbol, 'name': name.strip(), 'cost': 0, 'purchase_date': '',
             'buy_flag': '', 'first_selected_at': stamp.isoformat(),
             'last_selected_at': stamp.isoformat(), 'data_identity': 'real',
             'selection_source': 'manual', 'selection_reason': '用户主动选择',
             'identity_source': stock.get('identity_source', 'tushare.stock_basic'),
             'entry_origin': {'entered_at': stamp.isoformat(), 'selection_source': 'manual',
                              'selection_reason': '用户主动选择', 'hotspot_context': [],
                              'hotspot_roles': [], 'thesis_ref': None}}
    if previous:
        entry['tracking_history'] = [*previous.get('tracking_history', []),
                                     {k: v for k, v in previous.items() if k != 'tracking_history'}]
        rows = [entry if row.get('symbol') == symbol else row for row in rows]
    else:
        rows = [*rows, entry]
    config.update(hold_stocks=rows, last_updated=stamp.date().isoformat())
    atomic_write_text(path, json.dumps(config, ensure_ascii=False, indent=2, allow_nan=False))
    return entry


def validate_selected_stocks(stocks):
    """Validate the entire researched list before any persistent mutation."""
    if not isinstance(stocks, list):
        raise ValueError('选股结果必须为列表')
    seen = set()
    for stock in stocks:
        if not isinstance(stock, dict):
            raise ValueError('选股结果条目必须为对象')
        symbol = validate_stock_symbol(stock.get('symbol'))
        if symbol in seen:
            raise ValueError('选股结果包含重复股票')
        seen.add(symbol)
        for field in ('name', 'selection_reason'):
            if not isinstance(stock.get(field), str) or not stock[field].strip():
                raise ValueError(f'选股结果缺少 {field}')
        evidence = stock.get('evidence_ids')
        if not isinstance(evidence, list) or not evidence or any(
                not isinstance(item, str) or not item.strip() for item in evidence):
            raise ValueError('选股结果缺少有效 evidence_ids')
        if stock.get('data_identity', 'real') != 'real':
            raise ValueError('拒绝模拟选股结果')
    json.dumps(stocks, ensure_ascii=False, allow_nan=False)


@serialized_pool_write
def replace_selected_stocks(stocks, *, output_dir=None, selection_metadata) -> Path:
    """Merge admitted research, retaining pending evidence and prior user tracking."""
    if (not isinstance(selection_metadata, dict) or selection_metadata.get('ok') is not True
            or selection_metadata.get('data_identity') != 'real'):
        raise ValueError('仅允许保存完整成功的真实选股结果')
    validate_selected_stocks(stocks)
    # Serialization failures must also precede initialization or migration.
    json.dumps(selection_metadata, ensure_ascii=False, allow_nan=False)
    path = ensure_hold_stock_file(output_dir)
    config = _read_config(path)
    existing = {row['symbol']: row for row in config.get('hold_stocks', [])}
    merged = dict(existing)
    selected_at = selection_metadata.get('selected_at') or datetime.now(ZoneInfo('Asia/Shanghai')).isoformat()
    for row in stocks:
        previous = existing.get(row['symbol'], {})
        restart = bool(previous) and is_sell_status(previous.get('buy_flag'))
        active_previous = {} if restart else previous
        entry = {**active_previous, **row}
        if restart:
            history = list(previous.get('tracking_history', []))
            history.append({k:v for k,v in previous.items() if k != 'tracking_history'})
            entry['tracking_history'] = history
        for field, default in (('cost', 0), ('purchase_date', ''), ('buy_flag', '')):
            entry[field] = active_previous.get(field, default)
        for field in ('watch_started_at', 'watch_price', 'watch_quote_date', 'watch_quote_source'):
            if field in active_previous:
                entry[field] = active_previous[field]
            else:
                entry.pop(field, None)
        entry['first_selected_at'] = active_previous.get('first_selected_at') or active_previous.get('last_selected_at') or selected_at
        entry['last_selected_at'] = selected_at
        if not active_previous:
            for field in ('analysis_tracking_started_at', 'tracking_status_updated_at', 'watch_started_at',
                          'watch_price', 'watch_quote_date', 'watch_quote_source', 'sold_at'):
                entry.pop(field, None)
            thesis = row.get('thesis') or {}
            entry['entry_origin'] = {'entered_at': selected_at, 'thesis_ref': thesis.get('thesis_ref'),
                                     'hotspot_context': thesis.get('hotspot_context', []),
                                     'hotspot_roles': row.get('hotspot_roles', thesis.get('hotspot_roles', []))}
        elif previous.get('entry_origin'):
            entry['entry_origin'] = previous['entry_origin']
        merged[row['symbol']] = entry
    reselected = sum(row['symbol'] in existing and not is_sell_status(existing[row['symbol']].get('buy_flag')) for row in stocks)
    replaced = sum(row['symbol'] in existing for row in stocks)
    pool_metadata = dict(selection_metadata, tracking_pool_count=len(merged),
                         newly_added_count=len(stocks) - reselected, reselected_count=reselected,
                         retained_count=len(existing) - replaced)
    config.update(hold_stocks=list(merged.values()), selection_metadata=pool_metadata)
    _write_config(config, path)
    return path


def normalize_buy_flag(value) -> str:
    """将旧布尔 buy_flag 和新字符串状态统一为 buy/sell/watch/new。"""
    if value is True:
        return BUY_STATUS
    if value is False:
        return SELL_STATUS

    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in VALID_BUY_STATUSES:
            return normalized

    return ''


def is_buy_status(value) -> bool:
    return normalize_buy_flag(value) == BUY_STATUS


def is_sell_status(value) -> bool:
    return normalize_buy_flag(value) == SELL_STATUS


def is_watch_status(value) -> bool:
    return normalize_buy_flag(value) == WATCH_STATUS


def load_hold_stocks(hold_stock_path: Optional[Union[str, Path]] = None):
    """加载持仓配置，返回股票列表"""
    config_path = Path(hold_stock_path) if hold_stock_path is not None else ensure_hold_stock_file()
    if not config_path.exists():
        return []
    with open(config_path, 'r', encoding='utf-8') as f:
        config = json.load(f)
    return normalize_hold_stocks(config.get('hold_stocks', []))


def normalize_hold_stocks(hold_stocks: List[Dict]) -> List[Dict]:
    """返回 buy_flag 已规范化的新持仓列表，不修改输入对象。"""
    normalized_stocks = []
    for stock in hold_stocks:
        normalized_stock = dict(stock)
        normalized_stock['buy_flag'] = normalize_buy_flag(stock.get('buy_flag'))
        normalized_stocks.append(normalized_stock)
    return normalized_stocks


def _read_config(hold_stock_path: Optional[Union[str, Path]] = None):
    config_path = Path(hold_stock_path) if hold_stock_path is not None else ensure_hold_stock_file()
    if not config_path.exists():
        return {'hold_stocks': []}
    with open(config_path, 'r', encoding='utf-8') as f:
        return json.load(f)


def _write_config(config, hold_stock_path: Optional[Union[str, Path]] = None):
    config['last_updated'] = datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()
    # Normalize recognized legacy values only; unknown/missing states are not trades.
    for row in config.get('hold_stocks', []):
        value = row.get('buy_flag')
        if isinstance(value, bool) or (isinstance(value, str) and value.strip().lower() in VALID_BUY_STATUSES):
            row['buy_flag'] = normalize_buy_flag(value)
    config_path = Path(hold_stock_path) if hold_stock_path is not None else ensure_hold_stock_file()
    atomic_write_text(config_path, json.dumps(config, ensure_ascii=False, indent=2, allow_nan=False))


@serialized_pool_write
def update_stock_in_hold_config(symbol, updates, hold_stock_path: Optional[Union[str, Path]] = None):
    """更新持仓配置中指定股票的字段"""
    config = _read_config(hold_stock_path)
    hold_stocks = config.get('hold_stocks', [])
    for stock in hold_stocks:
        if stock.get('symbol') == symbol:
            if 'buy_flag' in updates:
                updates = dict(updates)
                updates['buy_flag'] = normalize_buy_flag(updates['buy_flag'])
            stock.update(updates)
            _write_config(config, hold_stock_path)
            return
    raise ValueError(f"未找到股票 {symbol}")


@serialized_pool_write
def add_stock_to_hold_config(stock_data, hold_stock_path: Optional[Union[str, Path]] = None):
    """添加新股票到持仓配置"""
    config = _read_config(hold_stock_path)
    normalized_stock = dict(stock_data)
    normalized_stock['buy_flag'] = normalize_buy_flag(normalized_stock.get('buy_flag', BUY_STATUS))
    config.setdefault('hold_stocks', []).append(normalized_stock)
    _write_config(config, hold_stock_path)


@serialized_pool_write
def add_buy_recommendations_to_watch(analysis_results: List[Dict],
                                     as_of_date: Optional[str] = None,
                                     hold_stock_path: Optional[Union[str, Path]] = None) -> Dict:
    """把分析结果中新增的买入推荐加入 hold_stock.json 的 watch 状态。"""
    config = _read_config(hold_stock_path)
    hold_stocks = config.setdefault('hold_stocks', [])
    hold_stocks[:] = normalize_hold_stocks(hold_stocks)
    stock_by_symbol = {stock.get('symbol'): stock for stock in hold_stocks}
    watch_date = as_of_date or date.today().strftime('%Y-%m-%d')

    added_symbols = []
    updated_symbols = []
    skipped_symbols = []

    for result in analysis_results:
        symbol = result.get('股票代码') or result.get('symbol')
        if not symbol:
            continue

        if result.get('操作建议') != '买入':
            continue

        current_price = _parse_price(result.get('当前价格'))

        existing_stock = stock_by_symbol.get(symbol)
        if existing_stock:
            if is_sell_status(existing_stock.get('buy_flag')):
                existing_stock.update({
                    'purchase_date': watch_date,
                    'cost': current_price,
                    'buy_flag': WATCH_STATUS
                })
                updated_symbols.append(symbol)
                continue

            skipped_symbols.append(symbol)
            continue

        stock = {
            'symbol': symbol,
            'name': result.get('股票名称') or result.get('name') or symbol,
            'purchase_date': watch_date,
            'cost': current_price,
            'buy_flag': WATCH_STATUS
        }

        hold_stocks.append(stock)
        stock_by_symbol[symbol] = stock
        added_symbols.append(symbol)

    if added_symbols or updated_symbols:
        _write_config(config, hold_stock_path)
    else:
        config['hold_stocks'] = normalize_hold_stocks(config.get('hold_stocks', []))

    return {
        'added_count': len(added_symbols),
        'added_symbols': added_symbols,
        'updated_count': len(updated_symbols),
        'updated_symbols': updated_symbols,
        'skipped_count': len(skipped_symbols),
        'skipped_symbols': skipped_symbols
    }


def _parse_price(price_value) -> float:
    if price_value is None:
        return 0.0

    if isinstance(price_value, (int, float)):
        return float(price_value)

    price_text = str(price_value).strip()
    if not price_text or price_text.upper() == 'N/A':
        return 0.0

    try:
        return float(price_text.replace('元', '').replace(',', ''))
    except ValueError:
        return 0.0
