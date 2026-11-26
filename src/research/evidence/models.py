# -*- coding: utf-8 -*-
"""CAP-09 校验/合并结果模型（R-009）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Sequence


CHECK_PASS = "PASS"
CHECK_FAIL = "FAIL"
CHECK_MISSING = "MISSING"


@dataclass(frozen=True)
class CheckResult:
    """单条检查结论。"""

    code: str
    status: str  # PASS | FAIL | MISSING
    message: str
    related_refs: Sequence[str] = field(default_factory=list)
    extras: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "status": self.status,
            "message": self.message,
            "related_refs": list(self.related_refs),
            "extras": dict(self.extras),
        }


@dataclass(frozen=True)
class ReportValidationOutcome:
    """单份报告的校验结果。"""

    task_id: str
    stock_code: str
    snapshot_id: Optional[str]
    agent_type: str
    status: str
    overall_valid: bool
    checks: Sequence[CheckResult]
    rejection_reasons: Sequence[str]
    critical_gaps: Sequence[str]
    contradictions: Sequence[str]
    soft_divergence: Sequence[str] = field(default_factory=list)
    report: Optional[Mapping[str, Any]] = None
    gaps_evaluated: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "stock_code": self.stock_code,
            "snapshot_id": self.snapshot_id,
            "agent_type": self.agent_type,
            "status": self.status,
            "overall_valid": self.overall_valid,
            "checks": [c.to_dict() for c in self.checks],
            "rejection_reasons": list(self.rejection_reasons),
            "critical_gaps": list(self.critical_gaps),
            "contradictions": list(self.contradictions),
            "soft_divergence": list(self.soft_divergence),
            "gaps_evaluated": self.gaps_evaluated,
        }


@dataclass(frozen=True)
class ReviewSignal:
    """复核信号（供 R-013 消费；本项不实现调度）。"""

    reason_codes: Sequence[str]
    stock_code: str
    task_ids: Sequence[str]
    details: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "reason_codes": list(self.reason_codes),
            "stock_code": self.stock_code,
            "task_ids": list(self.task_ids),
            "details": dict(self.details),
        }


@dataclass(frozen=True)
class ValidationResult:
    """批量校验结果：有效决策输入子集 + 缺口/矛盾传递。"""

    outcomes: Sequence[ReportValidationOutcome]
    effective_decision_input: Sequence[Mapping[str, Any]]
    rejection_reasons: Sequence[str]
    critical_gaps: Sequence[str]
    contradictions: Sequence[str]
    soft_divergence: Sequence[str]
    review_signals: Sequence[ReviewSignal]
    gaps_evaluated: bool = True
    schema_version: str = "research.evidence_validation.v1"

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "outcomes": [o.to_dict() for o in self.outcomes],
            "effective_decision_input": list(self.effective_decision_input),
            "rejection_reasons": list(self.rejection_reasons),
            "critical_gaps": list(self.critical_gaps),
            "contradictions": list(self.contradictions),
            "soft_divergence": list(self.soft_divergence),
            "review_signals": [s.to_dict() for s in self.review_signals],
            "gaps_evaluated": self.gaps_evaluated,
        }


@dataclass(frozen=True)
class MergedOpinion:
    """观点合并结果：保留独立观点；禁止买入/综合分。"""

    stock_code: str
    as_of: str
    agent_opinions: Mapping[str, Mapping[str, Any]]
    verified_facts: Sequence[Mapping[str, Any]]
    agent_reasoning: Sequence[Mapping[str, Any]]
    forecast_hypotheses: Sequence[Mapping[str, Any]]
    risk_constraints: Sequence[Mapping[str, Any]]
    conflicts: Sequence[str]
    review_recommended: bool
    review_signals: Sequence[ReviewSignal]
    schema_version: str = "research.merged_opinion.v1"

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "stock_code": self.stock_code,
            "as_of": self.as_of,
            "agent_opinions": dict(self.agent_opinions),
            "verified_facts": list(self.verified_facts),
            "agent_reasoning": list(self.agent_reasoning),
            "forecast_hypotheses": list(self.forecast_hypotheses),
            "risk_constraints": list(self.risk_constraints),
            "conflicts": list(self.conflicts),
            "review_recommended": self.review_recommended,
            "review_signals": [s.to_dict() for s in self.review_signals],
        }
