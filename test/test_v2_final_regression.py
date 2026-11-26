# -*- coding: utf-8 -*-
"""R-015 最终回归 — SC-REG-01～05、Legacy 烟测、文档抽检。"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHON = str(ROOT / ".venv" / "bin" / "python")
if not Path(PYTHON).exists():
    PYTHON = sys.executable

from src.research.bootstrap import (
    FakeIndustryRunner,
    FakeSettlementRunner,
    FakeTrackingRunner,
    V2CompositionRoot,
)
from src.research.cli_parser import parse_cli_argv
from src.research.decision.engine import DecisionEngine
from src.research.decision.ports import (
    DecisionInput,
    EvidenceBundle,
    HistoricalEdgeResult,
    PositionView,
    RiskSnapshot,
    ThesisView,
)
from src.research.e2e_demo import MockE2EDemo

MATRIX = ROOT / "requirements/R-015-e2e-delivery/evidence_matrix.json"


class AlwaysAdvantage:
    def evaluate(self, *, stock_code, as_of, context=None):
        return HistoricalEdgeResult(
            advantage_proven=True, sample_size=100, reason="fixture", is_mock=True
        )


class TestEvidenceMatrix(unittest.TestCase):
    def test_sc_reg_01_twelve_classes(self) -> None:
        self.assertTrue(MATRIX.exists(), "evidence_matrix.json missing")
        data = json.loads(MATRIX.read_text(encoding="utf-8"))
        rows = data["classes"]
        self.assertEqual(len(rows), 12)
        for row in rows:
            for key in (
                "class_id",
                "name",
                "provider",
                "evidence_path",
                "mock_or_real",
                "status",
            ):
                self.assertIn(key, row, row)
            if row["status"] == "missing":
                self.assertTrue(row.get("repair_owner"), row)
            else:
                path = row.get("evidence_path") or ""
                if path and not row.get("path_optional"):
                    self.assertTrue(
                        (ROOT / path).exists(),
                        f"missing evidence file: {path}",
                    )
                sec = row.get("secondary_path") or ""
                if sec and not row.get("secondary_optional"):
                    self.assertTrue((ROOT / sec).exists(), f"missing secondary: {sec}")


class TestComboAntipatterns(unittest.TestCase):
    def test_sc_reg_02_conflict_gap_risk(self) -> None:
        engine = DecisionEngine(historical_edge_port=AlwaysAdvantage())
        # 冲突 → 不买
        conflict = engine.decide(
            DecisionInput(
                stock_code="C1",
                as_of="2024-01-02",
                thesis=ThesisView(thesis_valid=True, thesis_id="t"),
                evidence=EvidenceBundle(
                    has_verified_short_edge=True,
                    conflicts=["AGENT_CONFLICT"],
                    contradictions=["price_vs_flow"],
                    review_recommended=True,
                ),
                position=PositionView(has_position=False),
                risk=RiskSnapshot(),
                tradable=True,
            )
        )
        self.assertNotEqual(conflict.decision.status.value, "BUY")

        # 关键缺失 → 禁买
        gap = engine.decide(
            DecisionInput(
                stock_code="C2",
                as_of="2024-01-02",
                thesis=ThesisView(thesis_valid=True, thesis_id="t"),
                evidence=EvidenceBundle(
                    has_verified_short_edge=True,
                    critical_gaps=["missing_liquidity"],
                ),
                position=PositionView(has_position=False),
                risk=RiskSnapshot(),
                tradable=True,
            )
        )
        self.assertNotEqual(gap.decision.status.value, "BUY")

        # 重大风险优先
        risk = engine.decide(
            DecisionInput(
                stock_code="C3",
                as_of="2024-01-02",
                thesis=ThesisView(thesis_valid=True, thesis_id="t"),
                evidence=EvidenceBundle(has_verified_short_edge=True),
                position=PositionView(has_position=False),
                risk=RiskSnapshot(risk_level="high"),
                tradable=True,
                major_risk=True,
            )
        )
        self.assertNotEqual(risk.decision.status.value, "BUY")


class TestResume(unittest.TestCase):
    def test_sc_reg_05_interrupt_resume(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            industry = FakeIndustryRunner()
            tracking = FakeTrackingRunner()
            settlement = FakeSettlementRunner()
            demo = MockE2EDemo(
                root=V2CompositionRoot(
                    industry=industry,
                    tracking=tracking,
                    settlement=settlement,
                ),
                state_dir=Path(tmp) / "state",
            )
            partial = demo.run(
                output_dir=tmp,
                task_id="resume-1",
                as_of="2024-01-02",
                interrupt_after="industry",
            )
            self.assertTrue(partial.ok, partial.error)
            self.assertTrue(partial.interrupted)
            self.assertEqual(partial.completed_steps, ["industry"])
            self.assertEqual(len(industry.calls), 1)

            final = demo.run(
                output_dir=tmp,
                task_id="resume-1",
                as_of="2024-01-02",
                resume=True,
                settle_as_of="2024-01-09",
            )
            self.assertTrue(final.ok, final.error)
            self.assertFalse(final.interrupted)
            self.assertIn("settle", final.completed_steps)
            # 恢复后不重复 industry
            self.assertEqual(len(industry.calls), 1)
            self.assertEqual(len(tracking.calls), 1)
            self.assertEqual(final.data_identity, "mock")


class TestLegacySmoke(unittest.TestCase):
    def test_sc_reg_04_legacy_parse(self) -> None:
        for mode in ("select", "hold", "both", "industry", "tracking"):
            args = parse_cli_argv(["--mode", mode])
            self.assertEqual(args.mode, mode)
            self.assertEqual(args.data_identity, "real")
        for mode in ("backtest", "research", "tick"):
            with self.assertRaises(SystemExit):
                parse_cli_argv(["--mode", mode])
        self.assertEqual(parse_cli_argv([]).engine, "v2")
        proc = subprocess.run(
            [PYTHON, str(ROOT / "main.py"), "--help"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0)
        for m in ("industry", "tracking", "both", "evaluate"):
            self.assertIn(m, proc.stdout)


class TestDocs(unittest.TestCase):
    def test_sc_doc_architecture_and_readme(self) -> None:
        arch = ROOT / "docs/V2_ARCHITECTURE.md"
        readme = ROOT / "README.md"
        self.assertTrue(arch.exists())
        self.assertTrue(readme.exists())
        text = arch.read_text(encoding="utf-8")
        for needle in (
            "修改文件清单",
            "新旧模块映射",
            "Agent 任务协议",
            "Workflow",
            "决策规则",
            "配置说明",
            "运行命令",
            "自动化测试",
            "未完成",
            "--engine v2",
            "R-016",
            "mock",
        ):
            self.assertIn(needle, text)
        self.assertNotRegex(text, r"sk-[A-Za-z0-9]{8,}")
        readme_text = readme.read_text(encoding="utf-8")
        self.assertIn("V2", readme_text)
        self.assertIn("--engine v2", readme_text)
        self.assertIn("docs/V2_ARCHITECTURE.md", readme_text)
        # 诚实披露：须含否定/限制表述，禁止肯定成功句式
        self.assertIn("未完成", text)
        self.assertIn("R-016", text)
        self.assertIn("未验证", text)
        self.assertRegex(text, r"(≠|不得).{0,20}真实市场分析成功")
        self.assertNotRegex(text, r"(?<![不得称「])保证盈利")
        self.assertNotRegex(text, r"本项.{0,10}已验证盈利")


class TestFinalVersionIdentity(unittest.TestCase):
    def test_sc_reg_03_final_run_identity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = MockE2EDemo().run(
                output_dir=tmp, task_id="final-build", as_of="2024-01-02"
            )
            self.assertTrue(result.ok, result.error)
            summary = json.loads(
                (Path(tmp) / "v2_mock_e2e_summary.json").read_text(encoding="utf-8")
            )
            self.assertEqual(summary["task_id"], "final-build")
            self.assertEqual(summary["data_identity"], "mock")


if __name__ == "__main__":
    unittest.main()
