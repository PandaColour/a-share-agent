# -*- coding: utf-8 -*-
"""HistoryStatsPort 默认实现（advantage_proven 恒 false / DEC-11-05）。"""

from __future__ import annotations

from typing import Any, Mapping, Optional

from src.research.contracts.history import FeatureVector, HistoryEvidence
from src.research.history.constants import (
    ADVANTAGE_REASON_DEFERRED,
    ADVANTAGE_REASON_INSUFFICIENT,
    ADVANTAGE_REASON_MOCK_ONLY,
    DEFAULT_FEATURE_VERSION,
    DEFAULT_MIN_SAMPLES_REQUIRED,
    DEFAULT_STATS_VERSION,
    SEARCH_STATUS_INSUFFICIENT,
    SEARCH_STATUS_OK,
)
from src.research.history.search import SimilaritySearch
from src.research.history.store import HistoricalCaseStore


class DefaultHistoryStatsPort:
    """
    CAP-11 统计证据端口。

    任意路径 advantage_proven is False；充足真实命中亦 deferred_to_r012。
    """

    def __init__(
        self,
        store: HistoricalCaseStore,
        search: SimilaritySearch | None = None,
        *,
        feature_version: str = DEFAULT_FEATURE_VERSION,
        stats_version: str = DEFAULT_STATS_VERSION,
        min_samples_required: int = DEFAULT_MIN_SAMPLES_REQUIRED,
    ) -> None:
        self._store = store
        self._search = search or SimilaritySearch(
            store,
            min_samples_required=min_samples_required,
            feature_version=feature_version,
            stats_version=stats_version,
        )
        self._feature_version = feature_version
        self._stats_version = stats_version
        self._min_samples = min_samples_required

    def get_evidence(
        self,
        *,
        symbol: str,
        as_of: str,
        context: Mapping[str, Any] | None = None,
    ) -> HistoryEvidence:
        ctx = dict(context or {})
        target: FeatureVector | None = ctx.get("target_features")
        if target is None and "features" in ctx:
            raw = ctx["features"]
            target = (
                raw
                if isinstance(raw, FeatureVector)
                else FeatureVector.from_dict(raw)
            )

        if target is not None:
            result = self._search.query(
                target_features=target,
                symbol=symbol,
                as_of=as_of,
                feature_version=ctx.get("feature_version") or self._feature_version,
                snapshot_id=ctx.get("snapshot_id"),
            )
            real_ids = [h.case_id for h in result.cases if not h.is_mock]
            mock_only = result.sample_size == 0 and any(h.is_mock for h in result.cases)
            if result.status == SEARCH_STATUS_INSUFFICIENT:
                reason = ADVANTAGE_REASON_INSUFFICIENT
                if mock_only:
                    reason = ADVANTAGE_REASON_MOCK_ONLY
                status = SEARCH_STATUS_INSUFFICIENT
            else:
                reason = ADVANTAGE_REASON_DEFERRED
                status = SEARCH_STATUS_OK
            return HistoryEvidence(
                feature_version=result.feature_version,
                stats_version=result.stats_version or self._stats_version,
                sample_size=result.sample_size,
                case_ids=tuple(real_ids),
                advantage_proven=False,
                advantage_reason=reason,
                min_samples_required=result.min_samples_required,
                is_mock_only=mock_only,
                status=status,
            )

        # 无目标特征：仅按 as_of 统计真实案例数
        real = self._store.list_as_of(
            as_of=as_of,
            feature_version=self._feature_version,
            include_mock=False,
        )
        # 可选按 symbol 过滤
        if symbol:
            real = [c for c in real if c.symbol == symbol]
        sample_size = len(real)
        if sample_size < self._min_samples:
            return HistoryEvidence(
                feature_version=self._feature_version,
                stats_version=self._stats_version,
                sample_size=sample_size,
                case_ids=tuple(c.case_id for c in real),
                advantage_proven=False,
                advantage_reason=ADVANTAGE_REASON_INSUFFICIENT,
                min_samples_required=self._min_samples,
                is_mock_only=False,
                status=SEARCH_STATUS_INSUFFICIENT,
            )
        return HistoryEvidence(
            feature_version=self._feature_version,
            stats_version=self._stats_version,
            sample_size=sample_size,
            case_ids=tuple(c.case_id for c in real),
            advantage_proven=False,
            advantage_reason=ADVANTAGE_REASON_DEFERRED,
            min_samples_required=self._min_samples,
            is_mock_only=False,
            status=SEARCH_STATUS_OK,
        )
