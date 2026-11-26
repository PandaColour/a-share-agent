# -*- coding: utf-8 -*-
"""将 HistoryStatsPort 适配为 R-010 HistoricalEdgePort 消费形状。"""

from __future__ import annotations

from typing import Any, Mapping

from src.research.decision.ports import HistoricalEdgeResult
from src.research.history.ports import DefaultHistoryStatsPort


class HistoryEdgeAdapter:
    """
    CAP-11 → CAP-10 适配器。

    始终传递 advantage_proven=False（及 reason/sample_size），
    使决策侧在 R-012 就绪前保持观察/复核。
    """

    def __init__(self, stats_port: DefaultHistoryStatsPort) -> None:
        self._stats = stats_port

    def evaluate(
        self,
        *,
        stock_code: str,
        as_of: str,
        context: Mapping[str, Any] | None = None,
    ) -> HistoricalEdgeResult:
        evidence = self._stats.get_evidence(
            symbol=stock_code,
            as_of=as_of,
            context=context,
        )
        return HistoricalEdgeResult(
            advantage_proven=False,
            sample_size=evidence.sample_size,
            metric_name="history_similarity_samples",
            metric_value=float(evidence.sample_size),
            reason=evidence.advantage_reason,
            is_mock=evidence.is_mock_only,
        )
