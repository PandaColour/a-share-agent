"""Cancellable identity lookup; only the UI caller can commit an admission."""
from PyQt6.QtCore import QThread, pyqtSignal
from PyQt6.QtWidgets import QDialog, QVBoxLayout, QLabel, QPushButton
from src.research.manual_stock import resolve_stock

_WORKERS = set()


class StockLookupWorker(QThread):
    ready = pyqtSignal(dict)
    failed = pyqtSignal(str)

    def __init__(self, query):
        super().__init__()
        self.query = query

    def run(self):
        try:
            self.ready.emit(resolve_stock(self.query))
        except Exception as exc:
            self.failed.emit(f'股票核验失败：{exc}')


def _release(worker):
    _WORKERS.discard(worker)
    worker.deleteLater()


class StockLookupDialog(QDialog):
    def __init__(self, query, parent=None):
        super().__init__(parent)
        self.query = query
        self.stock = None
        self.error = None
        self.setWindowTitle('核验股票')
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel('正在通过 Tushare 核对股票代码和名称…'))
        cancel = QPushButton('取消')
        cancel.clicked.connect(self.reject)
        layout.addWidget(cancel)

    def exec(self):
        worker = StockLookupWorker(self.query)
        _WORKERS.add(worker)
        worker.ready.connect(self._ready)
        worker.failed.connect(self._failed)
        worker.finished.connect(lambda: _release(worker))
        worker.start()
        try:
            return super().exec()
        finally:
            try:
                worker.ready.disconnect(self._ready)
                worker.failed.disconnect(self._failed)
            except (TypeError, RuntimeError):
                pass

    def _ready(self, stock):
        self.stock = stock
        self.accept()

    def _failed(self, error):
        self.error = error
        self.reject()
