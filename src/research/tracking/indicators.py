# -*- coding: utf-8 -*-
"""
Price 用 Python 指标工具（NO-006：禁止 LLM 手算）。

返回可复算的结构化指标，供 Price Agent 引用。
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from src.research.tracking.constants import PRICE_DIMENSIONS
from src.research.tracking.snapshot_view import SymbolBarsView

MA_FAST_WINDOW = 5
MA_SLOW_WINDOW = 20
VOLUME_HIGH_RATIO = 1.2
VOLUME_LOW_RATIO = 0.8
MIN_BARS_FOR_PAIR = 2
MIN_BARS_FOR_ACCEL = 3
MIN_SAMPLES_FOR_STDEV = 2


def compute_price_indicators(bars: SymbolBarsView) -> dict[str, Any]:
    """基于 OHLCV 计算八维相关指标。"""
    closes = [float(x) for x in bars.close]
    volumes = [float(x) for x in bars.volume] if bars.volume else [0.0] * len(closes)
    turnovers = [float(x) for x in bars.turnover] if bars.turnover else []
    n = len(closes)
    if n == 0:
        return {
            "trading_days": 0,
            "dimensions": {d: {"status": "missing"} for d in PRICE_DIMENSIONS},
            "missing": list(PRICE_DIMENSIONS),
        }

    ret = []
    for i in range(1, n):
        if closes[i - 1] == 0:
            ret.append(0.0)
        else:
            ret.append((closes[i] - closes[i - 1]) / closes[i - 1])
    vol = _stdev(ret) if ret else 0.0
    ma5 = _sma(closes, MA_FAST_WINDOW)
    ma20 = _sma(closes, MA_SLOW_WINDOW)
    trend = "up" if ma5 > ma20 else ("down" if ma5 < ma20 else "flat")
    avg_vol = sum(volumes) / n if n else 0.0
    last_vol = volumes[-1] if volumes else 0.0
    volume_state = (
        "high"
        if last_vol > avg_vol * VOLUME_HIGH_RATIO
        else ("low" if last_vol < avg_vol * VOLUME_LOW_RATIO else "normal")
    )
    # 简易量价背离：价升量缩
    price_up = n >= MIN_BARS_FOR_PAIR and closes[-1] > closes[-2]
    vol_down = n >= MIN_BARS_FOR_PAIR and volumes[-1] < volumes[-2]
    divergence = bool(price_up and vol_down)
    high = max(float(x) for x in bars.high) if bars.high else max(closes)
    low = min(float(x) for x in bars.low) if bars.low else min(closes)
    turnover_last = turnovers[-1] if turnovers else None

    dims = {
        "trend": {"value": trend, "ma5": ma5, "ma20": ma20},
        "relative_to_industry": {"status": "missing", "note": "benchmark optional"},
        "volatility": {"value": vol, "window": max(0, n - 1)},
        "volume": {"value": last_vol, "avg": avg_vol, "state": volume_state},
        "turnover": {"value": turnover_last} if turnover_last is not None else {"status": "missing"},
        "key_levels": {"high": high, "low": low, "last": closes[-1]},
        "trend_change": {
            "value": (
                "accelerating"
                if trend == "up"
                and n >= MIN_BARS_FOR_ACCEL
                and closes[-1] > closes[-MIN_BARS_FOR_ACCEL]
                else "stable"
            )
        },
        "volume_price_divergence": {"value": divergence},
    }
    missing = [k for k, v in dims.items() if isinstance(v, Mapping) and v.get("status") == "missing"]
    return {
        "trading_days": n,
        "dimensions": dims,
        "missing": missing,
        "last_close": closes[-1],
        "returns_sample": ret[-5:],
        "returns_mean": (sum(ret) / len(ret)) if ret else 0.0,
    }


def _sma(values: Sequence[float], window: int) -> float:
    if not values:
        return 0.0
    chunk = list(values[-window:])
    return sum(chunk) / len(chunk)


def _stdev(values: Sequence[float]) -> float:
    if len(values) < MIN_SAMPLES_FOR_STDEV:
        return 0.0
    mean = sum(values) / len(values)
    var = sum((x - mean) ** 2 for x in values) / (len(values) - 1)
    return var ** 0.5
