# -*- coding: utf-8 -*-
"""CAP-08 四角色跟踪常量（R-008）。"""

from enum import Enum

PROMPT_VERSION = "tracking.prompts.v1"
DEFAULT_HORIZON_DAYS = 5
TARGET_TRADING_DAYS = 60
MIN_ACCEPTABLE_TRADING_DAYS = 60

AGENT_PRICE = "PRICE"
AGENT_EVENT = "EVENT"
AGENT_FLOW = "FLOW"
AGENT_RISK = "RISK"

TRACKING_AGENTS = (AGENT_PRICE, AGENT_EVENT, AGENT_FLOW, AGENT_RISK)

# 禁止出现在研究报告中的买卖/交易字段（NO-003/008）
FORBIDDEN_TRADE_ACTION_FIELDS = frozenset(
    {
        "trade_action",
        "buy_order",
        "sell_order",
        "place_order",
        "execute_trade",
        "order_id",
        "broker",
        "account",
        "买入",
        "卖出指令",
        "下单",
    }
)

# Price 八维（§7.1）
PRICE_DIMENSIONS = (
    "trend",
    "relative_to_industry",
    "volatility",
    "volume",
    "turnover",
    "key_levels",
    "trend_change",
    "volume_price_divergence",
)

# Event 四维（§7.2）
EVENT_DIMENSIONS = (
    "message_quality",
    "vs_expectation",
    "already_priced",
    "validity_period",
)

FLOW_DEGRADATION_DAILY = "daily_ohlcv"


class PoolSource(str, Enum):
    WATCHLIST = "watchlist"
    HOLDING = "holding"
    BOTH = "both"


class ReportStatus(str, Enum):
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    UNCERTAIN = "UNCERTAIN"
    PARTIAL = "PARTIAL"
