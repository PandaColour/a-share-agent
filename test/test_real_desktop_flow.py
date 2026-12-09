"""Offline contracts for the real selection / pool prediction desktop flow."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtWidgets import QApplication
from src.qt.analysis_controller import AnalysisController, PROJECT_ROOT
from src.qt.analysis_widget import AnalysisWidget
from test_tracking_async import wait_for_refresh
from src.qt.research_results_widget import ResearchResultsWidget
from src.research.desktop_report import validate_report


def selection(**updates):
    return dict(ok=True, data_identity='real', mode='select', report_kind='selection',
                task_id='one-run', stocks=[{'symbol': '000001.SZ', 'monitor': True}], **updates)


class RealDesktopFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_commands_keep_modes_and_never_override_pool(self):
        controller = AnalysisController()
        self.assertEqual(controller.output_dir, PROJECT_ROOT / 'outputs')
        for mode in ('select', 'hold', 'both'):
            command = controller.build_command(mode)
            self.assertEqual(command[command.index('--mode') + 1], mode)
            self.assertEqual(command[command.index('--data-identity') + 1], 'real')
            self.assertNotIn('--symbols', command)
        for kwargs in ({'data_identity': 'mock'}, {'symbols': '000001.SZ'}):
            with self.assertRaises(ValueError):
                controller.build_command('both', **kwargs)

    def test_controls_and_finish_message_follow_stage(self):
        with tempfile.TemporaryDirectory() as output:
            widget = AnalysisWidget(output_dir=output)
            self.addCleanup(widget.close)
            self.assertFalse(hasattr(widget, 'identity_combo'))
            self.assertFalse(hasattr(widget, 'symbols_input'))
            completed_messages = []
            widget.analysis_finished.connect(lambda code: completed_messages.append(widget.status_label.text()))
            with patch.object(widget.controller, 'start') as start:
                for index, mode in enumerate(('select', 'hold')):
                    widget.schedule_mode.setCurrentIndex(index)
                    widget.execute_now_btn.click()
                    self.assertEqual(start.call_args.args[0], mode)
                    self.assertNotIn('symbols', start.call_args.kwargs)
                    widget._finished(0)
                    if mode == 'select':
                        self.assertIn('股票池', widget.status_label.text())
                        self.assertNotIn('预测已更新', widget.status_label.text())
                    else:
                        self.assertIn('预测', completed_messages[-1])
                        self.assertEqual(start.call_args.args[0], 'article')
                        widget._finished(0)
                        self.assertIn('公众号草稿已生成', widget.status_label.text())

    def test_schedule_defaults_to_selection_then_hold(self):
        from PyQt6.QtCore import QTime
        with tempfile.TemporaryDirectory() as output:
            widget = AnalysisWidget(output_dir=output)
            self.addCleanup(widget.close)
            self.assertEqual(widget.schedule_mode.currentData(), 'both')
            self.assertEqual(widget.schedule_mode.currentText(), '选股 → 持股 → 公众号')
            widget.schedule_btn.click()
            self.assertIn('选股 → 持股 → 公众号', widget.schedule_status_label.text())
            self.assertFalse(widget.schedule_mode.isEnabled())
            widget.scheduled_time = QTime(0, 0, 0)
            widget.last_execution_date = None
            with patch.object(widget.controller, 'start', return_value=True) as start, patch('src.qt.analysis_widget.datetime') as clock:
                clock.now.return_value = datetime(2026, 11, 23, 7, 30)
                widget.check_scheduled_time()
                self.assertEqual(start.call_args.args[0], 'both')
                widget.check_scheduled_time()
                self.assertEqual(start.call_count, 1)
            widget.schedule_btn.click()
            self.assertFalse(widget.timer.isActive())

    def test_timer_routes_weekdays_saturday_and_sunday_once_per_day(self):
        from PyQt6.QtCore import QTime
        with tempfile.TemporaryDirectory() as output:
            widget = AnalysisWidget(output_dir=output)
            self.addCleanup(widget.close)
            widget.scheduled_time = QTime(0, 0, 0)
            monday = datetime(2026, 11, 23, 7, 30)
            with patch('src.qt.analysis_widget.datetime') as clock, patch.object(widget, 'start_analysis') as start:
                for day in range(7):
                    with self.subTest(day=day):
                        clock.now.return_value = monday + timedelta(days=day)
                        start.reset_mock()
                        widget.check_scheduled_time()
                        widget.check_scheduled_time()
                        if day == 6:
                            start.assert_not_called()
                        else:
                            start.assert_called_once_with('review' if day == 5 else 'both', write_article_after=True)
                        self.assertEqual(widget.last_execution_date, clock.now.return_value.date())
                clock.now.return_value = monday + timedelta(days=7)
                widget.check_scheduled_time()
                start.assert_called_once_with('both', write_article_after=True)

    def test_weekend_manual_execution_keeps_selected_task(self):
        with tempfile.TemporaryDirectory() as output:
            widget = AnalysisWidget(output_dir=output)
            self.addCleanup(widget.close)
            with patch('src.qt.analysis_widget.datetime') as clock, patch.object(widget, 'start_analysis') as start:
                for day in (28, 29):
                    clock.now.return_value = datetime(2026, 11, day, 7, 30)
                    for mode in ('select', 'hold', 'both'):
                        start.reset_mock()
                        widget.schedule_mode.setCurrentIndex(widget.schedule_mode.findData(mode))
                        widget.execute_now_btn.click()
                        start.assert_called_once_with(mode, write_article_after=True)

    def test_entry_rejects_mock_and_symbol_override(self):
        from win_main import parse_args
        for argv in (['--data-identity', 'mock'], ['--symbols', '000001.SZ']):
            with self.assertRaises(SystemExit):
                parse_args(argv)
        self.assertEqual(parse_args([]).data_identity, 'real')

    def test_report_rejects_mock_even_when_loaded_explicitly(self):
        widget = ResearchResultsWidget()
        self.addCleanup(widget.close)
        valid = selection()
        self.assertTrue(widget.render_report(valid))
        invalid = dict(valid, data_identity='mock')
        with self.assertRaises(ValueError):
            validate_report(invalid)
        self.assertFalse(widget.render_report(invalid))
        self.assertEqual(widget.current_report, valid)

    def test_dated_reports_with_same_task_are_not_lost(self):
        with tempfile.TemporaryDirectory() as output:
            folder = Path(output)
            for name, kind, symbol in [('大盘', 'selection', '000001.SZ'), ('000001.SZ', 'prediction', '000001.SZ'), ('600519.SH', 'prediction', '600519.SH')]:
                path = folder / name / '2026-11-18.json'
                path.parent.mkdir()
                data = dict(selection(), report_kind=kind, stocks=[{'symbol': symbol}])
                path.write_text(json.dumps(data), encoding='utf-8')
            widget = ResearchResultsWidget(output_dir=folder)
            self.addCleanup(widget.close)
            self.assertTrue(widget.load_latest())
            self.assertEqual(widget.history_combo.count(), 3)

    def test_selection_report_does_not_present_pending_predictions(self):
        widget = ResearchResultsWidget()
        self.addCleanup(widget.close)
        self.assertTrue(widget.render_report(selection()))
        self.assertIn('选股', widget.prediction_note.text())
        for column in (3, 4, 5):
            self.assertTrue(widget.results_table.isColumnHidden(column))
        self.assertNotIn('待结算', widget.detail_output.toPlainText())

    def test_empty_pool_success_does_not_claim_predictions_updated(self):
        with tempfile.TemporaryDirectory() as output:
            widget = AnalysisWidget(output_dir=output)
            self.addCleanup(widget.close)
            report = dict(selection(), mode='both', report_kind='prediction', stocks=[])
            path = Path(output) / 'full_analysis.json'
            path.write_text(json.dumps(report), encoding='utf-8')
            widget._report_ready(report, str(path))
            widget._finished(0)
            self.assertIn('股票池为空', widget.status_label.text())
            self.assertNotIn('预测已更新', widget.status_label.text())

    def test_custom_output_directory_owns_holdings_comparison_and_saves(self):
        from src.qt.main_window import MainWindow
        from src.research.daily_reports import write_daily_report
        from PyQt6.QtWidgets import QMessageBox, QDialog
        from src.qt.holdings_widget import TrackingStatusDialog
        with tempfile.TemporaryDirectory() as output:
            root = Path(output)
            chosen = root / 'chosen'
            chosen.mkdir()
            default = root / 'default' / 'hold_stock.json'
            default.parent.mkdir()
            default.write_text(json.dumps({'hold_stocks': []}), encoding='utf-8')
            untouched = default.read_bytes()
            held = {'symbol': '000001.SZ', 'name': 'fixture', 'cost': 10,
                    'purchase_date': '2026-11-01', 'buy_flag': 'buy'}
            pool = chosen / 'hold_stock.json'
            pool.write_text(json.dumps({'hold_stocks': [held]}), encoding='utf-8')
            candidate = {'symbol': '600519.SH', 'name': 'fixture candidate',
                         'selection_reason': 'fixture evidence', 'evidence_ids': ['news:1', 'market:1']}
            report = dict(selection(), stocks=[candidate])
            write_daily_report(report, chosen)
            with patch('src.utils.hold_stock_io.HOLD_STOCK_PATH', default), \
                 patch('src.research.daily_reports.get_output_dir',
                       side_effect=lambda value=None: Path(value) if value is not None else default.parent), \
                 patch.object(TrackingStatusDialog, 'exec', return_value=QDialog.DialogCode.Accepted), \
                 patch.object(TrackingStatusDialog, 'values', return_value=('sell', None, None)), \
                 patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes), \
                 patch.object(QMessageBox, 'information'), \
                 patch.object(QMessageBox, 'critical') as error, \
                 patch.object(QMessageBox, 'warning') as warning:
                window = MainWindow(output_dir=chosen, settings_path=root / 'agents.json')
                self.addCleanup(window.close)
                holdings = window.holdings_widget
                holdings.reload_pool()
                wait_for_refresh(holdings)
                self.assertEqual(holdings.holdings_table.rowCount(), 1)
                self.assertEqual(holdings.holdings_table.item(0, 0).text(), held['symbol'])
                holdings.handle_trade_action(dict(held, current_price=12))
                self.assertEqual(json.loads(pool.read_text())['hold_stocks'][0]['buy_flag'], 'sell')
                from src.qt.stock_comparison_widget import StockComparisonWidget
                comparison = StockComparisonWidget(output_dir=chosen)
                self.addCleanup(comparison.close)
                self.assertEqual(comparison.comparison_table.rowCount(), 1)
                self.assertEqual(comparison.comparison_table.item(0, 0).text(), candidate['symbol'])
                comparison.comparison_table.cellWidget(0, 7).click()
                rows = json.loads(pool.read_text())['hold_stocks']
                self.assertEqual([row['symbol'] for row in rows], [held['symbol'], candidate['symbol']])
                self.assertEqual(rows[1]['buy_flag'], 'watch')
                comparison.load_comparison_data()
                self.assertEqual(comparison.comparison_table.rowCount(), 0)
                holdings.reload_pool()
                wait_for_refresh(holdings)
                self.assertEqual(holdings.holdings_table.rowCount(), 1)
                self.assertEqual(holdings.holdings_table.item(0, 0).text(), candidate['symbol'])
                self.assertEqual(default.read_bytes(), untouched)
                error.assert_not_called()
                warning.assert_not_called()

    def test_injected_default_root_still_migrates_legacy_pool(self):
        from src.qt.main_window import MainWindow
        with tempfile.TemporaryDirectory() as output:
            root = Path(output)
            default = root / 'outputs' / 'hold_stock.json'
            legacy = root / 'legacy.json'
            legacy.write_text(json.dumps({'hold_stocks': [{'symbol': '000001.SZ'}]}))
            original = legacy.read_bytes()
            with patch('src.utils.hold_stock_io.HOLD_STOCK_PATH', default), \
                 patch('src.utils.hold_stock_io.LEGACY_HOLD_STOCK_PATH', legacy):
                window = MainWindow(output_dir=default.parent, settings_path=root / 'agents.json')
                self.addCleanup(window.close)
                self.assertTrue(default.is_file())
                self.assertEqual(default.read_bytes(), original)
                self.assertEqual(legacy.read_bytes(), original)

    def test_market_navigation_runs_select(self):
        from src.qt.main_window import MainWindow
        with tempfile.TemporaryDirectory() as output:
            widget = MainWindow(output_dir=output, settings_path=Path(output) / 'agents.json')
            self.addCleanup(widget.close)
            self.assertIn('选股分析', widget.analysis_btn.text())
            with patch.object(widget.analysis_widget, 'start_analysis') as start:
                widget.start_industry()
                start.assert_called_once_with('select')

if __name__ == '__main__':
    unittest.main()
