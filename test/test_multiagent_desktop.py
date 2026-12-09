"""Offline Qt regressions for the research-only desktop entry point."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QEventLoop, QTimer
from PyQt6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]


class MultiagentDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        from win_main import configure_application_font
        configure_application_font(cls.app)

    def make_widget(self, **kwargs):
        self.assertIsNotNone(importlib.util.find_spec("src.qt.research_widget"),
                             "Research-only desktop widget must exist")
        from src.qt.research_widget import ResearchWidget
        widget = ResearchWidget(**kwargs)
        self.addCleanup(widget.close)
        return widget

    def test_compatibility_widget_uses_real_analysis_page(self):
        from src.qt.analysis_widget import AnalysisWidget
        widget = self.make_widget()
        self.assertIsInstance(widget, AnalysisWidget)
        self.assertFalse(hasattr(widget, "identity_combo"))
        self.assertFalse(hasattr(widget, "symbols_input"))
        with self.assertRaises(ValueError):
            self.make_widget(data_identity="mock")

    def run_child(self, widget, command):
        loop = QEventLoop()
        codes = []
        widget.analysis_finished.connect(lambda code: (codes.append(code), loop.quit()))
        widget.controller.build_command = lambda *args, **kwargs: command
        widget.start_analysis("both")
        QTimer.singleShot(5000, loop.quit)
        loop.exec()
        self.assertTrue(codes, "Background process must deliver a completion signal")
        return codes[-1]

    def test_process_streams_logs_and_loads_new_report(self):
        with tempfile.TemporaryDirectory() as output:
            widget = self.make_widget(output_dir=output)
            path = Path(output) / "full_analysis.json"
            report = {"ok": True, "data_identity": "real", "stocks": [{"symbol": "600519.SH"}]}
            script = f"from pathlib import Path; Path({str(path)!r}).write_text({json.dumps(report)!r}); print('analysis progress', flush=True)"
            code = self.run_child(widget, [sys.executable, "-c", script])
            self.assertEqual(code, 0)
            self.assertIn("analysis progress", widget.output_text.toPlainText())
            self.assertEqual(widget._latest_run_report, report)
            self.assertTrue(widget.execute_now_btn.isEnabled())
            self.assertFalse(widget.stop_btn.isEnabled())

    def test_failed_process_does_not_load_stale_success_report(self):
        with tempfile.TemporaryDirectory() as output:
            widget = self.make_widget(output_dir=output)
            (Path(output) / "full_analysis.json").write_text(json.dumps({"ok": True, "stocks": [{"symbol": "STALE"}]}))
            code = self.run_child(widget, [sys.executable, "-c", "print('provider failed'); raise SystemExit(7)"])
            self.assertEqual(code, 7)
            self.assertIsNone(widget._latest_run_report)
            self.assertIn("失败", widget.status_label.text())

    def test_success_without_report_is_failure(self):
        with tempfile.TemporaryDirectory() as output:
            widget = self.make_widget(output_dir=output)
            code = self.run_child(widget, [sys.executable, "-c", "print('no output')"])
            self.assertNotEqual(code, 0)
            self.assertIn("失败", widget.status_label.text())

    def test_successful_exit_cannot_reuse_stale_report(self):
        with tempfile.TemporaryDirectory() as output:
            widget = self.make_widget(output_dir=output)
            (Path(output) / "full_analysis.json").write_text(json.dumps({"ok": True, "stocks": [{"symbol": "STALE"}]}))
            code = self.run_child(widget, [sys.executable, "-c", "print('no fresh report')"])
            self.assertNotEqual(code, 0)
            self.assertIsNone(widget._latest_run_report)
            self.assertIn("拒绝将历史结果", widget.output_text.toPlainText())

    def test_cancel_terminates_background_child(self):
        with tempfile.TemporaryDirectory() as output:
            widget = self.make_widget(output_dir=output)
            QTimer.singleShot(100, widget.stop_analysis)
            code = self.run_child(widget, [sys.executable, "-c", "import time; time.sleep(10)"])
            self.assertEqual(code, 130)
            self.assertIn("分析已停止", widget.status_label.text())
            self.assertFalse(widget.stop_btn.isEnabled())

    def test_failed_start_delivers_nonzero_completion(self):
        with tempfile.TemporaryDirectory() as output:
            widget = self.make_widget(output_dir=output)
            code = self.run_child(widget, [str(Path(output) / "missing-python")])
            self.assertNotEqual(code, 0)
            self.assertTrue(widget.execute_now_btn.isEnabled())

    def test_report_failure_remains_failure_with_partial_rows(self):
        with tempfile.TemporaryDirectory() as output:
            widget = self.make_widget(output_dir=output)
            path = Path(output) / "full_analysis.json"
            report = {"ok": False, "stocks": [{"symbol": "600519.SH", "forecast_status": "unavailable"}], "errors": ["缺少行情"]}
            script = f"from pathlib import Path; Path({str(path)!r}).write_text({json.dumps(report)!r})"
            code = self.run_child(widget, [sys.executable, "-c", script])
            self.assertNotEqual(code, 0)
            self.assertIsNone(widget._latest_run_report)
            self.assertIn("报告未成功完成", widget.output_text.toPlainText())

    def test_main_window_does_not_import_or_start_old_quant_widgets(self):
        script = """
import sys
from PyQt6.QtWidgets import QApplication
from src.qt.main_window import MainWindow
app = QApplication([])
window = MainWindow()
assert window.stacked_widget.widget(0) is window.selection_page
assert window.stacked_widget.count() == 7
assert window.stacked_widget.widget(6) is window.review_page
assert window.stacked_widget.widget(3) is window.media_widget
for prefix in ('src.qt.backtest_widget', 'src.qt.research_mode_widget', 'src.factors', 'src.utils.scheduler'):
    assert not any(name == prefix or name.startswith(prefix + '.') for name in sys.modules), prefix
assert window.analysis_widget.controller.process is None
assert (window.analysis_widget.hour_spin.value(), window.analysis_widget.minute_spin.value()) == (6, 15)
assert window.analysis_widget.timer.isActive()
assert window.analysis_widget.schedule_btn.isChecked()
assert window.analysis_widget.schedule_btn.text() == '停止定时'
assert window.analysis_widget.schedule_mode.currentData() == 'both'
assert window.analysis_widget.scheduled_time.toString('HH:mm:ss') == '06:15:00'
assert not window.analysis_widget.schedule_mode.isEnabled()
window.analysis_widget.schedule_btn.click()
assert not window.analysis_widget.timer.isActive()
assert window.analysis_widget.schedule_mode.isEnabled()
window.analysis_widget.schedule_btn.click()
assert window.analysis_widget.timer.isActive()
assert window.analysis_widget.controller.process is None
window.close()
assert not window.analysis_widget.timer.isActive()
"""
        result = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_launch_options_support_reproducible_full_analysis(self):
        import win_main
        self.assertTrue(hasattr(win_main, "parse_args"), "Desktop needs explicit automation arguments")
        args = win_main.parse_args(["--run-full-analysis", "--exit-after-analysis", "--output-dir", "/tmp/report", "--data-identity", "real"])
        self.assertTrue(args.run_full_analysis)
        self.assertTrue(args.exit_after_analysis)
        self.assertEqual(args.data_identity, "real")


if __name__ == "__main__":
    unittest.main()
