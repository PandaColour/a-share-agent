# -*- coding: utf-8 -*-
"""Price 特征可复算实现（AC-04；NO-005/006）。"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from src.research.data.models import BenchmarkSeries, EvidenceEntry, ResearchSnapshot, SymbolBars

FORMULA_VERSION = "price_features@1"
# 收益率/波动率最少需要的收盘价点数（含起点）
MIN_CLOSE_POINTS_FOR_RETURN = 2
MIN_RETURNS_FOR_VOLATILITY = 2
MIN_POINTS_FOR_CORR = 2


@dataclass
class PriceFeaturesResult:
    values: Dict[str, Any] = field(default_factory=dict)
    missing: List[str] = field(default_factory=list)
    missing_reasons: Dict[str, str] = field(default_factory=dict)
    formula_version: str = FORMULA_VERSION
    window_fingerprint: str = ""
    benchmark_series_id: Optional[str] = None
    benchmark_source: Optional[str] = None


def _fingerprint(closes: Sequence[float], benchmark: Sequence[float] | None = None) -> str:
    payload = {"c": list(closes), "b": list(benchmark or [])}
    return hashlib.sha256(repr(payload).encode()).hexdigest()[:16]


def _cum_return(closes: Sequence[float]) -> float:
    if len(closes) < MIN_CLOSE_POINTS_FOR_RETURN or closes[0] == 0:
        return float("nan")
    return (closes[-1] / closes[0]) - 1.0


def _volatility(closes: Sequence[float]) -> float:
    if len(closes) < MIN_CLOSE_POINTS_FOR_RETURN:
        return float("nan")
    rets = []
    for i in range(1, len(closes)):
        if closes[i - 1] == 0:
            continue
        rets.append(math.log(closes[i] / closes[i - 1]))
    if len(rets) < MIN_RETURNS_FOR_VOLATILITY:
        return float("nan")
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
    return math.sqrt(var)


def _mean(vals: Sequence[float]) -> float:
    return sum(vals) / len(vals) if vals else float("nan")


def _corr(xs: Sequence[float], ys: Sequence[float]) -> float:
    n = min(len(xs), len(ys))
    if n < MIN_POINTS_FOR_CORR:
        return float("nan")
    xs, ys = xs[:n], ys[:n]
    mx, my = _mean(xs), _mean(ys)
    num = sum((xs[i] - mx) * (ys[i] - my) for i in range(n))
    den_x = math.sqrt(sum((xs[i] - mx) ** 2 for i in range(n)))
    den_y = math.sqrt(sum((ys[i] - my) ** 2 for i in range(n)))
    if den_x == 0 or den_y == 0:
        return float("nan")
    return num / (den_x * den_y)


def resolve_benchmark(
    snapshot: ResearchSnapshot,
    bars: SymbolBars,
) -> Tuple[Optional[BenchmarkSeries], Optional[str]]:
    """
    优先级：① snapshot.benchmark_series；② AC-03 industry_price Evidence 可解析 close。
    禁止名称推断。
    """
    if snapshot.benchmark_series is not None:
        return snapshot.benchmark_series, None
    for entry in snapshot.evidence_catalog:
        if entry.kind != "industry_price" or not entry.is_valid:
            continue
        # Look for inline payload in fundamentals/news research store via payload_ref convention
        # Tests inject close via Evidence.summary JSON or dedicated payload on catalog
        payload = _load_industry_price_payload(snapshot, entry)
        if payload and payload.get("close"):
            closes = tuple(float(x) for x in payload["close"])
            if len(closes) >= MIN_CLOSE_POINTS_FOR_RETURN:
                series = BenchmarkSeries(
                    series_id=str(payload.get("series_id") or entry.evidence_id),
                    close=closes,
                    source=str(payload.get("source") or entry.evidence.source),
                    as_of=snapshot.as_of,
                    dates=tuple(str(d) for d in payload.get("dates") or ()),
                )
                return series, None
    return None, "benchmark_unavailable"


def _load_industry_price_payload(
    snapshot: ResearchSnapshot, entry: EvidenceEntry
) -> Optional[Mapping[str, Any]]:
    """从 snapshot 附带的 research payload 字典读取 industry_price（由 build 注入到 fundamentals 特殊键）。"""
    # Convention: fundamentals["__industry_price__"][evidence_id] = {close, series_id, source}
    bucket = snapshot.fundamentals.get("__industry_price__")
    if isinstance(bucket, Mapping) and entry.evidence_id in bucket:
        return bucket[entry.evidence_id]
    # Also allow summary as "inline:" prefix for tiny fixtures
    summary = entry.evidence.summary or ""
    if summary.startswith("inline:"):
        import json

        return json.loads(summary[len("inline:") :])
    return None


def price_features(snapshot: ResearchSnapshot, symbol: str) -> PriceFeaturesResult:
    if symbol not in snapshot.bars:
        return PriceFeaturesResult(
            missing=["trend", "relative_performance", "volatility", "volume", "amount", "turnover", "key_price_zone", "volume_price_relation"],
            missing_reasons={"*": "symbol_missing"},
        )
    bars = snapshot.bars[symbol]
    result = PriceFeaturesResult()
    closes = list(bars.close)
    volumes = list(bars.volume)
    amounts = list(bars.amount) if bars.amount else []
    turnovers = list(bars.turnover) if bars.turnover else []
    highs = list(bars.high)
    lows = list(bars.low)

    bench, bench_reason = resolve_benchmark(snapshot, bars)
    result.window_fingerprint = _fingerprint(
        closes, list(bench.close) if bench else None
    )

    # trend: simple slope proxy = cum return
    tr = _cum_return(closes)
    if math.isnan(tr):
        result.missing.append("trend")
    else:
        result.values["trend"] = tr

    # relative_performance
    if bench is None:
        result.missing.append("relative_performance")
        result.missing_reasons["relative_performance"] = bench_reason or "benchmark_unavailable"
    else:
        # align by min length
        n = min(len(closes), len(bench.close))
        if n < MIN_CLOSE_POINTS_FOR_RETURN:
            result.missing.append("relative_performance")
            result.missing_reasons["relative_performance"] = "benchmark_unavailable"
        else:
            # use last n points for both
            sc = closes[-n:]
            bc = list(bench.close)[-n:]
            stock_r = _cum_return(sc)
            bench_r = _cum_return(bc)
            if math.isnan(stock_r) or math.isnan(bench_r):
                result.missing.append("relative_performance")
                result.missing_reasons["relative_performance"] = "benchmark_unavailable"
            else:
                excess = stock_r - bench_r
                result.values["relative_performance"] = {
                    "excess_return": excess,
                    "stock_return": stock_r,
                    "benchmark_return": bench_r,
                }
                result.benchmark_series_id = bench.series_id
                result.benchmark_source = bench.source

    vol = _volatility(closes)
    if math.isnan(vol):
        result.missing.append("volatility")
    else:
        result.values["volatility"] = vol

    if volumes:
        result.values["volume"] = {"mean": _mean(volumes)}
    else:
        result.missing.append("volume")

    if amounts:
        result.values["amount"] = {"mean": _mean(amounts)}
    elif volumes and closes:
        # proxy amount = close * volume when amount missing but both present
        proxy = [closes[i] * volumes[i] for i in range(min(len(closes), len(volumes)))]
        result.values["amount"] = {"mean": _mean(proxy)}
    else:
        result.missing.append("amount")

    if turnovers:
        result.values["turnover"] = {"mean": _mean(turnovers)}
    else:
        result.missing.append("turnover")

    if highs and lows and closes:
        result.values["key_price_zone"] = {
            "low_q": sorted(lows)[max(0, int(0.2 * (len(lows) - 1)))],
            "high_q": sorted(highs)[min(len(highs) - 1, int(0.8 * (len(highs) - 1)))],
        }
    else:
        result.missing.append("key_price_zone")

    if (
        len(closes) >= MIN_CLOSE_POINTS_FOR_RETURN
        and len(volumes) >= MIN_CLOSE_POINTS_FOR_RETURN
    ):
        rets = [
            (closes[i] / closes[i - 1] - 1.0) if closes[i - 1] else 0.0
            for i in range(1, len(closes))
        ]
        vol_chg = volumes[1 : 1 + len(rets)]
        result.values["volume_price_relation"] = {"corr": _corr(rets, vol_chg)}
    else:
        result.missing.append("volume_price_relation")

    return result


# Explicitly no name-based industry inference API (NO-005 / SC-17)
def infer_industry_from_name(stock_name: str) -> None:  # noqa: ARG001
    """禁止入口：名称推断行业对照。"""
    raise NotImplementedError("industry inference from name is forbidden (NO-005)")
