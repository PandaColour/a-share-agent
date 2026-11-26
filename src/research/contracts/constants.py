# -*- coding: utf-8 -*-
"""
V2 领域协议常量与枚举（不含密钥）。

长期研究窗口语义：30–120 个交易日（业务执行归 R-007）。
"""

from enum import Enum

PROTOCOL_VERSION = "research.contracts.v1"

# 长期假设窗口（交易日）— 常量说明，非运行调度
LONG_HORIZON_TRADING_DAYS_MIN = 30
LONG_HORIZON_TRADING_DAYS_MAX = 120

SCHEMA_AGENT_TASK = "research.agent_task.v1"
SCHEMA_AGENT_RESULT = "research.agent_result.v1"
SCHEMA_EVIDENCE = "research.evidence.v1"
SCHEMA_RESEARCH_REPORT = "research.research_report.v1"
SCHEMA_FORECAST_REPORT = "research.forecast_report.v1"
SCHEMA_INDUSTRY_THESIS = "research.industry_thesis.v1"
SCHEMA_STOCK_CANDIDATE = "research.stock_candidate.v1"
SCHEMA_DECISION = "research.decision.v1"
SCHEMA_FEATURE_VECTOR = "research.feature_vector.v1"
SCHEMA_HISTORICAL_CASE = "research.historical_case.v1"

# 历史特征/统计版本默认值（CAP-11 / R-011；变更公式须递增）
DEFAULT_FEATURE_VERSION = "histfeat-0.1.0"
DEFAULT_STATS_VERSION = "histstat-0.1.0"

# 特征维缺失哨兵（可解释检索；不得填假中性）
FEATURE_MISSING = "missing"


class AgentResultStatus(str, Enum):
    """AgentResult 结构化状态（不得仅凭 stdout 推断成功）。"""

    SUCCESS = "SUCCESS"
    FAILURE = "FAILURE"
    TIMEOUT = "TIMEOUT"
    CANCELLED = "CANCELLED"


class Direction(str, Enum):
    """ResearchReport 方向。"""

    BULLISH = "BULLISH"
    BEARISH = "BEARISH"
    NEUTRAL = "NEUTRAL"
    UNCERTAIN = "UNCERTAIN"


class IndustryRole(str, Enum):
    """产业链角色，可多选重叠。"""

    PRODUCER = "PRODUCER"
    CONSUMER = "CONSUMER"
    UPSTREAM_SUPPLIER = "UPSTREAM_SUPPLIER"
    DOWNSTREAM_CUSTOMER = "DOWNSTREAM_CUSTOMER"
    MIXED = "MIXED"


class DecisionStatus(str, Enum):
    """研究建议 / 模拟信号（无实盘下单语义）。"""

    OBSERVE = "OBSERVE"
    BUY_CANDIDATE = "BUY_CANDIDATE"
    HOLD = "HOLD"
    REDUCE_CANDIDATE = "REDUCE_CANDIDATE"
    SELL_CANDIDATE = "SELL_CANDIDATE"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    NO_ACTION = "NO_ACTION"


class ForecastScenarioKind(str, Enum):
    """ForecastReport 三情景。"""

    UPSIDE = "UPSIDE"
    RANGE = "RANGE"
    DOWNSIDE = "DOWNSIDE"


# 禁止进入正式 Schema 的综合分 / 评分相加字段名（NO-008）
FORBIDDEN_COMPOSITE_SCORE_FIELDS = frozenset(
    {
        "composite_score",
        "score_sum",
        "agent_score",
        "normalized_score_neg1_1",
        "legacy_score_neg1_1",
    }
)
