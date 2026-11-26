# -*- coding: utf-8 -*-
"""相似案例检索（DEC-11-01 加权欧氏 + z-score；不足态明确）。"""

from __future__ import annotations

import math
from statistics import mean, pstdev
from typing import Mapping, Sequence

from src.research.contracts.history import (
    FeatureVector,
    SimilarCaseHit,
    SimilaritySearchResult,
)
from src.research.history.constants import (
    DEFAULT_FEATURE_VERSION,
    DEFAULT_MIN_SAMPLES_REQUIRED,
    DEFAULT_STATS_VERSION,
    NUMERIC_DISTANCE_DIMS,
    SEARCH_STATUS_ERROR,
    SEARCH_STATUS_INSUFFICIENT,
    SEARCH_STATUS_OK,
)
from src.research.history.store import HistoricalCaseStore

MIN_SAMPLES_FOR_DIM_STATS = 2
SIGMA_FLOOR_EPSILON = 1e-12


class SimilaritySearch:
    """给定目标特征，在 as_of 前候选中检索相似案例。"""

    def __init__(
        self,
        store: HistoricalCaseStore,
        *,
        min_samples_required: int = DEFAULT_MIN_SAMPLES_REQUIRED,
        feature_version: str = DEFAULT_FEATURE_VERSION,
        stats_version: str = DEFAULT_STATS_VERSION,
        dim_weights: Mapping[str, float] | None = None,
        top_k: int = 10,
    ) -> None:
        self._store = store
        self._min_samples = min_samples_required
        self._feature_version = feature_version
        self._stats_version = stats_version
        self._weights = dict(dim_weights or {d: 1.0 for d in NUMERIC_DISTANCE_DIMS})
        self._top_k = top_k

    def query(
        self,
        *,
        target_features: FeatureVector | None = None,
        symbol: str | None = None,
        as_of: str | None = None,
        snapshot_id: str | None = None,
        feature_version: str | None = None,
        top_k: int | None = None,
        min_samples: int | None = None,
    ) -> SimilaritySearchResult:
        """
        必填：as_of +（target_features 或 symbol）。
        symbol 单独给出时仍需 target_features 才能算距离；缺 as_of/symbol 时 error。
        """
        _ = snapshot_id  # 追溯字段，由调用方放入 features.snapshot_id
        fv = feature_version or (
            target_features.feature_version if target_features else self._feature_version
        )
        k = top_k if top_k is not None else self._top_k
        min_req = min_samples if min_samples is not None else self._min_samples

        if as_of is None or str(as_of).strip() == "":
            return SimilaritySearchResult(
                status=SEARCH_STATUS_ERROR,
                feature_version=fv,
                stats_version=self._stats_version,
                min_samples_required=min_req,
                error="missing_required_field:as_of",
                reason="missing_required_field:as_of",
            )
        if target_features is None and (symbol is None or str(symbol).strip() == ""):
            return SimilaritySearchResult(
                status=SEARCH_STATUS_ERROR,
                feature_version=fv,
                stats_version=self._stats_version,
                min_samples_required=min_req,
                error="missing_required_field:symbol_or_target_features",
                reason="missing_required_field:symbol_or_target_features",
            )
        if target_features is None:
            return SimilaritySearchResult(
                status=SEARCH_STATUS_ERROR,
                feature_version=fv,
                stats_version=self._stats_version,
                min_samples_required=min_req,
                error="missing_required_field:target_features",
                reason="missing_required_field:target_features",
            )

        candidates = self._store.list_as_of(
            as_of=as_of,
            feature_version=fv,
            include_mock=True,
        )
        real_candidates = [c for c in candidates if not c.is_mock]
        real_count = len(real_candidates)

        if real_count < min_req:
            # 仍可返回 Mock 命中供观察，但不虚构真实样本；状态不足
            mock_hits = self._rank(target_features, [c for c in candidates if c.is_mock], k)
            return SimilaritySearchResult(
                status=SEARCH_STATUS_INSUFFICIENT,
                cases=tuple(mock_hits),
                feature_version=fv,
                stats_version=self._stats_version,
                sample_size=real_count,
                min_samples_required=min_req,
                reason=SEARCH_STATUS_INSUFFICIENT,
            )

        hits = self._rank(target_features, candidates, k)
        return SimilaritySearchResult(
            status=SEARCH_STATUS_OK,
            cases=tuple(hits),
            feature_version=fv,
            stats_version=self._stats_version,
            sample_size=real_count,
            min_samples_required=min_req,
            reason=SEARCH_STATUS_OK,
        )

    def _rank(
        self,
        target: FeatureVector,
        candidates: Sequence,
        top_k: int,
    ) -> list[SimilarCaseHit]:
        if not candidates:
            return []
        # 训练集 = 候选数值维（as_of 前）
        dim_stats = self._fit_zscore(candidates)
        target_num = target.numeric_map()
        scored: list[tuple[float, SimilarCaseHit]] = []
        for case in candidates:
            case_num = case.features.numeric_map()
            distance, contrib = self._weighted_distance(
                target_num, case_num, dim_stats
            )
            # 相似度：1/(1+d)，不作盈利概率
            similarity = 1.0 / (1.0 + distance)
            explanation = {
                "distance": distance,
                "dimension_contributions": contrib,
                "source_ref": case.source_ref,
                "note": "similarity_is_not_profit_probability",
            }
            hit = SimilarCaseHit(
                case_id=case.case_id,
                event_time=case.event_time,
                source_ref=case.source_ref,
                is_mock=case.is_mock,
                similarity=similarity,
                explanation=explanation,
                features=case.features.to_dict(),
            )
            scored.append((distance, hit))
        scored.sort(key=lambda x: x[0])
        return [h for _, h in scored[:top_k]]

    def _fit_zscore(
        self, candidates: Sequence
    ) -> dict[str, tuple[float, float]]:
        columns: dict[str, list[float]] = {d: [] for d in self._weights}
        for case in candidates:
            nums = case.features.numeric_map()
            for dim in self._weights:
                if dim in nums:
                    columns[dim].append(nums[dim])
        stats: dict[str, tuple[float, float]] = {}
        for dim, values in columns.items():
            if len(values) < MIN_SAMPLES_FOR_DIM_STATS:
                stats[dim] = (0.0, 1.0)
                continue
            mu = mean(values)
            sigma = pstdev(values)
            stats[dim] = (mu, sigma if sigma > SIGMA_FLOOR_EPSILON else 1.0)
        return stats

    def _weighted_distance(
        self,
        a: Mapping[str, float],
        b: Mapping[str, float],
        dim_stats: Mapping[str, tuple[float, float]],
    ) -> tuple[float, dict[str, float]]:
        contrib: dict[str, float] = {}
        total = 0.0
        weight_sum = 0.0
        for dim, weight in self._weights.items():
            if dim not in a or dim not in b:
                continue
            mu, sigma = dim_stats.get(dim, (0.0, 1.0))
            za = (a[dim] - mu) / sigma
            zb = (b[dim] - mu) / sigma
            part = weight * (za - zb) ** 2
            contrib[dim] = part
            total += part
            weight_sum += weight
        if weight_sum <= 0:
            return 0.0, contrib
        return math.sqrt(total / weight_sum), contrib
