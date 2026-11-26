# -*- coding: utf-8 -*-
"""DecisionEngine：确定性七状态裁决（CAP-10 / R-010）。"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Sequence

from src.research.contracts import Decision, DecisionStatus
from src.research.contracts.constants import FORBIDDEN_COMPOSITE_SCORE_FIELDS
from src.research.decision.buy_gates import compute_buy_position_size, evaluate_buy_gates
from src.research.decision.ports import (
    DecisionInput,
    HistoricalEdgePort,
    HistoricalEdgeResult,
)
from src.research.decision.risk_budget import (
    resolve_max_position_size,
    resolve_position_exit,
)
from src.research.decision.sell_rules import evaluate_exit

# 禁止出现在决策产物中的交易/综合分字段
FORBIDDEN_DECISION_FIELDS = frozenset(
    {
        *FORBIDDEN_COMPOSITE_SCORE_FIELDS,
        "trade_action",
        "buy_order",
        "sell_order",
        "place_order",
        "order_id",
        "broker",
        "account",
        "score_sum",
        "majority_buy",
        "buy_recommendation",
        "weighted_signal",
        "legacy_score_neg1_1",
        "normalized_score_neg1_1",
    }
)

SEVEN_STATES = frozenset(s.value for s in DecisionStatus)


@dataclass(frozen=True)
class DecisionOutcome:
    """CAP-01 Decision + 可审计规则元数据（Schema 外字段）。"""

    decision: Decision
    triggered_rules: Sequence[str]
    veto_rules: Sequence[str]
    suggested_position: Optional[float] = None
    notes: Sequence[str] = field(default_factory=list)
    meta: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        base = self.decision.to_dict()
        return {
            **base,
            "triggered_rules": list(self.triggered_rules),
            "veto_rules": list(self.veto_rules),
            "suggested_position": self.suggested_position,
            "notes": list(self.notes),
            "meta": dict(self.meta),
        }


def _stable_decision_id(inp: DecisionInput) -> str:
    if inp.decision_id:
        return inp.decision_id
    raw = f"{inp.stock_code}|{inp.as_of}|{inp.position.has_position}"
    return "dec-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _collect_evidence_refs(inp: DecisionInput) -> list[str]:
    refs = list(inp.evidence.evidence_refs)
    for fact in inp.evidence.verified_facts:
        eid = fact.get("evidence_id") or fact.get("id")
        if eid and str(eid) not in refs:
            refs.append(str(eid))
    if inp.thesis.thesis_id:
        refs.append(f"thesis:{inp.thesis.thesis_id}")
    return refs


def _reject_forbidden(payload: Mapping[str, Any]) -> None:
    for key in payload.keys():
        if key in FORBIDDEN_DECISION_FIELDS:
            raise ValueError(f"forbidden decision field: {key}")


class DecisionEngine:
    """
    Python 确定性决策引擎。

    - 有持仓：优先 exit.* 路径
    - 无持仓：buy.gate.* 路径
    - 不调用 PortfolioManager / 下单 / 写持仓
    - Legacy agent_scores / -1～1 忽略
    """

    def __init__(
        self,
        *,
        historical_edge_port: HistoricalEdgePort | None = None,
        default_config: Mapping[str, Any] | None = None,
    ) -> None:
        self._edge_port = historical_edge_port
        self._default_config = dict(default_config or {})

    def decide(self, inp: DecisionInput) -> DecisionOutcome:
        if inp.data_identity not in {"real", "mock"}:
            raise ValueError(f"invalid data_identity: {inp.data_identity}")
        # Legacy 分数存在也不参与分支（仅记录忽略）
        ignored_legacy = bool(inp.legacy_scores or inp.agent_scores)

        config = {**self._default_config, **dict(inp.config or {})}
        exit_cfg = resolve_position_exit(config)
        max_pos = (
            inp.max_position_size
            if inp.max_position_size is not None
            else resolve_max_position_size(config)
        )
        # 使用输入已解析的 max；若调用方用默认 0.12 即可
        effective_inp = inp
        if inp.max_position_size != max_pos and not inp.config:
            pass

        if inp.position.has_position:
            exit_result = evaluate_exit(effective_inp, exit_cfg=exit_cfg)
            status = exit_result.status
            triggered = list(exit_result.triggered_rules)
            veto = list(exit_result.veto_rules)
            notes = list(exit_result.notes)
            suggested = None
            rationale = f"holding path: {status.value}; " + "; ".join(notes)
        else:
            from src.research.decision.buy_gates import (
                GATE_CONFLICT,
                GATE_CRITICAL_GAP,
                GATE_MAJOR_RISK,
                GATE_TRADABLE,
            )

            edge = self._evaluate_edge(inp)
            position_size = compute_buy_position_size(inp)
            gate = evaluate_buy_gates(inp, edge=edge, position_size=position_size)
            status = gate.preferred_status or DecisionStatus.OBSERVE
            triggered = list(gate.triggered_rules)
            veto = list(gate.veto_rules)
            notes = list(gate.notes)
            suggested = gate.suggested_position if gate.passed else position_size
            if gate.passed:
                status = DecisionStatus.BUY_CANDIDATE
            else:
                # 无复核级事由且明确不可交易 → NO_ACTION；其余 OBSERVE/REVIEW
                if (
                    status == DecisionStatus.OBSERVE
                    and GATE_TRADABLE in veto
                    and inp.tradable is False
                    and GATE_CRITICAL_GAP not in veto
                    and GATE_MAJOR_RISK not in veto
                    and GATE_CONFLICT not in veto
                ):
                    status = DecisionStatus.NO_ACTION
            rationale = f"buy path: {status.value}; " + "; ".join(notes)
            if edge is not None:
                notes = list(notes) + [f"edge_proven={edge.advantage_proven}"]

        if status.value not in SEVEN_STATES:
            raise ValueError(f"illegal decision status: {status}")

        decision = Decision(
            decision_id=_stable_decision_id(inp),
            stock_code=inp.stock_code,
            as_of=inp.as_of,
            status=status,
            rationale=rationale,
            evidence_refs=_collect_evidence_refs(inp),
        )
        # 契约校验
        decision.to_dict()

        meta = {
            "mock": inp.data_identity == "mock",
            "data_identity": inp.data_identity,
            "position_exit_source": exit_cfg.source,
            "ignored_legacy_scores": ignored_legacy,
            "path": "holding" if inp.position.has_position else "buy",
            "rule_namespaces": {
                "buy": [r for r in triggered + veto if r.startswith("buy.")],
                "exit": [r for r in triggered + veto if r.startswith("exit.")],
            },
        }
        outcome = DecisionOutcome(
            decision=decision,
            triggered_rules=triggered,
            veto_rules=veto,
            suggested_position=suggested,
            notes=notes,
            meta=meta,
        )
        plain = outcome.to_dict()
        _reject_forbidden(plain)
        return outcome

    def _evaluate_edge(self, inp: DecisionInput) -> HistoricalEdgeResult | None:
        if self._edge_port is None:
            return None
        return self._edge_port.evaluate(
            stock_code=inp.stock_code,
            as_of=inp.as_of,
            context={"evidence": inp.evidence.raw_meta},
        )


@dataclass
class FakeHistoricalEdgePort:
    """测试用 Fake；明确 Mock。"""

    result: HistoricalEdgeResult

    def evaluate(
        self,
        *,
        stock_code: str,
        as_of: str,
        context: Mapping[str, Any] | None = None,
    ) -> HistoricalEdgeResult:
        _ = (stock_code, as_of, context)
        return self.result
