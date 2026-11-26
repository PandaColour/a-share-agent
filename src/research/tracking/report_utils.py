# -*- coding: utf-8 -*-
"""研究报告组装与禁止字段校验。"""

from __future__ import annotations

from typing import Any, Mapping, MutableMapping, Sequence

from src.research.contracts import Direction, ResearchReport
from src.research.contracts.validation import SchemaValidationError, to_plain_dict
from src.research.tracking.constants import (
    DEFAULT_HORIZON_DAYS,
    FORBIDDEN_TRADE_ACTION_FIELDS,
    PROMPT_VERSION,
    ReportStatus,
)


def reject_trade_actions(payload: Mapping[str, Any], *, path: str = "") -> None:
    if not isinstance(payload, Mapping):
        return
    for key, value in payload.items():
        key_l = str(key).lower()
        if key in FORBIDDEN_TRADE_ACTION_FIELDS or key_l in FORBIDDEN_TRADE_ACTION_FIELDS:
            loc = f"{path}.{key}" if path else str(key)
            raise SchemaValidationError(f"forbidden trade field present: {loc}")
        if isinstance(value, Mapping):
            reject_trade_actions(value, path=f"{path}.{key}" if path else str(key))
        elif isinstance(value, list):
            for i, item in enumerate(value):
                if isinstance(item, Mapping):
                    reject_trade_actions(
                        item, path=f"{path}.{key}[{i}]" if path else f"{key}[{i}]"
                    )


def build_research_report(
    *,
    task_id: str,
    agent_type: str,
    stock_code: str,
    as_of: str,
    direction: Direction | str,
    conclusion: str,
    status: str = ReportStatus.SUCCESS.value,
    horizon_days: int = DEFAULT_HORIZON_DAYS,
    positive_drivers: Sequence[str] | None = None,
    negative_drivers: Sequence[str] | None = None,
    evidence: Sequence[Mapping[str, Any]] | None = None,
    risk_flags: Sequence[str] | None = None,
    missing_information: Sequence[str] | None = None,
    invalidation_conditions: Sequence[str] | None = None,
    extra_meta: Mapping[str, Any] | None = None,
) -> ResearchReport:
    direction_enum = direction if isinstance(direction, Direction) else Direction(direction)
    missing = list(missing_information or [])
    if direction_enum == Direction.UNCERTAIN and not missing:
        missing = ["insufficient_information"]
    report = ResearchReport(
        task_id=task_id,
        agent_type=agent_type,
        stock_code=stock_code,
        as_of=as_of,
        status=status,
        horizon_days=int(horizon_days),
        direction=direction_enum,
        conclusion=conclusion,
        positive_drivers=list(positive_drivers or []),
        negative_drivers=list(negative_drivers or []),
        evidence=list(evidence or []),
        risk_flags=list(risk_flags or []),
        missing_information=missing,
        invalidation_conditions=list(invalidation_conditions or []),
    )
    data = report.to_dict()
    reject_trade_actions(data)
    # 元数据不进入 Schema；调用方可单独保存
    _ = extra_meta
    return report


def attach_meta(report: ResearchReport, **meta: Any) -> dict[str, Any]:
    """报告 dict + 非 Schema 元数据（snapshot_id / prompt_version / degradation）。"""
    data = report.to_dict()
    data["_meta"] = {
        "prompt_version": PROMPT_VERSION,
        **meta,
    }
    reject_trade_actions(data)
    return data
