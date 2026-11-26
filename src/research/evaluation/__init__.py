# -*- coding: utf-8 -*-
"""预测归档、五日结算与评估（CAP-12 / R-012）。"""

from src.research.evaluation.advantage import SettledAdvantageEvaluator
from src.research.evaluation.archive import ArchiveRejectError, ForecastArchiveWriter
from src.research.evaluation.calendar_utils import add_trading_days, next_trading_day
from src.research.evaluation.costs import LegacyCostModel, roundtrip_net_return
from src.research.evaluation.legacy_compare import LegacyBaselineCompare
from src.research.evaluation.metrics import EvaluationMetricsService
from src.research.evaluation.ports import ArchivePredictionPortAdapter, StatsPortAdapter
from src.research.evaluation.price_port import DictPriceSeriesPort, OhlcBar
from src.research.evaluation.settlement import SettlementService
from src.research.evaluation.store import ForecastArchiveStore

__all__ = [
    "ForecastArchiveWriter",
    "ArchiveRejectError",
    "ForecastArchiveStore",
    "SettlementService",
    "EvaluationMetricsService",
    "LegacyBaselineCompare",
    "LegacyCostModel",
    "roundtrip_net_return",
    "DictPriceSeriesPort",
    "OhlcBar",
    "add_trading_days",
    "next_trading_day",
    "ArchivePredictionPortAdapter",
    "StatsPortAdapter",
    "SettledAdvantageEvaluator",
]
