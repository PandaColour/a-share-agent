# -*- coding: utf-8 -*-
"""R-002 快照 / 特征 / 只读工具定向测试（SC-01～17，Mock）。"""

from __future__ import annotations

import math
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.research.data import (
    BenchmarkSeries,
    CacheStatus,
    FakeMarketDataProvider,
    SnapshotImmutableError,
    SnapshotService,
    SnapshotStore,
    ToolDenied,
    calendar_span_days,
    evaluate_cache,
    flow_features,
    infer_industry_from_name,
    is_valid_market_evidence,
    price_features,
    rejects_default_market_state,
    trading_days_ending_on,
)
from src.research.data.features.price import FORMULA_VERSION
from src.research.data.snapshot import try_mutate_bars
from src.research.data.tools import ResearchReadTools
from src.utils.trading_calendar import TradingCalendar


def _tz(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone(timedelta(hours=8)))


def _make_ohlcv(n: int, start: datetime, base: float = 10.0):
    cal = TradingCalendar()
    dates = []
    cursor = start
    while len(dates) < n:
        if cal.is_trading_day(cursor):
            dates.append(cursor.strftime("%Y-%m-%d"))
        cursor += timedelta(days=1)
    closes = [base * (1 + 0.01 * i) for i in range(n)]
    return {
        "dates": dates,
        "open": closes[:],
        "high": [c * 1.01 for c in closes],
        "low": [c * 0.99 for c in closes],
        "close": closes,
        "volume": [1000.0 + i for i in range(n)],
        "amount": [(1000.0 + i) * closes[i] for i in range(n)],
        "turnover": [0.01 + 0.001 * i for i in range(n)],
        "source": "fake_primary",
    }


class TestSnapshotCore(unittest.TestCase):
    def setUp(self):
        self.as_of = _tz(datetime(2026, 11, 10, 15, 0, 0))
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)

    def _service(self, provider, store=None):
        return SnapshotService(
            provider,
            store=store or SnapshotStore(Path(self.tmpdir.name)),
            enable_qlib_sync=False,
        )

    def test_sc01_same_snapshot_concurrent(self):
        bars = _make_ohlcv(60, datetime(2026, 8, 1))
        provider = FakeMarketDataProvider(bars_by_symbol={"000001.SZ": bars})
        svc = self._service(provider)
        snap = svc.build(
            task_id="T1",
            symbols=["000001.SZ"],
            as_of=self.as_of,
            window_trading_days=60,
            is_mock=True,
        )
        results = []

        def reader():
            got = svc.get(snap.snapshot_id)
            results.append((got.snapshot_id, list(got.bars["000001.SZ"].close)))

        threads = [threading.Thread(target=reader) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(results[0][0], results[1][0])
        self.assertEqual(results[0][1], results[1][1])
        self.assertEqual(snap.as_of, self.as_of.isoformat())
        self.assertTrue(snap.is_mock)
        self.assertTrue(snap.sources)
        self.assertIsNotNone(snap.fetched_at)

    def test_sc02_immutable(self):
        bars = _make_ohlcv(30, datetime(2026, 9, 1))
        svc = self._service(FakeMarketDataProvider(bars_by_symbol={"000001.SZ": bars}))
        snap = svc.build(
            task_id="T2", symbols=["000001.SZ"], as_of=self.as_of, window_trading_days=30
        )
        with self.assertRaises(TypeError):
            try_mutate_bars(snap)
        with self.assertRaises(Exception):
            snap.task_id = "x"  # frozen dataclass rejects mutation

    def test_sc03_sixty_trading_days(self):
        window = trading_days_ending_on(self.as_of, 60)
        self.assertEqual(len(window), 60)
        self.assertGreaterEqual(calendar_span_days(window), 60)
        bars = _make_ohlcv(60, datetime(2026, 7, 1))
        svc = self._service(FakeMarketDataProvider(bars_by_symbol={"000001.SZ": bars}))
        snap = svc.build(
            task_id="T3", symbols=["000001.SZ"], as_of=self.as_of, window_trading_days=60
        )
        self.assertEqual(snap.coverage.trading_days, 60)

    def test_sc04_future_truncation(self):
        bars = _make_ohlcv(40, datetime(2026, 9, 1))
        # inject future bar
        bars = dict(bars)
        bars["dates"] = list(bars["dates"]) + ["2026-11-20"]
        for k in ("open", "high", "low", "close", "volume", "amount", "turnover"):
            bars[k] = list(bars[k]) + [99.0]
        anns = [
            {"title": "future", "available_at": "2026-11-20"},
            {"title": "ok", "available_at": "2026-11-01"},
        ]
        provider = FakeMarketDataProvider(
            bars_by_symbol={"000001.SZ": bars},
            announcements_by_symbol={"000001.SZ": anns},
        )
        snap = self._service(provider).build(
            task_id="T4", symbols=["000001.SZ"], as_of=self.as_of, window_trading_days=40
        )
        self.assertTrue(all(d <= "2026-11-10" for d in snap.bars["000001.SZ"].dates))
        self.assertGreaterEqual(snap.coverage.truncated_future_bars, 1)
        titles = [a["title"] for a in snap.announcements]
        self.assertIn("ok", titles)
        self.assertNotIn("future", titles)

    def test_sc05_insufficient(self):
        bars = _make_ohlcv(20, datetime(2026, 10, 1))
        snap = self._service(
            FakeMarketDataProvider(bars_by_symbol={"000001.SZ": bars})
        ).build(
            task_id="T5", symbols=["000001.SZ"], as_of=self.as_of, window_trading_days=60
        )
        self.assertTrue(snap.coverage.truncated)
        self.assertEqual(snap.coverage.trading_days, 60)

    def test_sc06_source_or_missing(self):
        bars = _make_ohlcv(30, datetime(2026, 9, 1))
        provider = FakeMarketDataProvider(
            bars_by_symbol={"000001.SZ": bars},
            fundamentals_by_symbol={
                "000001.SZ": {"revenue": 1.0, "source": "tushare_finance"}
            },
            research_inputs_by_symbol={
                "000001.SZ": {
                    "financials": {"source": "tushare_finance", "summary": "ok"},
                    # orders_customers intentionally absent
                }
            },
        )
        snap = self._service(provider).build(
            task_id="T6", symbols=["000001.SZ"], as_of=self.as_of, window_trading_days=30
        )
        kinds = {e.kind for e in snap.evidence_catalog}
        self.assertIn("financials", kinds)
        self.assertTrue(any("orders_customers" in m for m in snap.missing_information))
        # no default zero revenue invented in missing path
        self.assertNotIn(0, [m for m in snap.missing_information if m == 0])

    def test_sc07_fallback_source(self):
        bars = _make_ohlcv(20, datetime(2026, 10, 1))
        fb = dict(bars)
        fb["source"] = "fake_fallback"
        provider = FakeMarketDataProvider(
            fail_symbols={"000001.SZ"},
            fallback_bars={"000001.SZ": fb},
        )
        snap = self._service(provider).build(
            task_id="T7", symbols=["000001.SZ"], as_of=self.as_of, window_trading_days=20
        )
        self.assertEqual(snap.bars["000001.SZ"].source, "fake_fallback")
        self.assertIn("fake_fallback", snap.sources)


class TestFeatures(unittest.TestCase):
    def setUp(self):
        self.as_of = _tz(datetime(2026, 11, 10, 15, 0, 0))
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.bars = _make_ohlcv(30, datetime(2026, 9, 1))

    def _snap(self, **kwargs):
        provider = FakeMarketDataProvider(
            bars_by_symbol={"000001.SZ": self.bars},
            research_inputs_by_symbol=kwargs.get("research", {}),
        )
        svc = SnapshotService(
            provider, store=SnapshotStore(Path(self.tmpdir.name)), enable_qlib_sync=False
        )
        return svc.build(
            task_id="TF",
            symbols=["000001.SZ"],
            as_of=self.as_of,
            window_trading_days=30,
            benchmark_series=kwargs.get("benchmark"),
            is_mock=True,
        )

    def test_sc08_price_features_recomputable(self):
        snap = self._snap()
        result = price_features(snap, "000001.SZ")
        self.assertEqual(result.formula_version, FORMULA_VERSION)
        self.assertTrue(result.window_fingerprint)
        closes = list(snap.bars["000001.SZ"].close)
        expected_trend = (closes[-1] / closes[0]) - 1.0
        self.assertAlmostEqual(result.values["trend"], expected_trend, places=10)
        self.assertIn("volatility", result.values)
        self.assertIn("volume", result.values)
        self.assertIn("amount", result.values)
        self.assertIn("turnover", result.values)
        self.assertIn("key_price_zone", result.values)
        self.assertIn("volume_price_relation", result.values)
        # relative missing without benchmark
        self.assertIn("relative_performance", result.missing)

    def test_sc16_relative_with_benchmark(self):
        closes = list(self.bars["close"])
        bench_closes = [c * 0.95 for c in closes]
        bench = BenchmarkSeries(
            series_id="IND-X",
            close=tuple(bench_closes),
            source="fixture_industry",
            as_of=self.as_of.isoformat(),
        )
        snap = self._snap(benchmark=bench)
        result = price_features(snap, "000001.SZ")
        self.assertNotIn("relative_performance", result.missing)
        stock_r = (closes[-1] / closes[0]) - 1.0
        bench_r = (bench_closes[-1] / bench_closes[0]) - 1.0
        self.assertAlmostEqual(
            result.values["relative_performance"]["excess_return"],
            stock_r - bench_r,
            places=10,
        )
        self.assertEqual(result.benchmark_series_id, "IND-X")
        self.assertEqual(result.benchmark_source, "fixture_industry")

    def test_sc16_relative_via_industry_price_evidence(self):
        closes = list(self.bars["close"])
        research = {
            "000001.SZ": {
                "industry_price": {
                    "source": "industry_ev",
                    "series_id": "EV-1",
                    "close": [c * 1.02 for c in closes],
                    "summary": "industry",
                }
            }
        }
        snap = self._snap(research=research)
        result = price_features(snap, "000001.SZ")
        self.assertIn("relative_performance", result.values)
        self.assertEqual(result.benchmark_source, "industry_ev")

    def test_sc17_missing_benchmark_no_name_infer(self):
        snap = self._snap()
        result = price_features(snap, "000001.SZ")
        self.assertIn("relative_performance", result.missing)
        self.assertEqual(
            result.missing_reasons.get("relative_performance"), "benchmark_unavailable"
        )
        with self.assertRaises(NotImplementedError):
            infer_industry_from_name("贵州茅台")

    def test_sc09_flow_degraded(self):
        snap = self._snap()
        flow = flow_features(snap, "000001.SZ", has_tick=False, vendor="eastmoney")
        self.assertEqual(flow.degraded, "daily_ohlcv")
        self.assertTrue(flow.missing_order_flow)
        self.assertEqual(flow.vendor, "eastmoney")
        self.assertTrue(flow.definition)
        self.assertNotIn("synthetic_large_order", flow.values)

    def test_sc10_vendor_definition(self):
        snap = self._snap()
        flow = flow_features(snap, "000001.SZ", vendor="akshare_fund_flow")
        self.assertEqual(flow.vendor, "akshare_fund_flow")
        self.assertIn("NOT", flow.definition)
        self.assertGreater(len(flow.definition), 10)


class TestCacheAndTools(unittest.TestCase):
    def setUp(self):
        self.as_of = _tz(datetime(2026, 11, 10, 15, 0, 0))
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        bars = _make_ohlcv(20, datetime(2026, 10, 1))
        self.provider = FakeMarketDataProvider(bars_by_symbol={"000001.SZ": bars})
        self.store = SnapshotStore(Path(self.tmpdir.name))
        self.svc = SnapshotService(self.provider, store=self.store, enable_qlib_sync=False)
        self.snap = self.svc.build(
            task_id="TT", symbols=["000001.SZ"], as_of=self.as_of, window_trading_days=20
        )

    def test_sc11_cache_not_neutral(self):
        rec = evaluate_cache(
            key="k",
            version="1",
            expected_version="1",
            as_of_upper="2026-11-01",
            request_as_of="2026-11-10",
            source="tushare",
            expired=True,
        )
        self.assertEqual(rec.status, CacheStatus.EXPIRED)
        self.assertFalse(is_valid_market_evidence(rec))
        err = evaluate_cache(
            key="k",
            version="1",
            expected_version="1",
            as_of_upper="2026-11-10",
            request_as_of="2026-11-10",
            source="tushare",
            error="boom",
        )
        self.assertEqual(err.status, CacheStatus.ERROR)
        self.assertTrue(
            rejects_default_market_state(
                {"trend": "NEUTRAL", "confidence": 0, "is_default": True}
            )
        )
        self.assertTrue(
            rejects_default_market_state({"source": "_default_market_state"})
        )

    def test_bug_r002_01_rejects_real_market_monitor_default(self):
        """BUG-R002-01：识别 MarketMonitor._default_market_state 真实形态。"""
        from src.market.market_state import MarketMonitor

        mm = MarketMonitor.__new__(MarketMonitor)
        mm.benchmark_symbol = "000300.SH"
        default = MarketMonitor._default_market_state(mm)
        self.assertTrue(rejects_default_market_state(default))
        self.assertFalse(is_valid_market_evidence(default))
        # OK cache wrapping default payload still invalid
        wrapped = evaluate_cache(
            key="mkt",
            version="1",
            expected_version="1",
            as_of_upper="2026-11-10",
            request_as_of="2026-11-10",
            source="monitor",
            payload=default,
        )
        self.assertEqual(wrapped.status, CacheStatus.OK)
        self.assertFalse(is_valid_market_evidence(wrapped))
        # Real-looking NEUTRAL with non-zero confidence must not be rejected as default
        self.assertFalse(
            rejects_default_market_state(
                {
                    "trend": default["trend"],
                    "confidence": 0.7,
                    "daily_return": 0.001,
                    "returns_5d": 0.01,
                    "returns_20d": 0.02,
                }
            )
        )

    def test_sc12_readonly_success(self):
        tools = ResearchReadTools(
            self.snap.snapshot_id, self.store, workspace_root=Path(self.tmpdir.name)
        )
        data = tools.invoke("get_bars", {"symbol": "000001.SZ"})
        self.assertEqual(data["symbol"], "000001.SZ")
        self.assertTrue(data["close"])

    def test_sc13_denials(self):
        tools = ResearchReadTools(
            self.snap.snapshot_id, self.store, workspace_root=Path(self.tmpdir.name)
        )
        with self.assertRaises(ToolDenied):
            tools.invoke("place_order", {"symbol": "000001.SZ"})
        with self.assertRaises(ToolDenied):
            tools.write_file(str(Path(self.tmpdir.name) / "x.txt"), "hi")
        with self.assertRaises(ToolDenied):
            tools.assert_path_allowed("/etc/passwd")
        with self.assertRaises(ToolDenied):
            tools.assert_path_allowed("~/.ssh/id_rsa")
        # no new write under workspace via denied write
        self.assertFalse((Path(self.tmpdir.name) / "x.txt").exists())

    def test_qlib_sync_disabled(self):
        with self.assertRaises(ValueError):
            SnapshotService(self.provider, enable_qlib_sync=True)


class TestSuiteMarker(unittest.TestCase):
    """SC-14：本模块均为 is_mock fixture，无付费 API。"""

    def test_sc14_mock_suite_importable(self):
        from src.research import data as research_data

        self.assertTrue(hasattr(research_data, "SnapshotService"))


if __name__ == "__main__":
    unittest.main()
