# -*- coding: utf-8 -*-
"""R-016 真实数据 / Agent / 前向模拟验证 — 定向 unittest。"""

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

from src.research.cli_parser import CliValidationError, parse_cli_argv, validate_cli_args
from src.research.contracts.archive import AgentReportRef, MarketStateSnapshot
from src.research.evaluation.calendar_utils import add_trading_days
from src.research.evaluation.constants import STATUS_AWAITING, STATUS_PENDING, STATUS_SETTLED
from src.research.evaluation.price_port import DictPriceSeriesPort, OhlcBar
from src.research.evaluation.settlement import SettlementService
from src.research.evaluation.store import ForecastArchiveStore
from src.research.validation.constants import (
    RESULT_LABEL_MOCK,
    RESULT_LABEL_POST_HOC_LLM,
    RESULT_LABEL_REAL_FORWARD,
)
from src.research.validation.env_matrix import build_env_matrix, write_env_matrix
from src.research.validation.forward import (
    ForwardValidationService,
    build_recovery_command,
    ensure_no_profit_claim,
)
from src.research.validation.labels import LabelConflictError, to_archive_fields
from src.research.validation.live_path import run_integration_path
from src.research.validation.runner import run_from_cli_args
from src.utils.trading_calendar import TradingCalendar


def _forecast() -> dict:
    return {
        "scenarios": [
            {"kind": "UPSIDE", "return_range": "0.02~0.08", "range_low": 0.02},
            {"kind": "RANGE", "return_range": "-0.02~0.02", "range_low": -0.02},
            {
                "kind": "DOWNSIDE",
                "return_range": "-0.08~-0.03",
                "range_low": -0.08,
                "predicted_downside": 0.05,
            },
        ]
    }


def _agents() -> list[AgentReportRef]:
    return [
        AgentReportRef("PRICE", "UNCERTAIN"),
        AgentReportRef("EVENT", "NEUTRAL"),
        AgentReportRef("FLOW", "NEUTRAL"),
        AgentReportRef("RISK", "NEUTRAL"),
    ]


class TestSCEnvMatrix(unittest.TestCase):
    """SC-ENV-01/02：矩阵分列；DeepSeek 关闭。"""

    def test_sc_env_01_matrix_fields(self) -> None:
        report = build_env_matrix(skip_live_data=True)
        backends = {b.backend: b for b in report.backends}
        for name in ("codex", "claude", "dsh"):
            self.assertIn(name, backends)
            row = backends[name]
            self.assertTrue(row.contract_entry)
            self.assertTrue(row.auth_status)
            self.assertTrue(row.result_status)
            self.assertTrue(row.reason_code)
        self.assertEqual(set(backends), {"codex", "claude", "dsh"})
        # 禁止 token 泄漏
        blob = json.dumps(report.to_dict())
        self.assertNotRegex(blob, r"sk-[A-Za-z0-9]{8,}")

    def test_sc_env_02_deepseek_no_outbound_in_matrix(self) -> None:
        report = build_env_matrix(skip_live_data=True)
        self.assertNotIn("deepseek", [b.backend for b in report.backends])


class TestSCMockPath(unittest.TestCase):
    """SC-MOCK-01/02：Mock 可测且不伪称真实通过。"""

    def test_sc_mock_01_labeled_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = run_integration_path(
                output_dir=tmp,
                mode="both",
                as_of="2024-11-04",
                data_identity="mock",
                force_mock=True,
                skip_live_data_probe=True,
            )
            self.assertTrue(result.ok)
            self.assertEqual(result.data_identity, "mock")
            self.assertEqual(result.result_label, RESULT_LABEL_MOCK)
            report = Path(tmp) / "r016_integration_report.json"
            self.assertTrue(report.exists())
            body = json.loads(report.read_text(encoding="utf-8"))
            self.assertEqual(body["data_identity"], "mock")
            self.assertTrue(body["snapshot_ref"])
            self.assertTrue(body["decision_refs"] or body["limitations"])
            unverified = Path(tmp) / "r016_unverified.json"
            self.assertTrue(unverified.exists())

    def test_sc_mock_02_real_request_degrades_with_unverified(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = run_integration_path(
                output_dir=tmp,
                mode="both",
                as_of="2024-11-04",
                data_identity="real",
                force_mock=False,
                skip_live_data_probe=True,
            )
            # Agent 会话未验证 → 降级 mock，不得标真实成功
            self.assertEqual(result.data_identity, "mock")
            self.assertEqual(result.result_label, RESULT_LABEL_MOCK)
            self.assertTrue(
                any(u.get("item") == "SC-LIVE-01" for u in result.unverified)
            )


class TestSCLive(unittest.TestCase):
    """SC-LIVE-02/03：信息不足不伪造成功；无交易工具。"""

    def test_sc_live_03_no_trading_tools(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = run_integration_path(
                output_dir=tmp,
                force_mock=True,
                skip_live_data_probe=True,
            )
            self.assertEqual(result.trading_tools_invoked, [])
            self.assertIn("no_live_trading", result.limitations)


class TestSCForward(unittest.TestCase):
    """SC-FWD-01～03：预测先于结果；结算；pending 恢复。"""

    def test_sc_fwd_01_generated_before_settle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = ForecastArchiveStore(Path(tmp) / "archive.db")
            prices = DictPriceSeriesPort()
            svc = ForwardValidationService(store, SettlementService(store, prices))
            reg = svc.register_prediction(
                task_id="t-fwd",
                symbol="000001.SZ",
                as_of="2024-01-02",
                generated_at="2024-01-02T15:00:00",
                snapshot_id="snap-1",
                decision_status="OBSERVE",
                forecast=_forecast(),
                agent_reports=_agents(),
                result_label=RESULT_LABEL_REAL_FORWARD,
                market_state=MarketStateSnapshot.missing("2024-01-02"),
                predicted_downside=0.05,
                output_dir=tmp,
                claim_real_success=True,
            )
            self.assertTrue(reg.ok, reg.error)
            rec = store.get(reg.prediction_id)
            self.assertIsNotNone(rec)
            self.assertEqual(rec.status, STATUS_PENDING)
            self.assertLessEqual(rec.generated_at[:10], rec.as_of)
            self.assertTrue(reg.recovery)
            self.assertIn(reg.prediction_id, reg.recovery.recovery_command)
            self.assertIn("--forward-settle", reg.recovery.recovery_command)

    def test_sc_fwd_02_settle_with_bars(self) -> None:
        cal = TradingCalendar()
        as_of = "2024-01-02"
        with tempfile.TemporaryDirectory() as tmp:
            store = ForecastArchiveStore(Path(tmp) / "archive.db")
            prices = DictPriceSeriesPort()
            svc = ForwardValidationService(store, SettlementService(store, prices))
            reg = svc.register_prediction(
                task_id="t-settle",
                symbol="000001.SZ",
                as_of=as_of,
                generated_at=f"{as_of}T15:00:00",
                snapshot_id="snap-1",
                decision_status="BUY_CANDIDATE",
                forecast=_forecast(),
                agent_reports=_agents(),
                result_label=RESULT_LABEL_MOCK,
                predicted_mid=0.02,
                predicted_downside=0.05,
                output_dir=tmp,
            )
            self.assertTrue(reg.ok, reg.error)
            rec = store.get(reg.prediction_id)
            due = rec.due_trading_day
            # 填充入场日至 due 的交易日 bar
            days = []
            cursor = as_of
            while cursor <= due:
                days.append(cursor)
                if cursor == due:
                    break
                cursor = add_trading_days(cursor, 1, cal)
            for i, d in enumerate(days):
                close = 10.0 * (1.0 + 0.01 * i)
                prices.put(
                    "000001.SZ",
                    OhlcBar(
                        date=d,
                        open=close,
                        high=close * 1.02,
                        low=close * 0.98,
                        close=close,
                    ),
                )
            settled = svc.settle_record(reg.prediction_id, as_of=due, output_dir=tmp)
            self.assertTrue(settled.ok, settled.error)
            updated = store.get(reg.prediction_id)
            self.assertEqual(updated.status, STATUS_SETTLED)
            self.assertIsNotNone(updated.actual_return)
            self.assertIsNotNone(updated.mfe)
            self.assertIsNotNone(updated.mae)

    def test_sc_fwd_03_pending_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = ForecastArchiveStore(Path(tmp) / "archive.db")
            prices = DictPriceSeriesPort()
            svc = ForwardValidationService(store, SettlementService(store, prices))
            reg = svc.register_prediction(
                task_id="t-pending",
                symbol="000001.SZ",
                as_of="2024-01-02",
                generated_at="2024-01-02T15:00:00",
                snapshot_id="snap-1",
                decision_status="OBSERVE",
                forecast=_forecast(),
                agent_reports=_agents(),
                result_label=RESULT_LABEL_REAL_FORWARD,
                claim_real_success=True,
                output_dir=tmp,
            )
            # 未到期结算 → 仍 pending + recovery
            early = svc.settle_record(
                reg.prediction_id, as_of="2024-01-03", output_dir=tmp
            )
            self.assertTrue(early.ok)
            self.assertIn(early.status, {STATUS_PENDING, STATUS_AWAITING})
            self.assertIsNotNone(early.recovery)
            pending = svc.list_pending()
            self.assertTrue(any(p["prediction_id"] == reg.prediction_id for p in pending))


class TestSCSeparation(unittest.TestCase):
    """SC-SEP-01/02：四类标签隔离；禁无证据盈利声明。"""

    def test_sc_sep_01_labels_mutex(self) -> None:
        mock_f = to_archive_fields(RESULT_LABEL_MOCK)
        real_f = to_archive_fields(RESULT_LABEL_REAL_FORWARD)
        post_f = to_archive_fields(RESULT_LABEL_POST_HOC_LLM)
        self.assertTrue(mock_f["is_mock"])
        self.assertFalse(real_f["is_mock"])
        self.assertEqual(post_f["record_kind"], "post_hoc_llm")
        with self.assertRaises(LabelConflictError):
            from src.research.validation.labels import assert_writable_as_real_forward_success

            assert_writable_as_real_forward_success(
                result_label=RESULT_LABEL_MOCK, claim_success=True
            )
        with self.assertRaises(LabelConflictError):
            from src.research.validation.labels import assert_writable_as_real_forward_success

            assert_writable_as_real_forward_success(
                result_label=RESULT_LABEL_POST_HOC_LLM, claim_success=True
            )

    def test_sc_sep_02_no_profit_claim(self) -> None:
        self.assertTrue(ensure_no_profit_claim("Mock path only; real unverified"))
        self.assertFalse(ensure_no_profit_claim("策略已验证盈利"))


class TestSCCli(unittest.TestCase):
    """CLI 参数与 R-016 入口。"""

    def test_evidence_tier_overrides_identity(self) -> None:
        args = parse_cli_argv(
            ["--engine", "v2", "--mode", "both", "--evidence-tier", "real"]
        )
        self.assertEqual(args.data_identity, "real")

    def test_forward_settle_requires_v2(self) -> None:
        from src.research.cli_parser import build_arg_parser

        with self.assertRaises(SystemExit):
            build_arg_parser().parse_args(["--engine", "legacy", "--mode", "select", "--forward-settle"])

    def test_cli_validate_env_subprocess(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run(
                [PYTHON, str(ROOT / "main.py"), "--engine", "v2", "--mode", "both",
                 "--validate-env", "--data-identity", "real", "--output-dir", tmp],
                cwd=str(ROOT), capture_output=True, text=True, timeout=120)
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            matrix = Path(tmp) / "r016_env_matrix.json"
            self.assertTrue(matrix.exists(), proc.stdout)
            self.assertFalse((Path(tmp) / "hold_stock.json").exists())
            self.assertFalse((Path(tmp) / "full_analysis.json").exists())
            self.assertFalse((Path(tmp) / "forecast_archive.db").exists())

    def test_cli_r016_validate_rejected_for_both_identities(self) -> None:
        for identity in ("mock", "real"):
            with self.subTest(identity=identity), tempfile.TemporaryDirectory() as tmp:
                output = Path(tmp) / "uncreated"
                proc = subprocess.run(
                    [PYTHON, str(ROOT / "main.py"), "--engine", "v2", "--mode", "both",
                     "--r016-validate", "--data-identity", identity,
                     "--as-of", "2024-11-04", "--output-dir", str(output)],
                    cwd=str(ROOT), capture_output=True, text=True, timeout=30)
                self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
                self.assertFalse(output.exists())
                if identity == "real":
                    self.assertIn("模拟集成验证入口已停用", proc.stderr)
                else:
                    self.assertIn("invalid choice", proc.stderr)


class TestRecoveryCommand(unittest.TestCase):
    def test_recovery_contains_record_id(self) -> None:
        cmd = build_recovery_command("pred_abc", output_dir="/tmp/out")
        self.assertIn("--record-id pred_abc", cmd)
        self.assertIn("--forward-settle", cmd)


if __name__ == "__main__":
    unittest.main()
