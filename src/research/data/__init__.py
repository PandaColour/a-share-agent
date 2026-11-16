# -*- coding: utf-8 -*-
"""
CAP-02：研究数据、不可变快照与只读证据工具（R-002）。

外部行情仍经 src/data；本包提供快照冻结、特征复算与只读工具边界。
"""

from src.research.data.adapters import FakeMarketDataProvider, MultiSourceMarketDataProvider
from src.research.data.cache_policy import (
    CacheRecord,
    CacheStatus,
    evaluate_cache,
    is_valid_market_evidence,
    rejects_default_market_state,
)
from src.research.data.features import (
    FlowFeatureResult,
    PriceFeaturesResult,
    flow_features,
    infer_industry_from_name,
    price_features,
)
from src.research.data.models import (
    BenchmarkSeries,
    DataSourceKind,
    EvidenceEntry,
    ResearchSnapshot,
    SnapshotImmutableError,
    ToolDenied,
)
from src.research.data.snapshot import SnapshotService, SnapshotStore
from src.research.data.tools import ResearchReadTools
from src.research.data.window import calendar_span_days, trading_days_ending_on

__all__ = [
    "FakeMarketDataProvider",
    "MultiSourceMarketDataProvider",
    "BenchmarkSeries",
    "DataSourceKind",
    "EvidenceEntry",
    "ResearchSnapshot",
    "SnapshotImmutableError",
    "ToolDenied",
    "SnapshotService",
    "SnapshotStore",
    "ResearchReadTools",
    "trading_days_ending_on",
    "calendar_span_days",
    "price_features",
    "flow_features",
    "PriceFeaturesResult",
    "FlowFeatureResult",
    "infer_industry_from_name",
    "evaluate_cache",
    "is_valid_market_evidence",
    "rejects_default_market_state",
    "CacheRecord",
    "CacheStatus",
]
