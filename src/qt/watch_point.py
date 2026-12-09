"""Shared cancellable quote capture for both watch actions; writes only on success."""
import json
from pathlib import Path
from PyQt6.QtCore import QThread,pyqtSignal
from PyQt6.QtWidgets import QDialog,QVBoxLayout,QLabel,QPushButton
from src.research.tracking_metrics import fetch_tracking_quote
from src.utils.hold_stock_io import _shanghai_datetime,set_stock_tracking_status,normalize_buy_flag

_WORKERS=set()

class WatchQuoteWorker(QThread):
    ready=pyqtSignal(dict)
    failed=pyqtSignal(str)
    def __init__(self,symbol,stamp):
        super().__init__();self.symbol=symbol;self.stamp=stamp
    def run(self):
        try: self.ready.emit(fetch_tracking_quote(self.symbol,as_of=self.stamp))
        except Exception as exc: self.failed.emit(f'获取观察价格失败：{exc}')

def _release(worker):
    _WORKERS.discard(worker);worker.deleteLater()

class WatchQuoteDialog(QDialog):
    def __init__(self,symbol,stamp,parent=None):
        super().__init__(parent)
        self.symbol=symbol;self.stamp=stamp;self.quote=None;self.error=None
        self.setWindowTitle('记录观察点');layout=QVBoxLayout(self)
        layout.addWidget(QLabel(f'{symbol} 正在获取最新价格（闭市使用收盘价）…\n成功后保存价格、行情日期及本次操作时间。'))
        cancel=QPushButton('取消');cancel.clicked.connect(self.reject);layout.addWidget(cancel)
    def exec(self):
        worker=WatchQuoteWorker(self.symbol,self.stamp);_WORKERS.add(worker)
        worker.ready.connect(self._ready);worker.failed.connect(self._failed)
        worker.finished.connect(lambda:_release(worker))
        worker.start()
        try: return super().exec()
        finally:
            try:
                worker.ready.disconnect(self._ready);worker.failed.disconnect(self._failed)
            except (TypeError,RuntimeError): pass
    def _ready(self,quote):
        self.quote=quote;self.accept()
    def _failed(self,error):
        self.error=error;self.reject()

def record_watch_point(parent,symbol,path,*,can_save,watch_only=False):
    if not can_save(): return False
    snapshot=next((r for r in json.loads(Path(path).read_text())['hold_stocks'] if r['symbol']==symbol),None)
    if snapshot is None: raise ValueError(f'未找到股票 {symbol}')
    if watch_only and normalize_buy_flag(snapshot.get('buy_flag'))!='watch':
        raise ValueError('只有 watch 股票可以更新观察点')
    stamp=_shanghai_datetime().isoformat()
    dialog=WatchQuoteDialog(symbol,stamp,parent)
    result=dialog.exec()
    if dialog.error: raise ValueError(dialog.error)
    if result!=QDialog.DialogCode.Accepted or not can_save(): return False
    set_stock_tracking_status(symbol,'watch',watch_quote=dialog.quote,hold_stock_path=path,
                              as_of=stamp,expected_row=snapshot)
    return True
