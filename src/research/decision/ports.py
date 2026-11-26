# -*- coding: utf-8 -*-
"""决策引擎端口与输入模型（CAP-10 / R-010）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Protocol, Sequence


@dataclass(frozen=True)
class HistoricalEdgeResult:
    """历史统计优势评估结果（CAP-11 消费形状；本项可 Fake）。"""

    advantage_proven: bool
    sample_size: int = 0
    metric_name: str = ""
    metric_value: Optional[float] = None
    reason: str = ""
    is_mock: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "advantage_proven": self.advantage_proven,
            "sample_size": self.sample_size,
            "metric_name": self.metric_name,
            "metric_value": self.metric_value,
            "reason": self.reason,
            "is_mock": self.is_mock,
        }


class HistoricalEdgePort(Protocol):
    """历史优势端口；未注入或无证明 → 否决买入（DEC-03）。"""

    def evaluate(
        self,
        *,
        stock_code: str,
        as_of: str,
        context: Mapping[str, Any] | None = None,
    ) -> HistoricalEdgeResult: ...


@dataclass(frozen=True)
class PositionView:
    """持仓只读视图（不写真实持仓文件）。"""

    has_position: bool = False
    quantity: float = 0.0
    cost_basis: Optional[float] = None
    meta: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ThesisView:
    """长期假设只读摘要（消费 CAP-07 字段）。"""

    thesis_valid: bool
    thesis_id: str = ""
    status: str = "ACTIVE"
    invalidation_triggered: bool = False
    researched_at: str = ""


@dataclass(frozen=True)
class EvidenceBundle:
    """R-009 校验/合并消费形状（可从 ValidationResult+MergedOpinion 组装）。"""

    has_verified_short_edge: bool = False
    critical_gaps: Sequence[str] = field(default_factory=list)
    contradictions: Sequence[str] = field(default_factory=list)
    conflicts: Sequence[str] = field(default_factory=list)
    review_recommended: bool = False
    short_term_direction: str = "neutral"  # weak|neutral|bullish|bearish
    evidence_refs: Sequence[str] = field(default_factory=list)
    major_risk_from_constraints: bool = False
    verified_facts: Sequence[Mapping[str, Any]] = field(default_factory=list)
    agent_opinions: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    raw_meta: Mapping[str, Any] = field(default_factory=dict)

    @property
    def has_conflict(self) -> bool:
        return bool(self.contradictions or self.conflicts)


@dataclass(frozen=True)
class RiskSnapshot:
    """风险输入；可由 RiskManager 包装或测试显式注入。"""

    risk_level: Optional[str] = None
    risk_score: Optional[float] = None
    position_recommendation: Optional[float] = None
    risk_factors: Sequence[str] = field(default_factory=list)
    source: str = "explicit"


@dataclass(frozen=True)
class DecisionInput:
    """DecisionEngine.decide 同步输入（调用方组装；引擎无全局可变状态）。"""

    stock_code: str
    as_of: str
    thesis: ThesisView
    evidence: EvidenceBundle
    position: PositionView
    risk: RiskSnapshot
    tradable: Optional[bool] = None  # None → fail-closed 不可交易
    remaining_budget: float = 0.12
    max_position_size: float = 0.12
    suggested_position: Optional[float] = None
    major_risk: bool = False
    legacy_scores: Mapping[str, Any] = field(default_factory=dict)
    agent_scores: Mapping[str, Any] = field(default_factory=dict)
    config: Mapping[str, Any] = field(default_factory=dict)
    decision_id: Optional[str] = None
    # Callers must explicitly identify real inputs; unspecified legacy/test inputs stay mock.
    data_identity: str = "mock"
