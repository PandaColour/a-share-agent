# -*- coding: utf-8 -*-
"""CAP-01 PredictionArchivePort / EvaluationStatsPort 适配实现。"""

from __future__ import annotations

from typing import Any, Mapping, Optional

from src.research.contracts.archive import ForecastArchiveInput
from src.research.evaluation.archive import ForecastArchiveWriter
from src.research.evaluation.metrics import EvaluationMetricsService
from src.research.evaluation.store import ForecastArchiveStore


class ArchivePredictionPortAdapter:
    """实现 PredictionArchivePort：archive_prediction / get_prediction。"""

    def __init__(self, writer: ForecastArchiveWriter, store: ForecastArchiveStore) -> None:
        self._writer = writer
        self._store = store

    def archive_prediction(self, prediction: Mapping[str, Any]) -> str:
        return self._writer.save(prediction)

    def get_prediction(self, archive_id: str) -> Mapping[str, Any] | None:
        rec = self._store.get(archive_id)
        return rec.to_dict() if rec else None


class StatsPortAdapter:
    """实现 EvaluationStatsPort.get_stats。"""

    def __init__(self, metrics: EvaluationMetricsService) -> None:
        self._metrics = metrics

    def get_stats(
        self,
        *,
        group_by: str,
        as_of: str | None = None,
    ) -> Mapping[str, Any]:
        return self._metrics.query(group_by=group_by, as_of=as_of)
