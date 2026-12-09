"""Shared desktop process lifecycle; all actions execute the multiagent CLI."""
import codecs
import json
from pathlib import Path
from src.utils.app_config import get_output_dir
import re
import sys
import uuid
from datetime import datetime
from src.research.desktop_report import validate_report

from PyQt6.QtCore import QObject, QProcess, QProcessEnvironment, pyqtSignal

PROJECT_ROOT = Path(__file__).resolve().parents[2]



class AnalysisController(QObject):
    output = pyqtSignal(str)
    started = pyqtSignal()
    finished = pyqtSignal(int)
    report_ready = pyqtSignal(dict, str)
    stock_report_ready = pyqtSignal(dict, str)

    def __init__(self, output_dir=None, parent=None):
        super().__init__(parent)
        self.output_dir = get_output_dir(output_dir)
        self.process = None
        self._completed = True
        self._cancelled = False
        self._before = None
        self._holding_symbol = None
        self.reserved_symbols = []
        self._result_path = self.output_dir / 'full_analysis.json'

    @property
    def is_running(self):
        return not self._completed

    def build_command(self, mode, *, settings=None, symbols='', data_identity='real', resume_selection_run=None, holding_symbol=None, cleanup_after_article=False):
        if mode not in {'select', 'hold', 'both', 'review', 'article', 'weekly_article'}:
            raise ValueError('分析模式必须为 select、hold、both、review、article 或 weekly_article')
        if resume_selection_run and mode not in {'select', 'both'}:
            raise ValueError('续跑选股只允许 select 或 both 模式')
        if data_identity != 'real':
            raise ValueError('仅支持真实数据，模拟分析已停用')
        if symbols:
            raise ValueError('股票范围统一使用 outputs/hold_stock.json，不支持手工覆盖')
        settings = settings or {'default_backend':'dsh','role_backends':{}}
        from src.research.agent_settings import RESEARCH_ROLES, validate_agent_settings
        settings = validate_agent_settings(settings)
        effective_roles = {role: settings['role_backends'].get(role, settings['default_backend'])
                           for role in RESEARCH_ROLES}
        cmd = [sys.executable, str(PROJECT_ROOT/'main.py'), '--engine','v2', '--mode',mode,
               '--data-identity','real', '--output-dir',str(self.output_dir),
               '--backend',settings['default_backend'], '--role-backends',json.dumps(effective_roles)]
        if resume_selection_run:
            cmd.extend(['--resume-selection-run', str(Path(resume_selection_run).expanduser().resolve())])
        if holding_symbol:
            from src.utils.hold_stock_io import validate_stock_symbol
            if mode != 'hold':
                raise ValueError('单股立刻分析仅允许 hold 模式')
            cmd.extend(['--holding-symbol', validate_stock_symbol(holding_symbol)])
        if cleanup_after_article:
            if mode != 'article': raise ValueError('过程清理仅允许在公众号成功后执行')
            cmd.append('--cleanup-after-article')
        return cmd

    def _signature(self):
        try:
            st = self._result_path.stat()
            return st.st_ino, st.st_mtime_ns, st.st_size
        except FileNotFoundError:
            return None

    def start(self, mode='both', **options):
        if self.is_running:
            return False
        from src.qt.analysis_jobs import reserve
        from src.qt.report_repository import pool_stocks
        from src.research.daily_reports import daily_report_path
        try:
            self._mode = mode
            self._holding_symbol = options.get('holding_symbol')
            symbols = ([row['symbol'] for row in pool_stocks(self.output_dir, holding_only=True)]
                       if mode in {'hold', 'both'} and (self.output_dir/'hold_stock.json').exists() else [])
            if self._holding_symbol:
                if mode != 'hold' or self._holding_symbol not in symbols:
                    raise ValueError('该股票不在当前持股分析范围内')
                symbols = [self._holding_symbol]
            self._result_path = (daily_report_path(self.output_dir, symbol=self._holding_symbol)
                                 if self._holding_symbol else self.output_dir / 'full_analysis.json')
            if mode in {'article', 'weekly_article'}:
                from src.research.wechat_article import article_path
                self._result_path = article_path(self.output_dir)
            busy = reserve(self.output_dir, ['*'] if mode in {'both', 'article', 'weekly_article'} else symbols, self)
            if busy:
                self.output.emit('正在分析，未重复启动：' + '、'.join(busy) + '\n')
                return False
            self.reserved_symbols = symbols
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.output.emit(str(exc) + '\n')
            return False
        self._completed = False
        self._cancelled = False
        self._run_started_at = datetime.now().astimezone()
        self.started.emit()
        try:
            self.output_dir.mkdir(parents=True, exist_ok=True)
            command = self.build_command(mode, **options)
            self._data_identity = options.get('data_identity', 'real')
            self._before = self._signature()
            self._decoder = codecs.getincrementaldecoder('utf-8')('replace')
            self._line_buffer = ''
            if self.process:
                self.process.deleteLater()
            self.process = QProcess(self)
            self.process.setWorkingDirectory(str(PROJECT_ROOT))
            self.process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
            env = QProcessEnvironment.systemEnvironment()
            env.insert('PYTHONUNBUFFERED','1')
            env.insert('PYTHONIOENCODING','utf-8')
            self.process.setProcessEnvironment(env)
            self.process.readyReadStandardOutput.connect(self._read)
            self.process.finished.connect(self._process_finished)
            self.process.errorOccurred.connect(self._error)
            self.process.started.connect(lambda: self.cancel() if self._cancelled else None)
            self.output.emit('正在启动多智能体分析…\n')
            self.process.start(command[0], command[1:])
            return True
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.output.emit(str(exc)+'\n')
            self._finish(1)
            return False

    def _read(self):
        data = bytes(self.process.readAllStandardOutput())
        if data:
            chunk = self._decoder.decode(data)
            self.output.emit(chunk)
            self._line_buffer += chunk
            lines = self._line_buffer.split('\n')
            self._line_buffer = lines.pop()[-65536:]
            for line in lines:
                if not line.startswith('HOLDING_REPORT_READY '):
                    continue
                try:
                    event = json.loads(line[len('HOLDING_REPORT_READY '):])
                    from src.utils.hold_stock_io import validate_stock_symbol
                    symbol = validate_stock_symbol(event['symbol'])
                    path = Path(event['path']).resolve()
                    if path.parent != (self.output_dir / symbol).resolve():
                        raise ValueError('单股报告路径越界')
                    report = json.loads(path.read_text(encoding='utf-8'))
                    validate_report(report)
                    if report.get('report_kind') != 'prediction' or [r['symbol'] for r in report['stocks']] != [symbol]:
                        raise ValueError('单股报告类型不匹配')
                    if self._holding_symbol:
                        if symbol != self._holding_symbol or not re.fullmatch(r'\d{4}-\d{2}-\d{2}\.json', path.name):
                            raise ValueError('单股发布事件与请求不匹配')
                        generated = datetime.fromisoformat(report['generated_at'])
                        if generated.tzinfo is None or generated < self._run_started_at:
                            raise ValueError('单股发布事件不是本轮新报告')
                        # No deadline: a job may publish on a later Shanghai day.
                        if path != self._result_path:
                            self._result_path = path
                            self._before = None
                    self.stock_report_ready.emit(report, str(path))
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    self.output.emit(f'增量报告读取失败：{exc}\n')

    def _error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.output.emit(self.process.errorString()+'\n')
            self._finish(1)

    def _process_finished(self, code, status):
        self._read()
        if self._cancelled:
            self._finish(130)
            return
        if status != QProcess.ExitStatus.NormalExit:
            code = code or 1
        if code == 0:
            try:
                if self._signature() == self._before:
                    raise ValueError('未生成本次报告，拒绝将历史结果作为本次成功')
                path = self._result_path
                if getattr(self, '_mode', None) in {'article', 'weekly_article'}:
                    from src.research.wechat_docx import read_article_docx
                    report = read_article_docx(path)
                else:
                    report = json.loads(path.read_text(encoding='utf-8'))
                validate_report(report)
                if self._holding_symbol and (report.get('report_kind') != 'prediction' or
                        [row['symbol'] for row in report['stocks']] != [self._holding_symbol]):
                    raise ValueError('单股报告与请求股票不匹配')
                if report['data_identity'] != self._data_identity:
                    raise ValueError('报告数据身份与本次请求不一致')
                if getattr(self, '_mode', None) in {'article', 'weekly_article'}:
                    if report.get('report_kind') != 'article':
                        raise ValueError('公众号结果类型不匹配')
                    self.report_ready.emit(report, str(path))
                    self._finish(0)
                    return
                task_id = re.sub(r'[^A-Za-z0-9_-]', '_', str(report.get('task_id') or uuid.uuid4().hex))
                history = self.output_dir/'history'/task_id/'full_analysis.json'
                history.parent.mkdir(parents=True,exist_ok=True)
                history.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
                self.report_ready.emit(report,str(path))
            except (OSError, ValueError, TypeError, AttributeError) as exc:
                self.output.emit(f'报告读取失败：{exc}\n')
                code = 1
        self._finish(code)

    def _finish(self, code):
        if self._completed:
            return
        self._completed = True
        from src.qt.analysis_jobs import release
        release(self)
        self.reserved_symbols = []
        self.finished.emit(code)

    def cancel(self):
        if not self.is_running or not self.process:
            return
        self._cancelled = True
        from src.utils.process_tree import terminate_process_tree
        terminate_process_tree(self.process.processId())
        if self._holding_symbol or getattr(self, '_mode', None) in {'article', 'weekly_article'}:
            return
        path = self.output_dir / 'holding_progress.json'
        try:
            progress = json.loads(path.read_text(encoding='utf-8'))
            started = datetime.fromisoformat(progress['started_at'])
            if progress.get('status') == 'RUNNING' and started >= self._run_started_at:
                progress['status'] = 'CANCELLED'
                for symbol in progress.get('requested_symbols', []):
                    progress.setdefault('stock_runs', {}).setdefault(symbol, {'ok':False,'errors':['用户停止分析']})
                from src.utils.hold_stock_io import atomic_write_text
                atomic_write_text(path, json.dumps(progress, ensure_ascii=False, indent=2))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass

    def shutdown(self):
        self.cancel()
        if self.process and self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.waitForFinished(2000)
            if self.process.state() != QProcess.ProcessState.NotRunning:
                self.process.kill()
                self.process.waitForFinished(1000)
