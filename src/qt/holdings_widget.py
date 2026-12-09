"""持股跟踪：真实行情、算术收益和人工状态登记，不启动 Agent。"""
from PyQt6.QtCore import QDate, QThread, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
    QTableWidget, QTableWidgetItem, QHeaderView, QDialog, QFormLayout, QComboBox,
    QLineEdit, QDateEdit, QDialogButtonBox, QStackedWidget, QProgressBar)

from src.utils.hold_stock_io import (ensure_hold_stock_file, load_hold_stocks,
    normalize_buy_flag, set_stock_tracking_status, _shanghai_datetime)
from src.research.tracking_metrics import collect_tracking_metrics, calculate_tracking_metrics, cached_tracking_metrics, merge_tracking_quote, tracking_quote
from src.qt.watch_point import record_watch_point
from src.qt.report_repository import latest_holding_conclusion
from src.research.intraday_state import MonitorStore, episode_key
from src.qt.intraday_view import decision_text
from src.research.conclusion_changes import collect_conclusion_changes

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
    ready=pyqtSignal(dict)
    preview=pyqtSignal(dict)
    failed=pyqtSignal(str)

    def __init__(self, path, cache, fetch_quotes):
        super().__init__()
        self.path=path
        self.cache=dict(cache)
        self.fetch_quotes=fetch_quotes

    def run(self):
        try:
            rows=[r for r in load_hold_stocks(self.path)
                  if normalize_buy_flag(r.get('buy_flag')) in {'buy','watch'}]
            metrics=[cached_tracking_metrics(row,self.cache.get(row['symbol'],(None,None))[1]) for row in rows]
            self.preview.emit({'originals':rows,'metrics':metrics,'preview':True})
            conclusions={r['symbol']:latest_holding_conclusion(self.path.parent,r['symbol']) for r in rows}
            changes=collect_conclusion_changes(self.path.parent,rows)
            if self.fetch_quotes and rows:
                metrics=collect_tracking_metrics(rows)
            intraday = {r['symbol']:MonitorStore(self.path.parent).latest(r) for r in rows}
            self.ready.emit({'originals':rows,'metrics':metrics,'conclusions':conclusions,'intraday':intraday,'changes':changes})
        except Exception as exc:
            self.failed.emit(str(exc))


def _release_worker(worker):
    _ACTIVE_WORKERS.discard(worker)
    worker.deleteLater()


class HoldingsWidget(QWidget):
    pool_changed=pyqtSignal()
    monitor_toggled=pyqtSignal(bool)

    def __init__(self, output_dir=None):
        super().__init__()
        self.hold_stock_path=ensure_hold_stock_file(output_dir)
        self._worker=None
        self._pending_refresh=None
        self._closed=False
        self._conclusions={}
        self._conclusion_changes={}
        self._intraday={}
        self._tracking_rows={}
        self._intraday_timer=QTimer(self)
        self._intraday_timer.timeout.connect(self._render_intraday)
        self._intraday_timer.start(30000)
        self._cache={}
        layout=QVBoxLayout(self)
        header=QHBoxLayout()
        title=QLabel('持股跟踪');title.setStyleSheet('font-size:24px;font-weight:600;color:#203c4c')
        header.addWidget(title);header.addStretch()
        self.refresh_btn=QPushButton('刷新行情');self.refresh_btn.clicked.connect(self.refresh_holdings)
        header.addWidget(self.refresh_btn)
        self.monitor_button=QPushButton('暂停盯盘')
        self.monitor_button.setCheckable(True);self.monitor_button.setChecked(True)
        self.monitor_button.toggled.connect(self._toggle_monitor)
        header.addWidget(self.monitor_button);layout.addLayout(header)
        self.monitor_status=QLabel('盯盘待机 · 仅 watch / buy · 交易日盘中每五分钟')
        self.monitor_status.setWordWrap(True);layout.addWidget(self.monitor_status)
        hint=QLabel('只显示 watch / buy · 五分钟行情与盯盘共用 · 闭市使用最新收盘价 · 盘中判断保留独立行情时点')
        hint.setWordWrap(True);layout.addWidget(hint)
        self.holdings_table=QTableWidget(0,16)
        self.holdings_table.setHorizontalHeaderLabels(['股票代码','股票名称','买入/观察日期','天数（日历）',
            '成本/观察基准','最新价格','每股价差（元）','涨跌幅','行情与计算说明','状态','操作','日级结论','盘中结论','盘中理由与变化','盯盘基准价 / 时间','上一次变更日期'])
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
        header.moveSection(header.visualIndex(12),2)
        header.moveSection(header.visualIndex(13),3)
        header.moveSection(header.visualIndex(14),4)
        for col,width in [(12,260),(13,330),(14,180)]: self.holdings_table.setColumnWidth(col,width)
        self.holdings_table.setColumnWidth(15,270)
        header.moveSection(header.visualIndex(15),header.visualIndex(3)+1)
        self.table_stack=QStackedWidget()
        self.table_stack.addWidget(self.holdings_table)
        self.loading_page=QWidget()
        self.loading_page.setObjectName('trackingLoading')
        self.loading_page.setStyleSheet('#trackingLoading{background:white;border:1px solid #e1e7ec;}')
        loading_layout=QVBoxLayout(self.loading_page)
        loading_layout.addStretch()
        self.loading_label=QLabel('正在加载持股数据…')
        self.loading_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.loading_label.setStyleSheet('font-size:18px;font-weight:600;color:#203c4c;')
        loading_layout.addWidget(self.loading_label)
        self.loading_progress=QProgressBar()
        self.loading_progress.setRange(0,0)
        self.loading_progress.setTextVisible(False)
        self.loading_progress.setFixedSize(240,6)
        self.loading_progress.setStyleSheet('QProgressBar{border:0;background:#eaf3f8;border-radius:3px;} QProgressBar::chunk{background:#009bd4;border-radius:3px;}')
        loading_layout.addWidget(self.loading_progress,0,Qt.AlignmentFlag.AlignHCenter)
        loading_hint=QLabel('数据正在后台更新，可以切换左侧其他页面')
        loading_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        loading_hint.setStyleSheet('color:#647b89;padding-top:8px;')
        loading_layout.addWidget(loading_hint)
        loading_layout.addStretch()
        self.table_stack.addWidget(self.loading_page)
        layout.addWidget(self.table_stack,1)
        stats=QHBoxLayout();self.total_label=QLabel();self.profit_label=QLabel('收益以每股价差与涨跌幅展示（未登记股数）')
        stats.addWidget(self.total_label);stats.addStretch();stats.addWidget(self.profit_label);layout.addLayout(stats)
        self.status_label=QLabel();self.status_label.setWordWrap(True);layout.addWidget(self.status_label)
        self.reload_pool()

    def reload_pool(self, *, fetch_quotes=False):
        """Reload local pool/reports in the background after state or report changes."""
        if self._worker is not None:
            # Coalesce invalidations; a changed pool must not be lost during a quote request.
            self._pending_refresh=bool(self._pending_refresh or fetch_quotes)
            return
        self._start_refresh(fetch_quotes=fetch_quotes)

    def refresh_holdings(self):
        if self._worker is not None:
            # An initial local load can be upgraded to a quote refresh after it finishes.
            if not self._worker.fetch_quotes:
                self._pending_refresh=True
            return
        self._start_refresh(fetch_quotes=True)

    def _start_refresh(self, *, fetch_quotes):
        if self._closed:
            return
        self.refresh_btn.setEnabled(False)
        for i in range(self.holdings_table.rowCount()):
            self.holdings_table.cellWidget(i,10).setEnabled(False)
        self.status_label.setText('正在后台刷新行情与最新结论…' if fetch_quotes else '正在后台加载名单与最新结论…')
        self.loading_label.setText('正在刷新持股数据…' if fetch_quotes else '正在加载持股数据…')
        self.table_stack.setCurrentWidget(self.loading_page)
        worker=QuoteWorker(self.hold_stock_path,self._cache,fetch_quotes)
        self._worker=worker
        _ACTIVE_WORKERS.add(worker)
        worker.ready.connect(self._received)
        worker.preview.connect(self._received)
        worker.failed.connect(self._failed)
        worker.finished.connect(self._finished)
        worker.finished.connect(lambda:_release_worker(worker))
        worker.start()

    def _received(self, result):
        if self._closed:
            return
        rows=[merge_tracking_quote(row,tracking_quote(self._cache.get(row['symbol'],(None,{}))[1]))
              for row in result['metrics']]
        self._cache={row['symbol']:(original,row) for original,row in zip(result['originals'],rows)}
        if self._pending_refresh is not None:
            return
        if not result.get('preview'):
            self._conclusions=result['conclusions']
            self._conclusion_changes=result.get('changes',{})
            for symbol,value in result.get('intraday',{}).items():
                if value.get('completed_at','') >= self._intraday.get(symbol,{}).get('completed_at',''):
                    self._intraday[symbol]=value
        self.update_holdings_table(rows)
        if result.get('preview'):
            return
        if not rows:
            self.status_label.setText('暂无 watch / buy 股票，请在持股分析中登记。')
        elif self._worker.fetch_quotes:
            errors=sum('失败' in row.get('note','') or row.get('current_price') is None for row in rows)
            self.status_label.setText(f'刷新完成：{len(rows)} 只，行情失败 {errors} 只。价格时间与来源见每行说明。')
        else:
            self.status_label.setText('名单与最新结论已加载；行情日期见每行说明。')

    def _failed(self, message):
        self.status_label.setText(f'刷新失败，保留已有显示：{message}')

    def _finished(self):
        self._worker=None
        pending=self._pending_refresh
        self._pending_refresh=None
        if pending is not None and not self._closed:
            self._start_refresh(fetch_quotes=pending)
            return
        self.table_stack.setCurrentWidget(self.holdings_table)
        self.refresh_btn.setEnabled(True)
        for i in range(self.holdings_table.rowCount()):
            self.holdings_table.cellWidget(i,10).setEnabled(True)

    def _render_tracking_row(self, i, stock):
        status=normalize_buy_flag(stock.get('buy_flag'))
        price=stock.get('current_price');base=stock.get('baseline_price')
        profit=stock.get('profit');pct=stock.get('profit_percent');days=stock.get('holding_days')
        description=' · '.join(filter(None,[stock.get('quote_time') or stock.get('quote_date'),stock.get('quote_source'),stock.get('quote_note'),stock.get('note')]))
        values=[stock['symbol'],stock.get('name',''),stock.get('start_date') or '—',
            str(days) if days is not None else '—',f'{base:.2f}' if base is not None else '—',
            f'{price:.2f}' if price is not None else '行情缺失',f'{profit:+.2f}' if profit is not None else '—',
            f'{pct:+.2f}%' if pct is not None else '—',description,'已买入' if status=='buy' else '观察']
        for col,value in enumerate(values):
            item=QTableWidgetItem(value);item.setToolTip(value)
            if col in (6,7) and profit is not None: item.setForeground(QColor('#d43a3a' if profit>0 else '#16856b' if profit<0 else '#555555'))
            self.holdings_table.setItem(i,col,item)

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
            self._render_tracking_row(i,stock)
            conclusion,detail=self._conclusions.get(stock['symbol'],('暂无结论','尚未加载个股分析报告'))
            conclusion_item=QTableWidgetItem(conclusion);conclusion_item.setToolTip(detail)
            color={'下探等待':'#936300','上升买入':'#16856b','高点卖出':'#c43b3b'}.get(conclusion.split('\n')[0],'#666666')
            conclusion_item.setForeground(QColor(color))
            self.holdings_table.setItem(i,11,conclusion_item)
            change,change_detail=self._conclusion_changes.get(stock['symbol'],('加载中…','正在读取日级结论历史'))
            change_item=QTableWidgetItem(change);change_item.setToolTip(change_detail)
            self.holdings_table.setItem(i,15,change_item)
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
        self._tracking_rows={r['symbol']:r for r in holdings}
        self._render_intraday()

    def _toggle_monitor(self, enabled):
        self.monitor_button.setText('暂停盯盘' if enabled else '启动盯盘')
        self.monitor_toggled.emit(enabled)

    def update_intraday(self, result):
        self._intraday[result['symbol']]=result
        self._render_intraday()

    def _render_intraday(self):
        for index in range(self.holdings_table.rowCount()):
            symbol=self.holdings_table.item(index,0).text()
            stock=self._tracking_rows.get(symbol,{})
            value=self._intraday.get(symbol,{})
            if value.get('episode') != episode_key(stock): value={}
            if value.get('status') == 'success':
                bar=value.get('quote') or {}
                quote={'price':bar.get('close'),'date':str(bar.get('time',''))[:10],
                       'time':bar.get('time'),'source':bar.get('source'),'kind':'intraday_monitor',
                       'note':'盯盘已完成五分钟行情；与判断共用价格时点'}
                updated=merge_tracking_quote(stock,quote)
                if updated is not stock:
                    self._tracking_rows[symbol]=updated
                    original=self._cache.get(symbol,(stock,None))[0]
                    self._cache[symbol]=(original,updated)
                    self._render_tracking_row(index,updated)
            label,detail,price=decision_text(value)
            self.holdings_table.setRowHeight(index, max(54, self.holdings_table.fontMetrics().lineSpacing() * max(2, label.count('\n') + 1) + 16))
            for col,caption in [(12,label),(13,detail),(14,price)]:
                item=QTableWidgetItem(caption);item.setToolTip(detail)
                self.holdings_table.setItem(index,col,item)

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
        self.reload_pool(fetch_quotes=status=='buy');self.pool_changed.emit()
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
        self._intraday_timer.stop()
        self._closed=True
        self._pending_refresh=None
        if self._worker is not None:
            self._worker.ready.disconnect(self._received)
            self._worker.preview.disconnect(self._received)
            self._worker.failed.disconnect(self._failed)
            self._worker.finished.disconnect(self._finished)
            self._worker=None
