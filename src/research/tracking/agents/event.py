# -*- coding: utf-8 -*-
"""Event Agent（R-008-AC-03）。"""

from __future__ import annotations

from typing import Any, Mapping, Optional

from src.research.contracts import Direction, ResearchReport
from src.research.tracking.constants import AGENT_EVENT, EVENT_DIMENSIONS, ReportStatus
from src.research.tracking.report_utils import build_research_report
from src.research.tracking.snapshot_view import TrackingSnapshotView


def run_event_agent(
    *,
    stock_code: str,
    snapshot: TrackingSnapshotView,
    task_id: str,
    draft: Optional[Mapping[str, Any]] = None,
) -> ResearchReport:
    as_of = snapshot.as_of
    # 截断：事件 available_at/as_of > snapshot.as_of 不纳入
    included: list[dict[str, Any]] = []
    truncated = 0
    for raw in snapshot.events:
        event = dict(raw)
        if event.get("symbol") and _norm(event.get("symbol")) != _norm(stock_code):
            continue
        evt_time = str(event.get("as_of") or event.get("available_at") or "")
        if evt_time and evt_time > as_of:
            truncated += 1
            continue
        # 规范化四维
        dims = {
            "message_quality": event.get("message_quality") or event.get("tone") or "unknown",
            "vs_expectation": event.get("vs_expectation") or event.get("expectation_gap") or "unknown",
            "already_priced": event.get("already_priced"),
            "validity_period": event.get("validity_period") or event.get("valid_until") or "unknown",
        }
        for key in EVENT_DIMENSIONS:
            if dims.get(key) is None:
                dims[key] = "unknown"
        event["dimensions"] = dims
        included.append(event)

    missing: list[str] = []
    categories = {"announcement", "financial", "industry_news", "policy", "upstream_downstream", "earnings_expectation"}
    present = {str(e.get("category") or "") for e in included}
    for cat in categories:
        if cat not in present:
            missing.append(f"event_category_missing:{cat}")

    if draft:
        direction = Direction(str(draft.get("direction") or Direction.NEUTRAL.value))
        conclusion = str(draft.get("conclusion") or "event draft")
        pos = list(draft.get("positive_drivers") or [])
        neg = list(draft.get("negative_drivers") or [])
        missing.extend(list(draft.get("missing_information") or []))
        status = str(draft.get("status") or ReportStatus.SUCCESS.value)
    else:
        if not included:
            direction = Direction.UNCERTAIN
            conclusion = "no in-window events"
            pos, neg = [], []
            missing.append("no_events_in_window")
            status = ReportStatus.UNCERTAIN.value
        else:
            tones = [str(e.get("dimensions", {}).get("message_quality")) for e in included]
            if any(t in ("positive", "good", "bullish") for t in tones):
                direction = Direction.BULLISH
                conclusion = "net positive event tone in window"
                pos, neg = ["positive_events"], []
            elif any(t in ("negative", "bad", "bearish") for t in tones):
                direction = Direction.BEARISH
                conclusion = "net negative event tone in window"
                pos, neg = [], ["negative_events"]
            else:
                direction = Direction.NEUTRAL
                conclusion = "events present without clear tone"
                pos, neg = [], []
            status = ReportStatus.SUCCESS.value

    if truncated:
        missing.append(f"truncated_future_events:{truncated}")

    evidence = [
        {
            "evidence_id": f"evt-{i}",
            "source": "snapshot_events",
            "as_of_or_available_at": str(e.get("as_of") or as_of),
            "event_time": str(e.get("as_of") or as_of),
            "summary": str(e.get("summary") or e.get("title") or e.get("category")),
            "dimensions": e.get("dimensions"),
            "category": e.get("category"),
        }
        for i, e in enumerate(included)
    ]

    return build_research_report(
        task_id=task_id,
        agent_type=AGENT_EVENT,
        stock_code=stock_code,
        as_of=as_of,
        direction=direction,
        conclusion=conclusion,
        status=status,
        positive_drivers=pos,
        negative_drivers=neg,
        evidence=evidence,
        missing_information=missing,
    )


def _norm(value: Any) -> str:
    return str(value or "").strip().upper()
