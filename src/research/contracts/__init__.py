# -*- coding: utf-8 -*-
"""
V2 领域协议唯一维护入口（CAP-01 / R-001）。

导出任务/报告/长期模型/决策枚举与评估端口。
V2 StockCandidate 仅从此包导入，勿与 Legacy 热度模型混淆。
"""

from src.research.contracts.adapters import (
    adapt_agent_run_result,
    reject_stdout_only_success,
)
from src.research.contracts.constants import (
    LONG_HORIZON_TRADING_DAYS_MAX,
    LONG_HORIZON_TRADING_DAYS_MIN,
    PROTOCOL_VERSION,
    AgentResultStatus,
    DecisionStatus,
    Direction,
    ForecastScenarioKind,
    IndustryRole,
)
from src.research.contracts.evidence import Evidence
from src.research.contracts.forecast import ForecastReport, ForecastScenario
from src.research.contracts.models import Decision, IndustryThesis, StockCandidate
from src.research.contracts.ports import EvaluationStatsPort, PredictionArchivePort
from src.research.contracts.reports import ResearchReport
from src.research.contracts.task import AgentResult, AgentTask
from src.research.contracts.validation import (
    SchemaValidationError,
    redact_secrets,
    validate_payload,
)

__all__ = [
    "PROTOCOL_VERSION",
    "LONG_HORIZON_TRADING_DAYS_MIN",
    "LONG_HORIZON_TRADING_DAYS_MAX",
    "AgentResultStatus",
    "Direction",
    "IndustryRole",
    "DecisionStatus",
    "ForecastScenarioKind",
    "AgentTask",
    "AgentResult",
    "Evidence",
    "ResearchReport",
    "ForecastScenario",
    "ForecastReport",
    "IndustryThesis",
    "StockCandidate",
    "Decision",
    "PredictionArchivePort",
    "EvaluationStatsPort",
    "SchemaValidationError",
    "validate_payload",
    "redact_secrets",
    "adapt_agent_run_result",
    "reject_stdout_only_success",
]
