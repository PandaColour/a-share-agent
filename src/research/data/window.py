# -*- coding: utf-8 -*-
"""交易日窗口辅助（基于 TradingCalendar，ISS-R002-05）。"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import List

from src.utils.trading_calendar import TradingCalendar


def trading_days_ending_on(
    as_of: datetime,
    n: int,
    calendar: TradingCalendar | None = None,
) -> List[datetime]:
    """
    自 as_of 起向前取至多 n 个交易日（含 as_of 若其为交易日）。

    返回按时间升序的日期列表（仅日期部分）。
    """
    if n <= 0:
        return []
    cal = calendar or TradingCalendar()
    cursor = as_of.replace(hour=0, minute=0, second=0, microsecond=0)
    if not cal.is_trading_day(cursor):
        cursor = cal.get_previous_trading_day(cursor)
    days: List[datetime] = []
    while len(days) < n:
        days.append(cursor)
        cursor = cal.get_previous_trading_day(cursor)
    days.reverse()
    return days


def calendar_span_days(window: List[datetime]) -> int:
    """窗口首尾日历跨度（天）。"""
    if not window:
        return 0
    return (window[-1] - window[0]).days + 1
