import json
from datetime import datetime
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PyQt6.QtWidgets import QApplication
from PyQt6.QtCore import QEventLoop,QTimer

class RestoredDesktopTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls): cls.app=QApplication.instance() or QApplication([])
 def test_old_navigation_and_controls_restored_without_quant(self):
  from src.qt.main_window import MainWindow
  with TemporaryDirectory() as temp:
   w=MainWindow(output_dir=temp,settings_path=Path(temp)/'agents.json');self.addCleanup(w.close)
   self.assertEqual(w.sidebar.width(),180)
   self.assertEqual(w.PAGE_NAMES,['选股分析','持股分析','持股跟踪','自媒体','智能体配置','运行日志','复盘'])
   self.assertEqual(w.stacked_widget.count(),7)
   for index in range(7):
    w.switch_page(index);self.assertEqual(w.stacked_widget.currentIndex(),index)
   for name in ('schedule_mode','schedule_btn','execute_now_btn','output_text'):
    self.assertTrue(hasattr(w.analysis_widget,name))
   self.assertTrue(w.analysis_widget.timer.isActive())
   self.assertFalse(hasattr(w.analysis_widget,'tabs'))
   self.assertFalse(hasattr(w.analysis_widget,'both_btn'))
   self.assertEqual(w.agent_settings_widget.default_combo.currentText(),'dsh')
 def test_explicit_backend_label_matches_execution_and_schedule_is_v2(self):
  from src.qt.main_window import MainWindow
  with TemporaryDirectory() as temp:
   w=MainWindow(output_dir=temp,settings_path=Path(temp)/'agents.json',backend='claude');self.addCleanup(w.close)
   self.assertIn('claude',w.analysis_widget.agent_label.text())
   self.assertEqual(w.agent_settings_widget.default_combo.currentText(),'claude')
   with patch.object(w.analysis_widget.controller,'start') as start, patch('src.qt.analysis_widget.datetime') as clock:
    clock.now.return_value=datetime(2026,11,23,7,30)
    w.analysis_widget.execute_now();self.assertEqual(start.call_args.args[0],'both')
    w.analysis_widget.schedule_mode.setCurrentIndex(1)
    w.analysis_widget.execute_scheduled_analysis();self.assertEqual(start.call_args.args[0],'hold')
    self.assertEqual(start.call_args.kwargs['settings']['default_backend'],'claude')

 def test_scope_and_agent_config_passed_to_v2(self):
  from src.qt.analysis_controller import AnalysisController
  with TemporaryDirectory() as temp:
   c=AnalysisController(output_dir=temp)
   settings={'default_backend':'claude','role_backends':{'PRICE':'codex'}}
   for mode in ('select','hold','both'):
    cmd=c.build_command(mode,settings=settings)
    self.assertEqual(cmd[cmd.index('--mode')+1],mode)
    self.assertEqual(cmd[cmd.index('--backend')+1],'claude')
    mapping=json.loads(cmd[cmd.index('--role-backends')+1])
    self.assertEqual(mapping['PRICE'],'codex')
    self.assertEqual(mapping['RISK'],'claude')
    from src.research.agent_settings import RESEARCH_ROLES
    self.assertEqual(set(mapping),set(RESEARCH_ROLES))
    self.assertNotIn('--symbols',cmd)
 def test_controller_rejects_stale_report_and_cancels(self):
  from src.qt.analysis_controller import AnalysisController
  import sys
  with TemporaryDirectory() as temp:
   c=AnalysisController(output_dir=temp);self.addCleanup(c.shutdown)
   Path(temp,'full_analysis.json').write_text(json.dumps({'ok':True,'stocks':[]}))
   loop=QEventLoop();codes=[];c.finished.connect(lambda code:(codes.append(code),loop.quit()))
   c.build_command=lambda *a,**k:[sys.executable,'-c','print("no fresh report")']
   c.start('both');QTimer.singleShot(5000,loop.quit);loop.exec();self.assertEqual(codes,[1])
   c.build_command=lambda *a,**k:[sys.executable,'-c','import time;time.sleep(20)']
   c.start('both');QTimer.singleShot(100,c.cancel);QTimer.singleShot(5000,loop.quit);loop.exec();self.assertEqual(codes[-1],130)
 def test_invalid_new_report_exits_failure_without_success_signal(self):
  from src.qt.analysis_controller import AnalysisController
  import sys
  with TemporaryDirectory() as temp:
   c=AnalysisController(output_dir=temp);self.addCleanup(c.shutdown)
   loop=QEventLoop();codes=[];reports=[]
   c.finished.connect(lambda code:(codes.append(code),loop.quit()));c.report_ready.connect(lambda r,p:reports.append(r))
   for report in ({'ok':True,'data_identity':'real','stocks':[{}]}, {'ok':True,'stocks':[]}):
    script=f"from pathlib import Path;Path({str(Path(temp)/'full_analysis.json')!r}).write_text({json.dumps(report)!r})"
    c.build_command=lambda *a,**k:[sys.executable,'-c',script]
    c.start('both');QTimer.singleShot(5000,loop.quit);loop.exec()
    self.assertEqual(codes[-1],1)
   self.assertEqual(reports,[])

 def test_success_delivers_report_and_preserves_history(self):
  from src.qt.analysis_controller import AnalysisController
  import sys
  with TemporaryDirectory() as temp:
   c=AnalysisController(output_dir=temp);self.addCleanup(c.shutdown)
   report={'ok':True,'data_identity':'real','task_id':'test-task','stocks':[{'symbol':'000001.SZ'}]}
   script=f"from pathlib import Path;Path({str(Path(temp)/'full_analysis.json')!r}).write_text({json.dumps(report)!r})"
   c.build_command=lambda *a,**k:[sys.executable,'-c',script]
   loop=QEventLoop();codes=[];reports=[];c.finished.connect(lambda code:(codes.append(code),loop.quit()));c.report_ready.connect(lambda r,p:reports.append(r))
   c.start('both');QTimer.singleShot(5000,loop.quit);loop.exec()
   self.assertEqual(codes,[0]);self.assertEqual(reports,[report]);self.assertTrue(Path(temp,'history','test-task','full_analysis.json').exists())

if __name__=='__main__':unittest.main()

class RestoredContentTests(unittest.TestCase):
 def test_media_uses_research_report_without_old_recommendations(self):
  from src.content.xiaohongshu_generator import XiaohongshuContentGenerator
  with TemporaryDirectory() as temp:
   Path(temp,'full_analysis.json').write_text(json.dumps({'ok':True,'data_identity':'real','stocks':[{'symbol':'000001.SZ','monitor':True,'predicted_return_5d_pct':-1.0}]}))
   generator=XiaohongshuContentGenerator()
   with patch.object(generator,'_generate_with_agent',return_value='文案') as invoke,patch.object(generator,'_extract_recent_buys_from_backtest',side_effect=AssertionError('old backtest recommendations called')):
    self.assertEqual(generator.generate_content(temp),'文案')
    self.assertIn('000001.SZ',invoke.call_args.args[0]);self.assertIn('监控不等于买入',invoke.call_args.args[0])
 def test_missing_holdings_price_is_not_replaced_by_cost(self):
  from src.qt.holdings_widget import HoldingsWidget
  app=QApplication.instance() or QApplication([])
  w=HoldingsWidget();self.addCleanup(w.close)
  from src.research.tracking_metrics import calculate_tracking_metrics
  row=calculate_tracking_metrics({'symbol':'000001.SZ','buy_flag':'buy','cost':10,'purchase_date':'2026-11-01'})
  w.update_holdings_table([row])
  self.assertEqual(w.holdings_table.item(0,5).text(),'行情缺失')
  self.assertEqual(w.holdings_table.item(0,6).text(),'—')
