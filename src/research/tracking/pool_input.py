# -*- coding: utf-8 -*-
"""
跟踪池 ∪ 持仓池输入合并（R-008-AC-01）。

持仓只读：仅 load_hold_stocks / normalize；不写 hold_stock（NO-002/014）。
DEC-H1：buy/watch 进持仓风险主集；sell 排除。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Optional, Protocol, Sequence, runtime_checkable

from src.utils.hold_stock_io import (
    BUY_STATUS,
    SELL_STATUS,
    WATCH_STATUS,
    load_hold_stocks,
    normalize_buy_flag,
    normalize_hold_stocks,
)
from src.research.tracking.constants import PoolSource


@runtime_checkable
class WatchlistReadPort(Protocol):
    """CAP-07 只读端口。"""

    def list_active_symbols(self) -> Sequence[Mapping[str, Any]]:
        """返回 [{symbol, thesis_ref?, status?, invalidation_conditions?}, ...]"""
        ...


@dataclass(frozen=True)
class HoldingRisk:
    symbol: str
    buy_flag: str
    cost: Optional[float] = None
    buy_date: Optional[str] = None
    quantity: Optional[float] = None
    raw: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "buy_flag": self.buy_flag,
            "cost": self.cost,
            "buy_date": self.buy_date,
            "quantity": self.quantity,
        }


@dataclass(frozen=True)
class TrackingUniverse:
    """双池并集输入视图。"""

    symbols: Sequence[str]
    pool_sources: Mapping[str, str]
    holding_risk: Mapping[str, HoldingRisk]
    thesis_refs: Mapping[str, Any]
    watchlist_count: int
    holding_main_count: int
    data_identity: str = "mock"

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbols": list(self.symbols),
            "pool_sources": dict(self.pool_sources),
            "holding_risk": {k: v.to_dict() for k, v in self.holding_risk.items()},
            "thesis_refs": dict(self.thesis_refs),
            "watchlist_count": self.watchlist_count,
            "holding_main_count": self.holding_main_count,
            "data_identity": self.data_identity,
        }


def _normalize_symbol(raw: Any) -> str:
    return str(raw or "").strip().upper()


def build_tracking_universe(
    watchlist_port: WatchlistReadPort,
    *,
    hold_stock_path: Optional[str | Path] = None,
    hold_stocks: Optional[Sequence[Mapping[str, Any]]] = None,
    data_identity: str = "mock",
) -> TrackingUniverse:
    """
    合并跟踪池与持仓。

    hold_stocks 若直接传入则不读文件（测试用）；否则只读 load_hold_stocks。
    """
    watch_rows = list(watchlist_port.list_active_symbols() or [])
    watch_symbols: set[str] = set()
    thesis_refs: dict[str, Any] = {}
    for row in watch_rows:
        sym = _normalize_symbol(row.get("symbol") or row.get("stock_code"))
        if not sym:
            continue
        watch_symbols.add(sym)
        thesis_refs[sym] = {
            "thesis_ref": row.get("thesis_ref") or row.get("thesis_id"),
            "status": row.get("status"),
            "invalidation_conditions": list(row.get("invalidation_conditions") or []),
        }

    if hold_stocks is not None:
        holdings = normalize_hold_stocks([dict(x) for x in hold_stocks])
    else:
        holdings = load_hold_stocks(hold_stock_path)

    holding_main: dict[str, HoldingRisk] = {}
    holding_all_symbols: set[str] = set()
    for row in holdings:
        sym = _normalize_symbol(row.get("symbol"))
        if not sym:
            continue
        flag = normalize_buy_flag(row.get("buy_flag", BUY_STATUS))
        holding_all_symbols.add(sym)
        # DEC-H1：sell 不进持仓风险主集
        if flag == SELL_STATUS:
            continue
        if flag in (BUY_STATUS, WATCH_STATUS):
            holding_main[sym] = HoldingRisk(
                symbol=sym,
                buy_flag=flag,
                cost=_as_float(row.get("cost") or row.get("buy_price")),
                buy_date=str(row.get("buy_date") or row.get("date") or "") or None,
                quantity=_as_float(row.get("quantity") or row.get("qty")),
                raw=dict(row),
            )

    symbols = sorted(watch_symbols | set(holding_main.keys()))
    pool_sources: dict[str, str] = {}
    for sym in symbols:
        in_w = sym in watch_symbols
        in_h = sym in holding_main
        if in_w and in_h:
            pool_sources[sym] = PoolSource.BOTH.value
        elif in_w:
            pool_sources[sym] = PoolSource.WATCHLIST.value
        else:
            pool_sources[sym] = PoolSource.HOLDING.value

    return TrackingUniverse(
        symbols=tuple(symbols),
        pool_sources=pool_sources,
        holding_risk=holding_main,
        thesis_refs=thesis_refs,
        watchlist_count=len(watch_symbols),
        holding_main_count=len(holding_main),
        data_identity=data_identity,
    )


def _as_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
