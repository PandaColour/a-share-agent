# -*- coding: utf-8 -*-
"""全局修复 GR-001/002/003 接线定向测试（真实 Workflow；外部边界 Mock）。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from src.research.assembly import (
    MockMarketRepository,
    RealEvidenceReviewRunner,
    RealTrackingRunner,
    run_production_tick,
)
from src.research.bootstrap import V2CompositionRoot, V2RunContext
from src.research.contracts.archive import AgentReportRef, MarketStateSnapshot
from src.research.e2e_demo import MockE2EDemo
from src.research.evaluation.calendar_utils import add_trading_days
from src.research.evaluation.constants import STATUS_AWAITING, STATUS_SETTLED
from src.research.evaluation.price_port import DictPriceSeriesPort, OhlcBar
from src.research.evaluation.settlement import SettlementService
from src.research.evaluation.store import ForecastArchiveStore
from src.research.validation.constants import RESULT_LABEL_MOCK, RESULT_LABEL_REAL_FORWARD
from src.research.validation.forward import ForwardValidationService


def _forecast() -> dict:
    return {
        "scenarios": [
            {"kind": "UPSIDE", "return_range": "0.02~0.08"},
            {"kind": "RANGE", "return_range": "-0.02~0.02"},
            {"kind": "DOWNSIDE", "return_range": "-0.08~-0.03"},
        ]
    }


def _agents() -> list[AgentReportRef]:
    return [
        AgentReportRef("PRICE", "BULLISH", report_ref="tracking.json"),
        AgentReportRef("EVENT", "NEUTRAL", report_ref="tracking.json"),
        AgentReportRef("FLOW", "NEUTRAL", report_ref="tracking.json"),
        AgentReportRef("RISK", "BEARISH", report_ref="tracking.json"),
    ]


class TestGR001RealAssembly(unittest.TestCase):
    def test_default_root_uses_real_modules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = V2CompositionRoot().run(
                V2RunContext(
                    mode="both",
                    as_of="2024-11-04",
                    output_dir=tmp,
                    data_identity="mock",
                )
            )
            self.assertTrue(result.ok, result.error)
            sources = {s["kind"]: s for s in result.payload["research_sources"]}
            self.assertIn("IndustryWatchlistWorkflow", sources["industry_watchlist"]["module"])
            self.assertIn("TrackingWorkflow", sources["stock_tracking"]["module"])
            members = sources["industry_watchlist"]["members"]
            self.assertTrue(members)
            self.assertTrue(all(m.get("thesis_id") for m in members))
            self.assertNotIn("000001.SZ", [m["stock_code"] for m in members])
            self.assertTrue(sources["industry_watchlist"].get("orchestrator_run_id"))
            evidence = result.payload["extra"]["evidence_review"]
            self.assertIn("EvidenceValidator", evidence["module"])
            self.assertIn("OpinionMerger", evidence["module"])
            self.assertEqual(evidence["rejection_reasons"], [])
            self.assertEqual(len(result.payload["opinions"]), 4 * len(members))
            self.assertEqual(len(result.payload["forecasts"]), len(members))
            for forecast in result.payload["forecasts"]:
                self.assertEqual(
                    set(forecast["scenarios"]), {"bull", "base", "downside"}
                    if "downside" in forecast["scenarios"]
                    else {"bull", "base", "bear"}
                )
            decision_symbols = {d["stock_code"] for d in result.decisions}
            self.assertEqual(
                decision_symbols, {m["stock_code"] for m in members}
            )
            self.assertNotIn("000001.SZ", decision_symbols)
            for decision in result.decisions:
                self.assertNotEqual(decision["status"], "BUY")
            self.assertFalse(
                any("Fake" in s.get("module", "") for s in sources.values())
            )

    def test_invalid_future_evidence_rejected_before_decision(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            market = MockMarketRepository()
            tracking = RealTrackingRunner(work_root=tmp_path, market=market)
            tracked = tracking.run_tracking(
                as_of="2024-11-04",
                snapshot_id="snap-evil",
                symbols=["300750.SZ"],
                task_id="evil",
            )
            reports = [
                dict(r) for r in tracked["opinions"] if r["stock_code"] == "300750.SZ"
            ]
            self.assertTrue(reports)
            bad = dict(reports[0])
            bad["evidence"] = [
                {
                    "evidence_id": "px-tool-300750.SZ",
                    "source": "python_indicators",
                    "as_of_or_available_at": "2025-01-01",
                    "event_time": "2025-01-01",
                    "summary": "future leak",
                }
            ]
            review = RealEvidenceReviewRunner(market=market)
            reviewed = review.review(
                as_of="2024-11-04",
                snapshot_id="snap-evil",
                opinions=[bad] + reports[1:],
            )
            joined = " ".join(reviewed["rejection_reasons"])
            self.assertTrue(
                "CHK_FUTURE_INFO" in joined or "CHK_DATA_TIME" in joined,
                reviewed["rejection_reasons"],
            )
            effective_agents = {
                str(r.get("agent_type"))
                for r in reviewed["per_symbol"]["300750.SZ"]["effective"]
            }
            self.assertNotIn(str(bad.get("agent_type")), effective_agents)
            self.assertTrue(reviewed["per_symbol"]["300750.SZ"]["review_recommended"])


class TestGR004DefaultUniverse(unittest.TestCase):
    def test_empty_pool_tracking_has_no_research_or_decisions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = V2CompositionRoot().run(
                V2RunContext(
                    mode="tracking",
                    as_of="2024-11-04",
                    output_dir=tmp,
                    data_identity="mock",
                )
            )
            self.assertTrue(result.ok, result.error)
            self.assertEqual(result.payload["opinions"], [])
            self.assertEqual(result.payload["forecasts"], [])
            self.assertEqual(result.decisions, [])
            source = result.payload["research_sources"][0]
            self.assertEqual(source["symbols"], [])
            self.assertFalse(source["explicit_symbols_used"])

    def test_explicit_symbols_still_researched(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = V2CompositionRoot().run(
                V2RunContext(
                    mode="tracking",
                    as_of="2024-11-04",
                    output_dir=tmp,
                    data_identity="mock",
                    symbols=("000001.SZ",),
                )
            )
            self.assertTrue(result.ok, result.error)
            self.assertEqual(len(result.payload["opinions"]), 4)
            self.assertEqual(
                [d["stock_code"] for d in result.decisions], ["000001.SZ"]
            )
            self.assertTrue(
                result.payload["research_sources"][0]["explicit_symbols_used"]
            )


class TestGR005FutureThesisEvidence(unittest.TestCase):
    def test_future_counter_evidence_rejected(self) -> None:
        from src.research.industry.thesis import ThesisBuilder
        from src.research.industry.company_research import (
            CompanyCandidate,
            RoleEvidence,
        )
        from src.research.industry.skeptic import SkepticReport
        from src.research.industry.watchlist_constants import (
            AssociationStrength,
            SKEPTIC_CLUE_KEYS,
        )
        from src.research.contracts import IndustryRole

        candidate = CompanyCandidate(
            stock_code="300750.SZ",
            industry="lithium-battery",
            roles=(
                RoleEvidence(
                    role=IndustryRole.PRODUCER, evidence_refs=("ev-main",)
                ),
            ),
            association_strength=AssociationStrength.STRONG,
            dimensions={"main_business_link": {"value": "cell"}},
            evidence_refs=("ev-main",),
            snapshot_id="snap-gr5",
            as_of="2024-11-04",
            data_identity="mock",
        )
        clues = {k: {"status": "not_found"} for k in SKEPTIC_CLUE_KEYS}
        skeptic = SkepticReport(
            stock_code="300750.SZ",
            snapshot_id="snap-gr5",
            clues=clues,
            counter_evidence=(
                {
                    "evidence_id": "ce-future",
                    "source": "mock",
                    "as_of_or_available_at": "2026-11-16",
                    "summary": "future leak",
                },
                {
                    "evidence_id": "ce-ok",
                    "source": "mock",
                    "as_of_or_available_at": "2024-10-01",
                    "summary": "valid",
                },
            ),
        )
        bundle = ThesisBuilder().merge(candidate, skeptic, horizon_trading_days=60)
        counter_ids = {
            str(e.get("evidence_id")) for e in bundle.thesis.counter_evidence
        }
        self.assertNotIn("ce-future", counter_ids)
        self.assertIn("ce-ok", counter_ids)
        self.assertEqual(
            [e["evidence_id"] for e in bundle.rejected_evidence], ["ce-future"]
        )
        self.assertEqual(
            bundle.rejected_evidence[0]["invalid_reason"], "future_information"
        )

    def test_mock_skeptic_uses_candidate_as_of(self) -> None:
        market = MockMarketRepository()
        tracking = RealTrackingRunner(work_root=Path(tempfile.mkdtemp()), market=market)
        tracked = tracking.run_tracking(
            as_of="2024-11-04",
            snapshot_id="snap-gr5",
            symbols=["300750.SZ"],
            task_id="gr5",
        )
        self.assertTrue(tracked["opinions"])
        self.assertFalse(
            any("2026-11-16" in json.dumps(o) for o in tracked["opinions"])
        )


class TestGR006Identity(unittest.TestCase):
    def test_real_request_downgraded_with_mock_boundary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = V2CompositionRoot().run(
                V2RunContext(
                    mode="both",
                    as_of="2024-11-04",
                    output_dir=tmp,
                    data_identity="real",
                )
            )
            self.assertTrue(result.ok, result.error)
            self.assertEqual(result.payload["data_identity"], "mock")
            self.assertEqual(
                result.payload["extra"]["requested_data_identity"], "real"
            )
            self.assertIn(
                "real_requested_but_external_boundary_mock", result.limitations
            )


class TestGR008ForecastError(unittest.TestCase):
    def test_derive_predicted_mid_from_numeric_scenarios(self) -> None:
        from src.research.evaluation.forecast_mid import (
            derive_predicted_downside,
            derive_predicted_mid,
        )

        forecast = {
            "scenarios": [
                {"kind": "UPSIDE", "return_range": "0.02~0.08"},
                {"kind": "RANGE", "return_range": "-0.01~0.03"},
                {"kind": "DOWNSIDE", "return_range": "-0.08~-0.02"},
            ]
        }
        self.assertAlmostEqual(derive_predicted_mid(forecast), 0.01)
        self.assertAlmostEqual(derive_predicted_downside(forecast), 0.08)
        self.assertIsNone(derive_predicted_mid({"scenarios": []}))


class TestGR009ProductionArchive(unittest.TestCase):
    def test_both_archives_predictions_and_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            round1 = V2CompositionRoot().run(
                V2RunContext(
                    mode="both",
                    as_of="2024-11-04",
                    output_dir=tmp,
                    data_identity="mock",
                    task_id="gr9-both",
                )
            )
            self.assertTrue(round1.ok, round1.error)
            archive = round1.payload["extra"]["prediction_archive"]
            self.assertEqual(archive["count"], 2)
            store = ForecastArchiveStore(
                Path(tmp) / "v2_work" / "forecast_archive.db"
            )
            records = store.list_all()
            self.assertEqual(len(records), 2)
            for record in records:
                self.assertEqual(record.status, "pending")
                self.assertTrue(record.snapshot_id)
                self.assertTrue(record.industry_thesis_ref)
                self.assertNotEqual(
                    record.industry_thesis_ref, "thesis-unspecified"
                )
                self.assertEqual(len(record.agent_reports), 4)
                self.assertTrue(
                    all(a.get("report_ref") for a in record.agent_reports)
                )
                self.assertTrue(record.forecast.get("scenarios"))
                self.assertIn(record.decision_status, {"REVIEW_REQUIRED", "OBSERVE"})
                self.assertIsNotNone(record.predicted_mid)
                self.assertTrue(record.is_mock)
            # 同 task/as_of 重跑：幂等，不重复建档
            round2 = V2CompositionRoot().run(
                V2RunContext(
                    mode="both",
                    as_of="2024-11-04",
                    output_dir=tmp,
                    data_identity="mock",
                    task_id="gr9-both",
                )
            )
            self.assertTrue(round2.ok, round2.error)
            self.assertEqual(
                len(ForecastArchiveStore(
                    Path(tmp) / "v2_work" / "forecast_archive.db"
                ).list_all()),
                2,
            )

    def test_tick_archives_and_later_settles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            first = run_production_tick(
                output_dir=tmp_path / "tick1",
                work_root=tmp_path / "work",
                state_dir=tmp_path / "state",
                as_of="2024-11-04",
            )
            self.assertTrue(first.ok, first.error)
            self.assertEqual(first.prediction_archive["count"], 2)
            self.assertEqual(
                {d["stock_code"] for d in first.production_decisions},
                {"300750.SZ", "002594.SZ"},
            )
            db = tmp_path / "work" / "forecast_archive.db"
            records = ForecastArchiveStore(db).list_all()
            self.assertEqual(len(records), 2)
            self.assertTrue(all(r.status == "pending" for r in records))
            # 同日重复 tick：同一 daily-tracking 幂等键，不重复建档
            again = run_production_tick(
                output_dir=tmp_path / "tick1b",
                work_root=tmp_path / "work",
                state_dir=tmp_path / "state",
                as_of="2024-11-04",
            )
            self.assertTrue(again.ok, again.error)
            self.assertEqual(len(ForecastArchiveStore(db).list_all()), 2)
            # 后续 tick 结算到期记录，并归档当日新预测
            later = run_production_tick(
                output_dir=tmp_path / "tick2",
                work_root=tmp_path / "work",
                state_dir=tmp_path / "state",
                as_of="2024-11-15",
                price_source="mock",
            )
            self.assertTrue(later.ok, later.error)
            settled = [
                r for r in later.settlement_records if r["status"] == "settled"
            ]
            self.assertEqual(
                {r["symbol"] for r in settled}, {"300750.SZ", "002594.SZ"}
            )
            for row in settled:
                self.assertIsInstance(row["actual_return"], float)
                self.assertIsInstance(row["forecast_error"], float)
            self.assertEqual(later.prediction_archive["count"], 2)


class TestGR002RealSettlement(unittest.TestCase):
    def test_e2e_archives_and_settles_with_numbers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = MockE2EDemo().run(
                output_dir=tmp,
                as_of="2024-01-02",
                task_id="gr2-e2e",
                settle_as_of="2024-01-09",
            )
            self.assertTrue(result.ok, result.error)
            summary = json.loads(
                (Path(tmp) / "v2_mock_e2e_summary.json").read_text(encoding="utf-8")
            )
            self.assertTrue(summary["archive_records"])
            for record in summary["archive_records"]:
                self.assertEqual(record["status"], STATUS_SETTLED)
                self.assertIsInstance(record["actual_return"], float)
                self.assertIsInstance(record["mfe"], float)
                self.assertIsInstance(record["mae"], float)
                # GR-008：三情景给出数值区间，predicted_mid 可复算
                self.assertIsInstance(record["forecast_error"], float)
                self.assertIsNotNone(record["settled_at"])
                self.assertTrue(record["industry_thesis_ref"])
                self.assertNotEqual(
                    record["industry_thesis_ref"], "thesis-unspecified"
                )
                self.assertTrue(
                    all(a.get("report_ref") for a in record["agent_reports"])
                )
            settle_meta = json.loads(
                (Path(tmp) / "mock_settlement.json").read_text(encoding="utf-8")
            )
            self.assertTrue(settle_meta["changed"])
            self.assertIn("SettlementService", settle_meta["module"])

    def test_mock_price_never_settles_real_record(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db = tmp_path / "archive.db"
            store = ForecastArchiveStore(db)
            reg = ForwardValidationService(store).register_prediction(
                task_id="t-real",
                symbol="000001.SZ",
                as_of="2024-01-02",
                generated_at="2024-01-02T15:00:00",
                snapshot_id="snap-real",
                decision_status="OBSERVE",
                forecast=_forecast(),
                agent_reports=_agents(),
                result_label=RESULT_LABEL_REAL_FORWARD,
                industry_thesis_ref="thesis-000001.SZ-demo",
                claim_real_success=True,
            )
            self.assertTrue(reg.ok, reg.error)
            from src.research.assembly import seed_mock_settlement_prices

            port = seed_mock_settlement_prices(
                store, MockMarketRepository(), as_of="2024-01-09"
            )
            service = SettlementService(store, port)
            service.settle_due("2024-01-09")
            record = store.get(reg.prediction_id)
            self.assertEqual(record.status, STATUS_AWAITING)
            self.assertIsNone(record.actual_return)
            self.assertFalse(record.is_mock)

    def test_forward_settle_awaiting_then_settled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db = tmp_path / "archive.db"
            store = ForecastArchiveStore(db)
            prices = DictPriceSeriesPort()
            service = ForwardValidationService(
                store, SettlementService(store, prices)
            )
            reg = service.register_prediction(
                task_id="t-gr2",
                symbol="000001.SZ",
                as_of="2024-01-02",
                generated_at="2024-01-02T15:00:00",
                snapshot_id="snap-gr2",
                decision_status="OBSERVE",
                forecast=_forecast(),
                agent_reports=_agents(),
                result_label=RESULT_LABEL_MOCK,
                market_state=MarketStateSnapshot.missing("2024-01-02"),
                industry_thesis_ref="thesis-000001.SZ-demo",
            )
            self.assertTrue(reg.ok, reg.error)
            record = store.get(reg.prediction_id)
            self.assertEqual(record.status, "pending")
            early = service.settle_record(
                reg.prediction_id, as_of="2024-01-03"
            )
            self.assertIn(early.status, {STATUS_AWAITING, "pending"})
            self.assertIsNotNone(early.recovery)
            due = record.due_trading_day
            cursor = "2024-01-02"
            while cursor <= due:
                close = 10.0 + (int(cursor[-2:]) % 5) * 0.1
                prices.put(
                    "000001.SZ",
                    OhlcBar(
                        date=cursor,
                        open=close,
                        high=close * 1.01,
                        low=close * 0.99,
                        close=close,
                    ),
                )
                if cursor == due:
                    break
                cursor = add_trading_days(cursor, 1)
            settled = service.settle_record(reg.prediction_id, as_of=due)
            self.assertEqual(settled.status, STATUS_SETTLED)
            updated = store.get(reg.prediction_id)
            self.assertIsNotNone(updated.actual_return)
            self.assertIsNotNone(updated.mfe)
            self.assertIsNotNone(updated.mae)


class TestGR003ProductionTick(unittest.TestCase):
    def test_tick_runs_real_workflows_and_persists_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            (tmp_path / "events.json").write_text(
                json.dumps(
                    {
                        "events": [
                            {
                                "event_type": "announcement",
                                "symbol": "300750.SZ",
                                "as_of": "2024-01-03",
                                "event_id": "evt-1",
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            (tmp_path / "vp.json").write_text(
                json.dumps(
                    {
                        "bars": [
                            {
                                "symbol": "300750.SZ",
                                "as_of": "2024-01-03",
                                "close_return_pct": -8.0,
                                "volume_ratio": 3.2,
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            kwargs = {
                "output_dir": tmp_path / "out",
                "work_root": tmp_path / "work",
                "state_dir": tmp_path / "state",
                "as_of": "2024-01-03",
                "events_file": tmp_path / "events.json",
                "volume_price_file": tmp_path / "vp.json",
            }
            first = run_production_tick(**kwargs)
            self.assertTrue(first.ok, first.error)
            triggers = {a["trigger"] for a in first.summary["actions"]}
            for expected in (
                "weekly_industry_scan",
                "daily_tracking",
                "daily_forecast_settlement",
                "event_research",
                "extra_analysis",
                "conflict_review",
            ):
                self.assertIn(expected, triggers)
            state = json.loads(
                (tmp_path / "state" / "trigger_state.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertTrue(state["last_industry_scan_at"])
            self.assertTrue(state["last_tracking_at"])
            self.assertTrue(state["last_settlement_at"])
            audit = (tmp_path / "state" / "triggers_audit.jsonl").read_text(
                encoding="utf-8"
            )
            self.assertIn("weekly_industry_scan", audit)
            self.assertIn("result_ref", audit)
            second = run_production_tick(**kwargs)
            self.assertTrue(second.ok, second.error)
            statuses = {
                (a.get("trigger"), a.get("status")) for a in second.summary["actions"]
            }
            self.assertIn(("event_research", "deduped"), statuses)
            # as_of 边界：事件晚于 research_as_of 被拒绝（受控重放）
            replay = run_production_tick(
                output_dir=tmp_path / "out_replay",
                work_root=tmp_path / "work_replay",
                state_dir=tmp_path / "state_replay",
                as_of="2024-01-03",
                research_as_of="2024-01-01",
                events_file=tmp_path / "events.json",
            )
            self.assertTrue(replay.ok, replay.error)
            self.assertTrue(replay.summary["rejected"])
            self.assertEqual(
                replay.summary["rejected"][0]["reason"], "as_of_out_of_bounds"
            )


if __name__ == "__main__":
    unittest.main()
