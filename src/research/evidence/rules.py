# -*- coding: utf-8 -*-
"""D-03/D-04/D-05 可配置规则（可被 R-001 枚举替换）。"""

from __future__ import annotations

from typing import Iterable, Sequence

# 检查码（稳定枚举）
CHK_SCHEMA = "CHK_SCHEMA"
CHK_TASK_STATUS = "CHK_TASK_STATUS"
CHK_DATA_TIME = "CHK_DATA_TIME"
CHK_SOURCE = "CHK_SOURCE"
CHK_EVIDENCE_EXISTS = "CHK_EVIDENCE_EXISTS"
CHK_FUTURE_INFO = "CHK_FUTURE_INFO"
CHK_CONTRADICTION = "CHK_CONTRADICTION"
CHK_CRITICAL_GAP = "CHK_CRITICAL_GAP"

# 复核信号 reason_codes
REASON_AGENT_CONFLICT = "AGENT_CONFLICT"
REASON_CRITICAL_DATA_MISSING = "CRITICAL_DATA_MISSING"
REASON_TASK_FAILED = "TASK_FAILED"

# R-001 AgentResultStatus 字面量（禁止自造 FAILED）
VALID_TASK_STATUSES = frozenset({"SUCCESS", "FAILURE", "TIMEOUT", "CANCELLED"})
SUCCESS_STATUS = "SUCCESS"

# D-05 关键缺失关键字（大小写不敏感）
CRITICAL_GAP_KEYWORDS = frozenset(
    {
        "行情",
        "价格",
        "成交",
        "公告",
        "财务",
        "流动性",
        "持仓",
        "长期假设",
        "snapshot",
        "price",
        "volume",
        "filing",
        "liquidity",
        "thesis",
    }
)

# D-05 阻断级 risk_flags 关键字（无 R-001 severity 时）
BLOCKING_RISK_KEYWORDS = frozenset(
    {
        "blocking",
        "severity_risk",
        "fatal",
        "阻断",
        "禁止买入",
    }
)

DEFAULT_REQUIRED_AGENTS = ("PRICE", "EVENT", "FLOW", "RISK")
DEFAULT_MIN_TRADING_DAYS = 60

# 合并输出禁止字段（NO-003/008）
FORBIDDEN_MERGE_FIELDS = frozenset(
    {
        "composite_score",
        "score_sum",
        "agent_score",
        "normalized_score_neg1_1",
        "legacy_score_neg1_1",
        "buy_recommendation",
        "majority_buy",
        "trade_action",
        "buy_order",
        "sell_order",
        "买入",
        "下单",
    }
)


def text_matches_keywords(text: str, keywords: Iterable[str]) -> bool:
    lowered = (text or "").lower()
    for kw in keywords:
        if kw.lower() in lowered:
            return True
    return False


def is_critical_missing_item(item: str) -> bool:
    return text_matches_keywords(item, CRITICAL_GAP_KEYWORDS)


def is_blocking_risk_flag(flag: str) -> bool:
    return text_matches_keywords(flag, BLOCKING_RISK_KEYWORDS)


def collect_critical_missing(items: Sequence[str]) -> list[str]:
    return [x for x in items if is_critical_missing_item(str(x))]
