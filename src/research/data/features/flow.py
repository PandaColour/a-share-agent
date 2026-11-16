# -*- coding: utf-8 -*-
"""资金流特征与口径（AC-05；NO-007）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from src.research.data.models import ResearchSnapshot

FLOW_DEFINITION = (
    "vendor net-inflow / active-buy fields when available; "
    "NOT interpreted as money created from nowhere"
)


@dataclass
class FlowFeatureResult:
    vendor: str
    definition: str = FLOW_DEFINITION
    degraded: Optional[str] = None
    missing: List[str] = field(default_factory=list)
    values: Dict[str, Any] = field(default_factory=dict)
    missing_order_flow: bool = False


def flow_features(
    snapshot: ResearchSnapshot,
    symbol: str,
    *,
    has_tick: bool = False,
    vendor: str = "unknown",
    tick_fields: Optional[Dict[str, Any]] = None,
) -> FlowFeatureResult:
    """
    无逐笔时 degraded=daily_ohlcv；不合成假大单/订单流。
    """
    result = FlowFeatureResult(vendor=vendor or "unknown", definition=FLOW_DEFINITION)
    if symbol not in snapshot.bars:
        result.missing.append("bars")
        result.missing_order_flow = True
        result.degraded = "daily_ohlcv"
        return result

    bars = snapshot.bars[symbol]
    if not has_tick or not tick_fields:
        result.degraded = "daily_ohlcv"
        result.missing_order_flow = True
        result.missing.extend(["active_buy_sell", "large_order"])
        # verifiable daily volume/amount only
        if bars.volume:
            result.values["daily_volume_mean"] = sum(bars.volume) / len(bars.volume)
        if bars.amount:
            result.values["daily_amount_mean"] = sum(bars.amount) / len(bars.amount)
        elif bars.volume and bars.close:
            n = min(len(bars.volume), len(bars.close))
            proxy = [bars.close[i] * bars.volume[i] for i in range(n)]
            result.values["daily_amount_mean"] = sum(proxy) / n if n else None
        return result

    # tick path: only pass through real fields, never invent
    for key in ("active_buy", "active_sell", "large_order", "net_inflow"):
        if key in tick_fields and tick_fields[key] is not None:
            result.values[key] = tick_fields[key]
        else:
            result.missing.append(key)
    if "large_order" in result.missing and "active_buy" in result.missing:
        result.missing_order_flow = True
    return result
