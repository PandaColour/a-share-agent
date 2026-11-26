# -*- coding: utf-8 -*-
"""真实历史相似案例检索（CAP-11 / R-011）。"""

from src.research.history.edge_adapter import HistoryEdgeAdapter
from src.research.history.features import HistoryFeatureBuilder, PriceBarSeries
from src.research.history.ports import DefaultHistoryStatsPort
from src.research.history.search import SimilaritySearch
from src.research.history.store import HistoricalCaseStore, StoreRejectError

__all__ = [
    "HistoryFeatureBuilder",
    "PriceBarSeries",
    "HistoricalCaseStore",
    "StoreRejectError",
    "SimilaritySearch",
    "DefaultHistoryStatsPort",
    "HistoryEdgeAdapter",
]
