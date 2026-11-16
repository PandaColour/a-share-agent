# -*- coding: utf-8 -*-
"""不可变快照构建与存储（AC-01～03）。"""

from __future__ import annotations

import hashlib
import json
import threading
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from src.research.contracts import Evidence
from src.research.data.adapters import MarketDataProvider
from src.research.data.models import (
    BenchmarkSeries,
    DataSourceKind,
    EvidenceEntry,
    ResearchSnapshot,
    SnapshotCoverage,
    SnapshotImmutableError,
    SymbolBars,
)
from src.research.data.window import trading_days_ending_on
from src.utils.trading_calendar import TradingCalendar

_RESEARCH_INPUT_KEYS = (
    "macro_policy",
    "industry_news",
    "capex",
    "capacity_inventory",
    "industry_price",
    "trading_heat",
    "financials",
    "main_business",
    "orders_customers",
)


def _parse_as_of(as_of: str | datetime) -> datetime:
    if isinstance(as_of, datetime):
        dt = as_of
    else:
        text = as_of.replace("Z", "+00:00")
        dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        raise ValueError("as_of must include timezone")
    return dt


def _date_key(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d")


def _freeze_bars(symbol: str, raw: Mapping[str, Any], as_of_date: str) -> tuple[SymbolBars, int]:
    """截断 as_of 之后的行情，返回 bars 与剔除点数。"""
    dates = list(raw.get("dates") or [])
    keep_idx = [i for i, d in enumerate(dates) if str(d)[:10] <= as_of_date]
    truncated = len(dates) - len(keep_idx)

    def _col(name: str) -> tuple:
        vals = list(raw.get(name) or [])
        return tuple(vals[i] for i in keep_idx if i < len(vals))

    bars = SymbolBars(
        symbol=symbol,
        dates=tuple(str(dates[i])[:10] for i in keep_idx),
        open=_col("open"),
        high=_col("high"),
        low=_col("low"),
        close=_col("close"),
        volume=_col("volume"),
        amount=_col("amount"),
        turnover=_col("turnover"),
        source=str(raw.get("source") or ""),
    )
    return bars, truncated


class SnapshotStore:
    """内存/目录快照存储：只追加，打开只读。"""

    def __init__(self, root: Path | None = None) -> None:
        self._root = Path(root) if root else None
        self._lock = threading.RLock()
        self._mem: Dict[str, ResearchSnapshot] = {}

    def put(self, snapshot: ResearchSnapshot) -> None:
        with self._lock:
            self._mem[snapshot.snapshot_id] = snapshot
            if self._root is not None:
                path = self._root / snapshot.snapshot_id
                path.mkdir(parents=True, exist_ok=True)
                meta = {
                    "snapshot_id": snapshot.snapshot_id,
                    "task_id": snapshot.task_id,
                    "as_of": snapshot.as_of,
                    "fetched_at": snapshot.fetched_at,
                    "is_mock": snapshot.is_mock,
                    "sources": list(snapshot.sources),
                    "evidence_refs": list(snapshot.evidence_refs),
                    "missing_information": list(snapshot.missing_information),
                    "coverage": {
                        "trading_days": snapshot.coverage.trading_days,
                        "truncated": snapshot.coverage.truncated,
                        "truncated_future_bars": snapshot.coverage.truncated_future_bars,
                        "truncated_future_announcements": snapshot.coverage.truncated_future_announcements,
                    },
                }
                (path / "meta.json").write_text(
                    json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
                )

    def get(self, snapshot_id: str) -> ResearchSnapshot:
        with self._lock:
            if snapshot_id not in self._mem:
                raise KeyError(snapshot_id)
            return self._mem[snapshot_id]


class SnapshotService:
    """按 task/as_of 构建不可变快照。"""

    def __init__(
        self,
        provider: MarketDataProvider,
        store: SnapshotStore | None = None,
        calendar: TradingCalendar | None = None,
        *,
        enable_qlib_sync: bool = False,
    ) -> None:
        if enable_qlib_sync:
            raise ValueError("research snapshot path must keep enable_qlib_sync=False")
        self._provider = provider
        self._store = store or SnapshotStore()
        self._calendar = calendar or TradingCalendar()
        self._enable_qlib_sync = False

    @property
    def store(self) -> SnapshotStore:
        return self._store

    def build(
        self,
        *,
        task_id: str,
        symbols: Sequence[str],
        as_of: str | datetime,
        window_trading_days: int = 60,
        is_mock: bool = True,
        benchmark_series: BenchmarkSeries | None = None,
    ) -> ResearchSnapshot:
        if not symbols:
            raise ValueError("symbols must be non-empty")
        as_of_dt = _parse_as_of(as_of)
        as_of_str = as_of_dt.isoformat()
        as_of_day = _date_key(as_of_dt)
        window = trading_days_ending_on(as_of_dt, window_trading_days, self._calendar)
        start = window[0] if window else as_of_dt
        end = as_of_dt

        bars_map: Dict[str, SymbolBars] = {}
        sources: List[str] = []
        missing_symbols: List[str] = []
        missing_info: List[str] = []
        evidence_entries: List[EvidenceEntry] = []
        announcements_all: List[Mapping[str, Any]] = []
        news_all: List[Mapping[str, Any]] = []
        fundamentals: Dict[str, Mapping[str, Any]] = {}
        truncated_bars = 0
        truncated_ann = 0

        for symbol in symbols:
            try:
                raw = self._provider.fetch_bars(symbol, start, end)
                bars, cut = _freeze_bars(symbol, raw, as_of_day)
                truncated_bars += cut
                bars_map[symbol] = bars
                if bars.source:
                    sources.append(bars.source)
            except Exception:
                missing_symbols.append(symbol)
                missing_info.append(f"bars:{symbol}")
                continue

            fund = self._provider.fetch_fundamentals(symbol, as_of_dt)
            if fund:
                fundamentals[symbol] = dict(fund)
                if fund.get("source"):
                    sources.append(str(fund["source"]))
            else:
                missing_info.append(f"financials:{symbol}")

            for ann in self._provider.fetch_announcements(symbol, as_of_dt):
                available = str(ann.get("available_at") or ann.get("as_of") or "")[:10]
                if available and available > as_of_day:
                    truncated_ann += 1
                    continue
                announcements_all.append(dict(ann))

            for item in self._provider.fetch_news(symbol, as_of_dt):
                available = str(item.get("available_at") or item.get("as_of") or "")[:10]
                if available and available > as_of_day:
                    truncated_ann += 1
                    continue
                news_all.append(dict(item))

            research = self._provider.fetch_research_inputs(symbol, as_of_dt)
            industry_bucket: Dict[str, Any] = dict(
                fundamentals.get("__industry_price__", {})  # type: ignore[arg-type]
            )
            for key in _RESEARCH_INPUT_KEYS:
                if key in research and research[key] is not None:
                    payload = research[key]
                    eid = f"{symbol}:{key}"
                    source_name = str(
                        (payload.get("source") if isinstance(payload, Mapping) else None)
                        or bars_map[symbol].source
                        or "provider"
                    )
                    evidence = Evidence(
                        evidence_id=eid,
                        source=source_name,
                        as_of_or_available_at=as_of_str,
                        payload_ref=(
                            payload.get("payload_ref")
                            if isinstance(payload, Mapping)
                            else None
                        )
                        or f"snap://{task_id}/{eid}",
                        summary=str(
                            payload.get("summary")
                            if isinstance(payload, Mapping)
                            else key
                        ),
                        is_valid=True,
                    )
                    evidence_entries.append(EvidenceEntry(evidence=evidence, kind=key))
                    if key == "industry_price" and isinstance(payload, Mapping):
                        industry_bucket[eid] = dict(payload)
                else:
                    missing_info.append(f"{key}:{symbol}")
            if industry_bucket:
                fundamentals["__industry_price__"] = industry_bucket

        if not bars_map and missing_symbols:
            raise RuntimeError(f"all symbols failed: {missing_symbols}")

        if benchmark_series is None:
            for entry in evidence_entries:
                if entry.kind == "industry_price" and entry.is_valid:
                    # payload may carry close series inline via research input
                    break

        min_bars = (
            min(len(b.dates) for b in bars_map.values()) if bars_map else 0
        )
        data_insufficient = min_bars < window_trading_days or bool(missing_symbols)
        coverage = SnapshotCoverage(
            trading_days=len(window),
            truncated=len(window) < window_trading_days or data_insufficient,
            truncated_future_bars=truncated_bars,
            truncated_future_announcements=truncated_ann,
        )
        fetched_at = datetime.now(timezone.utc).isoformat()
        uniq_sources = tuple(sorted(set(sources)))
        evidence_refs = tuple(e.evidence_id for e in evidence_entries)

        content_digest = hashlib.sha256(
            json.dumps(
                {
                    "bars": {k: list(v.close) for k, v in bars_map.items()},
                    "as_of": as_of_str,
                    "sources": list(uniq_sources),
                },
                sort_keys=True,
                default=str,
            ).encode("utf-8")
        ).hexdigest()[:16]
        snapshot_id = hashlib.sha256(
            f"{task_id}|{as_of_str}|{content_digest}|{','.join(uniq_sources)}".encode()
        ).hexdigest()[:24]

        # deep-freeze nested announcements/news
        frozen_ann = tuple(MappingProxy_safe(a) for a in announcements_all)
        frozen_news = tuple(MappingProxy_safe(n) for n in news_all)

        snap = ResearchSnapshot(
            snapshot_id=snapshot_id,
            task_id=task_id,
            as_of=as_of_str,
            fetched_at=fetched_at,
            is_mock=is_mock,
            sources=uniq_sources,
            evidence_refs=evidence_refs,
            bars=bars_map,
            evidence_catalog=tuple(evidence_entries),
            missing_information=tuple(sorted(set(missing_info))),
            missing_symbols=tuple(missing_symbols),
            coverage=coverage,
            benchmark_series=benchmark_series,
            announcements=frozen_ann,
            news=frozen_news,
            fundamentals=fundamentals,
            source_kind=DataSourceKind.MOCK if is_mock else DataSourceKind.REAL,
        )
        self._store.put(snap)
        return snap

    def get(self, snapshot_id: str) -> ResearchSnapshot:
        return self._store.get(snapshot_id)


def MappingProxy_safe(data: Mapping[str, Any]) -> Mapping[str, Any]:
    from types import MappingProxyType

    return MappingProxyType(deepcopy(dict(data)))


def try_mutate_bars(snapshot: ResearchSnapshot) -> None:
    """尝试修改 bars 映射；期望抛 TypeError / SnapshotImmutableError。"""
    key = next(iter(snapshot.bars))
    snapshot.bars[key] = None  # type: ignore[index]
