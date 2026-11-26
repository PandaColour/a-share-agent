# -*- coding: utf-8 -*-
"""跟踪用快照视图（经 CAP-02 端口注入；测试 Fake）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Protocol, Sequence, runtime_checkable


@dataclass(frozen=True)
class SymbolBarsView:
    symbol: str
    dates: Sequence[str]
    open: Sequence[float]
    high: Sequence[float]
    low: Sequence[float]
    close: Sequence[float]
    volume: Sequence[float]
    amount: Sequence[float] = ()
    turnover: Sequence[float] = ()

    @property
    def trading_days(self) -> int:
        return len(self.close)


@dataclass(frozen=True)
class TrackingSnapshotView:
    """不可变跟踪快照视图。"""

    snapshot_id: str
    as_of: str
    bars: Mapping[str, SymbolBarsView]
    events: Sequence[Mapping[str, Any]] = ()
    flow: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    market: Mapping[str, Any] = field(default_factory=dict)
    missing_information: Sequence[str] = ()
    data_identity: str = "mock"
    has_tick_data: bool = False
    flow_vendor: str = ""

    def bars_for(self, symbol: str) -> Optional[SymbolBarsView]:
        return self.bars.get(symbol) or self.bars.get(symbol.upper())


@runtime_checkable
class TrackingSnapshotPort(Protocol):
    def get_tracking_snapshot(self, as_of: str, symbols: Sequence[str]) -> TrackingSnapshotView:
        ...
