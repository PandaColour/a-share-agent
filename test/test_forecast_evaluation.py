# -*- coding: utf-8 -*-
"""R-012 预测归档 / 五日结算 / 评估 — 定向 unittest（Mock）。"""

from __future__ import annotations

import hashlib
import shutil
import tempfile
import unittest
from pathlib import Path

from src.research.contracts import (
    AgentReportRef,
    DecisionStatus,
    ForecastArchiveInput,
    MarketStateSnapshot,
)
from src.research.decision import DecisionEngine, FakeHistoricalEdgePort
from src.research.decision.ports import (
    DecisionInput,
    EvidenceBundle,
    HistoricalEdgeResult,
    PositionView,
    RiskSnapshot,
    ThesisView,
)
from src.research.evaluation import (
    ArchiveRejectError,
    DictPriceSeriesPort,
    EvaluationMetricsService,
    ForecastArchiveStore,
    ForecastArchiveWriter,
    LegacyBaselineCompare,
    LegacyCostModel,
    OhlcBar,
    SettlementService,
    SettledAdvantageEvaluator,
    add_trading_days,
    roundtrip_net_return,
)
from src.research.evaluation.constants import UNAVAILABLE
from src.utils.trading_calendar import TradingCalendar


def _agents(price_dir: str = "BULLISH") -> list[AgentReportRef]:
    return [
        AgentReportRef("price", price_dir),
        AgentReportRef("event", "NEUTRAL"),
        AgentReportRef("flow", "NEUTRAL"),
        AgentReportRef("risk", "NEUTRAL"),
    ]


def _forecast(**kwargs):
    base = {
        "scenarios": [
            {
                "kind": "UPSIDE",
                "conditions": "up",
                "return_range": "0.02~0.08",
                "range_low": 0.02,
            },
            {
                "kind": "RANGE",
                "conditions": "flat",
                "return_range": "-0.02~0.02",
                "range_low": -0.02,
            },
            {
                "kind": "DOWNSIDE",
                "conditions": "down",
                "return_range": "-0.08~-0.03",
                "range_low": -0.08,
                "predicted_downside": 0.05,
            },
        ]
    }
    base.update(kwargs)
    return base


def _input(
    *,
    task_id: str = "t1",
    symbol: str = "000001.SZ",
    as_of: str = "2024-01-02",
    decision: str = "BUY_CANDIDATE",
    market_label: str = "bull",
    market_source: str = "snapshot",
    record_kind: str = "forward",
    predicted_downside: float | None = 0.05,
    price_agent_dir: str = "BULLISH",
    prompt_bundle_version: str = "prompt.v1",
) -> ForecastArchiveInput:
    return ForecastArchiveInput(
        task_id=task_id,
        symbol=symbol,
        as_of=as_of,
        generated_at=f"{as_of}T15:00:00",
        snapshot_id="snap-1",
        industry_thesis_ref="thesis-1",
        agent_reports=_agents(price_agent_dir),
        forecast=_forecast(),
        decision_status=decision,
        model_versions={"price": "m1"},
        prompt_versions={"price": "p1"},
        market_state=MarketStateSnapshot(
            label=market_label, source=market_source, as_of=as_of
        ),
        record_kind=record_kind,
        predicted_downside=predicted_downside,
        predicted_mid=0.03,
        prompt_bundle_version=prompt_bundle_version,
        is_mock=True,
    )


def _fill_window(
    port: DictPriceSeriesPort,
    symbol: str,
    entry: str,
    due: str,
    *,
    entry_close: float = 100.0,
    exit_close: float = 102.0,
    high: float = 105.0,
    low: float = 92.0,
) -> None:
    cal = TradingCalendar()
    port.put(
        symbol,
        OhlcBar(entry, entry_close, entry_close, entry_close, entry_close),
    )
    # walk trading days from next(entry) to due
    from src.research.evaluation.calendar_utils import next_trading_day

    cursor = next_trading_day(entry, cal).strftime("%Y-%m-%d")
    while cursor <= due:
        is_exit = cursor == due
        c = exit_close if is_exit else (entry_close + exit_close) / 2
        port.put(symbol, OhlcBar(cursor, c, high, low, c))
        if cursor == due:
            break
        cursor = next_trading_day(cursor, cal).strftime("%Y-%m-%d")


class TestArchive(unittest.TestCase):
    def test_sc_arch_01_full_roundtrip(self) -> None:
        store = ForecastArchiveStore()
        writer = ForecastArchiveWriter(store)
        pid = writer.save(_input())
        rec = writer.get(pid)
        assert rec is not None
        self.assertEqual(rec.symbol, "000001.SZ")
        self.assertEqual(rec.market_state["label"], "bull")
        self.assertEqual(rec.horizon_trading_days, 5)
        self.assertEqual(rec.status, "pending")
        self.assertEqual(len(rec.agent_reports), 4)
        self.assertTrue(rec.model_versions)
        self.assertTrue(rec.prompt_versions)
        self.assertEqual(rec.due_trading_day, "2024-01-09")

    def test_sc_arch_02_idempotent(self) -> None:
        store = ForecastArchiveStore()
        writer = ForecastArchiveWriter(store)
        a = writer.save(_input(task_id="same"))
        b = writer.save(_input(task_id="same"))
        self.assertEqual(a, b)
        self.assertEqual(len(store.list_all()), 1)

    def test_reject_missing_fields(self) -> None:
        store = ForecastArchiveStore()
        writer = ForecastArchiveWriter(store)
        bad = _input()
        # bypass dataclass: use mapping
        with self.assertRaises(ArchiveRejectError):
            writer.save(
                {
                    "task_id": "t",
                    "symbol": "",
                    "as_of": "2024-01-02",
                    "generated_at": "x",
                    "snapshot_id": "s",
                    "industry_thesis_ref": "th",
                    "agent_reports": [{"agent_type": "price", "direction": "BULLISH"}],
                    "forecast": {"scenarios": []},
                    "decision_status": "BUY_CANDIDATE",
                }
            )


class TestSettlement(unittest.TestCase):
    def setUp(self) -> None:
        self.store = ForecastArchiveStore()
        self.writer = ForecastArchiveWriter(self.store)
        self.prices = DictPriceSeriesPort()
        self.svc = SettlementService(self.store, self.prices)

    def test_sc_settle_01_full_settle(self) -> None:
        pid = self.writer.save(_input(predicted_downside=0.05))
        rec = self.writer.get(pid)
        assert rec is not None
        _fill_window(
            self.prices,
            rec.symbol,
            "2024-01-02",
            rec.due_trading_day,
            exit_close=102.0,
            high=105.0,
            low=92.0,
        )
        changed = self.svc.settle_due("2024-01-09")
        self.assertIn(pid, changed)
        settled = self.writer.get(pid)
        assert settled is not None
        self.assertEqual(settled.status, "settled")
        self.assertAlmostEqual(float(settled.actual_return), 0.02, places=10)
        self.assertAlmostEqual(float(settled.mfe), 0.05, places=10)
        self.assertAlmostEqual(float(settled.mae), -0.08, places=10)
        self.assertEqual(settled.predicted_direction, "up")
        self.assertEqual(settled.actual_direction, "up")
        self.assertTrue(settled.direction_correct)
        self.assertAlmostEqual(float(settled.risk_forecast_bias), 0.03, places=10)

    def test_sc_settle_02_not_due(self) -> None:
        pid = self.writer.save(_input())
        rec = self.writer.get(pid)
        assert rec is not None
        _fill_window(self.prices, rec.symbol, "2024-01-02", rec.due_trading_day)
        changed = self.svc.settle_due("2024-01-05")
        self.assertEqual(changed, [])
        self.assertEqual(self.writer.get(pid).status, "pending")

    def test_sc_settle_03_holiday_window(self) -> None:
        # 2024-04-26 + 5 trading days crosses May holiday → 2024-05-08
        due = add_trading_days("2024-04-26", 5)
        self.assertEqual(due, "2024-05-08")
        pid = self.writer.save(_input(as_of="2024-04-26", task_id="holiday"))
        rec = self.writer.get(pid)
        assert rec is not None
        self.assertEqual(rec.due_trading_day, "2024-05-08")
        # natural 5 calendar days later still before due
        changed = self.svc.settle_due("2024-05-01")
        self.assertEqual(changed, [])
        self.assertEqual(self.writer.get(pid).status, "pending")

    def test_sc_settle_04_awaiting_data(self) -> None:
        pid = self.writer.save(_input(task_id="await"))
        changed = self.svc.settle_due("2024-01-09")
        self.assertIn(pid, changed)
        self.assertEqual(self.writer.get(pid).status, "awaiting_data")
        self.assertIsNone(self.writer.get(pid).actual_return)

    def test_sc_settle_05_idempotent_after_fill(self) -> None:
        pid = self.writer.save(_input(task_id="idem"))
        rec = self.writer.get(pid)
        assert rec is not None
        self.svc.settle_due("2024-01-09")
        self.assertEqual(self.writer.get(pid).status, "awaiting_data")
        _fill_window(self.prices, rec.symbol, "2024-01-02", rec.due_trading_day)
        self.svc.settle_due("2024-01-09")
        a = self.writer.get(pid)
        self.svc.settle_due("2024-01-09")
        b = self.writer.get(pid)
        assert a and b
        self.assertEqual(a.status, "settled")
        self.assertEqual(a.actual_return, b.actual_return)
        self.assertEqual(a.mfe, b.mfe)
        self.assertEqual(a.mae, b.mae)

    def test_sc_settle_06_no_legacy_overwrite(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="r012_"))
        try:
            legacy = tmp / "backtest"
            legacy.mkdir()
            ldb = legacy / "backtest.db"
            ldb.write_text("LEGACY", encoding="utf-8")
            before = hashlib.sha256(ldb.read_bytes()).hexdigest()
            v2 = tmp / "research_data" / "forecast_archive.db"
            store = ForecastArchiveStore(v2)
            writer = ForecastArchiveWriter(store)
            writer.save(_input(task_id="v2path"))
            self.assertTrue(v2.exists())
            after = hashlib.sha256(ldb.read_bytes()).hexdigest()
            self.assertEqual(before, after)
            with self.assertRaises(ValueError):
                ForecastArchiveStore(ldb)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_sc_dir_01_decision_vs_agent_conflict(self) -> None:
        pid = self.writer.save(
            _input(
                task_id="dir",
                decision="BUY_CANDIDATE",
                price_agent_dir="BEARISH",
            )
        )
        rec = self.writer.get(pid)
        assert rec is not None
        _fill_window(
            self.prices,
            rec.symbol,
            "2024-01-02",
            rec.due_trading_day,
            exit_close=102.0,
        )
        self.svc.settle_due("2024-01-09")
        settled = self.writer.get(pid)
        assert settled is not None
        self.assertTrue(settled.direction_correct)
        self.assertFalse(settled.agent_direction_correct.get("price"))

    def test_sc_eval_06_risk_bias_gold_and_unavailable(self) -> None:
        # gold
        pid1 = self.writer.save(
            _input(task_id="bias1", predicted_downside=0.05)
        )
        rec1 = self.writer.get(pid1)
        assert rec1 is not None
        _fill_window(
            self.prices,
            rec1.symbol,
            "2024-01-02",
            rec1.due_trading_day,
            low=92.0,
            exit_close=102.0,
        )
        self.svc.settle_due("2024-01-09")
        s1 = self.writer.get(pid1)
        assert s1 is not None
        self.assertAlmostEqual(float(s1.risk_forecast_bias), 0.03, places=10)

        # unavailable
        pid2 = self.writer.save(
            _input(
                task_id="bias2",
                as_of="2024-01-10",
                predicted_downside=None,
            )
        )
        # clear predicted_downside from forecast floors by empty scenarios downside
        store_rec = self.writer.get(pid2)
        assert store_rec is not None
        from dataclasses import replace

        cleared = replace(
            store_rec,
            predicted_downside=None,
            forecast={"scenarios": [{"kind": "UPSIDE", "conditions": "x", "return_range": "n/a"}]},
            due_trading_day=add_trading_days("2024-01-10", 5),
        )
        self.store.replace(cleared)
        due2 = cleared.due_trading_day
        _fill_window(self.prices, cleared.symbol, "2024-01-10", due2)
        self.svc.settle_due(due2)
        s2 = self.writer.get(pid2)
        assert s2 is not None
        self.assertEqual(s2.risk_forecast_bias, UNAVAILABLE)
        metrics = EvaluationMetricsService(self.store)
        # ensure unavailable not in mean denominator: only one valid bias sample
        snap = metrics.query(group_by="overall", exclude_unknown_market=False)
        bucket = snap["groups"]["all"]
        self.assertEqual(bucket["risk_bias_sample_size"], 1)
        self.assertAlmostEqual(bucket["mean_risk_forecast_bias"], 0.03, places=10)


class TestMetricsAndLegacy(unittest.TestCase):
    def _settle_many(self) -> ForecastArchiveStore:
        store = ForecastArchiveStore()
        writer = ForecastArchiveWriter(store)
        prices = DictPriceSeriesPort()
        svc = SettlementService(store, prices)
        specs = [
            ("b1", "bull", 104.0),
            ("b2", "bull", 103.0),
            ("e1", "bear", 98.0),
            ("e2", "bear", 97.0),
            ("u1", "unknown", 101.0, "missing"),
        ]
        for i, spec in enumerate(specs):
            task, label, exit_c = spec[0], spec[1], spec[2]
            source = spec[3] if len(spec) > 3 else "snapshot"
            as_of = f"2024-01-{2+i:02d}" if i < 4 else "2024-01-08"
            # keep weekdays
            as_ofs = ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05", "2024-01-08"]
            as_of = as_ofs[i]
            pid = writer.save(
                _input(
                    task_id=task,
                    as_of=as_of,
                    market_label=label,
                    market_source=source,
                    decision="BUY_CANDIDATE" if exit_c >= 100 else "SELL_CANDIDATE",
                )
            )
            rec = writer.get(pid)
            assert rec is not None
            _fill_window(
                prices,
                rec.symbol,
                as_of if as_of != "2024-01-01" else "2024-01-02",
                rec.due_trading_day,
                entry_close=100.0,
                exit_close=exit_c,
                high=max(105.0, exit_c),
                low=min(92.0, exit_c),
            )
            svc.settle_due(rec.due_trading_day)
        # post_hoc
        pid = writer.save(
            _input(task_id="ph", as_of="2024-01-09", record_kind="post_hoc_llm")
        )
        rec = writer.get(pid)
        assert rec is not None
        _fill_window(prices, rec.symbol, "2024-01-09", rec.due_trading_day)
        svc.settle_due(rec.due_trading_day)
        return store

    def test_sc_eval_07_market_state_groups(self) -> None:
        store = self._settle_many()
        metrics = EvaluationMetricsService(store)
        snap = metrics.query(group_by="market_state")
        self.assertIn("bull", snap["groups"])
        self.assertIn("bear", snap["groups"])
        self.assertNotIn("unknown", snap["groups"])
        bull_mean = snap["groups"]["bull"]["mean_actual_return"]
        bear_mean = snap["groups"]["bear"]["mean_actual_return"]
        self.assertGreater(bull_mean, bear_mean)
        # missing source must not become effective neutral silently
        for r in store.list_all():
            if r.market_state.get("label") == "unknown":
                self.assertEqual(r.market_state.get("source"), "missing")

    def test_sc_eval_03_post_hoc_excluded(self) -> None:
        store = self._settle_many()
        metrics = EvaluationMetricsService(store)
        default = metrics.query(group_by="overall")
        included = metrics.query(group_by="overall", exclude_post_hoc=False)
        self.assertLess(
            default["groups"]["all"]["sample_size"],
            included["groups"]["all"]["sample_size"],
        )

    def test_sc_eval_05_forward_pending(self) -> None:
        store = ForecastArchiveStore()
        writer = ForecastArchiveWriter(store)
        writer.save(_input(task_id="pend"))
        svc = SettlementService(store, DictPriceSeriesPort())
        pending = svc.list_forward_pending()
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0].status, "pending")

    def test_sc_eval_02_and_legacy(self) -> None:
        store = ForecastArchiveStore()
        writer = ForecastArchiveWriter(store)
        prices = DictPriceSeriesPort()
        svc = SettlementService(store, prices)
        pid = writer.save(_input(task_id="leg"))
        rec = writer.get(pid)
        assert rec is not None
        _fill_window(
            prices, rec.symbol, "2024-01-02", rec.due_trading_day, exit_close=110.0
        )
        svc.settle_due(rec.due_trading_day)
        settled = writer.get(pid)
        assert settled is not None
        gross = float(settled.actual_return)
        model = LegacyCostModel()
        net = roundtrip_net_return(gross, cost_model=model)
        # align with engine formula: buy max(n*rate,min) + sell commission+stamp
        cmp = LegacyBaselineCompare(store, cost_model=model).compare(pid)
        self.assertAlmostEqual(cmp["v2_net_return_after_cost"], net, places=12)
        self.assertIsNone(cmp["decision_instruction"])
        self.assertIsNone(cmp["buy_score"])
        self.assertIn("not_a_trading_signal", cmp["comparability_limits"])

    def test_sc_legacy_01_no_reverse_decision(self) -> None:
        # Legacy compare score must not feed DecisionEngine
        edge = HistoricalEdgeResult(advantage_proven=False, reason="no")
        engine = DecisionEngine(historical_edge_port=FakeHistoricalEdgePort(edge))
        inp = DecisionInput(
            stock_code="000001.SZ",
            as_of="2024-01-02",
            thesis=ThesisView(thesis_valid=True, thesis_id="t"),
            evidence=EvidenceBundle(has_verified_short_edge=True),
            position=PositionView(has_position=False),
            risk=RiskSnapshot(risk_level="low", position_recommendation=0.1),
            tradable=True,
            remaining_budget=0.12,
            suggested_position=0.1,
            legacy_scores={"legacy_score_neg1_1": 0.99},
        )
        outcome = engine.decide(inp)
        # without proven edge cannot BUY
        self.assertNotEqual(outcome.decision.status, DecisionStatus.BUY_CANDIDATE)

    def test_sc_eval_04_replay_future_leak(self) -> None:
        store = ForecastArchiveStore()
        writer = ForecastArchiveWriter(store)
        prices = DictPriceSeriesPort()
        svc = SettlementService(store, prices)
        pid = writer.save(
            _input(task_id="replay", record_kind="replay", as_of="2024-01-02")
        )
        rec = writer.get(pid)
        assert rec is not None
        _fill_window(prices, rec.symbol, "2024-01-02", rec.due_trading_day)
        # inject future bar beyond due
        prices.put(
            rec.symbol,
            OhlcBar("2024-02-01", 1, 1, 1, 1),
        )
        svc.settle_due(rec.due_trading_day)
        self.assertEqual(writer.get(pid).status, "invalid")

    def test_advantage_evaluator(self) -> None:
        store = self._settle_many()
        metrics = EvaluationMetricsService(store)
        adv = SettledAdvantageEvaluator(metrics, min_samples=2, min_direction_accuracy=0.0)
        result = adv.evaluate(stock_code="000001.SZ", as_of="2024-12-31")
        self.assertIsInstance(result.advantage_proven, bool)
        self.assertGreaterEqual(result.sample_size, 2)


class TestCostsAlign(unittest.TestCase):
    def test_cost_matches_engine_fields(self) -> None:
        model = LegacyCostModel()
        self.assertEqual(model.commission_rate, 0.0015)
        self.assertEqual(model.min_commission, 5.0)
        self.assertEqual(model.stamp_duty_rate, 0.001)
        notional = 10000.0
        buy = model.buy_cost(notional)
        self.assertEqual(buy, max(notional * 0.0015, 5.0))
        sell = model.sell_cost(notional)
        self.assertEqual(sell, max(notional * 0.0015, 5.0) + notional * 0.001)


if __name__ == "__main__":
    unittest.main()
