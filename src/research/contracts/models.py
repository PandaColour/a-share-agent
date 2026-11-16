# -*- coding: utf-8 -*-
"""
IndustryThesis / V2 StockCandidate / Decision（AC-04）。

V2 StockCandidate 仅自 src.research.contracts 导出；与 Legacy
src.stock.dynamic_stock_selector.StockCandidate（热度评分）命名空间隔离。
Decision 仅为研究建议/模拟信号，无经纪下单或账户字段。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Sequence

from src.research.contracts.constants import (
    SCHEMA_DECISION,
    SCHEMA_INDUSTRY_THESIS,
    SCHEMA_STOCK_CANDIDATE,
    DecisionStatus,
    IndustryRole,
)
from src.research.contracts.validation import dumps_json, loads_json, to_plain_dict, validate_payload


@dataclass(frozen=True)
class IndustryThesis:
    """长期产业投资假设。"""

    thesis_id: str
    industry: str
    logic: str
    evidence: Sequence[Mapping[str, Any]] = field(default_factory=list)
    counter_evidence: Sequence[Mapping[str, Any]] = field(default_factory=list)
    catalysts: Sequence[str] = field(default_factory=list)
    realization_window: str = ""
    invalidation_conditions: Sequence[str] = field(default_factory=list)
    researched_at: str = ""
    status: str = "ACTIVE"
    schema: str = SCHEMA_INDUSTRY_THESIS

    def to_dict(self) -> dict[str, Any]:
        data = to_plain_dict(self)
        validate_payload("industry_thesis", data)
        return data

    def to_json(self) -> str:
        return dumps_json(self.to_dict())

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "IndustryThesis":
        payload = dict(data)
        validate_payload("industry_thesis", payload)
        return cls(
            thesis_id=payload["thesis_id"],
            industry=payload["industry"],
            logic=payload["logic"],
            evidence=list(payload.get("evidence") or []),
            counter_evidence=list(payload.get("counter_evidence") or []),
            catalysts=list(payload.get("catalysts") or []),
            realization_window=payload.get("realization_window") or "",
            invalidation_conditions=list(payload.get("invalidation_conditions") or []),
            researched_at=payload.get("researched_at") or "",
            status=payload.get("status") or "ACTIVE",
            schema=payload.get("schema", SCHEMA_INDUSTRY_THESIS),
        )

    @classmethod
    def from_json(cls, text: str) -> "IndustryThesis":
        return cls.from_dict(loads_json(text))


@dataclass(frozen=True)
class StockCandidate:
    """
    V2 长期跟踪候选（证据/逻辑驱动）。

    判别字段 schema=research.stock_candidate.v1。
    禁止与 Legacy 热度评分模型互相 re-export。
    """

    stock_code: str
    industry: str
    roles: Sequence[IndustryRole]
    logic: str
    evidence: Sequence[Mapping[str, Any]] = field(default_factory=list)
    counter_evidence: Sequence[Mapping[str, Any]] = field(default_factory=list)
    catalysts: Sequence[str] = field(default_factory=list)
    realization_window: str = ""
    invalidation_conditions: Sequence[str] = field(default_factory=list)
    researched_at: str = ""
    status: str = "WATCH"
    thesis_id: Optional[str] = None
    schema: str = SCHEMA_STOCK_CANDIDATE

    def to_dict(self) -> dict[str, Any]:
        data = to_plain_dict(self)
        validate_payload("stock_candidate", data)
        return data

    def to_json(self) -> str:
        return dumps_json(self.to_dict())

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "StockCandidate":
        payload = dict(data)
        validate_payload("stock_candidate", payload)
        roles = [IndustryRole(r) for r in payload["roles"]]
        return cls(
            stock_code=payload["stock_code"],
            industry=payload["industry"],
            roles=roles,
            logic=payload["logic"],
            evidence=list(payload.get("evidence") or []),
            counter_evidence=list(payload.get("counter_evidence") or []),
            catalysts=list(payload.get("catalysts") or []),
            realization_window=payload.get("realization_window") or "",
            invalidation_conditions=list(payload.get("invalidation_conditions") or []),
            researched_at=payload.get("researched_at") or "",
            status=payload.get("status") or "WATCH",
            thesis_id=payload.get("thesis_id"),
            schema=payload.get("schema", SCHEMA_STOCK_CANDIDATE),
        )

    @classmethod
    def from_json(cls, text: str) -> "StockCandidate":
        return cls.from_dict(loads_json(text))


@dataclass(frozen=True)
class Decision:
    """
    研究建议 / 模拟交易信号。

    无 account / order / broker 等实盘执行字段（NO-003）。
    """

    decision_id: str
    stock_code: str
    as_of: str
    status: DecisionStatus
    rationale: str = ""
    evidence_refs: Sequence[str] = field(default_factory=list)
    schema: str = SCHEMA_DECISION

    def to_dict(self) -> dict[str, Any]:
        data = to_plain_dict(self)
        validate_payload("decision", data)
        return data

    def to_json(self) -> str:
        return dumps_json(self.to_dict())

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Decision":
        payload = dict(data)
        validate_payload("decision", payload)
        return cls(
            decision_id=payload["decision_id"],
            stock_code=payload["stock_code"],
            as_of=payload["as_of"],
            status=DecisionStatus(payload["status"]),
            rationale=payload.get("rationale") or "",
            evidence_refs=list(payload.get("evidence_refs") or []),
            schema=payload.get("schema", SCHEMA_DECISION),
        )

    @classmethod
    def from_json(cls, text: str) -> "Decision":
        return cls.from_dict(loads_json(text))
