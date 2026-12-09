"""Independent, non-overlapping background schedules for intraday research."""
from PyQt6.QtCore import QObject, QThread, QTimer, pyqtSignal
from src.research.intraday_state import collection_hours, local_time, monitor_slot
from src.research.intraday_service import IntradayService

_WORKERS = set()


def _release(worker):
    _WORKERS.discard(worker)
    worker.deleteLater()


class MonitorWorker(QThread):
    ready = pyqtSignal(str, object)
    progress = pyqtSignal(dict)
    failed = pyqtSignal(str, str)

    def __init__(self, kind, operation):
        super().__init__()
        self.kind, self.operation = kind, operation

    def run(self):
        try:
            self.ready.emit(self.kind, self.operation(self.progress.emit))
        except Exception as exc:
            self.failed.emit(self.kind, f'{type(exc).__name__}: {exc}')


class IntradayController(QObject):
    result_ready = pyqtSignal(dict)
    status_changed = pyqtSignal(str)
    output = pyqtSignal(str)

    def __init__(self, root, settings_provider, parent=None, *, service=None, clock=local_time):
        super().__init__(parent)
        self.service = service or IntradayService(root)
        self.settings_provider, self.clock = settings_provider, clock
        self.enabled = False
        self.closed = False
        self.jobs, self.slots = {}, {}
        self.day_calendar = None
        self.timer = QTimer(self)
        self.timer.setInterval(10000)
        self.timer.timeout.connect(self.tick)

    def set_enabled(self, enabled):
        self.enabled = enabled
        if enabled:
            self.timer.start()
            self.status_changed.emit('盯盘已开启 · 交易日盘中每五分钟判断，仅 watch / buy')
        else:
            self.timer.stop()
            self.service.cancel()
            self.status_changed.emit('盯盘已暂停；已保存的判断保留行情时点')

    def tick(self):
        if not self.enabled or self.closed:
            return
        if self.service.cancelled.is_set():
            if self.jobs:
                return
            self.service.resume()
        now = self.clock()
        day = now.date().isoformat()
        if not self.day_calendar or self.day_calendar['date'] != day:
            self._launch('calendar', int(now.timestamp())//120, lambda emit:self.service.calendar())
            return
        if not self.day_calendar['is_open']:
            self.status_changed.emit(f'{day} 非交易日 · 盯盘与异动采集休息')
            return
        if not collection_hours(now):
            self.status_changed.emit('盯盘待机 · 9:20 开始采集，9:30–11:30 / 13:00–15:00 判断')
            return
        self._launch('news', int(now.timestamp())//120, lambda emit:self.service.collect('news'))
        self._launch('social', int(now.timestamp())//300, lambda emit:self.service.collect('social'))
        slot = monitor_slot(now)
        if slot is None:
            self.status_changed.emit('午间休市 · 新闻与社交继续独立采集')
        elif now.second >= 10:
            try:
                settings = self.settings_provider()
            except ValueError as exc:
                self.status_changed.emit(f'盯盘配置错误：{exc}')
                return
            if self._launch('monitor', slot.isoformat(), lambda emit:self.service.monitor(settings, emit)):
                self.status_changed.emit(f'正在盯盘 · 行情槽 {slot:%H:%M} · 新闻与社交采集独立运行')

    def _launch(self, kind, slot, operation):
        if kind in self.jobs or self.slots.get(kind) == slot:
            return False
        self.slots[kind] = slot
        worker = MonitorWorker(kind, operation)
        self.jobs[kind] = worker
        _WORKERS.add(worker)
        worker.ready.connect(self._received)
        worker.failed.connect(self._failed)
        worker.progress.connect(self._progress)
        worker.finished.connect(self._finished)
        worker.finished.connect(lambda w=worker:_release(w))
        worker.start()
        return True

    def _progress(self, result):
        if self.closed or not self.enabled:
            return
        self.result_ready.emit(result)
        decision = result.get('decision', {})
        self.output.emit(f"[盯盘] {result['symbol']} {decision.get('label') or result.get('message')} · {result['as_of']}")

    def _received(self, kind, value):
        if self.closed or not self.enabled:
            return
        if kind == 'calendar':
            self.day_calendar = value
        elif kind == 'monitor':
            self.status_changed.emit(f'本轮盯盘结束 · {len(value)} 只 · 各股行情与判断时间见表格')
        elif value:
            self.output.emit(f"[盯盘采集] {kind} 完成 · {len(value.get('items', []))} 条 · {value.get('last_error') or '快照已发布，下一轮使用'}")

    def _failed(self, kind, message):
        if not self.closed:
            self.status_changed.emit(f'盯盘 {kind} 失败：{message}')
            self.output.emit(f'[盯盘] {kind} 失败：{message}')

    def _finished(self):
        worker = self.sender()
        self.jobs.pop(worker.kind, None)
        if worker.kind == 'calendar' and not self.closed:
            self.tick()

    def shutdown(self):
        self.closed = True
        self.set_enabled(False)
        for worker in list(self.jobs.values()):
            for signal, callback in ((worker.ready,self._received),(worker.failed,self._failed),
                                     (worker.progress,self._progress),(worker.finished,self._finished)):
                try: signal.disconnect(callback)
                except (TypeError,RuntimeError): pass
        self.jobs.clear()
