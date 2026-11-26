# -*- coding: utf-8 -*-
"""
CAP-06 产业热点 / 证据产业链常量（R-006）。

DemandClass 语义锁定自 SRC-001 §6.1；枚举落在 industry 模块
（R-001 尚未提供同义枚举，DEC-03）。
"""

from enum import Enum

SCHEMA_HOTSPOT_RESULT = "research.hotspot_result.v1"
SCHEMA_SUPPLY_CHAIN_GRAPH = "research.supply_chain_graph.v1"

# §6.1 七类输入槽位
HOTSPOT_INPUT_SLOTS = (
    "macro",
    "policy",
    "industry_news",
    "capex",
    "capacity_inventory",
    "industry_price",
    "trading_heat",
)

# 可作为「实体支持」的槽位（不含纯交易热度）
ENTITY_SUPPORT_SLOTS = frozenset(
    {
        "macro",
        "policy",
        "industry_news",
        "capex",
        "capacity_inventory",
        "industry_price",
    }
)

# §6.2 八维覆盖
SUPPLY_CHAIN_DIMENSIONS = (
    "production_input",
    "consumption_output",
    "upstream_supplier",
    "downstream_customer",
    "substitute",
    "capacity_constraint",
    "transmission_time",
    "beneficiary_link",
)

# 禁止出现在研究产物中的交易/买入字段（NO-003 / NO-008）
FORBIDDEN_TRADE_FIELDS = frozenset(
    {
        "buy_order",
        "sell_order",
        "order_id",
        "broker",
        "account",
        "account_id",
        "place_order",
        "execute_trade",
        "real_trade",
        "买入",
        "下单",
    }
)

ROLE_HOTSPOT = "hotspot"
ROLE_SUPPLY_CHAIN = "supply_chain"

NODE_HOTSPOT = "hotspot"
NODE_SUPPLY_CHAIN = "supply_chain"
NODE_SNAPSHOT = "snapshot"


class DemandClass(str, Enum):
    """热点需求三分类（§6.1）。"""

    REAL_DEMAND_GROWTH = "REAL_DEMAND_GROWTH"
    PRODUCTION_INVESTMENT_GROWTH = "PRODUCTION_INVESTMENT_GROWTH"
    CONCEPT_SPECULATION = "CONCEPT_SPECULATION"


class HotspotStatus(str, Enum):
    """热点结果状态。"""

    SUCCESS = "SUCCESS"
    UNCERTAIN = "UNCERTAIN"
    FAILURE = "FAILURE"


class VerificationStatus(str, Enum):
    """产业关系边验证状态。"""

    VERIFIED = "verified"
    UNVERIFIED = "unverified"
    INSUFFICIENT = "insufficient"
    CONFLICT = "conflict"
