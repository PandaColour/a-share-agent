"""Offline result-view tests using synthetic reports only."""
import importlib.util
from contextlib import closing
import json
import os
import sqlite3
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication


def report(identity="real"):
    return {"ok": True, "data_identity": identity, "generated_at": "2026-11-18T10:00:00",
            "as_of": "2026-11-18", "stocks": [
                {"symbol": "600001.SH", "name": "测试甲", "monitor": True,
                 "monitor_reason": "<b>完整理由</b>", "predicted_return_5d_pct": 10,
                 "forecast_range_5d_pct": [-2, 12], "actual_return_5d_pct": None,
                 "last_bar_date": "2026-11-17", "due_trading_day": "2026-11-24",
                 "missing_information": ["缺少全文"], "conflicts": ["估值分歧"]},
                {"symbol": "600002.SH", "name": "测试乙", "monitor": False,
                 "predicted_return_5d_pct": 2, "actual_return_5d_pct": 0}]}


class ResearchResultsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def widget(self, **kwargs):
        self.assertIsNotNone(importlib.util.find_spec("src.qt.research_results_widget"),
                             "Dedicated research results widget must exist")
        from src.qt.research_results_widget import ResearchResultsWidget
        widget = ResearchResultsWidget(**kwargs)
        self.addCleanup(widget.close)
        return widget

    def test_summary_numeric_sort_and_plaintext_details(self):
        widget = self.widget()
        emitted = []
        widget.report_loaded.connect(emitted.append)
        self.assertTrue(widget.render_report(report()))
        self.assertEqual(len(emitted), 1)
        self.assertIn("重点监控 1", widget.summary_label.text())
        self.assertIn("真实", widget.source_label.text())
        self.assertIn("2026-11-18", widget.source_label.text())
        table = widget.results_table
        self.assertEqual(table.item(0, 5).text(), "待结算")
        self.assertEqual(table.item(1, 5).text(), "+0.00%")
        table.sortItems(3, Qt.SortOrder.AscendingOrder)
        self.assertEqual(table.item(0, 0).text(), "600002.SH")
        table.selectRow(1)
        text = widget.detail_output.toPlainText()
        for value in ("<b>完整理由</b>", "缺少全文", "估值分歧", "2026-11-24"):
            self.assertIn(value, text)

    def test_filters_keep_sorted_selection_bound_to_stock(self):
        widget = self.widget()
        widget.render_report(report())
        widget.monitored_only.setChecked(True)
        self.assertEqual(widget.results_table.rowCount(), 1)
        widget.search_input.setText("测试乙")
        self.assertEqual(widget.results_table.rowCount(), 0)
        widget.monitored_only.setChecked(False)
        self.assertEqual(widget.results_table.rowCount(), 1)
        self.assertIn("真实", widget.source_label.text())

    def test_invalid_report_preserves_previous_as_historical(self):
        widget = self.widget()
        widget.render_report(report())
        for invalid in ({"ok": False, "stocks": []}, {"ok": True, "stocks": "bad"},
                        {"ok": True, "data_identity": "unknown", "stocks": []}):
            self.assertFalse(widget.render_report(invalid))
            self.assertEqual(widget.current_report, report())
            self.assertIn("历史", widget.source_label.text())
            self.assertIn("失败", widget.status_label.text())

    def test_explicit_directory_is_not_replaced_and_bad_files_excluded(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "chosen"
            target.mkdir()
            (root / "other").mkdir()
            (root / "other" / "full_analysis.json").write_text(json.dumps(report("mock")))
            widget = self.widget(output_dir=target)
            self.assertFalse(widget.load_latest())
            self.assertIsNone(widget.current_report)
            good = target / "full_analysis.json"
            good.write_text(json.dumps(report()))
            bad = target / "newer" / "full_analysis.json"
            bad.parent.mkdir()
            bad.write_text('{"ok":false}')
            self.assertTrue(widget.load_latest())
            self.assertEqual(widget.current_report_path, good.resolve())
            self.assertEqual(widget.history_combo.count(), 1)

    def test_default_discovers_reports_and_keeps_identity_in_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, identity in (("real_run", "real"), ("mock_run", "mock")):
                folder = root / "outputs" / name
                folder.mkdir(parents=True)
                (folder / "full_analysis.json").write_text(json.dumps(report(identity)))
            self.widget()  # import module before patching the module constant
            with patch("src.qt.research_results_widget.get_output_dir", return_value=root/'outputs'):
                widget = self.widget(data_identity=None)
                self.assertTrue(widget.load_latest())
                labels = [widget.history_combo.itemText(i) for i in range(widget.history_combo.count())]
                self.assertTrue(any("真实" in label for label in labels))
                self.assertFalse(any("模拟" in label for label in labels))

    def test_real_autoload_never_uses_mock_and_history_deduplicates_tasks(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            path = folder / "full_analysis.json"
            data = report("mock")
            path.write_text(json.dumps(data))
            widget = self.widget(output_dir=folder)
            self.assertFalse(widget.load_latest())
            data = report()
            data["task_id"] = "synthetic-task"
            path.write_text(json.dumps(data))
            archive = folder / "history" / "synthetic-task"
            archive.mkdir(parents=True)
            (archive / "full_analysis.json").write_text(json.dumps(data))
            self.assertTrue(widget.load_latest())
            self.assertEqual(widget.history_combo.count(), 1)
            self.assertEqual(widget.current_report_path, path.resolve())

    def test_role_reports_loaded_from_artifact_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            artifacts = folder / "artifacts"
            artifacts.mkdir()
            (artifacts / "role_reports.json").write_text(json.dumps([
                {"role": "PRICE", "symbol": "600001.SH", "rationale": "价格角色完整结论"}]))
            data = report()
            data["research_artifacts"] = str(artifacts)
            path = folder / "full_analysis.json"
            path.write_text(json.dumps(data))
            widget = self.widget(output_dir=folder)
            self.assertTrue(widget.load_report(path))
            widget.results_table.selectRow(0)
            self.assertIn("价格角色完整结论", widget.detail_output.toPlainText())

    def test_role_details_never_include_another_stock(self):
        widget = self.widget()
        data = report()
        data["role_reports"] = {
            "PRICE": {"600001.SH": {"conclusion": "所选股票价格"},
                      "600002.SH": {"conclusion": "其他股票价格"}},
            "EVENT": {"symbol": "600002.SH", "conclusion": "其他股票事件"},
            "INDUSTRY": {"conclusion": "共享行业结论"},
        }
        widget.render_report(data)
        text = widget.detail_output.toPlainText()
        self.assertIn("所选股票价格", text)
        self.assertIn("共享行业结论", text)
        self.assertNotIn("其他股票", text)

    def archive_fixture(self, folder):
        data = report()
        data.update(task_id="task-fixture", snapshot_id="snapshot-fixture", archive_db=str(folder / "archive.db"))
        data["stocks"][0].update(prediction_id="prediction-fixture", settlement_status="pending", decision="REVIEW_REQUIRED")
        record = {"prediction_id": "prediction-fixture", "task_id": "task-fixture", "symbol": "600001.SH",
                  "snapshot_id": "snapshot-fixture", "is_mock": False, "status": "settled", "actual_return": 0.0325,
                  "settled_at": "2026-11-24"}
        with closing(sqlite3.connect(data["archive_db"])) as connection:
            connection.execute("CREATE TABLE forecast_archives (prediction_id TEXT PRIMARY KEY, payload_json TEXT NOT NULL)")
            connection.commit()
        self.write_archive(data, record)
        return data, record

    def write_archive(self, data, record):
        with closing(sqlite3.connect(data["archive_db"])) as connection:
            connection.execute("INSERT OR REPLACE INTO forecast_archives VALUES (?, ?)",
                               ("prediction-fixture", json.dumps(record)))
            connection.commit()

    def test_archive_settlement_is_read_only_refreshable_and_does_not_mutate_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            data, record = self.archive_fixture(folder)
            original = json.dumps(data)
            path = folder / "full_analysis.json"
            path.write_text(original)
            widget = self.widget(output_dir=folder)
            widget.render_report(data, path)
            self.assertEqual(widget.results_table.item(0, 5).text(), "+3.25%")
            self.assertEqual(widget.results_table.item(0, 6).text(), "待复核")
            self.assertIn("已结算 2", widget.summary_label.text())
            self.assertIn("2026-11-24", widget.detail_output.toPlainText())
            self.assertIsNone(data["stocks"][0]["actual_return_5d_pct"])
            self.assertEqual(json.dumps(data), original)
            self.assertEqual(path.read_text(), original)
            record["actual_return"] = -0.04
            self.write_archive(data, record)
            widget.load_latest()
            self.assertEqual(widget.results_table.item(0, 5).text(), "-4.00%")

    def test_archive_mismatches_and_nonfinite_values_never_join(self):
        with tempfile.TemporaryDirectory() as tmp:
            data, record = self.archive_fixture(Path(tmp))
            widget = self.widget(output_dir=tmp)
            for key, value in (("prediction_id", "wrong"), ("task_id", "wrong"), ("snapshot_id", "wrong"),
                               ("symbol", "600002.SH"), ("is_mock", True), ("is_mock", "false"),
                               ("actual_return", float("inf")), ("actual_return", True), ("status", "pending")):
                with self.subTest(key=key, value=value):
                    self.write_archive(data, dict(record, **{key: value}))
                    widget.render_report(data)
                    self.assertEqual(widget.results_table.item(0, 5).text(), "待结算")

    def test_missing_archive_is_not_created_and_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = report()
            missing = Path(tmp) / "absent.db"
            data["archive_db"] = str(missing)
            widget = self.widget(output_dir=tmp)
            widget.render_report(data)
            self.assertFalse(missing.exists())
            self.assertEqual(widget.results_table.item(0, 5).text(), "待结算")
            self.assertIn("结算档案不可用", widget.status_label.text())


if __name__ == "__main__":
    unittest.main()
