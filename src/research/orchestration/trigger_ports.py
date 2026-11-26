# -*- coding: utf-8 -*-
"""TriggerBinder 注入端口（生产由 R-007/008/009/012 实现；测试 Fake）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Protocol, Sequence


class Clock(Protocol):
    def now(self) -> str:
        """返回 YYYY-MM-DD（研究 as_of / 交易日判定用）。"""
        ...


@dataclass
class FixedClock:
    current: str

    def now(self) -> str:
        return self.current[:10]

    def advance(self, day: str) -> None:
        self.current = day[:10]


class WatchlistPort(Protocol):
    def list_symbols(self) -> Sequence[str]: ...


class HoldingsPort(Protocol):
    """持仓只读（不写真实持仓文件）。"""

    def list_symbols(self) -> Sequence[str]: ...


@dataclass
class StaticSymbolPort:
    symbols: Sequence[str] = field(default_factory=tuple)

    def list_symbols(self) -> Sequence[str]:
        return list(self.symbols)


class IndustryWorkflowPort(Protocol):
    def run_industry(
        self, *, as_of: str, snapshot_id: str, task_id: str
    ) -> Mapping[str, Any]: ...


class TrackingWorkflowPort(Protocol):
    def run_tracking(
        self,
        *,
        as_of: str,
        snapshot_id: str,
        symbols: Sequence[str],
        task_id: str,
    ) -> Mapping[str, Any]: ...


class EventResearchPort(Protocol):
    def run_event_research(
        self,
        *,
        as_of: str,
        snapshot_id: str,
        symbol: str,
        event_id: str,
        task_id: str,
        trigger_reason: str,
    ) -> Mapping[str, Any]: ...


class ExtraAnalysisPort(Protocol):
    def run_extra_analysis(
        self,
        *,
        as_of: str,
        snapshot_id: str,
        symbol: str,
        task_id: str,
        threshold_snapshot: Mapping[str, Any],
    ) -> Mapping[str, Any]: ...


class ReviewWorkflowPort(Protocol):
    def run_review(
        self,
        *,
        as_of: str,
        snapshot_id: str,
        stock_code: str,
        task_id: str,
        reason_codes: Sequence[str],
        details: Mapping[str, Any],
    ) -> Mapping[str, Any]: ...


class SettlementPort(Protocol):
    def settle_due(self, as_of: str) -> Any: ...


@dataclass
class TriggerEvent:
    event_type: str
    symbol: str
    as_of: str
    event_id: str = ""
    snapshot_id: str = ""
    payload: Mapping[str, Any] = field(default_factory=dict)


class EventSourcePort(Protocol):
    def poll(self, *, as_of: str) -> Sequence[TriggerEvent]: ...


@dataclass
class MemoryEventSource:
    events: list[TriggerEvent] = field(default_factory=list)

    def poll(self, *, as_of: str) -> Sequence[TriggerEvent]:
        return [e for e in self.events if e.as_of <= as_of]

    def push(self, event: TriggerEvent) -> None:
        self.events.append(event)


@dataclass
class VolumePriceBar:
    symbol: str
    as_of: str
    close_return_pct: float
    volume_ratio: float


class VolumePricePort(Protocol):
    def scan(self, *, as_of: str) -> Sequence[VolumePriceBar]: ...


@dataclass
class MemoryVolumePricePort:
    bars: list[VolumePriceBar] = field(default_factory=list)

    def scan(self, *, as_of: str) -> Sequence[VolumePriceBar]:
        return [b for b in self.bars if b.as_of == as_of]


@dataclass
class ConflictOpinionView:
    """R-009 消费形状（测试可用；生产传 MergedOpinion）。"""

    stock_code: str
    as_of: str
    snapshot_id: str = ""
    conflict: bool = False
    conflicts: Sequence[str] = field(default_factory=tuple)
    review_recommended: bool = False
    review_signals: Sequence[Any] = field(default_factory=tuple)


class EvidenceReviewPort(Protocol):
    def list_conflict_opinions(self, *, as_of: str) -> Sequence[Any]: ...


@dataclass
class MemoryEvidenceReviewPort:
    opinions: list[Any] = field(default_factory=list)

    def list_conflict_opinions(self, *, as_of: str) -> Sequence[Any]:
        return [o for o in self.opinions if getattr(o, "as_of", as_of) <= as_of]
