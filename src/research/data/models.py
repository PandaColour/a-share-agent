# -*- coding: utf-8 -*-
"""
研究快照领域模型（CAP-02）。

复用 CAP-01 Evidence；快照类型落在 data 层，字段对齐 R-001 as_of/task_id/证据引用语义。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping, Optional, Sequence, Tuple

from src.research.contracts import Evidence


class DataSourceKind(str, Enum):
    MOCK = "mock"
    REAL = "real"


class CacheStatus(str, Enum):
    OK = "ok"
    EXPIRED = "expired"
    MISSING = "missing"
    ERROR = "error"
    SOURCE_MISMATCH = "source_mismatch"


@dataclass(frozen=True)
class BenchmarkSeries:
    """显式行业/对照价格序列（AC-04 相对行业入口①）。"""

    series_id: str
    close: Tuple[float, ...]
    source: str
    as_of: str
    dates: Tuple[str, ...] = ()


@dataclass(frozen=True)
class EvidenceEntry:
    """快照内证据目录项：CAP-01 Evidence + kind。"""

    evidence: Evidence
    kind: str

    @property
    def evidence_id(self) -> str:
        return self.evidence.evidence_id

    @property
    def is_valid(self) -> bool:
        return self.evidence.is_valid


@dataclass(frozen=True)
class SymbolBars:
    """单标的 OHLCV 切片（不可变）。"""

    symbol: str
    dates: Tuple[str, ...]
    open: Tuple[float, ...]
    high: Tuple[float, ...]
    low: Tuple[float, ...]
    close: Tuple[float, ...]
    volume: Tuple[float, ...]
    amount: Tuple[float, ...] = ()
    turnover: Tuple[float, ...] = ()
    source: str = ""


@dataclass(frozen=True)
class SnapshotCoverage:
    trading_days: int
    truncated: bool
    truncated_future_bars: int = 0
    truncated_future_announcements: int = 0


@dataclass(frozen=True)
class ResearchSnapshot:
    """不可变研究快照。"""

    snapshot_id: str
    task_id: str
    as_of: str
    fetched_at: str
    is_mock: bool
    sources: Tuple[str, ...]
    evidence_refs: Tuple[str, ...]
    bars: Mapping[str, SymbolBars]
    evidence_catalog: Tuple[EvidenceEntry, ...]
    missing_information: Tuple[str, ...]
    missing_symbols: Tuple[str, ...]
    coverage: SnapshotCoverage
    benchmark_series: Optional[BenchmarkSeries] = None
    announcements: Tuple[Mapping[str, Any], ...] = ()
    news: Tuple[Mapping[str, Any], ...] = ()
    fundamentals: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    source_kind: DataSourceKind = DataSourceKind.MOCK

    def __post_init__(self) -> None:
        object.__setattr__(self, "bars", MappingProxyType(dict(self.bars)))
        object.__setattr__(
            self,
            "fundamentals",
            MappingProxyType({k: MappingProxyType(dict(v)) for k, v in dict(self.fundamentals).items()}),
        )


class SnapshotImmutableError(PermissionError):
    """尝试修改冻结快照。"""

    def __init__(self, message: str = "snapshot is immutable") -> None:
        self.error_code = "SNAPSHOT_IMMUTABLE"
        super().__init__(f"[{self.error_code}] {message}")


class ToolDenied(PermissionError):
    """只读工具越权拒绝。"""

    def __init__(self, reason_code: str, message: str = "") -> None:
        self.reason_code = reason_code
        super().__init__(message or reason_code)
