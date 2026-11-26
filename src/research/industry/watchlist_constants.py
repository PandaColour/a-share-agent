# -*- coding: utf-8 -*-
"""CAP-07 公司研究 / 反证 / 跟踪池常量（R-007）。"""

from enum import Enum

from src.research.contracts.constants import (
    LONG_HORIZON_TRADING_DAYS_MAX,
    LONG_HORIZON_TRADING_DAYS_MIN,
)

# §6.3 公司—产业评估维度
COMPANY_DIMENSIONS = (
    "main_business_link",
    "revenue_share",
    "orders_customers",
    "market_share",
    "financial_quality",
    "capacity_utilization",
    "growth_elasticity",
    "valuation",
    "market_attention",
)

# 可作为实体关联主依据的维度（排除纯市场关注度）
ENTITY_ASSOCIATION_DIMENSIONS = frozenset(
    {
        "main_business_link",
        "revenue_share",
        "orders_customers",
        "market_share",
        "financial_quality",
        "capacity_utilization",
        "growth_elasticity",
    }
)

# §6.4 Skeptic 七类反面线索
SKEPTIC_CLUE_KEYS = (
    "demand_below_expectation",
    "overcapacity",
    "competition_intensify",
    "margin_decline",
    "weak_association",
    "orders_unfulfilled",
    "market_priced_in",
)

WATCHLIST_DIR_NAME = "v2_watchlist"
WATCHLIST_FILE_NAME = "watchlist.json"

# 允许入池的关联强度（D-01）
POOL_ELIGIBLE_STRENGTHS = frozenset({"STRONG", "MODERATE"})


class AssociationStrength(str, Enum):
    """公司—产业关联强度（D-01）。"""

    STRONG = "STRONG"
    MODERATE = "MODERATE"
    WEAK = "WEAK"
    INSUFFICIENT = "INSUFFICIENT"


class ThesisStatus(str, Enum):
    """长期假设状态（D-02）。"""

    ACTIVE = "ACTIVE"
    INVALIDATED = "INVALIDATED"
    SUPERSEDED = "SUPERSEDED"


class WatchlistCapacityError(ValueError):
    """容量已满，拒绝新写入（R007-Q04）。"""

    def __init__(self, message: str = "watchlist at capacity") -> None:
        self.error_code = "WATCHLIST_CAPACITY"
        super().__init__(f"[{self.error_code}] {message}")


class WatchlistValidationError(ValueError):
    """入池/字段校验失败。"""

    def __init__(self, message: str, *, error_code: str = "WATCHLIST_INVALID") -> None:
        self.error_code = error_code
        super().__init__(f"[{error_code}] {message}")


def clamp_horizon(days: int) -> int:
    """horizon_trading_days ∈ [30, 120]。"""
    value = int(days)
    if value < LONG_HORIZON_TRADING_DAYS_MIN or value > LONG_HORIZON_TRADING_DAYS_MAX:
        raise WatchlistValidationError(
            f"horizon_trading_days={value} not in "
            f"[{LONG_HORIZON_TRADING_DAYS_MIN},{LONG_HORIZON_TRADING_DAYS_MAX}]",
            error_code="HORIZON_OUT_OF_RANGE",
        )
    return value
