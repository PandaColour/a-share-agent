# -*- coding: utf-8 -*-
"""恢复左侧菜单和右侧工作区；分析入口只连接多智能体。"""
from pathlib import Path
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QStackedWidget, QPushButton, QFrame, QMessageBox, QLabel)

from src.qt.agent_settings_widget import AgentSettingsWidget
from src.qt.analysis_widget import AnalysisWidget
from src.qt.holdings_widget import HoldingsWidget
from src.qt.report_pages import SelectionReportPage, HoldingReportPage
from src.qt.report_repository import pool_stocks
from src.qt.review_page import ReviewReportPage


class MainWindow(QMainWindow):
    PAGE_NAMES = ['选股分析', '持股分析', '持股跟踪', '自媒体', '智能体配置', '运行日志', '复盘']

    def __init__(self, output_dir=None, symbols='', data_identity='real', backend=None, settings_path=None):
        super().__init__()
        self.setWindowTitle('A股多智能体研究系统')
        self.setGeometry(100, 100, 1280, 820)
        self.agent_settings_widget = AgentSettingsWidget(config_path=settings_path)
        if backend:
            self.agent_settings_widget.default_combo.setCurrentText(backend)
        self.analysis_widget = AnalysisWidget(output_dir=output_dir, symbols=symbols, data_identity=data_identity,
                                              settings_provider=self.agent_settings_widget.get_settings)
        self.holdings_widget = HoldingsWidget(output_dir=self.analysis_widget.output_dir)
        self.selection_page = SelectionReportPage(self.analysis_widget.output_dir)
        self.hold_analysis_page = HoldingReportPage(self.analysis_widget.output_dir)
        self.review_page = ReviewReportPage(self.analysis_widget.output_dir)
        self.review_page.start_requested.connect(self.start_research)
        self.review_page.stop_requested.connect(self.analysis_widget.stop_analysis)
        self.analysis_widget.running_changed.connect(lambda running: self.review_page.set_running(
            running, reviewing=self.analysis_widget._active_mode == "review"))
        from src.qt.single_stock_analysis import SingleStockAnalysis
        self.single_stock_analysis = SingleStockAnalysis(
            self.analysis_widget.output_dir, self.agent_settings_widget.get_settings, self)
        self.hold_analysis_page.single_analysis_requested.connect(self.single_stock_analysis.start)
        self.single_stock_analysis.output.connect(self.analysis_widget.append_output)
        self.single_stock_analysis.running_changed.connect(self._single_running)
        self.single_stock_analysis.finished.connect(self._single_finished)
        self.single_stock_analysis.report_ready.connect(self._single_report_ready)
        from src.qt.wechat_widget import WechatWidget
        self.media_widget = WechatWidget(self.analysis_widget.output_dir)
        self.media_widget.start_requested.connect(self.start_research)
        self.media_widget.stop_requested.connect(self.analysis_widget.stop_analysis)
        self.analysis_widget.running_changed.connect(lambda running: self.media_widget.set_running(
            running, writing=self.analysis_widget._active_mode in {"article", "weekly_article"}))
        self.industry_widget = self.selection_page
        # Desktop CLI automation shares the same controller as both report pages.
        self.research_widget = self.analysis_widget
        self.stacked_widget = QStackedWidget()
        for page in (self.selection_page, self.hold_analysis_page, self.holdings_widget,
                     self.media_widget, self.agent_settings_widget, self.analysis_widget, self.review_page):
            self.stacked_widget.addWidget(page)
        central = QWidget()
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.sidebar = self.create_sidebar()
        layout.addWidget(self.sidebar)
        layout.addWidget(self.stacked_widget, 1)
        self.setCentralWidget(central)
        self.create_menu_bar()
        self.setStyleSheet('QMainWindow { background-color: #f5f5f5; }')
        self.analysis_widget.report_ready.connect(self._report_ready)
        self.analysis_widget.controller.stock_report_ready.connect(
            lambda report, path: self.hold_analysis_page.load_latest())
        self.analysis_widget.controller.stock_report_ready.connect(
            lambda report, path: self.holdings_widget.reload_pool())
        self.analysis_widget.analysis_finished.connect(self._analysis_finished)
        self.hold_analysis_page.pool_changed.connect(self._pool_changed)
        self.holdings_widget.pool_changed.connect(self.hold_analysis_page.load_latest)
        self.analysis_widget.running_changed.connect(lambda running: self.holdings_widget.setEnabled(not running))
        for page in (self.selection_page, self.hold_analysis_page):
            page.start_requested.connect(self.start_research)
            page.stop_requested.connect(self.analysis_widget.stop_analysis)
            self.analysis_widget.running_changed.connect(page.set_running)
        self.analysis_widget.running_changed.connect(lambda _: self._update_single_stop())
        self.hold_analysis_page.stop_requested.connect(self.single_stock_analysis.cancel_all)
        self.analysis_widget.stop_btn.clicked.connect(self.single_stock_analysis.cancel_all)
        self.agent_settings_widget.settings_changed.connect(self._settings_saved)
        try:
            settings = self.agent_settings_widget.get_settings()
        except ValueError:
            settings = self.agent_settings_widget.settings()
        self._settings_saved(settings)
        self.switch_page(0)
        self.analysis_widget.schedule_btn.setChecked(True)
        self.analysis_widget.toggle_schedule()
        from src.qt.intraday_controller import IntradayController
        self.intraday = IntradayController(self.analysis_widget.output_dir,
            self.agent_settings_widget.get_settings, self)
        self.intraday.result_ready.connect(self.holdings_widget.update_intraday)
        self.intraday.result_ready.connect(self.hold_analysis_page.update_intraday)
        self.intraday.status_changed.connect(self.holdings_widget.monitor_status.setText)
        self.intraday.output.connect(self.analysis_widget.append_output)
        self.holdings_widget.monitor_toggled.connect(self.intraday.set_enabled)
        self.intraday.set_enabled(True)

    def create_sidebar(self):
        sidebar = QFrame()
        sidebar.setFixedWidth(180)
        sidebar.setStyleSheet('QFrame { background-color: #2c3e50; border-right: 1px solid #34495e; }')
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        title = QLabel('A股研究系统')
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet('color:white;font-size:16px;font-weight:bold;padding:20px 10px;background-color:#1a252f;')
        layout.addWidget(title)
        style = '''QPushButton {color:#ecf0f1;background-color:transparent;border:none;text-align:left;
            padding:15px 16px;font-size:14px;}
            QPushButton:hover {background-color:#34495e;}
            QPushButton:checked {background-color:#3498db;border-left:4px solid #2980b9;}'''
        self.nav_buttons = {}
        for index, attr, label in ((0,'analysis_btn','🔬 选股分析'),(1,'hold_analysis_btn','📊 持股分析'),
            (2,'holdings_btn','💼 持股跟踪'),(6,'review_btn','📝 复盘'),(3,'media_btn','📱 自媒体'),(4,'agent_settings_btn','⚙ 智能体配置'),(5,'logs_btn','📋 运行日志')):
            button = QPushButton(label)
            button.setCheckable(True)
            button.setStyleSheet(style)
            button.clicked.connect(lambda checked=False, page=index:self.switch_page(page))
            setattr(self, attr, button)
            self.nav_buttons[index] = button
            layout.addWidget(button)
        self.analysis_btn.setToolTip('按热点查看真实大盘与新闻研究，校验通过后更新股票池')
        layout.addStretch()
        info = QLabel('多智能体 · Tushare')
        info.setAlignment(Qt.AlignmentFlag.AlignCenter)
        info.setStyleSheet('color:#95a5a6;font-size:11px;padding:12px;')
        layout.addWidget(info)
        return sidebar

    def create_menu_bar(self):
        menu = self.menuBar()
        files = menu.addMenu('文件(&F)')
        action = QAction('退出(&X)',self)
        action.setShortcut('Ctrl+Q')
        action.triggered.connect(self.close)
        files.addAction(action)
        view = menu.addMenu('视图(&V)')
        for index, name in enumerate(self.PAGE_NAMES):
            action = QAction(name,self)
            action.setShortcut(f'Ctrl+{index+1}')
            action.triggered.connect(lambda checked=False,page=index:self.switch_page(page))
            view.addAction(action)
        view.addSeparator()
        refresh = QAction('刷新当前页(&R)',self)
        refresh.setShortcut('F5')
        refresh.triggered.connect(self.refresh_current)
        view.addAction(refresh)
        help_menu = menu.addMenu('帮助(&H)')
        about = QAction('关于(&A)',self)
        about.triggered.connect(self.show_about)
        help_menu.addAction(about)

    def start_industry(self):
        self.start_research('select')

    def start_research(self, mode='select'):
        self.switch_page(6 if mode == 'review' else 3 if mode in {'article', 'weekly_article'} else 0 if mode == 'select' else 1)
        self.analysis_widget.start_analysis(mode)

    def switch_page(self, index):
        if index not in self.nav_buttons:
            return
        for key, button in self.nav_buttons.items():
            button.setChecked(key == index)
        self.stacked_widget.setCurrentIndex(index)
        if index == 0:
            self.selection_page.load_latest()
        elif index == 1:
            self.hold_analysis_page.load_latest()
        elif index == 2:
            self.holdings_widget.refresh_holdings()
        elif index == 3:
            self.media_widget.load_latest()
        elif index == 6:
            self.review_page.load_latest()
        self.statusBar().showMessage(f'当前页面: {self.PAGE_NAMES[index]}')

    def refresh_current(self):
        index = self.stacked_widget.currentIndex()
        if index == 0:
            self.selection_page.load_latest()
        elif index == 1:
            self.hold_analysis_page.load_latest()
        elif index == 2:
            self.holdings_widget.refresh_holdings()
        elif index == 3:
            self.media_widget.load_latest()
        elif index == 6:
            self.review_page.load_latest()
        self.statusBar().showMessage(f'已刷新: {self.PAGE_NAMES[index]}')

    def _settings_saved(self, settings):
        self.analysis_widget.agent_label.setText('多智能体研究 · 默认 '+settings['default_backend']+' · 角色分工见「智能体配置」')

    def _update_single_stop(self):
        running = bool(self.single_stock_analysis.controllers) or self.analysis_widget.controller.is_running
        self.hold_analysis_page.stop_button.setEnabled(running)
        self.analysis_widget.stop_btn.setEnabled(running)

    def _single_running(self, symbol, running):
        self.hold_analysis_page.set_stock_running(symbol, running)
        self._update_single_stop()
        if running:
            self.hold_analysis_page.run_label.setText(f'{symbol} 正在单独分析…')

    def _single_finished(self, symbol, code):
        message = {0: '持股报告已更新', 130: '分析已停止'}.get(code, '分析未完成，请查看运行日志；保留此前报告')
        self.hold_analysis_page.run_label.setText(f'{symbol}：{message}')
        self.statusBar().showMessage(f'{symbol}：{message}')
        self._update_single_stop()

    def _single_report_ready(self, report, path):
        self.hold_analysis_page.load_latest()
        self.holdings_widget.reload_pool()

    def _report_ready(self, report, path):
        if report.get('report_kind') == 'article':
            self.media_widget.load_latest()
            return
        if report.get('report_kind') == 'review':
            self.review_page.load_latest()
            self.review_page.show_review(report, path)
            return
        self.selection_page.output_dir = Path(path).parent
        self.hold_analysis_page.output_dir = Path(path).parent
        self.selection_page.load_latest()
        self.hold_analysis_page.load_latest()
        self.holdings_widget.reload_pool()

    def _pool_changed(self):
        """Show saved baselines first, then fetch prices in the shared background worker."""
        try:
            self.holdings_widget.reload_pool(fetch_quotes=True)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            self.statusBar().showMessage(f'持股跟踪刷新失败：{exc}')

    def _analysis_finished(self, code):
        if self.analysis_widget._active_mode == "review":
            self.holdings_widget.reload_pool()
            self.hold_analysis_page.load_latest()
            self.review_page.run_label.setText(self.analysis_widget.status_label.text())
            self.statusBar().showMessage(self.analysis_widget.status_label.text())
            return
        if self.analysis_widget._active_mode in {"article", "weekly_article"}:
            if code == 0:
                self.media_widget.load_latest()
            else:
                self.media_widget.status_label.setText("本次写作已停止或失败，请查看运行日志；此前成功草稿仍保留。")
            self.statusBar().showMessage(self.analysis_widget.status_label.text())
            return
        self.hold_analysis_page.load_latest()
        self.statusBar().showMessage(self.analysis_widget.status_label.text())
        for page in (self.selection_page, self.hold_analysis_page):
            page.run_label.setText(self.analysis_widget.status_label.text())

    def show_about(self):
        QMessageBox.about(self,'关于','A股多智能体研究系统\n保留原桌面布局与快捷键。\n'
            'Codex / Claude / DSH · Tushare 默认数据源\nCtrl+1～7 切换页面 · F5 刷新 · Ctrl+Q 退出')

    def closeEvent(self, event):
        self.intraday.shutdown()
        self.single_stock_analysis.shutdown()
        self.holdings_widget.shutdown()
        self.analysis_widget.shutdown()
        super().closeEvent(event)
