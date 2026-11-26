# -*- coding: utf-8 -*-
"""
周期与事件触发绑定（R-013 / CAP-05 业务绑定）。

唯一入口：TriggerBinder.tick(now)。不另造第二调度器。
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Mapping, Optional, Sequence

from src.research.orchestration.trigger_constants import (
    DEFAULT_ABS_RETURN_PCT,
    DEFAULT_INDUSTRY_SCAN_PERIOD_DAYS,
    DEFAULT_STOCK_TRACKING_PERIOD_DAYS,
    DEFAULT_VOLUME_RATIO,
    EVENT_ABNORMAL_VOLUME_PRICE,
    EVENT_ANNOUNCEMENT,
    EVENT_CONFLICT,
    STATUS_ENQUEUED,
    STATUS_FAILED,
    STATUS_REJECTED,
    STATUS_SKIPPED,
    STATUS_SUCCESS,
    TRIGGER_DAILY_SETTLEMENT,
    TRIGGER_DAILY_TRACKING,
    TRIGGER_EVENT_RESEARCH,
    TRIGGER_EXTRA_ANALYSIS,
    TRIGGER_REVIEW,
    TRIGGER_WEEKLY_INDUSTRY,
)
from src.research.orchestration.trigger_ports import (
    Clock,
    EventResearchPort,
    EventSourcePort,
    EvidenceReviewPort,
    ExtraAnalysisPort,
    FixedClock,
    HoldingsPort,
    IndustryWorkflowPort,
    MemoryEventSource,
    MemoryEvidenceReviewPort,
    MemoryVolumePricePort,
    ReviewWorkflowPort,
    SettlementPort,
    StaticSymbolPort,
    TrackingWorkflowPort,
    TriggerEvent,
    VolumePricePort,
    WatchlistPort,
)
from src.research.orchestration.trigger_state import TriggerStateStore
from src.utils.trading_calendar import TradingCalendar

logger = logging.getLogger(__name__)


def needs_conflict_review(opinion: Any) -> bool:
    """对齐 R-009：conflict / review_recommended / ReviewSignal；禁止 review_required 权威名。"""
    if getattr(opinion, "conflict", False) is True:
        return True
    if getattr(opinion, "review_recommended", False) is True:
        return True
    conflicts = getattr(opinion, "conflicts", None) or ()
    if conflicts:
        return True
    signals = getattr(opinion, "review_signals", None) or ()
    return bool(signals)


def _trading_days_between(
    start: str, end: str, calendar: TradingCalendar
) -> int:
    """半开区间 (start, end] 内交易日个数。"""
    if end <= start:
        return 0
    cursor = datetime.strptime(start[:10], "%Y-%m-%d") + timedelta(days=1)
    end_dt = datetime.strptime(end[:10], "%Y-%m-%d")
    n = 0
    while cursor <= end_dt:
        if calendar.is_trading_day(cursor):
            n += 1
        cursor += timedelta(days=1)
    return n


@dataclass
class TriggerConfig:
    industry_scan_period_days: int = DEFAULT_INDUSTRY_SCAN_PERIOD_DAYS
    stock_tracking_period_days: int = DEFAULT_STOCK_TRACKING_PERIOD_DAYS
    abs_return_pct: float = DEFAULT_ABS_RETURN_PCT
    volume_ratio: float = DEFAULT_VOLUME_RATIO
    enable_abnormal_volume_price: bool = True
    max_concurrency: int = 4
    max_retries: int = 2
    snapshot_id: str = "snap-default"
    research_as_of: str | None = None  # 研究 as_of 上限；None=用 now


@dataclass
class TriggerBinder:
    """
    周期 + 事件触发门面。

    注入 Workflow/Settlement 端口；状态落 TriggerStateStore。
    """

    clock: Clock
    state: TriggerStateStore
    calendar: TradingCalendar = field(default_factory=TradingCalendar)
    config: TriggerConfig = field(default_factory=TriggerConfig)
    watchlist: WatchlistPort = field(default_factory=lambda: StaticSymbolPort())
    holdings: HoldingsPort = field(default_factory=lambda: StaticSymbolPort())
    industry: IndustryWorkflowPort | None = None
    tracking: TrackingWorkflowPort | None = None
    event_research: EventResearchPort | None = None
    extra_analysis: ExtraAnalysisPort | None = None
    review: ReviewWorkflowPort | None = None
    settlement: SettlementPort | None = None
    events: EventSourcePort = field(default_factory=MemoryEventSource)
    volume_price: VolumePricePort = field(default_factory=MemoryVolumePricePort)
    evidence_review: EvidenceReviewPort = field(
        default_factory=MemoryEvidenceReviewPort
    )
    # 可观测
    in_flight: int = 0
    peak_in_flight: int = 0
    retry_budget: dict[str, int] = field(default_factory=dict)

    def tick(self, now: str | None = None) -> dict[str, Any]:
        """执行一轮触发评估；now 可覆盖 clock。"""
        as_of = (now or self.clock.now())[:10]
        if isinstance(self.clock, FixedClock):
            self.clock.advance(as_of)
        summary: dict[str, Any] = {
            "as_of": as_of,
            "actions": [],
            "skipped": [],
            "rejected": [],
        }
        if not self.calendar.is_trading_day(
            datetime.strptime(as_of, "%Y-%m-%d")
        ):
            summary["skipped"].append({"reason": "non_trading_day", "as_of": as_of})
            return summary

        summary["actions"].extend(self._maybe_industry(as_of))
        summary["actions"].extend(self._maybe_tracking(as_of))
        summary["actions"].extend(self._maybe_settlement(as_of))
        ev_actions, rejected = self._process_events(as_of)
        summary["actions"].extend(ev_actions)
        summary["rejected"].extend(rejected)
        summary["actions"].extend(self._process_volume_price(as_of))
        summary["actions"].extend(self._process_conflicts(as_of))
        return summary

    # --- 周期 ---

    def _maybe_industry(self, as_of: str) -> list[dict[str, Any]]:
        if self.industry is None:
            return []
        last = self.state.get("last_industry_scan_at")
        period = int(self.config.industry_scan_period_days)
        if last:
            elapsed = _trading_days_between(str(last), as_of, self.calendar)
            if elapsed < period:
                return []
        task_id = self._new_task_id(TRIGGER_WEEKLY_INDUSTRY, as_of)
        self._begin(task_id)
        try:
            result = self.industry.run_industry(
                as_of=as_of,
                snapshot_id=self.config.snapshot_id,
                task_id=task_id,
            )
            ref = self._result_ref(result, task_id)
            self._complete(
                task_id,
                trigger_reason=TRIGGER_WEEKLY_INDUSTRY,
                symbol="*",
                snapshot_id=self.config.snapshot_id,
                result_ref=ref,
                as_of=as_of,
            )
            self.state.set("last_industry_scan_at", as_of)
            return [{"trigger": TRIGGER_WEEKLY_INDUSTRY, "task_id": task_id, "result_ref": ref}]
        except Exception as exc:  # noqa: BLE001 — 触发层捕获后持久化失败态
            self._fail(task_id, str(exc))
            raise
        finally:
            self._end()

    def _maybe_tracking(self, as_of: str) -> list[dict[str, Any]]:
        if self.tracking is None:
            return []
        last = self.state.get("last_tracking_at")
        period = int(self.config.stock_tracking_period_days)
        if last:
            elapsed = _trading_days_between(str(last), as_of, self.calendar)
            if elapsed < period:
                return []
        symbols = sorted(
            set(self.watchlist.list_symbols()) | set(self.holdings.list_symbols())
        )
        # 指纹不含 as_of 日变化时的池/快照/配置（AC-03 未变输入）
        fp = self._fingerprint_stable(symbols)
        prev = self.state.get_fingerprint("daily_tracking")
        # 同日二次 tick 幂等
        if last == as_of:
            return [{"trigger": TRIGGER_DAILY_TRACKING, "status": STATUS_SKIPPED}]
        # 未变输入：跳过全量日跟踪（NO-011）
        if prev is not None and prev == fp:
            self.state.append_audit(
                {
                    "trigger_reason": TRIGGER_DAILY_TRACKING,
                    "status": STATUS_SKIPPED,
                    "as_of": as_of,
                    "fingerprint": fp,
                }
            )
            self.state.set("last_tracking_at", as_of)
            return [{"trigger": TRIGGER_DAILY_TRACKING, "status": STATUS_SKIPPED}]

        task_id = self._new_task_id(TRIGGER_DAILY_TRACKING, as_of)
        self._begin(task_id)
        try:
            result = self.tracking.run_tracking(
                as_of=as_of,
                snapshot_id=self.config.snapshot_id,
                symbols=symbols,
                task_id=task_id,
            )
            ref = self._result_ref(result, task_id)
            self._complete(
                task_id,
                trigger_reason=TRIGGER_DAILY_TRACKING,
                symbol=",".join(symbols),
                snapshot_id=self.config.snapshot_id,
                result_ref=ref,
                as_of=as_of,
                extra={"symbols": symbols},
            )
            self.state.set("last_tracking_at", as_of)
            self.state.set_fingerprint("daily_tracking", fp)
            return [
                {
                    "trigger": TRIGGER_DAILY_TRACKING,
                    "task_id": task_id,
                    "symbols": symbols,
                    "result_ref": ref,
                }
            ]
        except Exception as exc:  # noqa: BLE001
            self._fail(task_id, str(exc))
            raise
        finally:
            self._end()

    def invalidate_symbol_cache(self, symbol: str) -> None:
        """局部变更：使日跟踪指纹失效，迫使下一 tick 重跑。"""
        self.state.set_fingerprint("daily_tracking", f"invalidated:{symbol}")

    def _maybe_settlement(self, as_of: str) -> list[dict[str, Any]]:
        if self.settlement is None:
            return []
        last = self.state.get("last_settlement_at")
        if last == as_of:
            return [{"trigger": TRIGGER_DAILY_SETTLEMENT, "status": STATUS_SKIPPED}]
        task_id = self._new_task_id(TRIGGER_DAILY_SETTLEMENT, as_of)
        self._begin(task_id)
        try:
            # 权威符号：SettlementService.settle_due(as_of)
            changed = self.settlement.settle_due(as_of=as_of)
            ref = f"settlement:{as_of}:{task_id}"
            self._complete(
                task_id,
                trigger_reason=TRIGGER_DAILY_SETTLEMENT,
                symbol="*",
                snapshot_id=self.config.snapshot_id,
                result_ref=ref,
                as_of=as_of,
                extra={"changed": list(changed) if changed is not None else []},
            )
            self.state.set("last_settlement_at", as_of)
            return [
                {
                    "trigger": TRIGGER_DAILY_SETTLEMENT,
                    "task_id": task_id,
                    "result_ref": ref,
                    "settle_due_as_of": as_of,
                }
            ]
        except Exception as exc:  # noqa: BLE001
            self._fail(task_id, str(exc))
            raise
        finally:
            self._end()

    # --- 事件 ---

    def _process_events(
        self, as_of: str
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        actions: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        research_as_of = (self.config.research_as_of or as_of)[:10]
        for ev in self.events.poll(as_of=as_of):
            if ev.event_type != EVENT_ANNOUNCEMENT:
                continue
            if ev.as_of > research_as_of:
                rejected.append(
                    {
                        "reason": "as_of_out_of_bounds",
                        "event_id": ev.event_id,
                        "event_as_of": ev.as_of,
                        "research_as_of": research_as_of,
                    }
                )
                self.state.append_audit(
                    {
                        "trigger_reason": EVENT_ANNOUNCEMENT,
                        "status": STATUS_REJECTED,
                        "symbol": ev.symbol,
                        "event_id": ev.event_id,
                        "reason": "as_of_out_of_bounds",
                    }
                )
                continue
            dedupe = self._dedupe_key(
                EVENT_ANNOUNCEMENT, ev.symbol, ev.event_id or self._hash_payload(ev), ev.as_of
            )
            if self.state.has_dedupe(dedupe):
                actions.append(
                    {
                        "trigger": TRIGGER_EVENT_RESEARCH,
                        "status": "deduped",
                        "event_id": ev.event_id,
                    }
                )
                continue
            if self.event_research is None:
                continue
            if self.in_flight >= self.config.max_concurrency:
                # 并发上限：本 tick 跳过剩余（记录）
                actions.append(
                    {
                        "trigger": TRIGGER_EVENT_RESEARCH,
                        "status": "deferred_concurrency",
                        "symbol": ev.symbol,
                    }
                )
                continue
            task_id = self._new_task_id(TRIGGER_EVENT_RESEARCH, ev.as_of, ev.symbol)
            self.state.mark_dedupe(dedupe, task_id)
            self.state.put_task(
                task_id,
                {
                    "status": STATUS_ENQUEUED,
                    "trigger_reason": EVENT_ANNOUNCEMENT,
                    "symbol": ev.symbol,
                    "event_id": ev.event_id,
                    "snapshot_id": ev.snapshot_id or self.config.snapshot_id,
                    "as_of": ev.as_of,
                },
            )
            self._begin(task_id)
            try:
                result = self._call_with_retry(
                    task_id,
                    lambda: self.event_research.run_event_research(
                        as_of=ev.as_of,
                        snapshot_id=ev.snapshot_id or self.config.snapshot_id,
                        symbol=ev.symbol,
                        event_id=ev.event_id,
                        task_id=task_id,
                        trigger_reason=EVENT_ANNOUNCEMENT,
                    ),
                )
                ref = self._result_ref(result, task_id)
                if not ref:
                    self._fail(task_id, "missing_result_ref")
                    raise RuntimeError("successful event task missing result_ref")
                self._complete(
                    task_id,
                    trigger_reason=EVENT_ANNOUNCEMENT,
                    symbol=ev.symbol,
                    snapshot_id=ev.snapshot_id or self.config.snapshot_id,
                    result_ref=ref,
                    as_of=ev.as_of,
                    extra={"event_id": ev.event_id},
                )
                actions.append(
                    {
                        "trigger": TRIGGER_EVENT_RESEARCH,
                        "task_id": task_id,
                        "symbol": ev.symbol,
                        "event_id": ev.event_id,
                        "result_ref": ref,
                    }
                )
            finally:
                self._end()
        return actions, rejected

    def _process_volume_price(self, as_of: str) -> list[dict[str, Any]]:
        if not self.config.enable_abnormal_volume_price or self.extra_analysis is None:
            return []
        actions = []
        for bar in self.volume_price.scan(as_of=as_of):
            hit = abs(bar.close_return_pct) >= self.config.abs_return_pct or (
                bar.volume_ratio >= self.config.volume_ratio
            )
            if not hit:
                continue
            dedupe = self._dedupe_key(
                EVENT_ABNORMAL_VOLUME_PRICE, bar.symbol, f"{bar.close_return_pct}:{bar.volume_ratio}", as_of
            )
            if self.state.has_dedupe(dedupe):
                continue
            threshold = {
                "abs_return_pct": self.config.abs_return_pct,
                "volume_ratio": self.config.volume_ratio,
                "observed_return_pct": bar.close_return_pct,
                "observed_volume_ratio": bar.volume_ratio,
            }
            task_id = self._new_task_id(TRIGGER_EXTRA_ANALYSIS, as_of, bar.symbol)
            self.state.mark_dedupe(dedupe, task_id)
            self._begin(task_id)
            try:
                result = self.extra_analysis.run_extra_analysis(
                    as_of=as_of,
                    snapshot_id=self.config.snapshot_id,
                    symbol=bar.symbol,
                    task_id=task_id,
                    threshold_snapshot=threshold,
                )
                ref = self._result_ref(result, task_id)
                if not ref:
                    raise RuntimeError("successful extra_analysis missing result_ref")
                self._complete(
                    task_id,
                    trigger_reason=EVENT_ABNORMAL_VOLUME_PRICE,
                    symbol=bar.symbol,
                    snapshot_id=self.config.snapshot_id,
                    result_ref=ref,
                    as_of=as_of,
                    extra={"threshold_snapshot": threshold},
                )
                actions.append(
                    {
                        "trigger": TRIGGER_EXTRA_ANALYSIS,
                        "task_id": task_id,
                        "symbol": bar.symbol,
                        "result_ref": ref,
                        "threshold_snapshot": threshold,
                    }
                )
            finally:
                self._end()
        return actions

    def _process_conflicts(self, as_of: str) -> list[dict[str, Any]]:
        if self.review is None:
            return []
        actions = []
        for opinion in self.evidence_review.list_conflict_opinions(as_of=as_of):
            if not needs_conflict_review(opinion):
                continue
            stock = getattr(opinion, "stock_code", None) or getattr(
                opinion, "symbol", ""
            )
            snap = getattr(opinion, "snapshot_id", None) or self.config.snapshot_id
            signals = list(getattr(opinion, "review_signals", None) or [])
            reason_codes: list[str] = []
            for sig in signals:
                reason_codes.extend(list(getattr(sig, "reason_codes", None) or []))
            if not reason_codes:
                if getattr(opinion, "conflicts", None):
                    reason_codes = ["AGENT_CONFLICT"]
                elif getattr(opinion, "review_recommended", False):
                    reason_codes = ["REVIEW_RECOMMENDED"]
                else:
                    reason_codes = ["AGENT_CONFLICT"]
            dedupe = self._dedupe_key(EVENT_CONFLICT, stock, "|".join(reason_codes), as_of)
            if self.state.has_dedupe(dedupe):
                continue
            task_id = self._new_task_id(TRIGGER_REVIEW, as_of, stock)
            self.state.mark_dedupe(dedupe, task_id)
            self._begin(task_id)
            try:
                result = self.review.run_review(
                    as_of=as_of,
                    snapshot_id=snap,
                    stock_code=stock,
                    task_id=task_id,
                    reason_codes=reason_codes,
                    details={
                        "conflicts": list(getattr(opinion, "conflicts", None) or []),
                        "review_recommended": bool(
                            getattr(opinion, "review_recommended", False)
                        ),
                    },
                )
                ref = self._result_ref(result, task_id)
                if not ref:
                    raise RuntimeError("successful review missing result_ref")
                self._complete(
                    task_id,
                    trigger_reason=EVENT_CONFLICT,
                    symbol=stock,
                    snapshot_id=snap,
                    result_ref=ref,
                    as_of=as_of,
                    extra={
                        "reason_codes": reason_codes,
                        "conflict_ref": f"merged:{stock}:{as_of}",
                    },
                )
                actions.append(
                    {
                        "trigger": TRIGGER_REVIEW,
                        "task_id": task_id,
                        "symbol": stock,
                        "result_ref": ref,
                        "reason_codes": reason_codes,
                    }
                )
            finally:
                self._end()
        return actions

    # --- helpers ---

    def _fingerprint_stable(self, symbols: Sequence[str]) -> str:
        raw = "|".join(
            [
                self.config.snapshot_id,
                ",".join(symbols),
                str(self.config.industry_scan_period_days),
                str(self.config.stock_tracking_period_days),
            ]
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]

    def _dedupe_key(
        self, event_type: str, symbol: str, event_id: str, as_of: str
    ) -> str:
        return f"{event_type}|{symbol}|{event_id}|{as_of}"

    @staticmethod
    def _hash_payload(ev: TriggerEvent) -> str:
        blob = f"{ev.event_type}|{ev.symbol}|{ev.as_of}|{dict(ev.payload)}"
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]

    def _new_task_id(self, kind: str, as_of: str, symbol: str = "") -> str:
        return f"{kind}:{as_of}:{symbol}:{uuid.uuid4().hex[:8]}"

    @staticmethod
    def _result_ref(result: Mapping[str, Any] | Any, task_id: str) -> str:
        """仅接受显式 result_ref / result_uri / workdir；成功但缺失则返回空串（验收失败）。"""
        if result is None:
            return ""
        if isinstance(result, Mapping):
            ref = result.get("result_ref") or result.get("result_uri") or result.get("workdir") or ""
            return str(ref) if ref else ""
        ref = getattr(result, "result_ref", None) or getattr(result, "result_uri", None)
        return str(ref) if ref else ""

    def _begin(self, task_id: str) -> None:
        self.in_flight += 1
        self.peak_in_flight = max(self.peak_in_flight, self.in_flight)
        self.state.put_task(
            task_id,
            {**(self.state.get_task(task_id) or {}), "status": STATUS_ENQUEUED},
        )

    def _end(self) -> None:
        self.in_flight = max(0, self.in_flight - 1)

    def _complete(
        self,
        task_id: str,
        *,
        trigger_reason: str,
        symbol: str,
        snapshot_id: str,
        result_ref: str,
        as_of: str,
        extra: Mapping[str, Any] | None = None,
    ) -> None:
        meta = {
            "status": STATUS_SUCCESS,
            "trigger_reason": trigger_reason,
            "symbol": symbol,
            "snapshot_id": snapshot_id,
            "result_ref": result_ref,
            "task_id": task_id,
            "as_of": as_of,
        }
        if extra:
            meta.update(dict(extra))
        self.state.put_task(task_id, meta)
        self.state.append_audit(meta)

    def _fail(self, task_id: str, reason: str) -> None:
        meta = {
            **(self.state.get_task(task_id) or {}),
            "status": STATUS_FAILED,
            "error": reason,
            "task_id": task_id,
        }
        self.state.put_task(task_id, meta)
        self.state.append_audit(meta)

    def _call_with_retry(self, task_id: str, fn):
        attempts = 0
        last_exc: Exception | None = None
        while attempts <= self.config.max_retries:
            try:
                return fn()
            except TimeoutError as exc:
                last_exc = exc
                attempts += 1
                self.retry_budget[task_id] = attempts
                if attempts > self.config.max_retries:
                    break
        assert last_exc is not None
        raise last_exc
