# -*- coding: utf-8 -*-
"""R-015 Mock E2E — SC-E2E-01～04。"""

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
from src.research.e2e_demo import MockE2EDemo
from src.research.tracking.constants import TRACKING_AGENTS

EXPECTED_TRACKING_AGENTS = frozenset(TRACKING_AGENTS)
EXPECTED_SCENARIOS = frozenset({"bull", "base", "bear"})


class TestMockE2E(unittest.TestCase):
    def test_sc_e2e_01_full_path(self) -> None:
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
            result = demo.run(
                output_dir=tmp,
                as_of="2024-01-02",
                task_id="e2e-main",
                settle_as_of="2024-01-09",
            )
            self.assertTrue(result.ok, result.error)
            self.assertEqual(
                result.completed_steps,
                ["industry", "tracking", "decide", "archive", "settle"],
            )
            self.assertEqual(len(industry.calls), 1)
            self.assertEqual(len(tracking.calls), 1)
            self.assertTrue(result.decisions)
            self.assertNotEqual(result.decisions[0]["status"], "BUY")
            summary = Path(tmp) / "v2_mock_e2e_summary.json"
            self.assertTrue(summary.exists())
            blob = json.loads(summary.read_text(encoding="utf-8"))
            self.assertEqual(blob["data_identity"], "mock")
            self.assertFalse(blob["trade_execution"])
            # GR-002：真实档案 + SettlementService 复算，非 settled_mock 占位
            settle_meta = Path(tmp) / "mock_settlement.json"
            self.assertTrue(settle_meta.exists())
            settled = json.loads(settle_meta.read_text(encoding="utf-8"))
            self.assertTrue(settled["changed"])
            self.assertEqual(
                settled["module"],
                "src.research.evaluation.settlement.SettlementService",
            )
            for row in settled["records"]:
                self.assertEqual(row["status"], "settled")
                self.assertIsNotNone(row["actual_return"])
                self.assertIsNotNone(row["mfe"])
                self.assertIsNotNone(row["mae"])
            archive_snapshot = json.loads(
                (Path(tmp) / "v2_forecast_archive.json").read_text(encoding="utf-8")
            )
            self.assertTrue(archive_snapshot["records"])
            self.assertTrue(
                all(r["status"] == "settled" for r in archive_snapshot["records"])
            )
            session_path = Path(tmp) / "v2_session_result.json"
            self.assertTrue(session_path.exists())
            session = json.loads(session_path.read_text(encoding="utf-8"))
            # BUG-R015-01：会话可观察四角色独立意见 + 五日三情景
            agents = {
                str(o.get("agent") or o.get("agent_type") or "").upper()
                for o in session.get("opinions") or []
            }
            self.assertEqual(
                agents,
                EXPECTED_TRACKING_AGENTS,
                f"expected four tracking roles, got {sorted(agents)}",
            )
            self.assertEqual(len(session.get("opinions") or []), 4)
            forecasts = session.get("forecasts") or []
            self.assertTrue(forecasts)
            scenarios = frozenset((forecasts[0].get("scenarios") or {}).keys())
            self.assertEqual(scenarios, EXPECTED_SCENARIOS)
            self.assertEqual(
                int(forecasts[0].get("horizon_trading_days") or 0), 5
            )
            record_scenarios = frozenset(
                (archive_snapshot["records"][0].get("forecast") or {})
                .get("scenarios", {})
                .keys()
            )
            self.assertTrue(record_scenarios)

    def test_sc_e2e_02_pool_not_buy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = MockE2EDemo().run(output_dir=tmp, task_id="e2e-pool")
            self.assertTrue(result.ok, result.error)
            for d in result.decisions:
                self.assertNotEqual(d["status"], "BUY")
            session = json.loads(
                (Path(tmp) / "v2_session_result.json").read_text(encoding="utf-8")
            )
            self.assertFalse(session.get("trade_execution"))

    def test_sc_e2e_03_public_cli_rejects_mock_without_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run(
                [
                    PYTHON,
                    str(ROOT / "main.py"),
                    "--mode",
                    "both",
                    "--engine",
                    "v2",
                    "--output-dir",
                    tmp,
                    "--as-of",
                    "2024-01-02",
                    "--data-identity",
                    "mock",
                    "--task-id",
                    "cli-e2e",
                ],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                timeout=90,
            )
            self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
            self.assertIn("--data-identity", proc.stderr)
            self.assertIn("invalid choice", proc.stderr)
            self.assertEqual(list(Path(tmp).iterdir()), [])
            self.assertNotRegex(proc.stdout + proc.stderr, r"sk-[A-Za-z0-9]{8,}")
            combined = (proc.stdout + proc.stderr).lower()
            self.assertNotIn("真实市场分析成功", combined)

    def test_sc_e2e_04_mock_label_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = MockE2EDemo().run(output_dir=tmp, task_id="e2e-label")
            self.assertTrue(result.ok, result.error)
            self.assertEqual(result.data_identity, "mock")
            summary = json.loads(
                (Path(tmp) / "v2_mock_e2e_summary.json").read_text(encoding="utf-8")
            )
            self.assertEqual(summary["data_identity"], "mock")
            self.assertNotEqual(summary["data_identity"], "real")
            # 拒绝非 mock 演示
            bad = MockE2EDemo().run(
                output_dir=tmp, task_id="bad", data_identity="real"
            )
            self.assertFalse(bad.ok)


if __name__ == "__main__":
    unittest.main()
