# -*- coding: utf-8 -*-
"""买入六门禁（buy.gate.*）；与 exit.* 命名空间隔离。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Sequence

from src.research.contracts import DecisionStatus
from src.research.decision.ports import DecisionInput, HistoricalEdgeResult
from src.research.decision.risk_budget import stricter_position


GATE_THESIS = "buy.gate.thesis_valid"
GATE_SHORT_EDGE = "buy.gate.short_term_evidence"
GATE_CRITICAL_GAP = "buy.gate.critical_data"
GATE_MAJOR_RISK = "buy.gate.major_risk"
GATE_TRADABLE = "buy.gate.tradable"
GATE_BUDGET = "buy.gate.position_budget"
GATE_HISTORICAL = "buy.gate.historical_edge"
GATE_CONFLICT = "buy.gate.evidence_conflict"


@dataclass
class GateResult:
    passed: bool
    veto_rules: list[str] = field(default_factory=list)
    triggered_rules: list[str] = field(default_factory=list)
    preferred_status: Optional[DecisionStatus] = None
    suggested_position: Optional[float] = None
    notes: list[str] = field(default_factory=list)


def evaluate_buy_gates(
    inp: DecisionInput,
    *,
    edge: HistoricalEdgeResult | None,
    position_size: float,
) -> GateResult:
    """六门禁 + 历史优势 + 冲突；任一门禁失败不得 BUY_CANDIDATE。"""
    veto: list[str] = []
    triggered: list[str] = []
    preferred: Optional[DecisionStatus] = None
    notes: list[str] = []

    # 1 长期假设有效
    if not inp.thesis.thesis_valid or inp.thesis.invalidation_triggered:
        veto.append(GATE_THESIS)
        preferred = DecisionStatus.REVIEW_REQUIRED
        notes.append("thesis invalid or invalidated")
    else:
        triggered.append(GATE_THESIS)

    # 2 短期有证据支持的交易优势（非纯推理）
    if not inp.evidence.has_verified_short_edge:
        veto.append(GATE_SHORT_EDGE)
        if preferred is None:
            preferred = DecisionStatus.OBSERVE
        notes.append("no verified short-term evidence edge")
    else:
        triggered.append(GATE_SHORT_EDGE)

    # 3 关键数据缺失
    if inp.evidence.critical_gaps:
        veto.append(GATE_CRITICAL_GAP)
        preferred = DecisionStatus.REVIEW_REQUIRED
        notes.append(f"critical_gaps={list(inp.evidence.critical_gaps)}")
    else:
        triggered.append(GATE_CRITICAL_GAP)

    # 冲突 → REVIEW（与缺失同级优先）
    if inp.evidence.has_conflict or inp.evidence.review_recommended:
        veto.append(GATE_CONFLICT)
        preferred = DecisionStatus.REVIEW_REQUIRED
        notes.append("evidence conflict or review_recommended")

    # 4 重大风险
    major = inp.major_risk or inp.evidence.major_risk_from_constraints
    if major:
        veto.append(GATE_MAJOR_RISK)
        preferred = DecisionStatus.REVIEW_REQUIRED
        notes.append("major_risk")
    else:
        triggered.append(GATE_MAJOR_RISK)

    # 5 可交易性（未知 fail-closed）
    if inp.tradable is not True:
        veto.append(GATE_TRADABLE)
        if preferred is None:
            preferred = DecisionStatus.OBSERVE
        notes.append("tradable fail-closed" if inp.tradable is None else "not tradable")
    else:
        triggered.append(GATE_TRADABLE)

    # 6 仓位预算：剩余预算须 ≥ 建议仓位（建议取显式/Risk 推荐，未钳制前）
    desired = inp.suggested_position
    if desired is None:
        desired = inp.risk.position_recommendation
    if desired is None:
        desired = position_size
    if (
        position_size <= 0
        or float(desired) > inp.remaining_budget + 1e-12
        or position_size > inp.remaining_budget + 1e-12
    ):
        veto.append(GATE_BUDGET)
        if preferred is None:
            preferred = DecisionStatus.OBSERVE
        notes.append(
            f"budget insufficient: desired={desired} size={position_size} "
            f"remaining={inp.remaining_budget}"
        )
    else:
        triggered.append(GATE_BUDGET)

    # 历史优势门禁（AC-03）— 未注入/无证明 → OBSERVE/REVIEW
    if edge is None or not edge.advantage_proven:
        veto.append(GATE_HISTORICAL)
        if preferred is None:
            preferred = DecisionStatus.OBSERVE
        notes.append(
            "historical edge not proven"
            if edge is not None
            else "HistoricalEdgePort not injected"
        )
    else:
        triggered.append(GATE_HISTORICAL)

    passed = len(veto) == 0
    if passed:
        preferred = DecisionStatus.BUY_CANDIDATE
        triggered.append("buy.pass.all_gates")

    return GateResult(
        passed=passed,
        veto_rules=veto,
        triggered_rules=triggered,
        preferred_status=preferred or DecisionStatus.OBSERVE,
        suggested_position=position_size if passed else position_size,
        notes=notes,
    )


def compute_buy_position_size(inp: DecisionInput) -> float:
    return stricter_position(
        config_max=inp.max_position_size,
        risk_recommendation=inp.risk.position_recommendation,
        remaining_budget=inp.remaining_budget,
        suggested=inp.suggested_position,
    )
