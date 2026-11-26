# -*- coding: utf-8 -*-
"""Risk Agent（R-008-AC-05）：独立反向检查 + 持仓风险。"""

from __future__ import annotations

from typing import Any, Mapping, Optional

from src.research.contracts import Direction, ResearchReport
from src.research.tracking.constants import AGENT_RISK, ReportStatus
from src.research.tracking.pool_input import HoldingRisk
from src.research.tracking.report_utils import build_research_report
from src.research.tracking.snapshot_view import TrackingSnapshotView


def run_risk_agent(
    *,
    stock_code: str,
    snapshot: TrackingSnapshotView,
    task_id: str,
    holding_risk: Optional[HoldingRisk] = None,
    thesis_invalidation: Optional[list[str]] = None,
    peer_bullish_hints: Optional[list[str]] = None,
    draft: Optional[Mapping[str, Any]] = None,
) -> ResearchReport:
    missing: list[str] = []
    market = dict(snapshot.market or {})
    # ISS-04：市场缺失不得冒充中性完整证据
    if not market or market.get("status") == "missing":
        missing.append("market_data_missing")
        market_note = "market data missing; not treating default-neutral as evidence"
    else:
        market_note = str(market.get("summary") or "market fields present")

    risk_flags: list[str] = []
    negative: list[str] = []
    positive: list[str] = []

    if holding_risk is None:
        holding_section = {"status": "no_holding", "note": "symbol not in holding risk main set"}
    else:
        holding_section = holding_risk.to_dict()
        risk_flags.append(f"holding:{holding_risk.buy_flag}")
        negative.append("current_holding_risk_present")

    inv = list(thesis_invalidation or [])
    if inv:
        risk_flags.extend([f"thesis_invalidation:{x}" for x in inv])
        negative.extend(inv)

    # 优先寻找看多缺陷
    bullish_hints = list(peer_bullish_hints or [])
    for hint in bullish_hints:
        negative.append(f"challenge_bullish:{hint}")
        risk_flags.append("challenge_bullish_case")

    if "market_data_missing" in missing:
        negative.append(market_note)
        risk_flags.append("no_fabricated_market_neutral")

    evidence = [
        {
            "evidence_id": f"risk-{stock_code}",
            "source": "risk_agent",
            "as_of_or_available_at": snapshot.as_of,
            "event_time": snapshot.as_of,
            "summary": market_note,
            "holding_risk": holding_section,
            "market": market if "market_data_missing" not in missing else {"status": "missing"},
        }
    ]

    if draft:
        direction = Direction(str(draft.get("direction") or Direction.BEARISH.value))
        conclusion = str(draft.get("conclusion") or "risk draft")
        positive = list(draft.get("positive_drivers") or positive)
        negative = list(draft.get("negative_drivers") or []) + negative
        missing.extend(list(draft.get("missing_information") or []))
        risk_flags = list(draft.get("risk_flags") or []) + risk_flags
        status = str(draft.get("status") or ReportStatus.SUCCESS.value)
    else:
        if "market_data_missing" in missing and not holding_risk and not inv:
            direction = Direction.UNCERTAIN
            conclusion = "risk inputs incomplete; withhold bullish confirmation"
            status = ReportStatus.UNCERTAIN.value
        elif negative:
            direction = Direction.BEARISH
            conclusion = "independent risk review prioritizes defects in bullish case"
            status = ReportStatus.SUCCESS.value
        else:
            direction = Direction.NEUTRAL
            conclusion = "no acute risk flags beyond baseline"
            status = ReportStatus.SUCCESS.value

    return build_research_report(
        task_id=task_id,
        agent_type=AGENT_RISK,
        stock_code=stock_code,
        as_of=snapshot.as_of,
        direction=direction,
        conclusion=conclusion,
        status=status,
        positive_drivers=positive,
        negative_drivers=negative,
        evidence=evidence,
        risk_flags=risk_flags,
        missing_information=missing,
        invalidation_conditions=inv,
    )
