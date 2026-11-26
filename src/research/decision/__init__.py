# -*- coding: utf-8 -*-
"""
CAP-10：Python 确定性决策与组合风控（R-010）。

七状态 Decision；买入六门禁 + 历史优势；持仓 exit.* 独立于 buy.gate.*；
包装 RiskManager 统计；无实盘下单；隔离 Legacy 因子评分。
"""

from src.research.contracts import Decision, DecisionStatus
from src.research.decision.buy_gates import (
    GATE_BUDGET,
    GATE_CONFLICT,
    GATE_CRITICAL_GAP,
    GATE_HISTORICAL,
    GATE_MAJOR_RISK,
    GATE_SHORT_EDGE,
    GATE_THESIS,
    GATE_TRADABLE,
    evaluate_buy_gates,
)
from src.research.decision.engine import (
    DecisionEngine,
    DecisionOutcome,
    FakeHistoricalEdgePort,
    FORBIDDEN_DECISION_FIELDS,
    SEVEN_STATES,
)
from src.research.decision.ports import (
    DecisionInput,
    EvidenceBundle,
    HistoricalEdgePort,
    HistoricalEdgeResult,
    PositionView,
    RiskSnapshot,
    ThesisView,
)
from src.research.decision.risk_budget import (
    DEFAULT_MAX_POSITION_SIZE,
    DEFAULT_POSITION_EXIT,
    PositionExitConfig,
    resolve_max_position_size,
    resolve_position_exit,
    stricter_position,
    wrap_risk_manager_assess,
)
from src.research.decision.sell_rules import evaluate_exit

__all__ = [
    "Decision",
    "DecisionStatus",
    "DecisionEngine",
    "DecisionOutcome",
    "DecisionInput",
    "EvidenceBundle",
    "ThesisView",
    "PositionView",
    "RiskSnapshot",
    "HistoricalEdgePort",
    "HistoricalEdgeResult",
    "FakeHistoricalEdgePort",
    "PositionExitConfig",
    "DEFAULT_POSITION_EXIT",
    "DEFAULT_MAX_POSITION_SIZE",
    "SEVEN_STATES",
    "FORBIDDEN_DECISION_FIELDS",
    "evaluate_buy_gates",
    "evaluate_exit",
    "stricter_position",
    "resolve_position_exit",
    "resolve_max_position_size",
    "wrap_risk_manager_assess",
    "GATE_THESIS",
    "GATE_SHORT_EDGE",
    "GATE_CRITICAL_GAP",
    "GATE_MAJOR_RISK",
    "GATE_TRADABLE",
    "GATE_BUDGET",
    "GATE_HISTORICAL",
    "GATE_CONFLICT",
]
