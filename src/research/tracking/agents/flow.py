# -*- coding: utf-8 -*-
"""Flow Agent（R-008-AC-04）：口径 + 日频降级，禁止伪造逐笔。"""

from __future__ import annotations

from typing import Any, Mapping, Optional

from src.research.contracts import Direction, ResearchReport
from src.research.tracking.constants import (
    AGENT_FLOW,
    FLOW_DEGRADATION_DAILY,
    ReportStatus,
)
from src.research.tracking.report_utils import build_research_report
from src.research.tracking.snapshot_view import TrackingSnapshotView


def run_flow_agent(
    *,
    stock_code: str,
    snapshot: TrackingSnapshotView,
    task_id: str,
    draft: Optional[Mapping[str, Any]] = None,
    force_failure: bool = False,
) -> ResearchReport:
    if force_failure:
        return build_research_report(
            task_id=task_id,
            agent_type=AGENT_FLOW,
            stock_code=stock_code,
            as_of=snapshot.as_of,
            direction=Direction.UNCERTAIN,
            conclusion="flow agent failed",
            status=ReportStatus.FAILED.value,
            missing_information=["flow_runtime_failed"],
            risk_flags=["FLOW_FAILED"],
        )

    flow = dict(snapshot.flow.get(stock_code) or snapshot.flow.get(stock_code.upper()) or {})
    missing: list[str] = []
    vendor = str(flow.get("vendor") or snapshot.flow_vendor or "unknown_vendor")
    has_tick = bool(snapshot.has_tick_data or flow.get("has_tick"))
    degradation = None if has_tick else FLOW_DEGRADATION_DAILY

    # 禁止伪造 tick
    if not has_tick and flow.get("tick_series"):
        raise ValueError("tick_series present without has_tick — refuse fabricated ticks")

    for key in ("active_buy_sell_imbalance", "large_order"):
        if flow.get(key) in (None, "", []):
            missing.append(f"flow_field_missing:{key}")

    net_inflow = flow.get("net_inflow")
    # 口径：不得把净流入解释为资金凭空进入（用结构化 disclaimer）
    disclaimer = (
        "net_inflow is vendor-defined daily metric; not proof of exogenous cash entering market"
    )

    bars = snapshot.bars_for(stock_code)
    volume_last = None
    if bars and bars.volume:
        volume_last = float(bars.volume[-1])

    evidence = [
        {
            "evidence_id": f"flow-{stock_code}",
            "source": vendor,
            "as_of_or_available_at": snapshot.as_of,
            "event_time": snapshot.as_of,
            "summary": f"vendor={vendor}; degradation={degradation}",
            "vendor_definition": flow.get("vendor_definition") or disclaimer,
            "net_inflow": net_inflow,
            "degradation": degradation,
            "has_tick": has_tick,
            "volume_last": volume_last,
        }
    ]

    if draft:
        direction = Direction(str(draft.get("direction") or Direction.NEUTRAL.value))
        conclusion = str(draft.get("conclusion") or "flow draft")
        # 仍强制附带口径 disclaimer 到 negative/risk 可读处
        pos = list(draft.get("positive_drivers") or [])
        neg = list(draft.get("negative_drivers") or []) + [disclaimer]
        missing.extend(list(draft.get("missing_information") or []))
        status = str(draft.get("status") or ReportStatus.SUCCESS.value)
    else:
        if volume_last is None and net_inflow is None:
            direction = Direction.UNCERTAIN
            conclusion = "insufficient flow/volume inputs"
            pos, neg = [], [disclaimer]
            missing.append("flow_and_volume_missing")
            status = ReportStatus.UNCERTAIN.value
        else:
            direction = Direction.NEUTRAL
            conclusion = (
                f"daily flow view via {vendor}; degradation={degradation}; {disclaimer}"
            )
            pos = ["daily_volume_available"] if volume_last is not None else []
            neg = [disclaimer]
            status = ReportStatus.SUCCESS.value

    report = build_research_report(
        task_id=task_id,
        agent_type=AGENT_FLOW,
        stock_code=stock_code,
        as_of=snapshot.as_of,
        direction=direction,
        conclusion=conclusion,
        status=status,
        positive_drivers=pos,
        negative_drivers=neg,
        evidence=evidence,
        missing_information=missing,
        risk_flags=["flow_degraded"] if degradation else [],
    )
    return report
