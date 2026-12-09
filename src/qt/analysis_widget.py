# -*- coding: utf-8 -*-
"""Shared analysis lifecycle, independent log page, and explicit stage scheduling."""
from datetime import datetime
from pathlib import Path
from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
    QTextEdit, QGroupBox, QLabel, QSpinBox, QComboBox)
from PyQt6.QtCore import QTimer, QTime, pyqtSignal
from src.qt.analysis_controller import AnalysisController


class AnalysisWidget(QWidget):
    analysis_finished = pyqtSignal(int)
    report_ready = pyqtSignal(dict, str)
    running_changed = pyqtSignal(bool)

    def __init__(self, output_dir=None, symbols="", data_identity="real", settings_provider=None, parent=None):
        super().__init__(parent)
        if data_identity != "real":
            raise ValueError("仅支持真实数据，模拟分析已停用")
        if symbols:
            raise ValueError("股票范围统一使用 outputs/hold_stock.json，不支持手工覆盖")
        self.data_identity = "real"
        self._active_mode = "select"
        self._article_after_hold = False
        self._scheduled_cleanup = False
        self._latest_run_report = None
        self.settings_provider = settings_provider or (lambda: {"default_backend":"dsh", "role_backends":{}})
        self.controller = AnalysisController(output_dir, self)
        self.output_dir = self.controller.output_dir
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.check_scheduled_time)
        self.scheduled_time = None
        self.last_execution_date = None
        self.init_ui()
        self.controller.output.connect(self.append_output)
        self.controller.started.connect(lambda: self._set_running(True))
        self.controller.finished.connect(self._finished)
        self.controller.report_ready.connect(self._report_ready)

    def init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 12)
        title = QLabel("运行日志")
        title.setStyleSheet('font-size:22px;font-weight:bold;color:#213547;')
        layout.addWidget(title)
        self.agent_label = QLabel("选股和持股分析共用运行日志；智能体分工见「智能体配置」。")
        self.agent_label.setWordWrap(True)
        layout.addWidget(self.agent_label)
        scheduled = QGroupBox("定时分析")
        scheduled_layout = QVBoxLayout(scheduled)
        row = QHBoxLayout()
        self.schedule_mode = QComboBox()
        self.schedule_mode.addItem('选股分析', 'select')
        self.schedule_mode.addItem('持股后写公众号', 'hold')
        self.schedule_mode.addItem('选股 → 持股 → 公众号', 'both')
        self.schedule_mode.setCurrentIndex(self.schedule_mode.findData('both'))
        self.schedule_mode.setToolTip('定时：周一至周五执行所选任务，周六执行复盘 → 公众号，周日跳过。手动执行不受星期限制。窗口需保持打开。')
        row.addWidget(self.schedule_mode)
        for attr, maximum, value, suffix in [('hour_spin',23,6,' 时'), ('minute_spin',59,15,' 分'), ('second_spin',59,0,' 秒')]:
            spin = QSpinBox()
            spin.setRange(0, maximum)
            spin.setValue(value)
            spin.setSuffix(suffix)
            setattr(self, attr, spin)
            row.addWidget(spin)
        row.addStretch()
        self.schedule_btn = QPushButton('启动定时')
        self.schedule_btn.setCheckable(True)
        self.schedule_btn.clicked.connect(self.toggle_schedule)
        self.execute_now_btn = QPushButton('立即执行所选任务')
        self.execute_now_btn.clicked.connect(self.execute_now)
        row.addWidget(self.schedule_btn)
        row.addWidget(self.execute_now_btn)
        scheduled_layout.addLayout(row)
        self.schedule_status_label = QLabel('定时未启动')
        scheduled_layout.addWidget(self.schedule_status_label)
        layout.addWidget(scheduled)
        tools = QHBoxLayout()
        self.stop_btn = QPushButton('停止分析')
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop_analysis)
        clear = QPushButton('清空显示')
        clear.clicked.connect(lambda:self.output_text.clear())
        tools.addStretch()
        tools.addWidget(clear)
        tools.addWidget(self.stop_btn)
        layout.addLayout(tools)
        self.output_text = QTextEdit()
        self.output_text.setReadOnly(True)
        self.output_text.setStyleSheet('QTextEdit {background:#18232d;color:#e0e7ed;font-family:monospace;font-size:12px;padding:12px;}')
        layout.addWidget(self.output_text, 1)
        self.status_label = QLabel('就绪')
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

    def start_analysis(self, mode="select", output_dir=None, *, resume_selection_run=None, write_article_after=False, cleanup_after_article=False):
        if self.controller.is_running:
            return
        if output_dir:
            self.controller.output_dir = Path(output_dir).resolve()
        self._active_mode = mode
        self._scheduled_cleanup = False
        self._article_after_hold = write_article_after and mode in {"hold", "both", "review"}
        self._latest_run_report = None
        self.append_output(f"\n[{datetime.now():%Y-%m-%d %H:%M:%S}] 开始 {mode} 分析\n")
        self.status_label.setText("正在执行多智能体分析…")
        try:
            settings = self.settings_provider()
            self.agent_label.setText('本次多智能体研究 · 默认 '+settings['default_backend']+' · 角色分工见「智能体配置」')
            options = {"resume_selection_run": resume_selection_run} if resume_selection_run else {}
            if cleanup_after_article:
                options['cleanup_after_article'] = True
            if not self.controller.start(mode, settings=settings, data_identity="real", **options):
                self._article_after_hold = False
                self.status_label.setText('未启动分析，请查看运行日志；可能已有同股任务正在执行。')
        except ValueError as exc:
            self.append_output(str(exc))
            self._finished(1)

    def _set_running(self, running):
        self.execute_now_btn.setEnabled(not running)
        self.stop_btn.setEnabled(running)
        self.running_changed.emit(running)

    def stop_analysis(self):
        self.status_label.setText("正在停止分析…")
        self.controller.cancel()

    def append_output(self, text):
        cursor = self.output_text.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        cursor.insertText(text)
        self.output_text.setTextCursor(cursor)
        self.output_text.ensureCursorVisible()

    def _report_ready(self, report, path):
        self._latest_run_report = report
        if report.get('mode') in {'select', 'hold', 'both', 'review', 'article', 'weekly_article'}:
            self._active_mode = report['mode']
        self.report_ready.emit(report, path)

    def _finished(self, code):
        write_next = code == 0 and self._article_after_hold
        article_mode = "weekly_article" if self._active_mode == "review" else "article"
        scheduled_cleanup = self._scheduled_cleanup
        self._scheduled_cleanup = False
        self._article_after_hold = False
        self._set_running(False)
        if code == 0:
            self.status_label.setText({
                "select": "选股完成 · 股票池已更新",
                "hold": "持股分析完成 · 一周与一月预测已更新",
                "both": "选股及持股分析完成 · 股票池与周月预测已更新",
                "article": "公众号草稿已生成 · 请到自媒体页面查看",
                "weekly_article": "复盘公众号已生成 · 请到自媒体页面查看",
                "review": "周末复盘完成 · 预测对照与经验已保存",
            }[self._active_mode])
            if (self._active_mode in {"hold", "both"} and self._latest_run_report is not None
                    and not self._latest_run_report["stocks"]):
                self.status_label.setText("分析完成 · 股票池为空，未执行预测")
        elif code == 130:
            self.status_label.setText("分析已停止 · 已完成的报告已保留")
        else:
            self.status_label.setText("复盘公众号生成失败 · 复盘已保留，可单独重试写作" if self._active_mode == "weekly_article" else "本次分析存在失败 · 已完成的个股报告会保留，请查看运行日志")
        self.analysis_finished.emit(code)
        if write_next:
            self.append_output("\n[定时流程] " + ("周末复盘完成，开始生成复盘公众号\n" if article_mode == "weekly_article" else "全部持股分析完成，开始生成公众号草稿\n"))
            self.start_analysis(article_mode, cleanup_after_article=scheduled_cleanup)

    def toggle_schedule(self):
        enabled = self.schedule_btn.isChecked()
        self.schedule_mode.setEnabled(not enabled)
        for spin in (self.hour_spin, self.minute_spin, self.second_spin):
            spin.setEnabled(not enabled)
        if enabled:
            self.scheduled_time = QTime(self.hour_spin.value(), self.minute_spin.value(), self.second_spin.value())
            self.last_execution_date = datetime.now().date() if QTime.currentTime() >= self.scheduled_time else None
            self.timer.start(1000)
            self.schedule_btn.setText("停止定时")
            self.schedule_status_label.setText(f"{self.scheduled_time.toString('HH:mm:ss')} · 周一至周五：{self.schedule_mode.currentText()}；周六：复盘 → 公众号；周日：不执行（窗口需保持打开）")
        else:
            self.timer.stop()
            self.scheduled_time = None
            self.schedule_btn.setText("启动定时")
            self.schedule_status_label.setText("定时未启动")

    def check_scheduled_time(self):
        today = datetime.now().date()
        if self.scheduled_time is None or self.last_execution_date == today or self.controller.is_running:
            return
        if QTime.currentTime() >= self.scheduled_time:
            self.last_execution_date = today
            self.execute_scheduled_analysis()

    def execute_scheduled_analysis(self):
        now = datetime.now()
        if now.weekday() == 6:
            return
        weekend_review = now.weekday() == 5
        mode = 'review' if weekend_review else self.schedule_mode.currentData()
        label = '周末复盘' if weekend_review else self.schedule_mode.currentText()
        self.schedule_status_label.setText(f"最近执行：{now:%Y-%m-%d %H:%M:%S} · {label}")
        self.start_analysis(mode, write_article_after=True)
        self._scheduled_cleanup = not weekend_review and self._article_after_hold

    def execute_now(self):
        self.start_analysis(self.schedule_mode.currentData(), write_article_after=True)

    def shutdown(self):
        self.timer.stop()
        self.controller.shutdown()

    def closeEvent(self, event):
        self.shutdown()
        super().closeEvent(event)
