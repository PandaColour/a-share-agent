# -*- coding: utf-8 -*-
"""研究路径数据采集适配（Fake / 注入 Provider；禁用 Qlib sync）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Mapping, Optional, Protocol, Sequence


class MarketDataProvider(Protocol):
    """只读行情采集端口（研究路径注入，不触发 Qlib 写）。"""

    def fetch_bars(
        self,
        symbol: str,
        start: datetime,
        end: datetime,
    ) -> Mapping[str, Any]:
        """返回 {dates, open, high, low, close, volume, amount?, turnover?, source}。"""
        ...

    def fetch_fundamentals(self, symbol: str, as_of: datetime) -> Optional[Mapping[str, Any]]:
        ...

    def fetch_announcements(
        self, symbol: str, as_of: datetime
    ) -> Sequence[Mapping[str, Any]]:
        ...

    def fetch_news(self, symbol: str, as_of: datetime) -> Sequence[Mapping[str, Any]]:
        ...

    def fetch_research_inputs(self, symbol: str, as_of: datetime) -> Mapping[str, Any]:
        """宏观/产能/订单等；缺失键省略，由上层记 missing。"""
        ...


@dataclass
class FakeMarketDataProvider:
    """测试用 FakeProvider（is_mock 路径）。"""

    bars_by_symbol: Dict[str, Mapping[str, Any]] = field(default_factory=dict)
    fundamentals_by_symbol: Dict[str, Mapping[str, Any]] = field(default_factory=dict)
    announcements_by_symbol: Dict[str, List[Mapping[str, Any]]] = field(default_factory=dict)
    news_by_symbol: Dict[str, List[Mapping[str, Any]]] = field(default_factory=dict)
    research_inputs_by_symbol: Dict[str, Mapping[str, Any]] = field(default_factory=dict)
    fail_symbols: set[str] = field(default_factory=set)
    fallback_bars: Dict[str, Mapping[str, Any]] = field(default_factory=dict)
    primary_source: str = "fake_primary"
    fallback_source: str = "fake_fallback"

    def fetch_bars(
        self, symbol: str, start: datetime, end: datetime
    ) -> Mapping[str, Any]:
        if symbol in self.fail_symbols:
            if symbol in self.fallback_bars:
                data = dict(self.fallback_bars[symbol])
                data.setdefault("source", self.fallback_source)
                return data
            raise RuntimeError(f"provider failed for {symbol}")
        if symbol not in self.bars_by_symbol:
            raise KeyError(symbol)
        data = dict(self.bars_by_symbol[symbol])
        data.setdefault("source", self.primary_source)
        return data

    def fetch_fundamentals(
        self, symbol: str, as_of: datetime
    ) -> Optional[Mapping[str, Any]]:
        return self.fundamentals_by_symbol.get(symbol)

    def fetch_announcements(
        self, symbol: str, as_of: datetime
    ) -> Sequence[Mapping[str, Any]]:
        return list(self.announcements_by_symbol.get(symbol, []))

    def fetch_news(self, symbol: str, as_of: datetime) -> Sequence[Mapping[str, Any]]:
        return list(self.news_by_symbol.get(symbol, []))

    def fetch_research_inputs(
        self, symbol: str, as_of: datetime
    ) -> Mapping[str, Any]:
        return dict(self.research_inputs_by_symbol.get(symbol, {}))


def _df_to_bars_mapping(df: Any, source: str) -> Dict[str, Any]:
    """将 MultiSource DataFrame 规范为快照 bars 字典（小写列）。"""
    if df is None or len(df) == 0:
        raise ValueError("empty bars dataframe")
    dates = [str(d)[:10] for d in df.index]
    def _col(*names: str) -> List[float]:
        for name in names:
            if name in df.columns:
                return [float(x) for x in df[name].tolist()]
        return []

    return {
        "dates": dates,
        "open": _col("open", "Open"),
        "high": _col("high", "High"),
        "low": _col("low", "Low"),
        "close": _col("close", "Close"),
        "volume": _col("volume", "Volume"),
        "amount": _col("amount", "Amount"),
        "turnover": _col("turnover", "Turnover"),
        "source": source,
    }


@dataclass
class MultiSourceMarketDataProvider:
    """
    包装既有 MultiSourceDataProvider 的只读适配器（研究路径）。

    不开启 Qlib sync；未知研究输入字段 fail-closed 为空映射（上层记 missing）。
    """

    inner: Any = None

    def __post_init__(self) -> None:
        if self.inner is None:
            from src.data.multi_source_data_provider import MultiSourceDataProvider

            self.inner = MultiSourceDataProvider()

    def fetch_bars(
        self, symbol: str, start: datetime, end: datetime
    ) -> Mapping[str, Any]:
        start_s = start.strftime("%Y-%m-%d")
        end_s = end.strftime("%Y-%m-%d")
        df = self.inner.get_stock_data(symbol, start_date=start_s, end_date=end_s)
        source = str(getattr(df, "attrs", {}).get("source") or "multisource")
        return _df_to_bars_mapping(df, source)

    def fetch_fundamentals(
        self, symbol: str, as_of: datetime
    ) -> Optional[Mapping[str, Any]]:
        try:
            fund = self.inner.get_fundamental_data(symbol)
        except Exception:
            return None
        if not fund:
            return None
        out = dict(fund)
        out.setdefault("source", "multisource_fundamental")
        return out

    def fetch_announcements(
        self, symbol: str, as_of: datetime
    ) -> Sequence[Mapping[str, Any]]:
        return []

    def fetch_news(self, symbol: str, as_of: datetime) -> Sequence[Mapping[str, Any]]:
        return []

    def fetch_research_inputs(
        self, symbol: str, as_of: datetime
    ) -> Mapping[str, Any]:
        # 宏观/订单等覆盖未逐字段验证 → 空映射，由 SnapshotService 记 missing
        return {}
