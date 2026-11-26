# -*- coding: utf-8 -*-
"""R-014 V2 CLI / 输出 / Legacy 兼容 — SC-01～10。"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHON = str(ROOT / ".venv" / "bin" / "python")
if not Path(PYTHON).exists():
    PYTHON = sys.executable

from src.output.analysis_output_manager import AnalysisOutputManager
from src.output.v2_output_adapter import V2OutputSink
from src.research.bootstrap import (
    FakeIndustryRunner,
    FakeSettlementRunner,
    FakeTrackingRunner,
    V2CompositionRoot,
    V2RunContext,
)
from src.research.cli_parser import (
    ALL_MODES,
    CliValidationError,
    build_arg_parser,
    parse_cli_argv,
    validate_cli_args,
)
from src.research.decision.engine import DecisionEngine


class TestSC01Help(unittest.TestCase):
    def test_sc01_help_and_choices(self) -> None:
        parser = build_arg_parser()
        help_text = parser.format_help()
        for m in ("select", "hold", "both", "industry", "tracking", "evaluate"):
            self.assertIn(m, ALL_MODES)
            self.assertIn(m, help_text)
        self.assertNotIn("tick", ALL_MODES)
        self.assertIn("--data-identity {real}", help_text)
        self.assertIn("--engine", help_text)
        self.assertNotIn("--engine {legacy", help_text)
        self.assertIn("v2", help_text)
        # 进程 help
        proc = subprocess.run(
            [PYTHON, str(ROOT / "main.py"), "--help"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("--engine", proc.stdout)
        self.assertIn("industry", proc.stdout)
        # 文档片段与 help 一致
        doc = (ROOT / "requirements/R-014-cli-output-compat/CLI_USAGE.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("--engine v2", doc)
        self.assertIn("--mode industry", doc)
        self.assertNotRegex(doc, r"sk-[A-Za-z0-9]{10,}")


class TestSC02Bootstrap(unittest.TestCase):
    def test_sc02_real_module_paths_mock(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            industry = FakeIndustryRunner()
            tracking = FakeTrackingRunner()
            settlement = FakeSettlementRunner()
            root = V2CompositionRoot(
                industry=industry,
                tracking=tracking,
                settlement=settlement,
            )
            self.assertIsInstance(root.decision_engine, DecisionEngine)
            ctx = V2RunContext(
                mode="both",
                as_of="2024-01-02",
                output_dir=tmp,
                data_identity="mock",
            )
            result = root.run(ctx)
            self.assertTrue(result.ok, result.error)
            self.assertIn("industry.run_industry", result.call_log)
            self.assertIn("tracking.run_tracking", result.call_log)
            self.assertIn("evidence.review", result.call_log)
            self.assertIn("history.evaluate_edge", result.call_log)
            self.assertIn("decision.decide", result.call_log)
            self.assertEqual(len(industry.calls), 1)
            self.assertEqual(len(tracking.calls), 1)
            self.assertTrue(result.decisions)
            status = result.decisions[0]["status"]
            self.assertIn(status, {"OBSERVE", "REVIEW_REQUIRED", "HOLD"})
            self.assertNotEqual(status, "BUY")
            # evaluate 路径
            ctx2 = V2RunContext(
                mode="evaluate", as_of="2024-01-02", output_dir=tmp, data_identity="mock"
            )
            r2 = root.run(ctx2)
            self.assertTrue(r2.ok, r2.error)
            self.assertIn("settlement.settle_due", r2.call_log)
            self.assertEqual(settlement.calls[-1], "2024-01-02")


class TestSC03LegacyArgs(unittest.TestCase):
    def test_sc03_qt_compatible_argv(self) -> None:
        for mode in ("select", "hold", "both", "industry", "tracking"):
            args = parse_cli_argv(["--mode", mode])
            self.assertEqual(args.mode, mode)
            self.assertEqual(args.data_identity, "real")
        for mode in ("backtest", "research", "tick"):
            with self.assertRaises(SystemExit):
                parse_cli_argv(["--mode", mode])
        args = parse_cli_argv(["--mode", "both"])
        self.assertEqual(args.engine, "v2")


class TestSC04LegacyOutput(unittest.TestCase):
    def test_sc04_legacy_csv_json_names(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mgr = AnalysisOutputManager()
            mgr.output_dir = tmp
            # 最小可写结果（跳过复杂 format，直接 save_results）
            results = [
                {
                    "股票代码": "000001.SZ",
                    "股票名称": "测试",
                    "操作建议": "持有",
                    "信心度": "50%",
                    "风险等级": "中",
                    "当前价格": "10.00元",
                    "当日最高": "10.10元",
                    "当日最低": "9.90元",
                    "当日涨跌": "0.00%",
                    "连续涨跌日": "0",
                    "连续涨跌幅度": "0%",
                    "决策理由": "fixture",
                    "分析时间": "2024-01-02 00:00:00",
                    "分析师详情": {},
                }
            ]
            mgr.save_results(results, output_dir=tmp)
            self.assertTrue((Path(tmp) / "analysis_summary.csv").exists())
            self.assertTrue((Path(tmp) / "analysis_detailed.json").exists())
            csv_text = (Path(tmp) / "analysis_summary.csv").read_text(encoding="utf-8-sig")
            self.assertIn("000001.SZ", csv_text)


class TestSC05NoLegacyScore(unittest.TestCase):
    def test_sc05_v2_ignores_weighted_signal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = V2CompositionRoot()
            result = root.run(
                V2RunContext(
                    mode="tracking",
                    as_of="2024-01-02",
                    output_dir=tmp,
                    data_identity="mock",
                    symbols=("000001.SZ",),
                )
            )
            self.assertTrue(result.ok, result.error)
            d = result.decisions[0]
            self.assertTrue(d.get("ignored_legacy_scores"))
            self.assertNotEqual(d.get("status"), "BUY")
            # 决策模块禁止字段
            from src.research.decision.engine import FORBIDDEN_DECISION_FIELDS

            self.assertIn("weighted_signal", FORBIDDEN_DECISION_FIELDS)
            src = (ROOT / "src/research/bootstrap.py").read_text(encoding="utf-8")
            # 组合根不得以 weighted_signal 作为分支条件
            self.assertNotIn('if .*weighted_signal', src)


class TestSC06NoOverwrite(unittest.TestCase):
    def test_sc06_protected_user_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            hold = tmp_path / "hold_stock.json"
            hold.write_text('{"positions":[{"code":"600519.SH"}]}', encoding="utf-8")
            before = hashlib.sha256(hold.read_bytes()).hexdigest()
            cfg = tmp_path / "unified_config.json"
            cfg.write_text('{"ok":true}', encoding="utf-8")
            cfg_before = hashlib.sha256(cfg.read_bytes()).hexdigest()

            out = tmp_path / "v2_out"
            root = V2CompositionRoot()
            result = root.run(
                V2RunContext(
                    mode="industry",
                    as_of="2024-01-02",
                    output_dir=out,
                    data_identity="mock",
                    protected_paths=[hold, cfg],
                )
            )
            self.assertTrue(result.ok, result.error)
            self.assertEqual(hashlib.sha256(hold.read_bytes()).hexdigest(), before)
            self.assertEqual(hashlib.sha256(cfg.read_bytes()).hexdigest(), cfg_before)
            # 拒绝直接写保护文件名
            sink = V2OutputSink(out, protected_paths=[hold])
            with self.assertRaises(PermissionError):
                bad = out / "hold_stock.json"
                sink._assert_safe_target(bad)


class TestSC07OutputFields(unittest.TestCase):
    def test_sc07_traceable_mock_payload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = V2CompositionRoot().run(
                V2RunContext(
                    mode="both",
                    as_of="2024-01-02",
                    output_dir=tmp,
                    data_identity="mock",
                    model_version="m1",
                    prompt_version="p1",
                )
            )
            self.assertTrue(result.ok, result.error)
            payload = result.payload
            self.assertEqual(payload["data_identity"], "mock")
            self.assertIn("research_sources", payload)
            self.assertIn("versions", payload)
            self.assertTrue(payload["versions"].get("model"))
            self.assertTrue(payload["versions"].get("prompt"))
            self.assertTrue(payload["versions"].get("task_id"))
            self.assertIn("opinions", payload)
            self.assertIn("forecasts", payload)
            self.assertIn("decisions", payload)
            self.assertIn("limitations", payload)
            self.assertFalse(payload.get("trade_execution"))
            path = Path(result.artifact_path)
            self.assertTrue(path.exists())
            disk = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(disk["data_identity"], "mock")


class TestSC08RealLabel(unittest.TestCase):
    def test_sc08_real_label_downgraded_with_mock_boundary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = V2CompositionRoot().run(
                V2RunContext(
                    mode="tracking",
                    as_of="2024-01-02",
                    output_dir=tmp,
                    data_identity="real",
                )
            )
            self.assertTrue(result.ok, result.error)
            # GR-006：外部边界为 Mock 时实际身份降级，请求身份单独记录
            self.assertEqual(result.payload["data_identity"], "mock")
            self.assertEqual(
                result.payload["extra"]["requested_data_identity"], "real"
            )
            self.assertIn(
                "real_requested_but_external_boundary_mock", result.limitations
            )


class TestSC09Errors(unittest.TestCase):
    def test_sc09_invalid_mode_engine(self) -> None:
        parser = build_arg_parser()
        with self.assertRaises(SystemExit):
            parser.parse_args(["--engine", "nope"])
        with self.assertRaises(SystemExit):
            parser.parse_args(["--mode", "industry", "--engine", "legacy"])
        with self.assertRaises(SystemExit):
            parser.parse_args(["--mode", "tick", "--engine", "v2"])
        # main 非 0
        proc = subprocess.run(
            [PYTHON, str(ROOT / "main.py"), "--mode", "industry", "--engine", "legacy"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertTrue(proc.stderr or proc.stdout)


class TestSC10DocsAndSmoke(unittest.TestCase):
    def test_sc10_v2_smoke_and_docs(self) -> None:
        doc = (ROOT / "requirements/R-014-cli-output-compat/CLI_USAGE.md").read_text(
            encoding="utf-8"
        )
        for needle in (
            "TUSHARE_TOKEN",
            "DEEPSEEK_API_KEY",
            "data-identity",
            "--engine v2",
            "mock",
        ):
            self.assertIn(needle, doc)
        self.assertNotRegex(doc, r"sk-[A-Za-z0-9]{8,}")
        self.assertNotRegex(doc, r"Bearer\s+[A-Za-z0-9_\-.]{8,}")
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run(
                [
                    PYTHON,
                    str(ROOT / "main.py"),
                    "--mode",
                    "industry",
                    "--engine",
                    "v2",
                    "--output-dir",
                    tmp,
                    "--as-of",
                    "2024-01-02",
                    "--data-identity",
                    "mock",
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


class TestRealPublicRoutes(unittest.TestCase):
    def test_main_routes_real_selection_prediction_and_aliases_to_workflow(self):
        from main import main
        for mode in ('select', 'hold', 'both', 'industry', 'tracking'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                with patch('src.research.workflow.run_research_workflow',
                           return_value={'ok': True, 'data_identity': 'real', 'stocks': []}) as workflow:
                    self.assertEqual(main(['--mode', mode, '--output-dir', tmp]), 0)
                workflow.assert_called_once()
                args = workflow.call_args.args[0]
                self.assertEqual(args.mode, mode)
                self.assertEqual(args.data_identity, 'real')
                self.assertEqual(Path(args.output_dir), Path(tmp).resolve())

    def test_mock_switches_rejected_before_output_directory_creation(self):
        for flag in ('--data-identity', '--evidence-tier', '--price-source'):
            with self.subTest(flag=flag), tempfile.TemporaryDirectory() as tmp:
                output = Path(tmp) / 'uncreated'
                proc = subprocess.run(
                    [PYTHON, str(ROOT / 'main.py'), '--mode', 'both',
                     '--output-dir', str(output), flag, 'mock'],
                    cwd=str(ROOT), capture_output=True, text=True, timeout=30)
                self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
                self.assertIn(flag, proc.stderr)
                self.assertIn('invalid choice', proc.stderr)
                self.assertFalse(output.exists())


class TestDefaultEngine(unittest.TestCase):
    def test_default_engine_v2(self) -> None:
        args = parse_cli_argv([])
        self.assertEqual(args.engine, "v2")


if __name__ == "__main__":
    unittest.main()
