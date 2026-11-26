# -*- coding: utf-8 -*-
"""R-010 DecisionEngine 场景 SC-01～18（L2 unittest）。"""

from __future__ import annotations

import copy
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pandas as pd

from src.research.contracts import DecisionStatus
from src.research.decision import (
    GATE_CRITICAL_GAP,
    GATE_HISTORICAL,
    GATE_MAJOR_RISK,
    SEVEN_STATES,
    DecisionEngine,
    DecisionInput,
    EvidenceBundle,
    FakeHistoricalEdgePort,
    HistoricalEdgeResult,
    PositionView,
    RiskSnapshot,
    ThesisView,
    stricter_position,
    wrap_risk_manager_assess,
)


AS_OF = "2024-06-10"
STOCK = "600000.SH"


def _thesis(valid=True, status="ACTIVE"):
    return ThesisView(
        thesis_valid=valid,
        thesis_id="th-1",
        status=status,
        invalidation_triggered=not valid,
    )


def _evidence(
    *,
    short_edge=True,
    gaps=None,
    conflicts=None,
    direction="neutral",
    major_from_constraints=False,
    review=False,
    refs=None,
):
    return EvidenceBundle(
        has_verified_short_edge=short_edge,
        critical_gaps=list(gaps or []),
        contradictions=list(conflicts or []),
        conflicts=list(conflicts or []),
        review_recommended=review,
        short_term_direction=direction,
        evidence_refs=list(refs or ["ev-1"]),
        major_risk_from_constraints=major_from_constraints,
        verified_facts=[{"evidence_id": "ev-1", "summary": "fact"}] if short_edge else [],
    )


def _buy_ready(**overrides):
    base = dict(
        stock_code=STOCK,
        as_of=AS_OF,
        thesis=_thesis(True),
        evidence=_evidence(short_edge=True),
        position=PositionView(has_position=False),
        risk=RiskSnapshot(risk_level="中等", risk_score=0.4, position_recommendation=0.05),
        tradable=True,
        remaining_budget=0.12,
        max_position_size=0.12,
        major_risk=False,
    )
    base.update(overrides)
    return DecisionInput(**base)


def _holding(**overrides):
    base = dict(
        stock_code=STOCK,
        as_of=AS_OF,
        thesis=_thesis(True),
        evidence=_evidence(short_edge=True, direction="weak"),
        position=PositionView(has_position=True, quantity=100),
        risk=RiskSnapshot(risk_level="中等", risk_score=0.5, position_recommendation=0.05),
        tradable=True,
        remaining_budget=0.12,
        max_position_size=0.12,
        major_risk=False,
    )
    base.update(overrides)
    return DecisionInput(**base)


def _edge_proven(proven=True):
    return FakeHistoricalEdgePort(
        HistoricalEdgeResult(
            advantage_proven=proven,
            sample_size=50 if proven else 0,
            metric_name="mock_edge",
            metric_value=0.1 if proven else None,
            reason="mock",
            is_mock=True,
        )
    )


class TestResearchDecisionEngine(unittest.TestCase):
    def test_sc01_seven_states_covered(self):
        """SC-01：七状态均可产出；含 triggered/veto/evidence_refs。"""
        seen = set()
        cases = [
            (_buy_ready(), _edge_proven(True), DecisionStatus.BUY_CANDIDATE),
            (
                _buy_ready(evidence=_evidence(short_edge=True, gaps=["行情不足"])),
                _edge_proven(True),
                DecisionStatus.REVIEW_REQUIRED,
            ),
            (
                _buy_ready(),
                _edge_proven(False),
                DecisionStatus.OBSERVE,
            ),
            (
                _buy_ready(tradable=False, evidence=_evidence(short_edge=False)),
                None,
                DecisionStatus.NO_ACTION,
            ),
            (
                _holding(risk=RiskSnapshot(risk_level="中等", risk_score=0.5)),
                None,
                DecisionStatus.HOLD,
            ),
            (
                _holding(risk=RiskSnapshot(risk_level="高", risk_score=0.65)),
                None,
                DecisionStatus.REDUCE_CANDIDATE,
            ),
            (
                _holding(risk=RiskSnapshot(risk_level="极高", risk_score=0.85)),
                None,
                DecisionStatus.SELL_CANDIDATE,
            ),
        ]
        for inp, edge_port, expected in cases:
            engine = DecisionEngine(historical_edge_port=edge_port)
            out = engine.decide(inp)
            self.assertEqual(out.decision.status, expected)
            self.assertIn(out.decision.status.value, SEVEN_STATES)
            self.assertTrue(out.triggered_rules or out.veto_rules)
            self.assertTrue(out.decision.evidence_refs)
            seen.add(out.decision.status.value)
        self.assertEqual(seen, SEVEN_STATES)

    def test_sc02_all_gates_pass_buy(self):
        """SC-02：六门禁+历史优势 → BUY_CANDIDATE；veto 空。"""
        engine = DecisionEngine(historical_edge_port=_edge_proven(True))
        out = engine.decide(_buy_ready())
        self.assertEqual(out.decision.status, DecisionStatus.BUY_CANDIDATE)
        self.assertEqual(out.veto_rules, [])
        self.assertTrue(any(r.startswith("buy.") for r in out.triggered_rules))

    def test_sc03_critical_gap_veto(self):
        """SC-03：关键缺失 → 非 BUY；REVIEW；veto 含缺失。"""
        engine = DecisionEngine(historical_edge_port=_edge_proven(True))
        out = engine.decide(
            _buy_ready(evidence=_evidence(short_edge=True, gaps=["行情不足"]))
        )
        self.assertNotEqual(out.decision.status, DecisionStatus.BUY_CANDIDATE)
        self.assertEqual(out.decision.status, DecisionStatus.REVIEW_REQUIRED)
        self.assertIn(GATE_CRITICAL_GAP, out.veto_rules)

    def test_sc04_major_risk_veto(self):
        """SC-04：重大风险否决买入。"""
        engine = DecisionEngine(historical_edge_port=_edge_proven(True))
        out = engine.decide(_buy_ready(major_risk=True))
        self.assertNotEqual(out.decision.status, DecisionStatus.BUY_CANDIDATE)
        self.assertIn(GATE_MAJOR_RISK, out.veto_rules)

    def test_sc05_tradable_and_budget(self):
        """SC-05：不可交易 / 预算不足。"""
        engine = DecisionEngine(historical_edge_port=_edge_proven(True))
        out1 = engine.decide(_buy_ready(tradable=False))
        self.assertNotEqual(out1.decision.status, DecisionStatus.BUY_CANDIDATE)

        out2 = engine.decide(
            _buy_ready(
                remaining_budget=0.01,
                risk=RiskSnapshot(
                    risk_level="低", risk_score=0.2, position_recommendation=0.08
                ),
            )
        )
        self.assertNotEqual(out2.decision.status, DecisionStatus.BUY_CANDIDATE)
        self.assertTrue(any("budget" in r or "BUDGET" in r.upper() or "buy.gate.position_budget" in r for r in out2.veto_rules))

    def test_sc06_no_historical_edge(self):
        """SC-06：无历史优势不强买；多数看多不改变。"""
        opinions = {
            "PRICE": {"direction": "BULLISH"},
            "EVENT": {"direction": "BULLISH"},
            "FLOW": {"direction": "BULLISH"},
            "RISK": {"direction": "NEUTRAL"},
        }
        inp = _buy_ready(
            evidence=_evidence(short_edge=True),
        )
        # inject majority via evidence agent_opinions
        inp = DecisionInput(
            stock_code=inp.stock_code,
            as_of=inp.as_of,
            thesis=inp.thesis,
            evidence=EvidenceBundle(
                has_verified_short_edge=True,
                evidence_refs=["ev-1"],
                verified_facts=[{"evidence_id": "ev-1", "summary": "f"}],
                agent_opinions=opinions,
            ),
            position=inp.position,
            risk=inp.risk,
            tradable=True,
            remaining_budget=0.12,
            max_position_size=0.12,
        )
        engine = DecisionEngine(historical_edge_port=_edge_proven(False))
        out = engine.decide(inp)
        self.assertNotEqual(out.decision.status, DecisionStatus.BUY_CANDIDATE)
        self.assertIn(out.decision.status, (DecisionStatus.OBSERVE, DecisionStatus.REVIEW_REQUIRED))
        self.assertIn(GATE_HISTORICAL, out.veto_rules)

        engine2 = DecisionEngine(historical_edge_port=None)
        out2 = engine2.decide(inp)
        self.assertNotEqual(out2.decision.status, DecisionStatus.BUY_CANDIDATE)

    def test_sc07_legacy_score_ignored(self):
        """SC-07：Legacy 高分不能越权。"""
        engine = DecisionEngine(historical_edge_port=_edge_proven(False))
        out = engine.decide(
            _buy_ready(
                legacy_scores={"weighted_signal": 0.99, "legacy_score_neg1_1": 0.95},
                agent_scores={"PRICE": 0.9, "EVENT": 0.9, "FLOW": 0.9},
            )
        )
        self.assertNotEqual(out.decision.status, DecisionStatus.BUY_CANDIDATE)
        self.assertTrue(out.meta.get("ignored_legacy_scores"))
        plain = out.to_dict()
        self.assertNotIn("composite_score", plain)
        self.assertNotIn("score_sum", plain)

    def test_sc08_hold_short_term_weak(self):
        """SC-08：持仓 + 短期转弱 + 中等风险 → HOLD。"""
        engine = DecisionEngine()
        out = engine.decide(
            _holding(
                evidence=_evidence(short_edge=True, direction="weak"),
                risk=RiskSnapshot(risk_level="中等", risk_score=0.5),
            )
        )
        self.assertEqual(out.decision.status, DecisionStatus.HOLD)
        self.assertIn("exit.hold.default", out.triggered_rules)
        self.assertNotIn(out.decision.status, (DecisionStatus.SELL_CANDIDATE, DecisionStatus.REDUCE_CANDIDATE))

    def test_sc09a_reduce(self):
        """SC-09a：高风险 → REDUCE_CANDIDATE。"""
        engine = DecisionEngine()
        out = engine.decide(
            _holding(risk=RiskSnapshot(risk_level="高", risk_score=0.65))
        )
        self.assertEqual(out.decision.status, DecisionStatus.REDUCE_CANDIDATE)
        self.assertTrue(any(r.startswith("exit.reduce.") for r in out.triggered_rules))
        self.assertFalse(any(r.startswith("buy.gate.") for r in out.triggered_rules))

    def test_sc09b_sell(self):
        """SC-09b：极高 / major / score≥0.8 → SELL。"""
        engine = DecisionEngine()
        cases = [
            _holding(major_risk=True, risk=RiskSnapshot(risk_level="中等", risk_score=0.5)),
            _holding(risk=RiskSnapshot(risk_level="极高", risk_score=0.7)),
            _holding(risk=RiskSnapshot(risk_level="中等", risk_score=0.85)),
        ]
        for inp in cases:
            out = engine.decide(inp)
            self.assertEqual(out.decision.status, DecisionStatus.SELL_CANDIDATE)
            self.assertTrue(any(r.startswith("exit.sell.") for r in out.triggered_rules))

    def test_sc09c_risk_input_missing(self):
        """SC-09c：风险输入缺失 → REVIEW；非默认 HOLD/SELL。"""
        engine = DecisionEngine()
        out = engine.decide(
            _holding(risk=RiskSnapshot(risk_level=None, risk_score=None))
        )
        self.assertEqual(out.decision.status, DecisionStatus.REVIEW_REQUIRED)
        self.assertIn("exit.review.risk_input_missing", out.triggered_rules)

    def test_sc10_buy_exit_rule_namespaces(self):
        """SC-10：买卖规则分离。"""
        buy_engine = DecisionEngine(historical_edge_port=_edge_proven(False))
        buy_out = buy_engine.decide(
            _buy_ready(evidence=_evidence(short_edge=True, gaps=["行情不足"]))
        )
        exit_out = DecisionEngine().decide(
            _holding(risk=RiskSnapshot(risk_level="高", risk_score=0.65))
        )
        buy_rules = set(buy_out.triggered_rules) | set(buy_out.veto_rules)
        exit_rules = set(exit_out.triggered_rules) | set(exit_out.veto_rules)
        self.assertTrue(all(r.startswith("buy.") for r in buy_rules))
        self.assertTrue(all(r.startswith("exit.") for r in exit_rules))
        self.assertFalse(buy_rules & exit_rules)

    def test_sc11_major_risk_priority(self):
        """SC-11：重大风险优先于短期看多。"""
        engine = DecisionEngine(historical_edge_port=_edge_proven(True))
        out = engine.decide(
            _buy_ready(
                major_risk=True,
                evidence=_evidence(short_edge=True, direction="bullish"),
            )
        )
        self.assertNotEqual(out.decision.status, DecisionStatus.BUY_CANDIDATE)
        self.assertIn(GATE_MAJOR_RISK, out.veto_rules)
        self.assertNotIn("score_sum", out.to_dict())

    def test_sc12_stricter_position(self):
        """SC-12：仓位取更严。"""
        self.assertAlmostEqual(
            stricter_position(
                config_max=0.12,
                risk_recommendation=0.08,
                remaining_budget=0.10,
            ),
            0.08,
        )
        self.assertAlmostEqual(
            stricter_position(
                config_max=0.05,
                risk_recommendation=0.08,
                remaining_budget=0.10,
            ),
            0.05,
        )
        # 可选包装 RiskManager
        df = pd.DataFrame(
            {
                "Close": [10 + i * 0.1 for i in range(80)],
                "High": [10.5 + i * 0.1 for i in range(80)],
                "Low": [9.5 + i * 0.1 for i in range(80)],
            }
        )
        snap = wrap_risk_manager_assess(df, symbol=STOCK)
        self.assertIsNotNone(snap.risk_level)
        self.assertIsNotNone(snap.position_recommendation)

    def test_sc13_no_score_sum_drive(self):
        """SC-13：禁止 -1～1 / sum 驱动状态。"""
        engine = DecisionEngine(historical_edge_port=_edge_proven(True))
        out = engine.decide(
            _buy_ready(agent_scores={"a": 1, "b": 1, "c": 1})
        )
        plain = out.to_dict()
        for banned in ("composite_score", "score_sum", "normalized_score_neg1_1"):
            self.assertNotIn(banned, plain)
        self.assertEqual(out.decision.status, DecisionStatus.BUY_CANDIDATE)

    def test_sc14_reproducible(self):
        """SC-14：同输入两次完全一致。"""
        engine = DecisionEngine(historical_edge_port=_edge_proven(True))
        inp = _buy_ready(decision_id="dec-fixed-1")
        a = engine.decide(inp)
        b = engine.decide(inp)
        self.assertEqual(a.to_dict(), b.to_dict())

    def test_sc15_no_real_trade(self):
        """SC-15：无真实交易；持仓 fixture 哈希不变。"""
        with tempfile.TemporaryDirectory() as tmp:
            hold = Path(tmp) / "hold_stock.json"
            hold.write_text('{"stocks":[]}', encoding="utf-8")
            before = hashlib.sha256(hold.read_bytes()).hexdigest()

            engine = DecisionEngine(historical_edge_port=_edge_proven(True))
            with mock.patch("src.agents.portfolio_manager.PortfolioManager", autospec=True) as pm:
                out = engine.decide(_buy_ready())
                self.assertEqual(out.decision.status, DecisionStatus.BUY_CANDIDATE)
                pm.assert_not_called()

            # 决策模块不应 import 下单
            import src.research.decision.engine as eng_mod

            self.assertFalse(hasattr(eng_mod, "place_order"))
            after = hashlib.sha256(hold.read_bytes()).hexdigest()
            self.assertEqual(before, after)

    def test_sc16_import_and_legacy_note(self):
        """SC-16：可导入；不触碰用户持仓。"""
        from src.research.decision import DecisionEngine as DE

        self.assertTrue(callable(DE().decide))

    def test_sc17_conflict_review(self):
        """SC-17：冲突信号 → REVIEW；非 BUY。"""
        engine = DecisionEngine(historical_edge_port=_edge_proven(True))
        out = engine.decide(
            _buy_ready(
                evidence=_evidence(
                    short_edge=True,
                    conflicts=["AGENT_CONFLICT: PRICE vs RISK"],
                    review=True,
                )
            )
        )
        self.assertEqual(out.decision.status, DecisionStatus.REVIEW_REQUIRED)
        self.assertNotEqual(out.decision.status, DecisionStatus.BUY_CANDIDATE)

    def test_sc18_check04_aggregate(self):
        """SC-18：强制复核子集聚合断言。"""
        # 复用关键场景一次断言集合
        self.test_sc01_seven_states_covered()
        self.test_sc02_all_gates_pass_buy()
        self.test_sc06_no_historical_edge()
        self.test_sc08_hold_short_term_weak()
        self.test_sc09a_reduce()
        self.test_sc09b_sell()
        self.test_sc10_buy_exit_rule_namespaces()


if __name__ == "__main__":
    unittest.main()
