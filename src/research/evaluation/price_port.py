# -*- coding: utf-8 -*-
"""只读 OHLC 端口（测试 Fake / 生产由 R-002 注入）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Optional, Protocol


@dataclass(frozen=True)
class OhlcBar:
    date: str
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0


class PriceSeriesPort(Protocol):
    def get_bar(self, symbol: str, date: str) -> OhlcBar | None: ...

    def get_bars(
        self, symbol: str, start: str, end: str
    ) -> list[OhlcBar]: ...


class DictPriceSeriesPort:
    """内存价量；键 (symbol, date) → OhlcBar。"""

    def __init__(self, bars: Mapping[tuple[str, str], OhlcBar] | None = None) -> None:
        self._bars: dict[tuple[str, str], OhlcBar] = dict(bars or {})

    def put(self, symbol: str, bar: OhlcBar) -> None:
        self._bars[(symbol, bar.date)] = bar

    def get_bar(self, symbol: str, date: str) -> OhlcBar | None:
        return self._bars.get((symbol, date))

    def get_bars(self, symbol: str, start: str, end: str) -> list[OhlcBar]:
        out = [
            bar
            for (sym, d), bar in self._bars.items()
            if sym == symbol and start <= d <= end
        ]
        out.sort(key=lambda b: b.date)
        return out
