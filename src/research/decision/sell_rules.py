# -*- coding: utf-8 -*-
"""持仓退出规则 DEC-06（exit.*）；与 buy.gate.* 隔离。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from src.research.contracts import DecisionStatus
from src.research.decision.ports import DecisionInput
from src.research.decision.risk_budget import PositionExitConfig


@dataclass
class ExitResult:
    status: DecisionStatus
    triggered_rules: list[str] = field(default_factory=list)
    veto_rules: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def evaluate_exit(
    inp: DecisionInput,
    *,
    exit_cfg: PositionExitConfig,
) -> ExitResult:
    """判定顺序高→低，命中即停（DEC-06）。"""
    major = inp.major_risk or inp.evidence.major_risk_from_constraints
    level = inp.risk.risk_level
    score = inp.risk.risk_score
    has_risk_input = level is not None or score is not None

    # fail-closed：风险输入缺失
    if not has_risk_input:
        return ExitResult(
            status=DecisionStatus.REVIEW_REQUIRED,
            triggered_rules=["exit.review.risk_input_missing"],
            notes=["risk_level/risk_score missing"],
        )

    # 1 major_risk → SELL
    if major and exit_cfg.major_risk_forces_sell:
        return ExitResult(
            status=DecisionStatus.SELL_CANDIDATE,
            triggered_rules=["exit.sell.major_risk"],
            notes=["major_risk forces sell"],
        )

    # 2 sell by level or score
    if level is not None and level in exit_cfg.sell_risk_levels:
        return ExitResult(
            status=DecisionStatus.SELL_CANDIDATE,
            triggered_rules=["exit.sell.risk_level"],
            notes=[f"risk_level={level}"],
        )
    if score is not None and score >= exit_cfg.sell_min_risk_score:
        return ExitResult(
            status=DecisionStatus.SELL_CANDIDATE,
            triggered_rules=["exit.sell.risk_score"],
            notes=[f"risk_score={score}>={exit_cfg.sell_min_risk_score}"],
        )

    # 3 reduce
    if level is not None and level in exit_cfg.reduce_risk_levels:
        return ExitResult(
            status=DecisionStatus.REDUCE_CANDIDATE,
            triggered_rules=["exit.reduce.risk_level"],
            notes=[f"risk_level={level}"],
        )
    if score is not None and score >= exit_cfg.reduce_min_risk_score:
        return ExitResult(
            status=DecisionStatus.REDUCE_CANDIDATE,
            triggered_rules=["exit.reduce.risk_score"],
            notes=[f"risk_score={score}>={exit_cfg.reduce_min_risk_score}"],
        )

    # 4 evidence conflict
    if inp.evidence.has_conflict:
        return ExitResult(
            status=DecisionStatus.REVIEW_REQUIRED,
            triggered_rules=["exit.review.evidence_conflict"],
            notes=["evidence conflict on holding path"],
        )

    # 5 thesis invalid
    if not inp.thesis.thesis_valid or inp.thesis.invalidation_triggered:
        action = exit_cfg.thesis_invalid_action
        if action == DecisionStatus.SELL_CANDIDATE.value:
            return ExitResult(
                status=DecisionStatus.SELL_CANDIDATE,
                triggered_rules=["exit.sell.thesis_invalid"],
                notes=["thesis invalid → configured SELL"],
            )
        return ExitResult(
            status=DecisionStatus.REVIEW_REQUIRED,
            triggered_rules=["exit.review.thesis_invalid"],
            notes=["thesis invalid → REVIEW"],
        )

    # 6 HOLD（含短期转弱）
    notes = ["default hold"]
    if inp.evidence.short_term_direction == "weak":
        notes.append("short_term_weak_does_not_force_exit")
    return ExitResult(
        status=DecisionStatus.HOLD,
        triggered_rules=["exit.hold.default"],
        notes=notes,
    )
