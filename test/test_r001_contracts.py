# -*- coding: utf-8 -*-
"""R-001 AC-01～04 Schema / 适配 / 命名空间隔离定向测试。"""

from __future__ import annotations

import unittest

from src.agents._result import AgentRunResult
from src.research.contracts import (
    AgentResult,
    AgentResultStatus,
    AgentTask,
    Decision,
    DecisionStatus,
    Direction,
    Evidence,
    ForecastReport,
    ForecastScenario,
    ForecastScenarioKind,
    IndustryRole,
    IndustryThesis,
    PredictionArchivePort,
    ResearchReport,
    SchemaValidationError,
    StockCandidate,
    adapt_agent_run_result,
    reject_stdout_only_success,
)
from src.research.contracts.validation import validate_payload


class TestAgentTaskResult(unittest.TestCase):
    """SC-01a～e"""

    def _task(self) -> AgentTask:
        return AgentTask(
            task_id="t-1",
            role="price",
            as_of="2026-11-16T09:30:00+08:00",
            snapshot_id="snap-1",
            output_dir="/tmp/task-t-1",
            stock_code="600519.SH",
            agent_type="price",
            snapshot_ref="snap-1",
        )

    def test_sc01a_roundtrip_success(self):
        task = self._task()
        restored = AgentTask.from_json(task.to_json())
        self.assertEqual(restored.to_dict(), task.to_dict())

        result = AgentResult(
            task_id="t-1",
            status=AgentResultStatus.SUCCESS,
            as_of=task.as_of,
            payload_ref="file://out/result.json",
            payload={"ok": True},
            session_id="sess-1",
            returncode=0,
        )
        again = AgentResult.from_json(result.to_json())
        self.assertEqual(again.status, AgentResultStatus.SUCCESS)
        self.assertEqual(again.to_dict(), result.to_dict())

    def test_sc01b_failure_timeout_cancelled(self):
        for status in (
            AgentResultStatus.FAILURE,
            AgentResultStatus.TIMEOUT,
            AgentResultStatus.CANCELLED,
        ):
            result = AgentResult(
                task_id="t-1",
                status=status,
                as_of="2026-11-16T09:30:00+08:00",
                error_message=f"diag-{status.value}",
            )
            data = result.to_dict()
            self.assertEqual(data["status"], status.value)
            self.assertTrue(data["error_message"])

    def test_sc01c_missing_field_and_bad_enum(self):
        with self.assertRaises(SchemaValidationError):
            AgentTask.from_dict(
                {
                    "schema": "research.agent_task.v1",
                    "role": "price",
                    "as_of": "2026-11-16T09:30:00+08:00",
                    "snapshot_id": "snap-1",
                    "output_dir": "/tmp/x",
                }
            )
        with self.assertRaises(SchemaValidationError):
            validate_payload(
                "agent_result",
                {
                    "schema": "research.agent_result.v1",
                    "task_id": "t-1",
                    "status": "NOT_A_STATUS",
                    "as_of": "2026-11-16T09:30:00+08:00",
                    "error_message": "x",
                },
            )

    def test_sc01d_adapt_agent_run_result(self):
        ok = AgentRunResult(text="hello", session_id="s1", returncode=0, error=None)
        adapted_ok = adapt_agent_run_result(
            ok,
            task_id="t-1",
            as_of="2026-11-16T09:30:00+08:00",
            payload_ref="p.json",
        )
        self.assertEqual(adapted_ok.status, AgentResultStatus.SUCCESS)
        self.assertEqual(adapted_ok.session_id, "s1")
        self.assertEqual(adapted_ok.returncode, 0)
        self.assertEqual(adapted_ok.raw_text, "hello")

        bad = AgentRunResult(text="err", session_id="s2", returncode=2, error="boom")
        adapted_bad = adapt_agent_run_result(
            bad,
            task_id="t-1",
            as_of="2026-11-16T09:30:00+08:00",
            payload={"partial": True},
        )
        self.assertEqual(adapted_bad.status, AgentResultStatus.FAILURE)
        self.assertIn("boom", adapted_bad.error_message or "")

    def test_sc01e_stdout_only_not_success(self):
        with self.assertRaises(SchemaValidationError):
            reject_stdout_only_success({"text": "only stdout"})

        legacy = AgentRunResult(text="only", session_id=None, returncode=0)
        adapted = adapt_agent_run_result(
            legacy,
            task_id="t-1",
            as_of="2026-11-16T09:30:00+08:00",
        )
        self.assertEqual(adapted.status, AgentResultStatus.FAILURE)
        self.assertIn("structured payload missing", adapted.error_message or "")

    def test_bug_r001_01_success_requires_structured_payload(self):
        """BUG-R001-01：SUCCESS + 仅 raw_text 必须被 Schema/构造拒绝。"""
        with self.assertRaises(SchemaValidationError):
            AgentResult(
                task_id="t-1",
                status=AgentResultStatus.SUCCESS,
                as_of="2026-11-16T09:30:00+08:00",
                raw_text="hello only",
            )
        with self.assertRaises(SchemaValidationError):
            AgentResult.from_dict(
                {
                    "schema": "research.agent_result.v1",
                    "task_id": "t-1",
                    "status": "SUCCESS",
                    "as_of": "2026-11-16T09:30:00+08:00",
                    "raw_text": "hello only",
                    "payload_ref": None,
                    "payload": None,
                }
            )
        with self.assertRaises(SchemaValidationError):
            reject_stdout_only_success(
                {
                    "status": "SUCCESS",
                    "raw_text": "hello only",
                    "payload_ref": None,
                    "payload": None,
                }
            )
        # 适配器成功路径仍绿
        ok = AgentRunResult(text="hello", session_id="s1", returncode=0)
        adapted = adapt_agent_run_result(
            ok,
            task_id="t-1",
            as_of="2026-11-16T09:30:00+08:00",
            payload_ref="p.json",
        )
        self.assertEqual(adapted.status, AgentResultStatus.SUCCESS)
        self.assertEqual(adapted.to_dict()["payload_ref"], "p.json")


class TestResearchReport(unittest.TestCase):
    """SC-02a～c"""

    def _base(self, **overrides):
        data = {
            "schema": "research.research_report.v1",
            "task_id": "r-1",
            "agent_type": "price",
            "stock_code": "600519.SH",
            "as_of": "2026-11-16T15:00:00+08:00",
            "status": "COMPLETE",
            "horizon_days": 5,
            "direction": "BULLISH",
            "conclusion": "short-term constructive",
            "positive_drivers": ["momentum"],
            "negative_drivers": ["valuation"],
            "evidence": [{"evidence_id": "e1"}],
            "risk_flags": [],
            "missing_information": [],
            "invalidation_conditions": ["break support"],
        }
        data.update(overrides)
        return data

    def test_sc02a_full_roundtrip(self):
        report = ResearchReport.from_dict(self._base())
        again = ResearchReport.from_json(report.to_json())
        self.assertEqual(again.to_dict().keys(), report.to_dict().keys())
        for key in self._base():
            self.assertIn(key, again.to_dict())

    def test_sc02b_uncertain_with_missing(self):
        report = ResearchReport.from_dict(
            self._base(direction="UNCERTAIN", missing_information=["no order data"])
        )
        self.assertEqual(report.direction, Direction.UNCERTAIN)
        self.assertTrue(report.missing_information)

    def test_sc02c_missing_evidence_key_rejected(self):
        data = self._base()
        del data["evidence"]
        with self.assertRaises(SchemaValidationError):
            ResearchReport.from_dict(data)


class TestForecastReport(unittest.TestCase):
    """SC-03a～c"""

    def _scenarios(self):
        return [
            ForecastScenario(
                kind=ForecastScenarioKind.UPSIDE,
                conditions="breakout",
                return_range="3%~8%",
                main_risks=["gap down"],
                rationale="momentum",
                subjective_probability=0.3,
                calibrated=False,
            ),
            ForecastScenario(
                kind=ForecastScenarioKind.RANGE,
                conditions="range-bound",
                return_range="-2%~2%",
                main_risks=["noise"],
                rationale="base",
                subjective_probability=0.5,
                calibrated=False,
            ),
            ForecastScenario(
                kind=ForecastScenarioKind.DOWNSIDE,
                conditions="break support",
                return_range="-8%~-3%",
                main_risks=["liquidity"],
                rationale="risk",
                subjective_probability=0.2,
                calibrated=False,
            ),
        ]

    def test_sc03a_three_scenarios(self):
        report = ForecastReport(
            task_id="f-1",
            stock_code="600519.SH",
            as_of="2026-11-16T15:00:00+08:00",
            horizon_trading_days=5,
            scenarios=self._scenarios(),
        )
        data = report.to_dict()
        self.assertEqual(len(data["scenarios"]), 3)
        kinds = {s["kind"] for s in data["scenarios"]}
        self.assertEqual(kinds, {"UPSIDE", "RANGE", "DOWNSIDE"})

    def test_sc03b_uncalibrated_probability(self):
        report = ForecastReport(
            task_id="f-1",
            stock_code="600519.SH",
            as_of="2026-11-16T15:00:00+08:00",
            horizon_trading_days=5,
            scenarios=self._scenarios(),
        )
        for scenario in report.to_dict()["scenarios"]:
            self.assertFalse(scenario["calibrated"])
            self.assertTrue(scenario["uncalibrated"])

    def test_sc03c_forbidden_composite_score(self):
        data = ForecastReport(
            task_id="f-1",
            stock_code="600519.SH",
            as_of="2026-11-16T15:00:00+08:00",
            horizon_trading_days=5,
            scenarios=self._scenarios(),
        ).to_dict()
        data["composite_score"] = 0.42
        with self.assertRaises(SchemaValidationError):
            validate_payload("forecast_report", data)

    def test_bug_r001_02_triple_upside_rejected(self):
        """BUG-R001-02：三个 UPSIDE 不得冒充涨/震/跌完备。"""
        upside = ForecastScenario(
            kind=ForecastScenarioKind.UPSIDE,
            conditions="x",
            return_range="1%~2%",
            main_risks=["r"],
            rationale="a",
        )
        report = ForecastReport(
            task_id="f-bad",
            stock_code="600519.SH",
            as_of="2026-11-16T15:00:00+08:00",
            horizon_trading_days=5,
            scenarios=[upside, upside, upside],
        )
        with self.assertRaises(SchemaValidationError):
            report.to_dict()
        with self.assertRaises(SchemaValidationError):
            validate_payload(
                "forecast_report",
                {
                    "schema": "research.forecast_report.v1",
                    "task_id": "f-bad",
                    "stock_code": "600519.SH",
                    "as_of": "2026-11-16T15:00:00+08:00",
                    "horizon_trading_days": 5,
                    "scenarios": [upside.to_dict(), upside.to_dict(), upside.to_dict()],
                },
            )


class TestLongHorizonAndDecision(unittest.TestCase):
    """SC-04a～d"""

    def test_sc04a_thesis_and_candidate(self):
        thesis = IndustryThesis(
            thesis_id="th-1",
            industry="白酒",
            logic="demand recovery",
            evidence=[{"evidence_id": "e1", "source": "filing"}],
            counter_evidence=[],
            catalysts=["festival"],
            realization_window="30-120 trading days",
            invalidation_conditions=["policy shock"],
            researched_at="2026-11-16T10:00:00+08:00",
            status="ACTIVE",
        )
        self.assertIn("evidence", thesis.to_dict())

        candidate = StockCandidate(
            stock_code="600519.SH",
            industry="白酒",
            roles=[IndustryRole.PRODUCER, IndustryRole.MIXED],
            logic="brand moat",
            evidence=[{"evidence_id": "e2"}],
            counter_evidence=[{"evidence_id": "c1"}],
            catalysts=["price hike"],
            realization_window="60 trading days",
            invalidation_conditions=["channel inventory"],
            researched_at="2026-11-16T10:00:00+08:00",
            status="WATCH",
            thesis_id="th-1",
        )
        data = candidate.to_dict()
        self.assertEqual(data["schema"], "research.stock_candidate.v1")
        self.assertEqual(set(data["roles"]), {"PRODUCER", "MIXED"})

    def test_sc04b_seven_decision_statuses(self):
        for status in DecisionStatus:
            decision = Decision(
                decision_id=f"d-{status.value}",
                stock_code="600519.SH",
                as_of="2026-11-16T15:00:00+08:00",
                status=status,
                rationale="test",
            )
            self.assertEqual(decision.to_dict()["status"], status.value)

    def test_sc04c_namespace_isolation(self):
        from src.stock.dynamic_stock_selector import StockCandidate as LegacyCandidate

        self.assertIsNot(StockCandidate, LegacyCandidate)
        v2_fields = set(StockCandidate.__dataclass_fields__)
        legacy_fields = set(LegacyCandidate.__dataclass_fields__)
        self.assertIn("score", legacy_fields)
        self.assertNotIn("score", v2_fields)
        self.assertIn("logic", v2_fields)
        self.assertNotIn("logic", legacy_fields)

    def test_sc04d_no_order_fields(self):
        props = Decision(
            decision_id="d-1",
            stock_code="600519.SH",
            as_of="2026-11-16T15:00:00+08:00",
            status=DecisionStatus.OBSERVE,
        ).to_dict()
        forbidden = {"account", "order", "broker", "order_id", "broker_account"}
        self.assertTrue(forbidden.isdisjoint(props.keys()))

    def test_ports_importable(self):
        class _FakeArchive:
            def archive_prediction(self, prediction):
                return "id-1"

            def get_prediction(self, archive_id):
                return None

        self.assertIsInstance(_FakeArchive(), PredictionArchivePort)


class TestEvidence(unittest.TestCase):
    def test_evidence_roundtrip(self):
        evidence = Evidence(
            evidence_id="e-1",
            source="akshare",
            as_of_or_available_at="2026-11-16T09:00:00+08:00",
            payload_ref="snap://e-1",
            summary="ohlcv",
            is_valid=True,
        )
        self.assertEqual(Evidence.from_json(evidence.to_json()).evidence_id, "e-1")


if __name__ == "__main__":
    unittest.main()
