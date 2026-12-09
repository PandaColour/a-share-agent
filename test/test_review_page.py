"""Review navigation and saved-report browsing, without launching agents."""
import json
import os
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import pytest
from PyQt6.QtWidgets import QApplication, QPushButton

from src.qt.review_page import ReviewReportPage


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def save_report(directory, day, **values):
    path = directory / (day + '.json')
    path.write_text(json.dumps(dict(ok=True, data_identity='real', report_kind='review',
        as_of=day, generated_at=day+'T17:00:00+08:00', summary=day+'复盘', **values)))
    return path


def test_history_newest_first_and_invalid_report_does_not_show_stale_success(app, tmp_path):
    directory = tmp_path / '复盘'
    directory.mkdir()
    save_report(directory, '2026-11-20')
    save_report(directory, '2026-11-27')
    (directory / '2026-11-28.json').write_text('{broken')
    page = ReviewReportPage(tmp_path)
    try:
        page.load_latest()
        assert page.history_combo.count() == 3
        assert page.history_combo.itemText(0) == '2026-11-28'
        assert '读取失败' in page.review_browser.toPlainText()
        page.history_combo.setCurrentIndex(1)
        assert page.current_report['as_of'] == '2026-11-27'
        page.history_combo.setCurrentIndex(2)
        assert page.current_report['as_of'] == '2026-11-20'
        page.history_combo.setCurrentIndex(0)
        assert page.current_report is None
        assert '2026-11-20复盘' not in page.review_browser.toPlainText()
    finally:
        page.close()


def test_review_navigation_stays_available_during_run_without_modal(app, tmp_path):
    from src.qt.main_window import MainWindow
    window = MainWindow(output_dir=tmp_path, settings_path=tmp_path / 'agents.json')
    try:
        texts = [b.text() for b in window.selection_page.findChildren(QPushButton)]
        assert '周末复盘' not in texts and '最近复盘' not in texts
        window.review_btn.click()
        assert window.stacked_widget.currentWidget() is window.review_page
        assert '暂无复盘报告' in window.review_page.review_browser.toPlainText()
        with patch.object(window.analysis_widget, 'start_analysis') as start:
            window.review_page.start_button.click()
            start.assert_called_once_with('review')
        window.analysis_widget._active_mode = 'review'
        window.analysis_widget.running_changed.emit(True)
        assert not window.review_page.start_button.isEnabled()
        assert window.review_page.stop_button.isEnabled()
        window.analysis_btn.click()
        assert window.stacked_widget.currentWidget() is window.selection_page
        window._report_ready(dict(ok=True, data_identity='real', report_kind='review', summary='复盘完成'), None)
        assert window.stacked_widget.currentWidget() is window.selection_page
        assert QApplication.activeModalWidget() is None
        assert '复盘完成' in window.review_page.review_browser.toPlainText()
        window.analysis_widget.running_changed.emit(False)
        assert window.review_page.start_button.isEnabled()
    finally:
        window.close()
