# -*- coding: utf-8 -*-
"""R-009 EvidenceValidator 场景：SC-V-01～08、SC-T-*、CHECK-04。"""

from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from src.research.contracts import Direction, ResearchReport
from src.research.evidence import (
    CHK_EVIDENCE_EXISTS,
    CHK_FUTURE_INFO,
    CHK_SCHEMA,
    CHK_SOURCE,
    CHK_TASK_STATUS,
    DictSnapshotContext,
    EvidenceValidator,
    OpinionMerger,
    REASON_AGENT_CONFLICT,
    REASON_CRITICAL_DATA_MISSING,
    REASON_TASK_FAILED,
)

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "evidence"
AS_OF = "2024-06-10"
STOCK = "600000.SH"
SNAP = "snap-mock-001"
EV_IDS = {"ev-price-1", "ev-event-1", "ev-flow-1", "ev-risk-1", "ev-extra-1"}


def _ev(eid: str, *, source="mock_snapshot", available=AS_OF, event_time=AS_OF, **extra):
    item = {
        "evidence_id": eid,
        "id": eid,
        "source": source,
        "as_of_or_available_at": available,
        "schema": "research.evidence.v1",
        "summary": f"summary-{eid}",
        "payload": {"event_time": event_time, "published_at": event_time},
        "origin": extra.pop("origin", "snapshot"),
        "_meta": {"mock": True},
    }
    item.update(extra)
    return item


def _report(
    agent: str,
    *,
    direction=Direction.NEUTRAL.value,
    status="SUCCESS",
    task_id=None,
    evidence=None,
    missing=None,
    risk_flags=None,
    conclusion=None,
    **overrides,
):
    tid = task_id or f"task-{agent.lower()}"
    eid = f"ev-{agent.lower()}-1"
    payload = {
        "schema": "research.research_report.v1",
        "task_id": tid,
        "agent_type": agent,
        "stock_code": STOCK,
        "as_of": AS_OF,
        "status": status,
        "horizon_days": 5,
        "direction": direction,
        "conclusion": conclusion or f"{agent} view",
        "positive_drivers": [f"{agent}-pos"],
        "negative_drivers": [],
        "evidence": evidence if evidence is not None else [_ev(eid)],
        "risk_flags": list(risk_flags or []),
        "missing_information": list(missing or []),
        "invalidation_conditions": [],
        "_meta": {"mock": True, "snapshot_id": SNAP},
    }
    if direction == Direction.UNCERTAIN.value and not payload["missing_information"]:
        payload["missing_information"] = ["insufficient_information"]
    payload.update(overrides)
    return payload


def _ctx(extra_ids=None, trading_days=60):
    ids = set(EV_IDS)
    if extra_ids:
        ids |= set(extra_ids)
    return DictSnapshotContext(
        evidence_ids=ids,
        trading_days_by_symbol={STOCK: trading_days},
        min_trading_days=60,
        snapshot_id=SNAP,
    )


def _check_codes(outcome, code, status=None):
    hits = [c for c in outcome.checks if c.code == code]
    if status is not None:
        hits = [c for c in hits if c.status == status]
    return hits


class TestEvidenceValidator(unittest.TestCase):
    def setUp(self):
        self.validator = EvidenceValidator()
        self.merger = OpinionMerger()
        FIXTURE_DIR.mkdir(parents=True, exist_ok=True)

    def test_sc_v01_schema_illegal(self):
        """SC-V-01：缺 task_id / 非法 direction → CHK_SCHEMA FAIL，不入有效输入。"""
        bad = _report("PRICE", direction="SIDEWAYS")
        bad.pop("task_id")
        result = self.validator.validate([bad], _ctx())
        self.assertEqual(len(result.effective_decision_input), 0)
        self.assertTrue(_check_codes(result.outcomes[0], CHK_SCHEMA, "FAIL"))
        self.assertTrue(result.rejection_reasons)
        self.assertTrue(result.gaps_evaluated)

    def test_sc_v02_task_failure_statuses(self):
        """SC-V-02：FAILURE/TIMEOUT/CANCELLED 及非法 FAILED。"""
        for st in ("FAILURE", "TIMEOUT", "CANCELLED"):
            with self.subTest(status=st):
                rep = _report("PRICE", status=st, direction=Direction.NEUTRAL.value)
                result = self.validator.validate([rep], _ctx())
                self.assertEqual(len(result.effective_decision_input), 0)
                self.assertTrue(_check_codes(result.outcomes[0], CHK_TASK_STATUS, "FAIL"))
                self.assertEqual(result.outcomes[0].task_id, "task-price")
                self.assertEqual(result.outcomes[0].stock_code, STOCK)
                self.assertEqual(result.outcomes[0].snapshot_id, SNAP)
                codes = [c for s in result.review_signals for c in s.reason_codes]
                self.assertIn(REASON_TASK_FAILED, codes)

        illegal = _report("PRICE", status="FAILED")
        result = self.validator.validate([illegal], _ctx())
        self.assertEqual(len(result.effective_decision_input), 0)
        self.assertTrue(
            _check_codes(result.outcomes[0], CHK_TASK_STATUS, "FAIL")
            or _check_codes(result.outcomes[0], CHK_SCHEMA, "FAIL")
        )

    def test_sc_v03_evidence_missing(self):
        """SC-V-03：evidence_ref 悬空。"""
        rep = _report(
            "PRICE",
            evidence=[_ev("ev-not-exists")],
        )
        result = self.validator.validate([rep], _ctx())
        self.assertEqual(len(result.effective_decision_input), 0)
        self.assertTrue(_check_codes(result.outcomes[0], CHK_EVIDENCE_EXISTS, "FAIL"))

    def test_sc_v04_future_info_variants(self):
        """SC-V-04：可得时间越界 / 事件时间越界 / 缺可得时间 / 别名 available_at。"""
        # 仅可得时间越界
        r1 = _report(
            "PRICE",
            evidence=[_ev("ev-price-1", available="2024-06-20", event_time=AS_OF)],
        )
        out1 = self.validator.validate([r1], _ctx())
        self.assertEqual(len(out1.effective_decision_input), 0)
        self.assertTrue(_check_codes(out1.outcomes[0], CHK_FUTURE_INFO, "FAIL"))

        # 仅事件时间越界
        r2 = _report(
            "EVENT",
            evidence=[_ev("ev-event-1", available=AS_OF, event_time="2024-07-01")],
        )
        out2 = self.validator.validate([r2], _ctx())
        self.assertEqual(len(out2.effective_decision_input), 0)
        self.assertTrue(_check_codes(out2.outcomes[0], CHK_FUTURE_INFO, "FAIL"))

        # 缺可得时间
        ev = _ev("ev-flow-1")
        ev.pop("as_of_or_available_at")
        r3 = _report("FLOW", evidence=[ev])
        out3 = self.validator.validate([r3], _ctx())
        self.assertEqual(len(out3.effective_decision_input), 0)
        miss = [c for c in out3.outcomes[0].checks if c.status == "MISSING"]
        self.assertTrue(miss)

        # 别名 available_at
        ev4 = _ev("ev-risk-1")
        ev4.pop("as_of_or_available_at")
        ev4["available_at"] = AS_OF
        r4 = _report("RISK", evidence=[ev4])
        out4 = self.validator.validate([r4], _ctx())
        self.assertEqual(len(out4.effective_decision_input), 1)

    def test_sc_v05_agent_conflict(self):
        """SC-V-05：PRICE BULLISH vs RISK BEARISH → contradictions + AGENT_CONFLICT。"""
        price = _report(
            "PRICE",
            direction=Direction.BULLISH.value,
            evidence=[_ev("ev-price-1")],
        )
        risk = _report(
            "RISK",
            direction=Direction.BEARISH.value,
            evidence=[_ev("ev-risk-1")],
        )
        event = _report("EVENT", evidence=[_ev("ev-event-1")])
        flow = _report("FLOW", evidence=[_ev("ev-flow-1")])
        result = self.validator.validate([price, event, flow, risk], _ctx())
        self.assertTrue(result.contradictions)
        codes = [c for s in result.review_signals for c in s.reason_codes]
        self.assertIn(REASON_AGENT_CONFLICT, codes)
        # 矛盾不自动清空有效意见
        self.assertGreaterEqual(len(result.effective_decision_input), 2)

    def test_sc_v06_critical_gap(self):
        """SC-V-06：missing 含行情不足；必需角色失败。"""
        rep = _report(
            "PRICE",
            missing=["行情不足", "细节注释"],
            evidence=[_ev("ev-price-1")],
        )
        result = self.validator.validate([rep], _ctx())
        self.assertTrue(result.critical_gaps)
        self.assertTrue(result.gaps_evaluated)
        self.assertNotEqual(result.critical_gaps, [])
        codes = [c for s in result.review_signals for c in s.reason_codes]
        self.assertIn(REASON_CRITICAL_DATA_MISSING, codes)

        # 必需角色失败
        failed = _report("EVENT", status="FAILURE")
        others = [
            _report("PRICE", evidence=[_ev("ev-price-1")]),
            failed,
            _report("FLOW", evidence=[_ev("ev-flow-1")]),
            _report("RISK", evidence=[_ev("ev-risk-1")]),
        ]
        result2 = self.validator.validate(others, _ctx())
        self.assertTrue(any("EVENT" in g for g in result2.critical_gaps))

    def test_sc_v07_partial_invalid_keeps_valid(self):
        """SC-V-07：1 条 Schema 失败、3 条合法 → 仅 3 条进入 merge。"""
        bad = _report("PRICE")
        bad.pop("task_id")
        good = [
            _report("EVENT", evidence=[_ev("ev-event-1")]),
            _report("FLOW", evidence=[_ev("ev-flow-1")]),
            _report("RISK", evidence=[_ev("ev-risk-1")]),
        ]
        result = self.validator.validate([bad] + good, _ctx())
        self.assertEqual(len(result.effective_decision_input), 3)
        self.assertTrue(result.rejection_reasons)
        merged = self.merger.merge(result.effective_decision_input, result)
        self.assertEqual(len(merged.agent_opinions), 3)

    def test_sc_v08_source_empty(self):
        """SC-V-08：Evidence.source 空 → CHK_SOURCE FAIL。"""
        rep = _report("PRICE", evidence=[_ev("ev-price-1", source="")])
        result = self.validator.validate([rep], _ctx())
        self.assertEqual(len(result.effective_decision_input), 0)
        self.assertTrue(_check_codes(result.outcomes[0], CHK_SOURCE, "FAIL"))

    def test_sc_t02_legitimate_four_agents(self):
        """SC-T-02：四角色 SUCCESS、无矛盾、无关键缺口。"""
        reports = [
            _report("PRICE", evidence=[_ev("ev-price-1", origin="python_tool", source="python_tool.price")]),
            _report("EVENT", evidence=[_ev("ev-event-1")]),
            _report("FLOW", evidence=[_ev("ev-flow-1")]),
            _report("RISK", evidence=[_ev("ev-risk-1")], risk_flags=["监控波动"]),
        ]
        # write fixture
        FIXTURE_DIR.joinpath("legitimate_four.json").write_text(
            json.dumps({"_meta": {"mock": True}, "reports": reports}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        result = self.validator.validate(reports, _ctx())
        self.assertEqual(len(result.effective_decision_input), 4)
        self.assertTrue(all(o.overall_valid for o in result.outcomes))
        self.assertFalse(result.contradictions)
        # 无关键缺口误触发：允许空 gaps
        self.assertEqual(result.critical_gaps, [])
        forecast = {
            "scenarios": [
                {
                    "kind": "UPSIDE",
                    "conditions": "c",
                    "return_range": "+1~3%",
                    "subjective_probability": 0.3,
                },
                {"kind": "RANGE", "conditions": "c", "return_range": "0~1%"},
                {"kind": "DOWNSIDE", "conditions": "c", "return_range": "-3~0%"},
            ]
        }
        merged = self.merger.merge(result.effective_decision_input, result, forecasts=[forecast])
        self.assertEqual(len(merged.agent_opinions), 4)
        self.assertFalse(merged.review_recommended)
        self.assertTrue(merged.forecast_hypotheses)
        self.assertTrue(any(h.get("uncalibrated") for h in merged.forecast_hypotheses if h.get("subjective_probability") is not None))

    def test_research_report_typed_input(self):
        """真实 ResearchReport 对象可走校验入口。"""
        data = _report("PRICE", evidence=[_ev("ev-price-1")])
        meta = data.pop("_meta")
        rr = ResearchReport.from_dict(data)
        result = self.validator.validate([rr], _ctx())
        # from_dict 路径无 _meta.snapshot_id；DictSnapshotContext 回填
        self.assertEqual(len(result.effective_decision_input), 1)
        self.assertEqual(result.outcomes[0].snapshot_id, SNAP)
        _ = meta


class TestOpinionMerger(unittest.TestCase):
    def setUp(self):
        self.validator = EvidenceValidator()
        self.merger = OpinionMerger()

    def _valid_four(self, directions=None):
        directions = directions or {
            "PRICE": Direction.BULLISH.value,
            "EVENT": Direction.BULLISH.value,
            "FLOW": Direction.BULLISH.value,
            "RISK": Direction.NEUTRAL.value,
        }
        reports = [
            _report(
                a,
                direction=directions[a],
                evidence=[
                    _ev(
                        f"ev-{a.lower()}-1",
                        origin="python_tool" if a == "PRICE" else "snapshot",
                        source="python_tool.price" if a == "PRICE" else "mock_snapshot",
                    )
                ],
                risk_flags=["波动风险"] if a == "RISK" else [],
                conclusion=f"{a} conclusion",
            )
            for a in ("PRICE", "EVENT", "FLOW", "RISK")
        ]
        return self.validator.validate(reports, _ctx())

    def test_sc_m01_majority_no_buy(self):
        """SC-M-01：3×BULLISH+1×NEUTRAL → 保留独立观点；无买入字段。"""
        result = self._valid_four()
        merged = self.merger.merge(result.effective_decision_input, result)
        self.assertEqual(len(merged.agent_opinions), 4)
        plain = merged.to_dict()
        for banned in ("buy_recommendation", "majority_buy", "trade_action", "composite_score", "score_sum"):
            self.assertNotIn(banned, plain)
        self.assertFalse(hasattr(merged, "buy_recommendation"))

    def test_sc_m02_four_buckets(self):
        """SC-M-02：四类分组均有条目且不混桶。"""
        result = self._valid_four()
        forecast = {
            "scenarios": [
                {"kind": "UPSIDE", "conditions": "up", "return_range": "+2%", "subjective_probability": 0.2},
                {"kind": "RANGE", "conditions": "mid", "return_range": "0%"},
                {"kind": "DOWNSIDE", "conditions": "down", "return_range": "-2%"},
            ]
        }
        merged = self.merger.merge(
            result.effective_decision_input, result, forecasts=[forecast]
        )
        self.assertTrue(merged.verified_facts)
        self.assertTrue(merged.agent_reasoning)
        self.assertTrue(merged.forecast_hypotheses)
        self.assertTrue(merged.risk_constraints)
        # 推理不进 facts：facts 条目不含 conclusion 全文作为唯一来源混桶检查
        fact_texts = {f.get("summary") for f in merged.verified_facts}
        self.assertNotIn("PRICE conclusion", fact_texts)

    def test_sc_m03_ignore_agent_scores(self):
        """SC-M-03：输入带 agent_scores → 不生成综合分 / 无 BUY。"""
        result = self._valid_four()
        reports = copy.deepcopy(list(result.effective_decision_input))
        for r in reports:
            r["agent_scores"] = {"PRICE": 0.9, "EVENT": 0.8}
            r["composite_score"] = 1.7
        # pop before merge path handles ignore; ensure no raise on ignore
        for r in reports:
            r.pop("composite_score", None)  # 顶层禁字段若保留会在校验阶段拒绝；合并忽略 scores
        merged = self.merger.merge(reports, result)
        plain = merged.to_dict()
        self.assertNotIn("composite_score", plain)
        self.assertNotIn("score_sum", plain)
        self.assertNotIn("buy_recommendation", plain)
        blob = json.dumps(plain, ensure_ascii=False)
        self.assertNotIn("majority_buy", blob)


class TestEvidenceAutomationChecklist(unittest.TestCase):
    """SC-T-01：每类至少 1 测试（汇总发现）。"""

    def test_sc_t01_checklist_modules_importable(self):
        from src.research.evidence import EvidenceValidator, OpinionMerger

        self.assertTrue(callable(EvidenceValidator().validate))
        self.assertTrue(callable(OpinionMerger().merge))


if __name__ == "__main__":
    unittest.main()
