# -*- coding: utf-8 -*-
"""R-013 周期与事件触发增量研究 — SC-01～15 定向 unittest。"""

from __future__ import annotations

import tempfile
import unittest
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Mapping, Sequence

from src.research.evidence.models import ReviewSignal
from src.research.orchestration import (
    ConflictOpinionView,
    FixedClock,
    MemoryEventSource,
    MemoryEvidenceReviewPort,
    MemoryVolumePricePort,
    StaticSymbolPort,
    TriggerBinder,
    TriggerConfig,
    TriggerEvent,
    TriggerStateStore,
    VolumePriceBar,
)
from src.research.orchestration.trigger_constants import (
    EVENT_ANNOUNCEMENT,
    STATUS_SKIPPED,
    TRIGGER_DAILY_SETTLEMENT,
    TRIGGER_DAILY_TRACKING,
    TRIGGER_EVENT_RESEARCH,
    TRIGGER_EXTRA_ANALYSIS,
    TRIGGER_REVIEW,
    TRIGGER_WEEKLY_INDUSTRY,
)
from src.utils.trading_calendar import TradingCalendar


def _next_trading_days(start: str, n: int, cal: TradingCalendar) -> list[str]:
    days = []
    cursor = datetime.strptime(start, "%Y-%m-%d")
    while len(days) < n:
        cursor += timedelta(days=1)
        if cal.is_trading_day(cursor):
            days.append(cursor.strftime("%Y-%m-%d"))
    return days


@dataclass
class FakeIndustry:
    calls: list[dict[str, Any]] = field(default_factory=list)

    def run_industry(self, *, as_of: str, snapshot_id: str, task_id: str) -> Mapping[str, Any]:
        self.calls.append(
            {"as_of": as_of, "snapshot_id": snapshot_id, "task_id": task_id}
        )
        return {"ok": True, "result_ref": f"industry://{task_id}", "buy": False}


@dataclass
class FakeTracking:
    calls: list[dict[str, Any]] = field(default_factory=list)

    def run_tracking(
        self,
        *,
        as_of: str,
        snapshot_id: str,
        symbols: Sequence[str],
        task_id: str,
    ) -> Mapping[str, Any]:
        self.calls.append(
            {
                "as_of": as_of,
                "snapshot_id": snapshot_id,
                "symbols": list(symbols),
                "task_id": task_id,
            }
        )
        return {"ok": True, "result_ref": f"tracking://{task_id}"}


@dataclass
class FakeSettlement:
    calls: list[str] = field(default_factory=list)

    def settle_due(self, as_of: str) -> list[str]:
        self.calls.append(as_of)
        return []


@dataclass
class FakeEventResearch:
    calls: list[dict[str, Any]] = field(default_factory=list)

    def run_event_research(
        self,
        *,
        as_of: str,
        snapshot_id: str,
        symbol: str,
        event_id: str,
        task_id: str,
        trigger_reason: str,
    ) -> Mapping[str, Any]:
        self.calls.append(
            {
                "as_of": as_of,
                "symbol": symbol,
                "event_id": event_id,
                "task_id": task_id,
                "snapshot_id": snapshot_id,
            }
        )
        return {"ok": True, "result_ref": f"event://{task_id}"}


@dataclass
class FakeExtra:
    calls: list[dict[str, Any]] = field(default_factory=list)

    def run_extra_analysis(
        self,
        *,
        as_of: str,
        snapshot_id: str,
        symbol: str,
        task_id: str,
        threshold_snapshot: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        self.calls.append(
            {
                "symbol": symbol,
                "task_id": task_id,
                "threshold_snapshot": dict(threshold_snapshot),
            }
        )
        return {"ok": True, "result_ref": f"extra://{task_id}"}


@dataclass
class FakeReview:
    calls: list[dict[str, Any]] = field(default_factory=list)

    def run_review(
        self,
        *,
        as_of: str,
        snapshot_id: str,
        stock_code: str,
        task_id: str,
        reason_codes: Sequence[str],
        details: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        self.calls.append(
            {
                "stock_code": stock_code,
                "task_id": task_id,
                "reason_codes": list(reason_codes),
                "details": dict(details),
            }
        )
        return {"ok": True, "result_ref": f"review://{task_id}"}


@dataclass
class FakeEventMissingRef(FakeEventResearch):
    def run_event_research(self, **kwargs) -> Mapping[str, Any]:
        super().run_event_research(**kwargs)
        return {"ok": True}


class TriggerTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="r013_"))
        self.cal = TradingCalendar()
        self.clock = FixedClock("2024-01-02")
        self.state = TriggerStateStore(self.tmp)
        self.industry = FakeIndustry()
        self.tracking = FakeTracking()
        self.settlement = FakeSettlement()
        self.events = MemoryEventSource()
        self.vp = MemoryVolumePricePort()
        self.evidence = MemoryEvidenceReviewPort()
        self.event_wf = FakeEventResearch()
        self.extra = FakeExtra()
        self.review = FakeReview()
        self.binder = TriggerBinder(
            clock=self.clock,
            state=self.state,
            calendar=self.cal,
            config=TriggerConfig(
                industry_scan_period_days=7,
                stock_tracking_period_days=1,
                snapshot_id="snap-1",
            ),
            watchlist=StaticSymbolPort(["A", "B"]),
            holdings=StaticSymbolPort(["C"]),
            industry=self.industry,
            tracking=self.tracking,
            settlement=self.settlement,
            events=self.events,
            volume_price=self.vp,
            evidence_review=self.evidence,
            event_research=self.event_wf,
            extra_analysis=self.extra,
            review=self.review,
        )

    def tearDown(self) -> None:
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def _audit_ok(self, trigger_reason: str, symbol: str) -> dict[str, Any]:
        rows = [
            r
            for r in self.state.read_audit()
            if r.get("trigger_reason") == trigger_reason and r.get("symbol") == symbol
        ]
        self.assertTrue(rows, f"missing audit for {trigger_reason}/{symbol}")
        row = rows[-1]
        for key in ("trigger_reason", "symbol", "snapshot_id", "result_ref", "task_id"):
            self.assertTrue(row.get(key), f"missing {key} in {row}")
        return row


class TestPeriodic(TriggerTestBase):
    def test_sc01_weekly_industry_respects_period(self) -> None:
        self.state.set("last_industry_scan_at", "2024-01-02")
        days = _next_trading_days("2024-01-02", 7, self.cal)
        for d in days[:6]:
            self.binder.tick(d)
            self.assertEqual(len(self.industry.calls), 0, d)
        self.binder.tick(days[6])
        self.assertEqual(len(self.industry.calls), 1)
        self.assertEqual(self.industry.calls[0]["as_of"], days[6])
        self.assertEqual(self.industry.calls[0]["snapshot_id"], "snap-1")
        self.assertNotIn("order", self.industry.calls[0])

    def test_sc02_daily_tracking_union_and_idempotent(self) -> None:
        self.binder.tick("2024-01-02")
        self.assertEqual(len(self.tracking.calls), 1)
        syms = set(self.tracking.calls[0]["symbols"])
        self.assertTrue({"A", "B", "C"}.issubset(syms))
        self.binder.tick("2024-01-02")
        self.assertEqual(len(self.tracking.calls), 1)

    def test_sc03_settle_due_name_and_arg(self) -> None:
        self.binder.tick("2024-01-02")
        self.assertEqual(self.settlement.calls, ["2024-01-02"])
        actions = [
            a
            for a in self.state.read_audit()
            if a.get("trigger_reason") == TRIGGER_DAILY_SETTLEMENT
        ]
        self.assertTrue(actions)
        # 同日不重复
        self.binder.tick("2024-01-02")
        self.assertEqual(self.settlement.calls, ["2024-01-02"])

    def test_sc11_non_trading_day_skip(self) -> None:
        # 2024-01-06 Saturday
        before = len(self.tracking.calls)
        summary = self.binder.tick("2024-01-06")
        self.assertEqual(len(self.tracking.calls), before)
        self.assertTrue(any(s.get("reason") == "non_trading_day" for s in summary["skipped"]))

    def test_sc15_config_change(self) -> None:
        self.binder.config.stock_tracking_period_days = 2
        self.state.set("last_tracking_at", "2024-01-02")
        # clear fingerprint so period gate is what matters
        self.state.set_fingerprint("daily_tracking", "other")
        nxt = _next_trading_days("2024-01-02", 1, self.cal)[0]
        self.binder.tick(nxt)
        self.assertEqual(len(self.tracking.calls), 0)
        nxt2 = _next_trading_days("2024-01-02", 2, self.cal)[1]
        self.binder.tick(nxt2)
        self.assertEqual(len(self.tracking.calls), 1)


class TestEvents(TriggerTestBase):
    def test_sc04_announcement_with_result_ref(self) -> None:
        self.events.push(
            TriggerEvent(
                event_type=EVENT_ANNOUNCEMENT,
                symbol="S1",
                as_of="2024-01-02",
                event_id="E1",
                snapshot_id="snap-1",
            )
        )
        self.binder.tick("2024-01-02")
        self.assertEqual(len(self.event_wf.calls), 1)
        self.assertEqual(self.event_wf.calls[0]["symbol"], "S1")
        row = self._audit_ok(EVENT_ANNOUNCEMENT, "S1")
        self.assertEqual(row["event_id"], "E1")

    def test_sc04_missing_result_ref_fails(self) -> None:
        self.binder.event_research = FakeEventMissingRef()
        self.events.push(
            TriggerEvent(
                event_type=EVENT_ANNOUNCEMENT,
                symbol="S1",
                as_of="2024-01-02",
                event_id="E1",
                snapshot_id="snap-1",
            )
        )
        with self.assertRaises(RuntimeError):
            self.binder.tick("2024-01-02")

    def test_sc05_abnormal_volume_price(self) -> None:
        self.vp.bars.append(
            VolumePriceBar("S2", "2024-01-02", close_return_pct=8.0, volume_ratio=1.0)
        )
        self.vp.bars.append(
            VolumePriceBar("OK", "2024-01-02", close_return_pct=1.0, volume_ratio=1.0)
        )
        self.binder.tick("2024-01-02")
        self.assertEqual(len(self.extra.calls), 1)
        self.assertEqual(self.extra.calls[0]["symbol"], "S2")
        row = self._audit_ok("abnormal_volume_price", "S2")
        self.assertIn("threshold_snapshot", row)

    def test_sc06_conflict_review(self) -> None:
        self.evidence.opinions.append(
            ConflictOpinionView(
                stock_code="S3",
                as_of="2024-01-02",
                snapshot_id="snap-1",
                conflict=True,
                review_recommended=False,
                review_signals=[
                    ReviewSignal(
                        reason_codes=["AGENT_CONFLICT"],
                        stock_code="S3",
                        task_ids=["t1"],
                    )
                ],
            )
        )
        self.evidence.opinions.append(
            ConflictOpinionView(
                stock_code="S4",
                as_of="2024-01-02",
                conflict=False,
                review_recommended=False,
            )
        )
        self.binder.tick("2024-01-02")
        self.assertEqual(len(self.review.calls), 1)
        self.assertEqual(self.review.calls[0]["stock_code"], "S3")
        row = self._audit_ok("agent_conflict", "S3")
        self.assertTrue(row.get("result_ref"))
        # 禁止权威使用 review_required 字段名
        self.assertNotIn("review_required", row)


class TestIncremental(TriggerTestBase):
    def test_sc07_unchanged_fingerprint_skip(self) -> None:
        self.binder.tick("2024-01-02")
        self.assertEqual(len(self.tracking.calls), 1)
        nxt = _next_trading_days("2024-01-02", 1, self.cal)[0]
        self.binder.tick(nxt)
        self.assertEqual(len(self.tracking.calls), 1)

    def test_sc08_partial_invalidate(self) -> None:
        self.binder.tick("2024-01-02")
        self.binder.invalidate_symbol_cache("S1")
        nxt = _next_trading_days("2024-01-02", 1, self.cal)[0]
        self.binder.tick(nxt)
        self.assertEqual(len(self.tracking.calls), 2)

    def test_sc09_event_dedupe(self) -> None:
        ev = TriggerEvent(
            event_type=EVENT_ANNOUNCEMENT,
            symbol="S1",
            as_of="2024-01-02",
            event_id="E1",
            snapshot_id="snap-1",
        )
        self.events.push(ev)
        self.binder.tick("2024-01-02")
        self.events.push(ev)
        self.binder.tick("2024-01-02")
        self.assertEqual(len(self.event_wf.calls), 1)

    def test_sc10_as_of_reject(self) -> None:
        self.binder.config.research_as_of = "2024-01-01"
        self.events.push(
            TriggerEvent(
                event_type=EVENT_ANNOUNCEMENT,
                symbol="S1",
                as_of="2024-01-02",
                event_id="E9",
                snapshot_id="snap-1",
            )
        )
        summary = self.binder.tick("2024-01-02")
        self.assertEqual(len(self.event_wf.calls), 0)
        self.assertTrue(
            any(r.get("reason") == "as_of_out_of_bounds" for r in summary["rejected"])
        )


class TestResilience(TriggerTestBase):
    def test_sc12_restart_no_duplicate_settlement(self) -> None:
        self.binder.tick("2024-01-02")
        self.assertEqual(len(self.settlement.calls), 1)
        # 模拟重启：新 binder 同 state
        binder2 = TriggerBinder(
            clock=FixedClock("2024-01-02"),
            state=TriggerStateStore(self.tmp),
            calendar=self.cal,
            config=self.binder.config,
            settlement=self.settlement,
            watchlist=self.binder.watchlist,
            holdings=self.binder.holdings,
        )
        binder2.tick("2024-01-02")
        self.assertEqual(len(self.settlement.calls), 1)

    def test_sc13_timeout_retry(self) -> None:
        attempts = {"n": 0}

        class FlakyEvent(FakeEventResearch):
            def run_event_research(self, **kwargs):
                attempts["n"] += 1
                if attempts["n"] == 1:
                    raise TimeoutError("timeout")
                return super().run_event_research(**kwargs)

        self.binder.event_research = FlakyEvent()
        self.binder.config.max_retries = 2
        self.events.push(
            TriggerEvent(
                event_type=EVENT_ANNOUNCEMENT,
                symbol="S1",
                as_of="2024-01-02",
                event_id="E2",
                snapshot_id="snap-1",
            )
        )
        self.binder.tick("2024-01-02")
        self.assertEqual(attempts["n"], 2)

    def test_sc14_concurrency_cap(self) -> None:
        self.binder.config.max_concurrency = 1
        # 占用 in_flight
        self.binder.in_flight = 1
        self.events.push(
            TriggerEvent(
                event_type=EVENT_ANNOUNCEMENT,
                symbol="S1",
                as_of="2024-01-02",
                event_id="E3",
                snapshot_id="snap-1",
            )
        )
        summary = self.binder.tick("2024-01-02")
        self.assertEqual(len(self.event_wf.calls), 0)
        self.assertTrue(
            any(a.get("status") == "deferred_concurrency" for a in summary["actions"])
        )


if __name__ == "__main__":
    unittest.main()
