# -*- coding: utf-8 -*-
"""Price Agent（R-008-AC-02）：Python 指标 + 结构化报告。"""

from __future__ import annotations

from typing import Any, Mapping, Optional

from src.research.contracts import Direction, ResearchReport
from src.research.tracking.constants import (
    AGENT_PRICE,
    MIN_ACCEPTABLE_TRADING_DAYS,
    PRICE_DIMENSIONS,
    ReportStatus,
)
from src.research.tracking.indicators import compute_price_indicators
from src.research.tracking.report_utils import build_research_report
from src.research.tracking.snapshot_view import TrackingSnapshotView


def run_price_agent(
    *,
    stock_code: str,
    snapshot: TrackingSnapshotView,
    task_id: str,
    draft: Optional[Mapping[str, Any]] = None,
) -> ResearchReport:
    bars = snapshot.bars_for(stock_code)
    missing: list[str] = []
    if bars is None:
        missing.append("price_bars_missing")
        return build_research_report(
            task_id=task_id,
            agent_type=AGENT_PRICE,
            stock_code=stock_code,
            as_of=snapshot.as_of,
            direction=Direction.UNCERTAIN,
            conclusion="no price bars in snapshot",
            status=ReportStatus.UNCERTAIN.value,
            missing_information=missing,
            evidence=[],
        )

    indicators = compute_price_indicators(bars)
    trading_days = int(indicators.get("trading_days") or 0)
    window_short = trading_days < MIN_ACCEPTABLE_TRADING_DAYS
    if window_short:
        missing.append(f"trading_window_insufficient:{trading_days}<{MIN_ACCEPTABLE_TRADING_DAYS}")

    dims = indicators.get("dimensions") or {}
    for key in PRICE_DIMENSIONS:
        if key not in dims:
            missing.append(f"price_dim:{key}")
        elif isinstance(dims[key], Mapping) and dims[key].get("status") == "missing":
            missing.append(f"price_dim:{key}")

    evidence = [
        {
            "evidence_id": f"px-tool-{stock_code}",
            "source": "python_indicators",
            "origin": "python_tool",
            "as_of_or_available_at": snapshot.as_of,
            "event_time": snapshot.as_of,
            "summary": f"trading_days={trading_days}",
            "payload_ref": "indicators",
            "indicators": indicators,
        }
    ]

    if draft:
        direction = Direction(str(draft.get("direction") or Direction.NEUTRAL.value))
        conclusion = str(draft.get("conclusion") or "price draft")
        pos = list(draft.get("positive_drivers") or [])
        neg = list(draft.get("negative_drivers") or [])
        missing.extend(list(draft.get("missing_information") or []))
    else:
        trend = (dims.get("trend") or {}).get("value")
        if window_short:
            direction = Direction.UNCERTAIN
            conclusion = "insufficient trading window for full price analysis"
            pos, neg = [], ["window_too_short"]
        elif trend == "up":
            direction = Direction.BULLISH
            conclusion = "short-term trend up per MA/structure"
            pos, neg = ["trend_up"], []
        elif trend == "down":
            direction = Direction.BEARISH
            conclusion = "short-term trend down per MA/structure"
            pos, neg = [], ["trend_down"]
        else:
            direction = Direction.NEUTRAL
            conclusion = "no clear short-term trend"
            pos, neg = [], []
        if (dims.get("volume_price_divergence") or {}).get("value"):
            neg.append("volume_price_divergence")

    status = (
        ReportStatus.UNCERTAIN.value
        if window_short or direction == Direction.UNCERTAIN
        else ReportStatus.SUCCESS.value
    )
    return build_research_report(
        task_id=task_id,
        agent_type=AGENT_PRICE,
        stock_code=stock_code,
        as_of=snapshot.as_of,
        direction=direction,
        conclusion=conclusion,
        status=status,
        positive_drivers=pos,
        negative_drivers=neg,
        evidence=evidence,
        missing_information=missing,
        risk_flags=["window_short"] if window_short else [],
    )
