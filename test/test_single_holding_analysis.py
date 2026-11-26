"""Single holding runs must be isolated and deduplicated in desktop memory."""
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import pytest
from PyQt6.QtCore import QEventLoop, QTimer, Qt
from PyQt6.QtWidgets import QApplication

@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def pool(root):
    (root/'hold_stock.json').write_text(json.dumps({'hold_stocks':[
        {'symbol':s,'name':s,'buy_flag':'watch'} for s in ('000039.SZ','300573.SZ')]}))


def wait_done(controller):
    loop=QEventLoop(); codes=[]
    controller.finished.connect(lambda c:(codes.append(c),loop.quit()))
    QTimer.singleShot(4000,loop.quit);loop.exec()
    assert codes
    return codes[-1]


def test_cli_single_only_allowed_for_hold():
    from src.research.cli_parser import parse_cli_argv, CliValidationError
    args=parse_cli_argv(['--mode','hold','--holding-symbol','000039.SZ'])
    assert args.holding_symbol=='000039.SZ'
    with pytest.raises(CliValidationError):
        parse_cli_argv(['--mode','select','--holding-symbol','000039.SZ'])


def test_single_workflow_publishes_only_target(tmp_path):
    from src.research.workflow import run_research_workflow
    pool(tmp_path)
    summary=tmp_path/'full_analysis.json';summary.write_text('previous aggregate')
    progress=tmp_path/'holding_progress.json';progress.write_text('previous progress')
    args=SimpleNamespace(output_dir=str(tmp_path),mode='hold',data_identity='real',
                         holding_symbol='000039.SZ',as_of='2026-11-24')
    report={'ok':True,'data_identity':'real','report_kind':'prediction','task_id':'single-test',
            'stocks':[{'symbol':'000039.SZ'}]}
    with patch('src.research.live_analysis._run_single_analysis',return_value=report) as run:
        result=run_research_workflow(args)
    assert run.call_args.kwargs['symbol']=='000039.SZ'
    assert run.call_args.kwargs['publish'] is False
    assert result['ok']
    assert list((tmp_path/'000039.SZ').glob('*.json'))
    assert not (tmp_path/'300573.SZ').exists()
    assert summary.read_text()=='previous aggregate'
    assert progress.read_text()=='previous progress'
    args.holding_symbol='600519.SH'
    with pytest.raises(ValueError,match='分析范围'):
        run_research_workflow(args)


def test_controllers_deduplicate_allow_other_stock_and_release(app,tmp_path):
    from src.qt.analysis_controller import AnalysisController
    pool(tmp_path)
    a,b,c= [AnalysisController(tmp_path) for _ in range(3)]
    for ctrl in (a,b,c):
        ctrl.build_command=lambda *a,**k:[sys.executable,'-c','import time;time.sleep(.15);raise SystemExit(7)']
    try:
        assert a.start('hold',holding_symbol='000039.SZ')
        assert not b.start('hold',holding_symbol='000039.SZ')
        assert c.start('hold',holding_symbol='300573.SZ')
        assert wait_done(a)==7
        if c.is_running: wait_done(c)
        assert b.start('hold',holding_symbol='000039.SZ')
        assert wait_done(b)==7
        assert not list(tmp_path.glob('*.lock'))
    finally:
        for ctrl in (a,b,c):ctrl.shutdown()


def test_single_reads_daily_not_global_report(app,tmp_path):
    from src.qt.analysis_controller import AnalysisController
    from src.research.daily_reports import daily_report_path
    pool(tmp_path)
    summary=tmp_path/'full_analysis.json';summary.write_text('unchanged')
    report={'ok':True,'data_identity':'real','report_kind':'prediction',
            'task_id':'test-single','stocks':[{'symbol':'000039.SZ'}]}
    daily=daily_report_path(tmp_path,symbol='000039.SZ')
    code=f'from pathlib import Path;p=Path({str(daily)!r});p.parent.mkdir();p.write_text({json.dumps(report)!r})'
    ctrl=AnalysisController(tmp_path);ready=[]
    ctrl.report_ready.connect(lambda r,p:ready.append((r,p)))
    ctrl.build_command=lambda *a,**k:[sys.executable,'-c',code]
    try:
        assert ctrl.start('hold',holding_symbol='000039.SZ')
        assert wait_done(ctrl)==0
        assert ready[0][1]==str(daily)
        assert summary.read_text()=='unchanged'
    finally:ctrl.shutdown()


def test_row_button_tracks_busy_state_across_refresh(app,tmp_path):
    from src.qt.report_pages import HoldingReportPage
    pool(tmp_path);page=HoldingReportPage(tmp_path);requests=[]
    page.single_analysis_requested.connect(requests.append)
    try:
        page.load_latest()
        button=page.analysis_buttons['000039.SZ'];button.click()
        assert requests==['000039.SZ']
        page.set_stock_running('000039.SZ',True)
        page.load_latest()
        assert not page.analysis_buttons['000039.SZ'].isEnabled()
        assert page.analysis_buttons['000039.SZ'].text()=='分析中…'
        assert page.analysis_buttons['300573.SZ'].isEnabled()
        page.set_stock_running('000039.SZ',False)
        assert page.analysis_buttons['000039.SZ'].isEnabled()
    finally:page.close()


def test_batch_cannot_overlap_single_and_releases_after_cancel(app,tmp_path):
    from src.qt.analysis_controller import AnalysisController
    pool(tmp_path)
    single=AnalysisController(tmp_path);batch=AnalysisController(tmp_path)
    for ctrl in (single,batch):
        ctrl.build_command=lambda *a,**k:[sys.executable,'-c','import time;time.sleep(10)']
    try:
        assert single.start('hold',holding_symbol='000039.SZ')
        assert not batch.start('hold')
        QTimer.singleShot(50,single.cancel)
        assert wait_done(single)==130
        assert batch.start('hold')
        assert not single.start('hold',holding_symbol='300573.SZ')
        QTimer.singleShot(50,batch.cancel)
        assert wait_done(batch)==130
    finally:single.shutdown();batch.shutdown()


def test_failed_start_releases_stock(app,tmp_path):
    from src.qt.analysis_controller import AnalysisController
    pool(tmp_path);ctrl=AnalysisController(tmp_path)
    ctrl.build_command=lambda *a,**k:['/not/a/real/executable']
    try:
        assert ctrl.start('hold',holding_symbol='000039.SZ')
        assert wait_done(ctrl)==1
        ctrl.build_command=lambda *a,**k:[sys.executable,'-c','raise SystemExit(7)']
        assert ctrl.start('hold',holding_symbol='000039.SZ')
        assert wait_done(ctrl)==7
    finally:ctrl.shutdown()


def test_manager_prevents_repeated_row_clicks_and_refreshes(app,tmp_path):
    from src.qt.main_window import MainWindow
    from src.research.daily_reports import daily_report_path
    from src.qt.analysis_controller import AnalysisController
    pool(tmp_path);window=MainWindow(output_dir=tmp_path,settings_path=tmp_path/'agents.json')
    symbol='000039.SZ';daily=daily_report_path(tmp_path,symbol=symbol)
    report={'ok':True,'data_identity':'real','report_kind':'prediction','task_id':'button-run',
            'generated_at':'2026-11-24T16:00:00+08:00','stocks':[{'symbol':symbol}]}
    code=f'import time;time.sleep(.1);from pathlib import Path;p=Path({str(daily)!r});p.parent.mkdir();p.write_text({json.dumps(report)!r})'
    try:
        window.hold_analysis_page.load_latest()
        stock_list = window.hold_analysis_page.stock_list
        for index in range(stock_list.count()):
            if stock_list.item(index).data(Qt.ItemDataRole.UserRole) == symbol:
                stock_list.setCurrentRow(index)
                break
        with patch.object(AnalysisController,'build_command',return_value=[sys.executable,'-c',code]) as build:
            window.hold_analysis_page.analysis_buttons[symbol].click()
            ctrl=window.single_stock_analysis.controllers[symbol]
            assert not window.single_stock_analysis.start(symbol)
            assert not window.hold_analysis_page.analysis_buttons[symbol].isEnabled()
            assert window.hold_analysis_page.stop_button.isEnabled()
            assert wait_done(ctrl)==0
            assert build.call_count==1
        assert not window.single_stock_analysis.controllers
        assert window.hold_analysis_page.current_report['task_id']=='button-run'
        assert window.hold_analysis_page.analysis_buttons[symbol].isEnabled()
        assert window.hold_analysis_page.output_dir==tmp_path
    finally:window.close()


def test_combined_run_reserves_new_pool_members(app,tmp_path):
    from src.qt.analysis_controller import AnalysisController
    pool(tmp_path);batch=AnalysisController(tmp_path);single=AnalysisController(tmp_path)
    batch.build_command=lambda *a,**k:[sys.executable,'-c','import time;time.sleep(.2);raise SystemExit(7)']
    single.build_command=batch.build_command
    try:
        assert batch.start('both')
        data=json.loads((tmp_path/'hold_stock.json').read_text())
        data['hold_stocks'].append({'symbol':'600519.SH','buy_flag':'watch'})
        (tmp_path/'hold_stock.json').write_text(json.dumps(data))
        assert not single.start('hold',holding_symbol='600519.SH')
        assert wait_done(batch)==7
    finally:batch.shutdown();single.shutdown()


def test_single_accepts_actual_publication_path_across_midnight(app,tmp_path):
    from src.qt.analysis_controller import AnalysisController
    from datetime import datetime, timedelta
    pool(tmp_path);ctrl=AnalysisController(tmp_path);ready=[]
    ctrl.report_ready.connect(lambda r,p:ready.append(p))
    next_day=(datetime.now().date()+timedelta(days=1)).isoformat()
    daily=tmp_path/'000039.SZ'/f'{next_day}.json'
    report={'ok':True,'data_identity':'real','report_kind':'prediction','task_id':'cross-midnight',
            'stocks':[{'symbol':'000039.SZ'}]}
    script=(f'import json;from pathlib import Path;from datetime import datetime;'
            f'r={report!r};r["generated_at"]=datetime.now().astimezone().isoformat();'
            f'p=Path({str(daily)!r});p.parent.mkdir();p.write_text(json.dumps(r));'
            f'print("HOLDING_REPORT_READY "+json.dumps({{"symbol":"000039.SZ","path":str(p)}}),flush=True)')
    ctrl.build_command=lambda *a,**k:[sys.executable,'-c',script]
    try:
        assert ctrl.start('hold',holding_symbol='000039.SZ')
        assert wait_done(ctrl)==0
        assert ready==[str(daily)]
    finally:ctrl.shutdown()
