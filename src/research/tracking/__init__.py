# -*- coding: utf-8 -*-
"""
CAP-08：四 Agent 股票跟踪与五日情景（R-008）。

跟踪池∪持仓池 → 同快照 Price/Event/Flow/Risk → ForecastReport。
持仓只读；禁止买卖动作与综合分多数决。
"""

from src.research.tracking.constants import (
    AGENT_EVENT,
    AGENT_FLOW,
    AGENT_PRICE,
    AGENT_RISK,
    DEFAULT_HORIZON_DAYS,
    FLOW_DEGRADATION_DAILY,
    PROMPT_VERSION,
    TARGET_TRADING_DAYS,
    TRACKING_AGENTS,
    PoolSource,
    ReportStatus,
)
from src.research.tracking.forecast import ForecastAssemblyResult, assemble_forecast
from src.research.tracking.indicators import compute_price_indicators
from src.research.tracking.pool_input import (
    HoldingRisk,
    TrackingUniverse,
    WatchlistReadPort,
    build_tracking_universe,
)
from src.research.tracking.report_utils import attach_meta, build_research_report, reject_trade_actions
from src.research.tracking.snapshot_view import (
    SymbolBarsView,
    TrackingSnapshotPort,
    TrackingSnapshotView,
)
from src.research.tracking.workflow import (
    SymbolTrackingResult,
    TrackingWorkflow,
    TrackingWorkflowResult,
)

__all__ = [
    "PROMPT_VERSION",
    "DEFAULT_HORIZON_DAYS",
    "TARGET_TRADING_DAYS",
    "FLOW_DEGRADATION_DAILY",
    "AGENT_PRICE",
    "AGENT_EVENT",
    "AGENT_FLOW",
    "AGENT_RISK",
    "TRACKING_AGENTS",
    "PoolSource",
    "ReportStatus",
    "HoldingRisk",
    "TrackingUniverse",
    "WatchlistReadPort",
    "build_tracking_universe",
    "SymbolBarsView",
    "TrackingSnapshotView",
    "TrackingSnapshotPort",
    "compute_price_indicators",
    "build_research_report",
    "attach_meta",
    "reject_trade_actions",
    "assemble_forecast",
    "ForecastAssemblyResult",
    "TrackingWorkflow",
    "TrackingWorkflowResult",
    "SymbolTrackingResult",
]
