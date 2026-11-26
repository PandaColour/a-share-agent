# -*- coding: utf-8 -*-
"""
可审计历史优势证据（供 R-010 HistoricalEdgePort 消费）。

默认 fail-closed：样本不足或准确率未达阈值 → advantage_proven=False。
阈值可配置；非产品签署公式，见 develop_report DEV-DEC-12-ADV。
"""

from __future__ import annotations

from typing import Any, Mapping

from src.research.decision.ports import HistoricalEdgeResult
from src.research.evaluation.metrics import EvaluationMetricsService


class SettledAdvantageEvaluator:
    """基于已结算 forward 统计产出 HistoricalEdgeResult。"""

    def __init__(
        self,
        metrics: EvaluationMetricsService,
        *,
        min_samples: int = 5,
        min_direction_accuracy: float = 0.55,
    ) -> None:
        self._metrics = metrics
        self._min_samples = min_samples
        self._min_acc = min_direction_accuracy

    def evaluate(
        self,
        *,
        stock_code: str,
        as_of: str,
        context: Mapping[str, Any] | None = None,
    ) -> HistoricalEdgeResult:
        _ = (stock_code, context)
        snap = self._metrics.query(group_by="overall", as_of=as_of)
        bucket = (snap.get("groups") or {}).get("all") or {}
        sample = int(bucket.get("sample_size") or 0)
        acc = bucket.get("direction_accuracy")
        if sample < self._min_samples or acc is None:
            return HistoricalEdgeResult(
                advantage_proven=False,
                sample_size=sample,
                metric_name="direction_accuracy",
                metric_value=float(acc) if acc is not None else None,
                reason="insufficient_settled_samples",
                is_mock=True,
            )
        proven = float(acc) >= self._min_acc
        return HistoricalEdgeResult(
            advantage_proven=proven,
            sample_size=sample,
            metric_name="direction_accuracy",
            metric_value=float(acc),
            reason=(
                "settled_forward_direction_accuracy"
                if proven
                else "accuracy_below_threshold"
            ),
            is_mock=False,
        )
