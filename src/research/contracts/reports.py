# -*- coding: utf-8 -*-
"""ResearchReport 领域模型（AC-02）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Sequence

from src.research.contracts.constants import SCHEMA_RESEARCH_REPORT, Direction
from src.research.contracts.validation import dumps_json, loads_json, to_plain_dict, validate_payload


@dataclass(frozen=True)
class ResearchReport:
    """短期跟踪研究报告；字段集与 SRC-001 §8 对齐，不得删键。"""

    task_id: str
    agent_type: str
    stock_code: str
    as_of: str
    status: str
    horizon_days: int
    direction: Direction
    conclusion: str
    positive_drivers: Sequence[str] = field(default_factory=list)
    negative_drivers: Sequence[str] = field(default_factory=list)
    evidence: Sequence[Mapping[str, Any]] = field(default_factory=list)
    risk_flags: Sequence[str] = field(default_factory=list)
    missing_information: Sequence[str] = field(default_factory=list)
    invalidation_conditions: Sequence[str] = field(default_factory=list)
    schema: str = SCHEMA_RESEARCH_REPORT

    def to_dict(self) -> dict[str, Any]:
        data = to_plain_dict(self)
        validate_payload("research_report", data)
        return data

    def to_json(self) -> str:
        return dumps_json(self.to_dict())

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ResearchReport":
        payload = dict(data)
        validate_payload("research_report", payload)
        direction = Direction(payload["direction"])
        if direction == Direction.UNCERTAIN and not payload.get("missing_information"):
            # 优先要求信息不足可观测；允许 status 另表表达，但缺 missing 且 UNCERTAIN 时拒绝
            raise ValueError(
                "direction=UNCERTAIN requires non-empty missing_information"
            )
        return cls(
            task_id=payload["task_id"],
            agent_type=payload["agent_type"],
            stock_code=payload["stock_code"],
            as_of=payload["as_of"],
            status=payload["status"],
            horizon_days=int(payload["horizon_days"]),
            direction=direction,
            conclusion=payload["conclusion"],
            positive_drivers=list(payload.get("positive_drivers") or []),
            negative_drivers=list(payload.get("negative_drivers") or []),
            evidence=list(payload.get("evidence") or []),
            risk_flags=list(payload.get("risk_flags") or []),
            missing_information=list(payload.get("missing_information") or []),
            invalidation_conditions=list(payload.get("invalidation_conditions") or []),
            schema=payload.get("schema", SCHEMA_RESEARCH_REPORT),
        )

    @classmethod
    def from_json(cls, text: str) -> "ResearchReport":
        return cls.from_dict(loads_json(text))
