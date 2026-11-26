# -*- coding: utf-8 -*-
"""可解释历史特征构建（DEC-11-04 / GS-01）。"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from typing import Mapping, Optional, Sequence, Tuple

from src.research.contracts.history import FeatureDimension, FeatureVector
from src.research.history.constants import (
    DEFAULT_FEATURE_VERSION,
    DIM_DRAWDOWN,
    DIM_INDUSTRY_STATE,
    DIM_MARKET_STATE,
    DIM_RELATIVE_VOLUME,
    DIM_RETURN_20D,
    DIM_VOLATILITY_20D,
    FEATURE_MISSING,
    MARKET_BEAR_THRESHOLD,
    MARKET_BULL_THRESHOLD,
    WINDOW_DRAWDOWN_MAX,
    WINDOW_RELATIVE_VOLUME,
    WINDOW_RETURN_DAYS,
    WINDOW_VOLATILITY_RETURNS,
)

MIN_RETURNS_FOR_STDEV = 2
MIN_CLOSES_FOR_DRAWDOWN = 2


@dataclass(frozen=True)
class PriceBarSeries:
    """
    按交易日对齐的价量序列（调用方保证 dates 升序且已截断到 as_of）。

    本模块不直接读生产库；由快照/fixture/只读工具注入。
    """

    dates: Tuple[str, ...]
    close: Tuple[float, ...]
    volume: Tuple[float, ...] = ()

    def __post_init__(self) -> None:
        if len(self.dates) != len(self.close):
            raise ValueError("dates/close length mismatch")
        if self.volume and len(self.volume) != len(self.close):
            raise ValueError("volume/close length mismatch")


class HistoryFeatureBuilder:
    """按 DEC-11-04 生成可复算特征向量。"""

    def __init__(self, feature_version: str = DEFAULT_FEATURE_VERSION) -> None:
        self._feature_version = feature_version

    @property
    def feature_version(self) -> str:
        return self._feature_version

    def build(
        self,
        *,
        symbol: str,
        as_of: str,
        bars: PriceBarSeries,
        snapshot_id: str = "",
        source_ref: str = "",
        industry_label: Optional[str] = None,
        benchmark_bars: Optional[PriceBarSeries] = None,
    ) -> FeatureVector:
        """
        仅使用 bars 中 ≤as_of 的点；调用方应已截断，此处再过滤一次防泄漏。
        """
        idx = self._truncate_to_as_of(bars, as_of)
        base_ref = source_ref or f"bars:{symbol}"
        dims: dict[str, FeatureDimension] = {}

        dims[DIM_RETURN_20D] = self._dim_return_20d(idx, as_of, base_ref)
        dims[DIM_VOLATILITY_20D] = self._dim_volatility_20d(idx, as_of, base_ref)
        dims[DIM_RELATIVE_VOLUME] = self._dim_relative_volume(idx, as_of, base_ref)
        dims[DIM_DRAWDOWN] = self._dim_drawdown(idx, as_of, base_ref)
        dims[DIM_INDUSTRY_STATE] = self._dim_industry(industry_label, as_of, base_ref)
        dims[DIM_MARKET_STATE] = self._dim_market_state(
            benchmark_bars, as_of, base_ref
        )

        return FeatureVector(
            symbol=symbol,
            as_of=as_of,
            dimensions=dims,
            feature_version=self._feature_version,
            snapshot_id=snapshot_id,
        )

    def _truncate_to_as_of(self, bars: PriceBarSeries, as_of: str) -> PriceBarSeries:
        keep: list[int] = [i for i, d in enumerate(bars.dates) if d <= as_of]
        if not keep:
            return PriceBarSeries(dates=(), close=(), volume=())
        vol = (
            tuple(bars.volume[i] for i in keep)
            if bars.volume
            else ()
        )
        return PriceBarSeries(
            dates=tuple(bars.dates[i] for i in keep),
            close=tuple(bars.close[i] for i in keep),
            volume=vol,
        )

    def _dim_return_20d(
        self, bars: PriceBarSeries, as_of: str, source_ref: str
    ) -> FeatureDimension:
        n = len(bars.close)
        need = WINDOW_RETURN_DAYS
        if n < need + 1:
            return self._missing(DIM_RETURN_20D, as_of, source_ref)
        # close[as_of] / close[as_of-20] - 1 → 索引 -1 与 -(21)
        c_now = bars.close[-1]
        c_past = bars.close[-(need + 1)]
        value = c_now / c_past - 1.0
        return FeatureDimension(
            name=DIM_RETURN_20D,
            value=float(value),
            source_ref=f"{source_ref}#close",
            available_at=bars.dates[-1],
        )

    def _dim_volatility_20d(
        self, bars: PriceBarSeries, as_of: str, source_ref: str
    ) -> FeatureDimension:
        # 20 个日收益需要 21 根收盘价
        need_closes = WINDOW_VOLATILITY_RETURNS + 1
        if len(bars.close) < need_closes:
            return self._missing(DIM_VOLATILITY_20D, as_of, source_ref)
        window = bars.close[-need_closes:]
        rets = [
            window[i] / window[i - 1] - 1.0 for i in range(1, len(window))
        ]
        if len(rets) < MIN_RETURNS_FOR_STDEV:
            return self._missing(DIM_VOLATILITY_20D, as_of, source_ref)
        stdev = statistics.stdev(rets)
        value = stdev * math.sqrt(252.0)
        return FeatureDimension(
            name=DIM_VOLATILITY_20D,
            value=float(value),
            source_ref=f"{source_ref}#close",
            available_at=bars.dates[-1],
        )

    def _dim_relative_volume(
        self, bars: PriceBarSeries, as_of: str, source_ref: str
    ) -> FeatureDimension:
        if not bars.volume or len(bars.volume) < WINDOW_RELATIVE_VOLUME:
            return self._missing(DIM_RELATIVE_VOLUME, as_of, source_ref)
        window = bars.volume[-WINDOW_RELATIVE_VOLUME:]
        mean_v = statistics.fmean(window)
        if mean_v == 0:
            return self._missing(DIM_RELATIVE_VOLUME, as_of, source_ref)
        value = window[-1] / mean_v
        return FeatureDimension(
            name=DIM_RELATIVE_VOLUME,
            value=float(value),
            source_ref=f"{source_ref}#volume",
            available_at=bars.dates[-1],
        )

    def _dim_drawdown(
        self, bars: PriceBarSeries, as_of: str, source_ref: str
    ) -> FeatureDimension:
        if len(bars.close) < MIN_CLOSES_FOR_DRAWDOWN:
            return self._missing(DIM_DRAWDOWN, as_of, source_ref)
        window = bars.close[-WINDOW_DRAWDOWN_MAX:]
        peak = window[0]
        max_dd = 0.0
        for price in window:
            if price > peak:
                peak = price
            if peak <= 0:
                return self._missing(DIM_DRAWDOWN, as_of, source_ref)
            dd = (peak - price) / peak
            if dd > max_dd:
                max_dd = dd
        return FeatureDimension(
            name=DIM_DRAWDOWN,
            value=float(max_dd),
            source_ref=f"{source_ref}#close",
            available_at=bars.dates[-1],
        )

    def _dim_industry(
        self, industry_label: Optional[str], as_of: str, source_ref: str
    ) -> FeatureDimension:
        if industry_label is None or str(industry_label).strip() == "":
            return self._missing(DIM_INDUSTRY_STATE, as_of, source_ref)
        label = str(industry_label).strip().lower()
        return FeatureDimension(
            name=DIM_INDUSTRY_STATE,
            value=label,
            source_ref=f"{source_ref}#industry",
            available_at=as_of,
        )

    def _dim_market_state(
        self,
        benchmark_bars: Optional[PriceBarSeries],
        as_of: str,
        source_ref: str,
    ) -> FeatureDimension:
        if benchmark_bars is None:
            return self._missing(DIM_MARKET_STATE, as_of, source_ref)
        bench = self._truncate_to_as_of(benchmark_bars, as_of)
        ret_dim = self._dim_return_20d(bench, as_of, f"{source_ref}#benchmark")
        if ret_dim.is_missing:
            return self._missing(DIM_MARKET_STATE, as_of, source_ref)
        ret = float(ret_dim.value)  # type: ignore[arg-type]
        if ret > MARKET_BULL_THRESHOLD:
            state = "bull"
        elif ret < MARKET_BEAR_THRESHOLD:
            state = "bear"
        else:
            state = "range"
        return FeatureDimension(
            name=DIM_MARKET_STATE,
            value=state,
            source_ref=f"{source_ref}#benchmark",
            available_at=bench.dates[-1] if bench.dates else as_of,
        )

    @staticmethod
    def _missing(name: str, as_of: str, source_ref: str) -> FeatureDimension:
        return FeatureDimension(
            name=name,
            value=FEATURE_MISSING,
            source_ref=source_ref,
            available_at=as_of,
        )
