# -*- coding: utf-8 -*-
"""
R-008 四 Agent 跟踪与五日情景定向测试（SC-01～15；Mock）。
"""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any, Mapping, Sequence
from unittest import mock

from src.research.contracts import Direction, ForecastScenarioKind
from src.research.contracts.constants import FORBIDDEN_COMPOSITE_SCORE_FIELDS
from src.research.contracts.validation import SchemaValidationError
from src.research.tracking import (
    AGENT_FLOW,
    AGENT_PRICE,
    AGENT_RISK,
    FLOW_DEGRADATION_DAILY,
    TrackingSnapshotView,
    TrackingWorkflow,
    SymbolBarsView,
    build_tracking_universe,
    compute_price_indicators,
    reject_trade_actions,
)
import src.utils.hold_stock_io as hold_io


def _bars(symbol: str, n: int = 60, start: float = 10.0) -> SymbolBarsView:
    dates = [f"2026-09-{(i % 28) + 1:02d}" for i in range(n)]
    closes = [start + (i * 0.05) for i in range(n)]
    opens = [c - 0.02 for c in closes]
    highs = [c + 0.1 for c in closes]
    lows = [c - 0.1 for c in closes]
    volumes = [1000.0 + i * 10 for i in range(n)]
    return SymbolBarsView(
        symbol=symbol,
        dates=dates,
        open=opens,
        high=highs,
        low=lows,
        close=closes,
        volume=volumes,
        turnover=[1.2] * n,
    )


class FakeWatchlist:
    def __init__(self, rows: Sequence[Mapping[str, Any]]) -> None:
        self.rows = list(rows)

    def list_active_symbols(self) -> Sequence[Mapping[str, Any]]:
        return list(self.rows)


class FakeSnapshotPort:
    def __init__(self, view: TrackingSnapshotView) -> None:
        self.view = view

    def get_tracking_snapshot(self, as_of: str, symbols: Sequence[str]) -> TrackingSnapshotView:
        return self.view


def _snapshot(
    symbols: Sequence[str],
    *,
    days: int = 60,
    events: Sequence[Mapping[str, Any]] | None = None,
    flow: Mapping[str, Mapping[str, Any]] | None = None,
    market: Mapping[str, Any] | None = None,
    has_tick: bool = False,
) -> TrackingSnapshotView:
    bars = {s: _bars(s, n=days) for s in symbols}
    return TrackingSnapshotView(
        snapshot_id="snap-r008-1",
        as_of="2026-11-16T15:00:00+08:00",
        bars=bars,
        events=list(events or []),
        flow=dict(flow or {}),
        market=dict(market) if market is not None else {"status": "missing"},
        missing_information=(),
        data_identity="mock",
        has_tick_data=has_tick,
        flow_vendor="mock-vendor",
    )


HOLD_FIXTURE = [
    {"symbol": "B.SZ", "buy_flag": "buy", "cost": 12.5, "buy_date": "2026-10-01", "quantity": 100},
    {"symbol": "C.SZ", "buy_flag": "watch", "cost": 8.0, "buy_date": "2026-10-02"},
    {"symbol": "D.SZ", "buy_flag": "sell", "cost": 9.0, "buy_date": "2026-09-01"},
]


class TestPoolInput(unittest.TestCase):
    def test_sc01_union_and_sources(self) -> None:
        uni = build_tracking_universe(
            FakeWatchlist(
                [
                    {"symbol": "A.SZ", "thesis_id": "t-a", "status": "ACTIVE"},
                    {"symbol": "B.SZ", "thesis_id": "t-b", "invalidation_conditions": ["x"]},
                ]
            ),
            hold_stocks=HOLD_FIXTURE,
        )
        self.assertEqual(set(uni.symbols), {"A.SZ", "B.SZ", "C.SZ"})
        self.assertEqual(uni.pool_sources["A.SZ"], "watchlist")
        self.assertEqual(uni.pool_sources["B.SZ"], "both")
        self.assertEqual(uni.pool_sources["C.SZ"], "holding")
        self.assertNotIn("D.SZ", uni.symbols)
        self.assertNotIn("D.SZ", uni.holding_risk)
        self.assertIn("B.SZ", uni.holding_risk)
        self.assertEqual(uni.holding_risk["B.SZ"].buy_flag, "buy")


class TestTrackingWorkflow(unittest.TestCase):
    def _run(
        self,
        *,
        days: int = 60,
        fail_agents: Sequence[str] = (),
        drafts: Mapping[str, Any] | None = None,
        events: Sequence[Mapping[str, Any]] | None = None,
        flow: Mapping[str, Mapping[str, Any]] | None = None,
        market: Mapping[str, Any] | None = None,
        hold_path: str | None = None,
        hold_stocks: Sequence[Mapping[str, Any]] | None = HOLD_FIXTURE,
    ):
        symbols = ["A.SZ", "B.SZ", "C.SZ"]
        default_flow = {
            s: {
                "vendor": "mock-vendor",
                "vendor_definition": "daily net_inflow vendor metric",
                "net_inflow": 1.2,
            }
            for s in symbols
        }
        if flow is not None:
            default_flow.update(flow)
        snap = _snapshot(
            symbols,
            days=days,
            events=events
            or [
                {
                    "symbol": "B.SZ",
                    "category": "announcement",
                    "as_of": "2026-11-15",
                    "summary": "contract win",
                    "message_quality": "positive",
                    "vs_expectation": "above",
                    "already_priced": False,
                    "validity_period": "2W",
                },
                {
                    "symbol": "B.SZ",
                    "category": "industry_news",
                    "as_of": "2026-12-01",
                    "summary": "future leak should truncate",
                    "message_quality": "positive",
                },
            ],
            flow=default_flow,
            market=market,
        )
        wf = TrackingWorkflow(
            watchlist_port=FakeWatchlist(
                [
                    {"symbol": "A.SZ", "thesis_id": "t-a"},
                    {
                        "symbol": "B.SZ",
                        "thesis_id": "t-b",
                        "invalidation_conditions": ["demand_miss"],
                    },
                ]
            ),
            snapshot_port=FakeSnapshotPort(snap),
            hold_stock_path=hold_path,
            fail_agents=fail_agents,
            drafts=drafts or {},
        )
        return wf.run(
            as_of="2026-11-16T15:00:00+08:00",
            hold_stocks=None if hold_path else hold_stocks,
            data_identity="mock",
        )

    def test_sc02_same_snapshot_metadata(self) -> None:
        result = self._run(market={"status": "ok", "summary": "volatile"})
        self.assertTrue(result.symbols)
        for sym_res in result.symbols:
            self.assertEqual(sym_res.snapshot_id, "snap-r008-1")
            for name, rep in sym_res.reports.items():
                self.assertEqual(rep.as_of, result.as_of)
                self.assertEqual(rep.stock_code.upper(), sym_res.stock_code.upper())
                self.assertEqual(sym_res.report_metas[name]["_meta"]["snapshot_id"], "snap-r008-1")
            # Risk holding for B
            if sym_res.stock_code == "B.SZ":
                evidence = sym_res.reports[AGENT_RISK].evidence[0]
                self.assertEqual(evidence["holding_risk"]["buy_flag"], "buy")

    def test_sc03_hold_readonly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            hold_path = Path(tmp) / "hold_stock.json"
            payload = {"hold_stocks": HOLD_FIXTURE, "last_updated": "2026-11-01"}
            hold_path.write_text(json.dumps(payload), encoding="utf-8")
            before = hashlib.sha256(hold_path.read_bytes()).hexdigest()
            with mock.patch.object(hold_io, "_write_config") as write_spy:
                with mock.patch.object(hold_io, "update_stock_in_hold_config") as upd:
                    with mock.patch.object(hold_io, "add_stock_to_hold_config") as add:
                        self._run(hold_path=str(hold_path), hold_stocks=None)
                        write_spy.assert_not_called()
                        upd.assert_not_called()
                        add.assert_not_called()
            after = hashlib.sha256(hold_path.read_bytes()).hexdigest()
            self.assertEqual(before, after)

    def test_sc04_price_dimensions_and_python_tool(self) -> None:
        result = self._run()
        price = next(s for s in result.symbols if s.stock_code == "A.SZ").reports[AGENT_PRICE]
        self.assertEqual(price.agent_type, "PRICE")
        self.assertTrue(price.evidence)
        indicators = price.evidence[0]["indicators"]
        self.assertGreaterEqual(indicators["trading_days"], 60)
        for key in (
            "trend",
            "volatility",
            "volume",
            "key_levels",
            "volume_price_divergence",
        ):
            self.assertIn(key, indicators["dimensions"])
        # 工具可复算
        bars = _bars("A.SZ", 60)
        again = compute_price_indicators(bars)
        self.assertEqual(again["trading_days"], indicators["trading_days"])

    def test_sc05_short_window(self) -> None:
        result = self._run(days=20)
        price = result.symbols[0].reports[AGENT_PRICE]
        self.assertTrue(
            any("trading_window_insufficient" in m for m in price.missing_information)
        )
        self.assertIn(price.direction, (Direction.UNCERTAIN,))
        self.assertNotEqual(price.status, "SUCCESS")

    def test_sc06_event_four_dims_and_truncate(self) -> None:
        result = self._run()
        event = next(s for s in result.symbols if s.stock_code == "B.SZ").reports["EVENT"]
        self.assertTrue(event.evidence)
        dims = event.evidence[0]["dimensions"]
        for key in ("message_quality", "vs_expectation", "already_priced", "validity_period"):
            self.assertIn(key, dims)
        # future event truncated
        self.assertTrue(any("truncated_future_events" in m for m in event.missing_information))
        summaries = [e.get("summary") for e in event.evidence]
        self.assertNotIn("future leak should truncate", summaries)

    def test_sc07_flow_vendor_and_degradation(self) -> None:
        result = self._run()
        flow = result.symbols[0].reports[AGENT_FLOW]
        ev = flow.evidence[0]
        self.assertEqual(ev.get("degradation"), FLOW_DEGRADATION_DAILY)
        self.assertTrue(ev.get("vendor_definition") or ev.get("source"))
        self.assertIn("not proof of exogenous cash", flow.conclusion.lower() + " ".join(flow.negative_drivers).lower())

    def test_sc08_missing_imbalance(self) -> None:
        result = self._run(
            flow={
                "A.SZ": {"vendor": "v", "net_inflow": 0.1},
                "B.SZ": {"vendor": "v", "net_inflow": 0.1},
                "C.SZ": {"vendor": "v", "net_inflow": 0.1},
            }
        )
        flow = next(s for s in result.symbols if s.stock_code == "A.SZ").reports[AGENT_FLOW]
        self.assertTrue(
            any("active_buy_sell_imbalance" in m for m in flow.missing_information)
        )
        self.assertTrue(any("large_order" in m for m in flow.missing_information))

    def test_sc09_risk_challenges_bullish(self) -> None:
        result = self._run(market={"status": "ok", "summary": "choppy"})
        risk = next(s for s in result.symbols if s.stock_code == "B.SZ").reports[AGENT_RISK]
        self.assertEqual(risk.agent_type, "RISK")
        self.assertTrue(risk.evidence[0]["holding_risk"].get("buy_flag"))
        joined = " ".join(risk.negative_drivers + risk.risk_flags)
        self.assertIn("challenge_bullish", joined)
        self.assertIn("demand_miss", joined)

    def test_sc10_market_missing_not_neutral_evidence(self) -> None:
        result = self._run(market={"status": "missing"})
        risk = result.symbols[0].reports[AGENT_RISK]
        self.assertIn("market_data_missing", risk.missing_information)
        self.assertEqual(risk.evidence[0]["market"].get("status"), "missing")
        self.assertIn("no_fabricated_market_neutral", risk.risk_flags)

    def test_sc11_four_directions_and_no_trade(self) -> None:
        for direction in ("BULLISH", "BEARISH", "NEUTRAL", "UNCERTAIN"):
            draft = {
                "A.SZ": {
                    AGENT_PRICE: {
                        "direction": direction,
                        "conclusion": f"d-{direction}",
                        "missing_information": ["x"] if direction == "UNCERTAIN" else [],
                    }
                }
            }
            result = self._run(drafts=draft, market={"status": "ok", "summary": "x"})
            price = next(s for s in result.symbols if s.stock_code == "A.SZ").reports[AGENT_PRICE]
            self.assertEqual(price.direction.value, direction)
            with self.assertRaises(SchemaValidationError):
                reject_trade_actions({"trade_action": "BUY"})

    def test_sc12_forecast_three_scenarios(self) -> None:
        result = self._run(market={"status": "ok", "summary": "x"})
        fc = result.symbols[0].forecast.forecast
        self.assertIsNotNone(fc)
        kinds = {s.kind for s in fc.scenarios}
        self.assertEqual(
            kinds,
            {
                ForecastScenarioKind.UPSIDE,
                ForecastScenarioKind.RANGE,
                ForecastScenarioKind.DOWNSIDE,
            },
        )
        for s in fc.scenarios:
            if s.subjective_probability is not None:
                self.assertFalse(s.calibrated)
        data = fc.to_dict()
        for bad in FORBIDDEN_COMPOSITE_SCORE_FIELDS:
            self.assertNotIn(bad, data)

    def test_sc13_failed_agent_preserved(self) -> None:
        result = self._run(fail_agents=[AGENT_FLOW], market={"status": "ok", "summary": "x"})
        sym = result.symbols[0]
        self.assertEqual(sym.reports[AGENT_FLOW].status, "FAILED")
        self.assertIn(AGENT_FLOW, sym.forecast.failed_agents)
        self.assertNotEqual(sym.forecast.status, "SUCCESS")
        # 不把 Flow 改写为 SUCCESS
        self.assertNotEqual(sym.reports[AGENT_FLOW].status, "SUCCESS")

    def test_sc14_conflict_not_majority_vote(self) -> None:
        drafts = {
            "A.SZ": {
                AGENT_PRICE: {
                    "direction": "BULLISH",
                    "conclusion": "bull",
                    "positive_drivers": ["p"],
                },
                AGENT_RISK: {
                    "direction": "BEARISH",
                    "conclusion": "bear",
                    "negative_drivers": ["n"],
                    "risk_flags": ["r"],
                },
            }
        }
        result = self._run(drafts=drafts, market={"status": "ok", "summary": "x"})
        sym = next(s for s in result.symbols if s.stock_code == "A.SZ")
        self.assertTrue(sym.forecast.disagreements)
        self.assertTrue(any("direction_conflict" in d for d in sym.forecast.disagreements))
        blob = json.dumps(sym.forecast.to_dict()).lower()
        self.assertNotIn("vote_winner", blob)
        self.assertNotIn("majority_decision", blob)
        self.assertNotIn("\"system_direction\"", blob)

    def test_sc15_e2e_mock_marked(self) -> None:
        result = self._run(market={"status": "ok", "summary": "x"})
        self.assertEqual(result.data_identity, "mock")
        self.assertGreaterEqual(len(result.symbols), 1)
        payload = result.to_dict()
        reject_trade_actions(payload)


if __name__ == "__main__":
    unittest.main()
