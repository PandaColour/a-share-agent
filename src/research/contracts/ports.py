# -*- coding: utf-8 -*-
"""评估 / 历史统计相关端口（仅签名；实现归 R-011/R-012）。"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Mapping, Protocol, runtime_checkable

if TYPE_CHECKING:
    from src.research.contracts.history import HistoryEvidence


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


@runtime_checkable
class HistoryStatsPort(Protocol):
    """
    历史统计证据端口（CAP-11）。

    实现方必须保证 advantage_proven 恒为 False（DEC-11-05）；
    可审计交易优势由 R-012 结算后产出，本端口只提供样本/案例/版本。
    """

    def get_evidence(
        self,
        *,
        symbol: str,
        as_of: str,
        context: Mapping[str, Any] | None = None,
    ) -> "HistoryEvidence":
        """返回可追溯历史证据；任意路径 advantage_proven is False。"""
        ...
