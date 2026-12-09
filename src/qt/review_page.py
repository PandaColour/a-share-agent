"""Dedicated review workspace, sharing the existing review runner and renderer."""
import json
from pathlib import Path

from PyQt6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QCheckBox

from src.qt.report_pages import ReportPage, browser
from src.qt.weekend_report import weekend_review_html


class ReviewReportPage(ReportPage):
    def __init__(self, output_dir=None):
        super().__init__(output_dir, 'review', '复盘')
        self.stop_button.setText('停止复盘')
        note = QLabel('先清理历史报告，再核验到期预测和入池逻辑，保存经验及验证历史。失效经验保留。')
        note.setWordWrap(True)
        self.layout.addWidget(note)
        history = QHBoxLayout()
        history.addWidget(QLabel('历史复盘'))
        self.history_combo = QComboBox()
        history.addWidget(self.history_combo, 1)
        self.layout.addLayout(history)
        self.review_browser = browser()
        self.layout.addWidget(self.review_browser, 1)
        self.layout.addWidget(self.status_label)
        self.history_combo.currentIndexChanged.connect(self._load_selected)
        self.background_toggle = QCheckBox('显示历史背景（不计入本周统计）')
        history.addWidget(self.background_toggle)
        self.background_toggle.toggled.connect(self._render_current)

    def load_latest(self):
        directory = self.output_dir / '复盘'
        paths = sorted(directory.glob('[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9].json'), reverse=True)
        if not paths and (directory / 'latest.json').is_file():
            paths = [directory / 'latest.json']
        self.history_combo.blockSignals(True)
        self.history_combo.clear()
        for path in paths:
            self.history_combo.addItem(path.stem if path.stem != 'latest' else '最近复盘', str(path))
        self.history_combo.blockSignals(False)
        self._load_selected()

    def _load_selected(self):
        path = self.history_combo.currentData()
        if not path:
            self._show_error('暂无复盘报告，请点击「开始复盘」。')
            return
        try:
            report = json.loads(Path(path).read_text(encoding='utf-8'))
            self.show_review(report, path)
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            self._show_error(f'复盘报告读取失败：{exc}', path)

    def _show_error(self, message, path=None):
        self.current_report = None
        self.current_report_path = Path(path) if path else None
        self.source_label.setText('尚未加载成功的真实复盘报告')
        self.review_browser.setPlainText(message)
        self.status_label.setText(f'报告：{path}' if path else '')

    def show_review(self, report, path=None):
        if not isinstance(report, dict) or report.get('data_identity') != 'real' or report.get('report_kind') != 'review':
            self._show_error('复盘报告无效：仅展示真实数据复盘。', path)
            return
        if report.get('ok') is not True:
            self._show_error('本次复盘未成功，请查看运行日志或选择历史报告。\n' +
                             '\n'.join(map(str, report.get('errors') or [])), path)
            return
        self.set_source(report, path)
        self._render_current()

    def _render_current(self):
        if self.current_report:
            self.review_browser.setHtml(weekend_review_html(self.current_report, include_background=self.background_toggle.isChecked()))

    def set_running(self, running, reviewing=True):
        self.start_button.setEnabled(not running)
        self.stop_button.setEnabled(running and reviewing)
        self.run_label.setText(
            '复盘运行中；当前展示历史报告，进度见「运行日志」。' if running and reviewing else
            '其他分析正在运行，完成后可开始复盘。' if running else '')
