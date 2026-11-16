# -*- coding: utf-8 -*-
"""评估相关端口（仅签名；存储实现归 R-012）。"""

from __future__ import annotations

from typing import Any, Mapping, Protocol, runtime_checkable


@runtime_checkable
class PredictionArchivePort(Protocol):
    """预测归档端口 — 写入/读取预测记录。"""

    def archive_prediction(self, prediction: Mapping[str, Any]) -> str:
        """归档一条预测，返回 archive_id。"""
        ...

    def get_prediction(self, archive_id: str) -> Mapping[str, Any] | None:
        """按 id 读取预测；不存在返回 None。"""
        ...


@runtime_checkable
class EvaluationStatsPort(Protocol):
    """评估统计端口 — 按分组读取可追溯统计。"""

    def get_stats(
        self,
        *,
        group_by: str,
        as_of: str | None = None,
    ) -> Mapping[str, Any]:
        """返回分组统计快照（口径由实现方定义）。"""
        ...
