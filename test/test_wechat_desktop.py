import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from unittest.mock import patch
from datetime import datetime
import pytest
from PyQt6.QtWidgets import QApplication
from src.qt.main_window import MainWindow
from src.qt.analysis_widget import AnalysisWidget
from src.qt.analysis_controller import AnalysisController
from src.research.cli_parser import parse_cli_argv

@pytest.fixture(scope='module')
def app():
    return QApplication.instance() or QApplication([])


def test_new_page_button_uses_article_and_role(app,tmp_path):
    w=MainWindow(output_dir=tmp_path,settings_path=tmp_path/'settings.json')
    try:
        w.media_btn.click()
        assert w.stacked_widget.currentWidget() is w.media_widget
        assert 'MEDIA' in w.agent_settings_widget.role_combos
        with patch.object(w.analysis_widget,'start_analysis') as start, patch('src.research.wechat_article.today',return_value='2026-12-04'):
            w.media_widget.write_button.click()
            start.assert_called_once_with('article')
        args=parse_cli_argv(['--mode','article','--role-backends','{"MEDIA":"codex"}'])
        assert args.mode=='article' and args.role_backends['MEDIA']=='codex'
    finally:w.close()


@pytest.mark.parametrize('mode,code,expect', [('both',0,True),('hold',0,True),('both',1,False),('both',130,False),('select',0,False)])
def test_schedule_writes_only_after_success(app,tmp_path,mode,code,expect):
    w=AnalysisWidget(output_dir=tmp_path)
    try:
        w.schedule_mode.setCurrentIndex(w.schedule_mode.findData(mode))
        with patch.object(w.controller,'start',return_value=True) as start, patch('src.qt.analysis_widget.datetime') as clock:
            clock.now.return_value = datetime(2026, 11, 23, 7, 30)
            w.execute_scheduled_analysis()
            assert start.call_count==1 and start.call_args.args[0]==mode
            w._finished(code)
            assert start.call_count==(2 if expect else 1)
            if expect: assert start.call_args.args[0]=='article'
    finally:w.close()


def test_manual_hold_does_not_auto_write(app,tmp_path):
    w=AnalysisWidget(output_dir=tmp_path)
    try:
        with patch.object(w.controller,'start',return_value=True) as start:
            w.start_analysis('hold');w._finished(0)
            assert start.call_count==1
    finally:w.close()


def test_article_command_uses_real_runtime(app,tmp_path):
    c=AnalysisController(tmp_path)
    cmd=c.build_command('article',settings={'default_backend':'dsh','role_backends':{'MEDIA':'claude'}})
    assert cmd[cmd.index('--mode')+1]=='article'
    assert cmd[cmd.index('--data-identity')+1]=='real'


def test_word_only_preview_and_open(app,tmp_path):
    from src.qt.wechat_widget import WechatWidget
    from src.research.wechat_article import article_path
    from src.research.wechat_docx import build_article_docx
    from test_wechat_html import compact_content
    text,context,_=compact_content();context['as_of']=article_path(tmp_path).stem
    path=article_path(tmp_path);path.parent.mkdir(parents=True)
    report=dict(ok=True,report_kind='article',data_identity='real',stocks=[],errors=[],
        as_of=context['as_of'],generated_at=context['as_of']+'T10:00:00+08:00',text=text,inputs=context)
    path.write_bytes(build_article_docx(report))
    page=WechatWidget(tmp_path)
    try:
        assert page.docx_button.isEnabled()
        assert not hasattr(page,'html_button') and not hasattr(page,'copy_html_button')
        assert '英维克' in page.preview.toPlainText()
        with patch('src.qt.wechat_widget.QDesktopServices.openUrl',return_value=True) as opened:
            page.docx_button.click()
            assert opened.call_args.args[0].toLocalFile()==str(path)
    finally:page.close()


def test_cleanup_flag_only_in_scheduled_article_chain(app,tmp_path):
    w=AnalysisWidget(output_dir=tmp_path)
    try:
        with patch.object(w.controller,'start',return_value=True) as start, patch('src.qt.analysis_widget.datetime') as clock:
            clock.now.return_value=datetime(2026,12,3,6,15)
            w.execute_scheduled_analysis();w._finished(0)
            assert start.call_args.kwargs['cleanup_after_article'] is True
            w.execute_now();w._finished(0)
            assert 'cleanup_after_article' not in start.call_args.kwargs
        cmd=w.controller.build_command('article',cleanup_after_article=True)
        assert '--cleanup-after-article' in cmd
        assert parse_cli_argv(['--mode','article','--cleanup-after-article']).cleanup_after_article
    finally:w.close()
