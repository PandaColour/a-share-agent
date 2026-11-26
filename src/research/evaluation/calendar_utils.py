# -*- coding: utf-8 -*-
"""交易日前进封装（TradingCalendar 无公开 add_n；CAL-API）。"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Union

from src.utils.trading_calendar import TradingCalendar

DateLike = Union[str, datetime]


def _to_dt(value: DateLike) -> datetime:
    if isinstance(value, datetime):
        return value.replace(hour=0, minute=0, second=0, microsecond=0)
    text = str(value)[:10]
    return datetime.strptime(text, "%Y-%m-%d")


def _fmt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d")


def next_trading_day(
    day: DateLike,
    calendar: TradingCalendar | None = None,
) -> datetime:
    """严格下一交易日（不含 day 本身，即使 day 为交易日）。"""
    cal = calendar or TradingCalendar()
    cursor = _to_dt(day) + timedelta(days=1)
    while not cal.is_trading_day(cursor):
        cursor += timedelta(days=1)
    return cursor


def add_trading_days(
    start: DateLike,
    n: int,
    calendar: TradingCalendar | None = None,
) -> str:
    """
    自 start 的**下一交易日**起数满 n 个交易日，返回该日 YYYY-MM-DD。

    DEC：due = 预测日下一交易日起数满 5 个交易日。
    n<=0 时返回规范化后的 start（若非交易日则下一交易日）。
    """
    cal = calendar or TradingCalendar()
    if n <= 0:
        dt = _to_dt(start)
        if not cal.is_trading_day(dt):
            dt = next_trading_day(dt, cal)
        return _fmt(dt)
    cursor = next_trading_day(start, cal)
    remaining = n - 1
    while remaining > 0:
        cursor = next_trading_day(cursor, cal)
        remaining -= 1
    return _fmt(cursor)


def align_entry_day(
    as_of: DateLike,
    calendar: TradingCalendar | None = None,
) -> str:
    """入场日：as_of 若非交易日则上一交易日。"""
    cal = calendar or TradingCalendar()
    dt = _to_dt(as_of)
    if cal.is_trading_day(dt):
        return _fmt(dt)
    return _fmt(cal.get_previous_trading_day(dt))
