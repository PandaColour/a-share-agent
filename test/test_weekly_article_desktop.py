import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from datetime import datetime
from unittest.mock import patch
import pytest
from PyQt6.QtWidgets import QApplication
from src.qt.analysis_widget import AnalysisWidget
from src.qt.analysis_controller import AnalysisController
from src.qt.wechat_widget import WechatWidget
from src.research.cli_parser import parse_cli_argv

@pytest.fixture(scope='module')
def app():
    return QApplication.instance() or QApplication([])

@pytest.mark.parametrize('code,expected', [(0, ['review', 'weekly_article']), (1, ['review']), (130, ['review'])])
def test_saturday_chain(app, tmp_path, code, expected):
    w = AnalysisWidget(output_dir=tmp_path)
    try:
        with patch.object(w.controller, 'start', return_value=True) as start, patch('src.qt.analysis_widget.datetime') as clock:
            clock.now.return_value = datetime(2026, 12, 5, 6, 15)
            w.execute_scheduled_analysis()
            w._finished(code)
            assert [call.args[0] for call in start.call_args_list] == expected
            if code == 0:
                w._finished(1)
                assert len(start.call_args_list) == 2
                assert '复盘已保留' in w.status_label.text()
    finally:
        w.close()

def test_sunday_no_action(app, tmp_path):
    w = AnalysisWidget(output_dir=tmp_path)
    try:
        with patch.object(w.controller, 'start') as start, patch('src.qt.analysis_widget.datetime') as clock:
            clock.now.return_value = datetime(2026, 12, 6, 6, 15)
            w.execute_scheduled_analysis()
            start.assert_not_called()
    finally:
        w.close()

def test_weekly_cli_and_button(app, tmp_path):
    c = AnalysisController(tmp_path)
    cmd = c.build_command('weekly_article')
    assert parse_cli_argv(cmd[2:]).mode == 'weekly_article'
    w = WechatWidget(tmp_path)
    try:
        modes = []
        w.start_requested.connect(modes.append)
        w.weekly_button.click()
        assert modes == ['weekly_article']
        w.set_running(True, writing=True)
        assert not w.weekly_button.isEnabled()
    finally:
        w.close()


def test_primary_article_button_routes_saturday_at_click_time(app, tmp_path):
    w = WechatWidget(tmp_path)
    try:
        modes = []
        w.start_requested.connect(modes.append)
        with patch('src.research.wechat_article.today', return_value='2026-12-05'):
            w.load_latest()
            assert '选股和持股分析' not in w.status_label.text()
            w.write_button.click()
        with patch('src.research.wechat_article.today', return_value='2026-12-07'):
            w.write_button.click()
        assert modes == ['weekly_article', 'article']
    finally:
        w.close()
