"""持股跟踪：真实行情、算术收益和人工状态登记，不启动 Agent。"""
from PyQt6.QtCore import QDate, QThread, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
    QTableWidget, QTableWidgetItem, QHeaderView, QDialog, QFormLayout, QComboBox,
    QLineEdit, QDateEdit, QDialogButtonBox)

from src.utils.hold_stock_io import (ensure_hold_stock_file, load_hold_stocks,
    normalize_buy_flag, set_stock_tracking_status, _shanghai_datetime)
from src.research.tracking_metrics import collect_tracking_metrics, calculate_tracking_metrics
from src.qt.watch_point import record_watch_point
from src.qt.report_repository import latest_holding_conclusion

# Keep in-flight requests alive safely if their window is closed.
_ACTIVE_WORKERS = set()


class TrackingStatusDialog(QDialog):
    def __init__(self, stock, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"修改跟踪 · {stock['symbol']} {stock.get('name', '')}")
        self.setMinimumWidth(440)
        layout=QFormLayout(self)
        self.status_input=QComboBox()
        for caption,value in [('观察 watch','watch'),('已买入 buy','buy'),('卖出/退出 sell','sell')]:
            self.status_input.addItem(caption,value)
        index=self.status_input.findData(normalize_buy_flag(stock.get('buy_flag')))
        self.status_input.setCurrentIndex(max(0,index))
        self.cost_input=QLineEdit(str(stock.get('cost','')) if stock.get('buy_flag')=='buy' else '')
        self.cost_input.setPlaceholderText('实际每股成本，不自动采用行情价')
        today=QDate.fromString(_shanghai_datetime().date().isoformat(),'yyyy-MM-dd')
        self.date_input=QDateEdit(today)
        previous=QDate.fromString(stock.get('purchase_date',''),'yyyy-MM-dd')
        if previous.isValid(): self.date_input.setDate(previous)
        self.date_input.setMaximumDate(today)
        self.date_input.setDisplayFormat('yyyy-MM-dd')
        self.date_input.setCalendarPopup(True)
        layout.addRow('状态',self.status_input)
        layout.addRow('实际成本（元/股）',self.cost_input)
        layout.addRow('买入日期',self.date_input)
        note=QLabel('保存观察时重新获取行情并记录观察点；实际成本和买入日期清空。\n转为 sell 后退出本页及持股分析。这里只登记状态，不执行证券交易。')
        note.setWordWrap(True); layout.addRow(note)
        self.error_label=QLabel(); layout.addRow(self.error_label)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Save|QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText('保存')
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject)
        layout.addRow(buttons)
        self.status_input.currentIndexChanged.connect(self._toggle)
        self._toggle()

    def _toggle(self):
        buy=self.status_input.currentData()=='buy'
        self.cost_input.setEnabled(buy); self.date_input.setEnabled(buy)

    def values(self):
        import math
        status=self.status_input.currentData()
        if status!='buy': return status,None,None
        cost=float(self.cost_input.text())
        if not math.isfinite(cost) or cost<=0:
            raise ValueError('实际成本必须为大于零的有限数值')
        return status,cost,self.date_input.date().toString('yyyy-MM-dd')

    def accept(self):
        try: self.values()
        except (ValueError,TypeError) as exc:
            self.error_label.setText(str(exc)); return
        super().accept()


class QuoteWorker(QThread):
    ready=pyqtSignal(list)
    def __init__(self, rows):
        super().__init__()
        self.rows=rows
    def run(self):
        self.ready.emit(collect_tracking_metrics(self.rows))


def _release_worker(worker):
    _ACTIVE_WORKERS.discard(worker)
    worker.deleteLater()


class HoldingsWidget(QWidget):
    pool_changed=pyqtSignal()

    def __init__(self, output_dir=None):
        super().__init__()
        self.hold_stock_path=ensure_hold_stock_file(output_dir)
        self._worker=None
        self._generation=0
        self._loaded_rows=None
        self._cache={}
        layout=QVBoxLayout(self)
        header=QHBoxLayout()
        title=QLabel('持股跟踪');title.setStyleSheet('font-size:24px;font-weight:600;color:#203c4c')
        header.addWidget(title);header.addStretch()
        self.refresh_btn=QPushButton('刷新行情');self.refresh_btn.clicked.connect(self.refresh_holdings)
        header.addWidget(self.refresh_btn);layout.addLayout(header)
        hint=QLabel('只显示 watch / buy · 观察涨跌与实际持仓盈亏分开计算 · 最新完整收盘行情')
        hint.setWordWrap(True);layout.addWidget(hint)
        self.holdings_table=QTableWidget(0,12)
        self.holdings_table.setHorizontalHeaderLabels(['股票代码','股票名称','买入/观察日期','天数（日历）',
            '成本/观察基准','最新收盘','每股价差（元）','涨跌幅','行情与计算说明','状态','操作','最新结论'])
        self.holdings_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.holdings_table.verticalHeader().setVisible(False)
        self.holdings_table.setWordWrap(False)
        self.holdings_table.setStyleSheet('QTableWidget{background:white;gridline-color:#e1e7ec;} QHeaderView::section{background:#edf3f7;padding:8px;border:1px solid #e1e7ec;}')
        header=self.holdings_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for i,width in enumerate([112,100,125,100,125,110,120,100,300,90,210]):
            self.holdings_table.setColumnWidth(i,width)
        self.holdings_table.setColumnWidth(11,180)
        header.moveSection(11,2)
        layout.addWidget(self.holdings_table,1)
        stats=QHBoxLayout();self.total_label=QLabel();self.profit_label=QLabel('收益以每股价差与涨跌幅展示（未登记股数）')
        stats.addWidget(self.total_label);stats.addStretch();stats.addWidget(self.profit_label);layout.addLayout(stats)
        self.status_label=QLabel();self.status_label.setWordWrap(True);layout.addWidget(self.status_label)
        self.reload_pool()

    def reload_pool(self):
        """Immediate local refresh; preserve quotes only for unchanged records."""
        try:
            rows=load_hold_stocks(self.hold_stock_path)
            if rows != self._loaded_rows:
                self._generation+=1
                self._loaded_rows=rows
            shown=[]
            for row in rows:
                if normalize_buy_flag(row.get('buy_flag')) not in {'buy','watch'}: continue
                cached=self._cache.get(row['symbol'])
                shown.append(cached[1] if cached and cached[0]==row else calculate_tracking_metrics(row))
            self.update_holdings_table(shown)
            self.status_label.setText('正在获取真实收盘行情并计算…' if self._worker else '名单已加载；点击刷新行情计算收益。')
        except (OSError,ValueError,TypeError) as exc:
            self.status_label.setText(f'读取股票池失败：{exc}')

    def refresh_holdings(self):
        if self._worker is not None: return
        self.reload_pool()
        try:
            rows=[r for r in load_hold_stocks(self.hold_stock_path) if normalize_buy_flag(r.get('buy_flag')) in {'buy','watch'}]
        except (OSError,ValueError) as exc:
            self.status_label.setText(f'读取失败：{exc}'); return
        if not rows:
            self.status_label.setText('暂无 watch / buy 股票，请在持股分析中登记。'); return
        self.refresh_btn.setEnabled(False)
        for i in range(self.holdings_table.rowCount()): self.holdings_table.cellWidget(i,10).setEnabled(False)
        self.status_label.setText('正在获取真实收盘行情并计算…')
        generation=self._generation
        worker=QuoteWorker(rows);self._worker=worker;_ACTIVE_WORKERS.add(worker)
        worker.ready.connect(lambda result:self._received(result,rows,generation))
        worker.finished.connect(self._finished)
        worker.finished.connect(lambda:_release_worker(worker))
        worker.start()

    def _received(self, result, originals, generation):
        if generation!=self._generation: return
        self._cache={row['symbol']:(original,row) for original,row in zip(originals,result)}
        self.update_holdings_table(result)
        errors=sum('失败' in row.get('note','') or row.get('current_price') is None for row in result)
        self.status_label.setText(f'刷新完成：{len(result)} 只，行情失败 {errors} 只。收盘日期见每行说明。')

    def _finished(self):
        self._worker=None;self.refresh_btn.setEnabled(True)
        for i in range(self.holdings_table.rowCount()): self.holdings_table.cellWidget(i,10).setEnabled(True)

    def update_holdings_table(self, holdings):
        holdings=[r for r in holdings if normalize_buy_flag(r.get('buy_flag')) in {'buy','watch'}]
        for index in range(self.holdings_table.rowCount()):
            button=self.holdings_table.cellWidget(index,10)
            if button is not None:
                button.hide()
                self.holdings_table.removeCellWidget(index,10)
        self.holdings_table.clearContents()
        self.holdings_table.setRowCount(len(holdings))
        for i,stock in enumerate(holdings):
            status=normalize_buy_flag(stock.get('buy_flag'))
            price=stock.get('current_price');base=stock.get('baseline_price')
            profit=stock.get('profit');pct=stock.get('profit_percent');days=stock.get('holding_days')
            description=' · '.join(filter(None,[stock.get('quote_date'),stock.get('quote_source'),stock.get('note')]))
            values=[stock['symbol'],stock.get('name',''),stock.get('start_date') or '—',
                str(days) if days is not None else '—',f'{base:.2f}' if base is not None else '—',
                f'{price:.2f}' if price is not None else '行情缺失',f'{profit:+.2f}' if profit is not None else '—',
                f'{pct:+.2f}%' if pct is not None else '—',description,'已买入' if status=='buy' else '观察']
            for col,value in enumerate(values):
                item=QTableWidgetItem(value);item.setToolTip(value)
                if col in (6,7) and profit is not None: item.setForeground(QColor('#d43a3a' if profit>0 else '#16856b' if profit<0 else '#555555'))
                self.holdings_table.setItem(i,col,item)
            conclusion,detail=latest_holding_conclusion(self.hold_stock_path.parent,stock['symbol'])
            conclusion_item=QTableWidgetItem(conclusion);conclusion_item.setToolTip(detail)
            color={'下探等待':'#936300','上升买入':'#16856b','高点卖出':'#c43b3b'}.get(conclusion.split('\n')[0],'#666666')
            conclusion_item.setForeground(QColor(color))
            self.holdings_table.setItem(i,11,conclusion_item)
            actions=QWidget();actions_layout=QHBoxLayout(actions);actions_layout.setContentsMargins(4,0,4,0)
            button=QPushButton('修改');actions_layout.addWidget(button)
            button.clicked.connect(lambda _,s=stock:self.handle_trade_action(s))
            if status=='watch':
                reset=QPushButton('更新观察点');actions_layout.addWidget(reset)
                reset.clicked.connect(lambda _,s=stock:self.update_watch_point(s))
            actions.setEnabled(self._worker is None)
            self.holdings_table.setCellWidget(i,10,actions);self.holdings_table.setRowHeight(i,54)
        buys=sum(normalize_buy_flag(r.get('buy_flag'))=='buy' for r in holdings)
        self.total_label.setText(f'已买入 {buys} 只 · 观察 {len(holdings)-buys} 只')

    def handle_trade_action(self, stock):
        if self._worker is not None or not self.isEnabled(): return
        dialog=TrackingStatusDialog(stock,self)
        if dialog.exec()!=QDialog.DialogCode.Accepted: return
        if not self.isEnabled() or self._worker is not None: return
        try:
            status,cost,day=dialog.values()
            if status=='watch':
                if not record_watch_point(self,stock['symbol'],self.hold_stock_path,
                        can_save=lambda:self.isEnabled() and self._worker is None): return
                self._cache_watch_point(stock['symbol'])
            else:
                set_stock_tracking_status(stock['symbol'],status,cost=cost,purchase_date=day,hold_stock_path=self.hold_stock_path)
        except (OSError,ValueError,TypeError) as exc:
            self.status_label.setText(f'保存失败：{exc}');return
        self.reload_pool();self.pool_changed.emit()
        self.status_label.setText(f"{stock['symbol']} 已更新为 {status}；这里只登记状态。")

    def update_watch_point(self,stock):
        try:
            saved=record_watch_point(self,stock['symbol'],self.hold_stock_path,watch_only=True,
                can_save=lambda:self.isEnabled() and self._worker is None)
            if not saved: return
        except (OSError,ValueError,TypeError) as exc:
            self.status_label.setText(f'观察点更新失败：{exc}');return
        self._cache_watch_point(stock['symbol'])
        self.reload_pool();self.pool_changed.emit()
        self.status_label.setText(f"{stock['symbol']} 观察日期与价格已更新，收益从新观察点开始计算。")

    def _cache_watch_point(self,symbol):
        row=next(r for r in load_hold_stocks(self.hold_stock_path) if r['symbol']==symbol)
        quote={'price':row['watch_price'],'date':row['watch_quote_date'],'source':row['watch_quote_source']}
        self._cache[symbol]=(row,calculate_tracking_metrics(row,quote))

    def closeEvent(self,event):
        self.shutdown()
        super().closeEvent(event)

    def shutdown(self):
        if self._worker is not None:
            self._worker.ready.disconnect()
            self._worker.finished.disconnect(self._finished)
            self._worker=None
