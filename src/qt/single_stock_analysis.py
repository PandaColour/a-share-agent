"""Independent per-stock background processes using the shared desktop lifecycle."""
from PyQt6.QtCore import QObject, pyqtSignal
from src.qt.analysis_controller import AnalysisController


class SingleStockAnalysis(QObject):
    output = pyqtSignal(str)
    running_changed = pyqtSignal(str, bool)
    finished = pyqtSignal(str, int)
    report_ready = pyqtSignal(dict, str)

    def __init__(self, output_dir, settings_provider, parent=None):
        super().__init__(parent)
        self.output_dir = output_dir
        self.settings_provider = settings_provider
        self.controllers = {}

    def start(self, symbol):
        if symbol in self.controllers:
            self.output.emit(f'[{symbol}] 正在分析，未重复启动。\n')
            return False
        controller = AnalysisController(self.output_dir, self)
        self.controllers[symbol] = controller
        controller.output.connect(lambda message: self.output.emit(f'[{symbol}] {message}'))
        controller.started.connect(lambda: self.running_changed.emit(symbol, True))
        controller.report_ready.connect(self.report_ready.emit)
        controller.finished.connect(lambda code: self._finished(symbol, controller, code))
        try:
            started = controller.start('hold', holding_symbol=symbol, settings=self.settings_provider())
        except (OSError, ValueError, TypeError, KeyError) as exc:
            self.output.emit(f'[{symbol}] 启动失败：{exc}\n')
            started = False
        if not started and self.controllers.get(symbol) is controller:
            self._finished(symbol, controller, 1)
        return started

    def _finished(self, symbol, controller, code):
        if self.controllers.get(symbol) is not controller:
            return
        del self.controllers[symbol]
        self.running_changed.emit(symbol, False)
        self.finished.emit(symbol, code)
        controller.deleteLater()

    def cancel_all(self):
        for controller in list(self.controllers.values()):
            controller.cancel()

    def shutdown(self):
        for controller in list(self.controllers.values()):
            controller.shutdown()
