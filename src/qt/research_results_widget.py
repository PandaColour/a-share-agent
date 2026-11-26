"""Read-only research reports, predictions and settlement results for the desktop."""
import json
import math
import sqlite3
from contextlib import closing
from pathlib import Path
from src.research.report_narratives import selection_pool_summary
from src.utils.app_config import get_output_dir

from src.research.desktop_report import validate_report

from PyQt6.QtCore import Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QDesktopServices
from PyQt6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QGroupBox,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPlainTextEdit,
    QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DECISION_LABELS = {
    "REVIEW_REQUIRED": "待复核", "OBSERVE": "观察", "BUY_CANDIDATE": "买入候选",
    "HOLD": "持有", "REDUCE": "减仓", "EXIT": "退出", "REJECT": "排除",
    "REDUCE_CANDIDATE": "减仓候选", "SELL_CANDIDATE": "卖出候选", "NO_ACTION": "暂无操作",
    "watch": "观察", "buy": "买入候选", "hold": "持有", "sell": "卖出",
}


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _percent(value, missing="暂无预测"):
    return f"{value:+.2f}%" if _number(value) else missing


def _text(value):
    if value is None or value == "":
        return "未提供"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, indent=2)
    return str(value)


class NumericItem(QTableWidgetItem):
    """Sort percentages by their value, retaining explicit missing text."""

    def __init__(self, text, value):
        super().__init__(text)
        self.value = value if _number(value) else float("-inf")
        self.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

    def __lt__(self, other):
        return self.value < other.value if isinstance(other, NumericItem) else super().__lt__(other)


class ResearchResultsWidget(QWidget):
    """Display successful reports without launching analysis or altering holdings."""

    report_loaded = pyqtSignal(dict)

    def __init__(self, output_dir=None, parent=None, data_identity="real"):
        super().__init__(parent)
        self.output_dir = get_output_dir(output_dir)
        if data_identity not in (None, "real"):
            raise ValueError("仅支持真实数据报告")
        self.data_identity = "real"
        self.current_report = None
        self.current_report_path = None
        self._role_reports = {}
        self._artifact_error = ""
        self._settlement_note = ""
        self._display_stocks = []
        self._init_ui()

    def _init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)
        actions = QHBoxLayout()
        self.history_combo = QComboBox()
        self.history_combo.setMinimumWidth(180)
        self.history_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.history_combo.setMinimumContentsLength(22)
        self.history_combo.activated.connect(self._load_history)
        actions.addWidget(QLabel("历史报告"))
        actions.addWidget(self.history_combo, 1)
        self.refresh_button = QPushButton("刷新结果")
        self.refresh_button.clicked.connect(self.load_latest)
        self.browse_button = QPushButton("浏览报告")
        self.browse_button.clicked.connect(self.browse_report)
        self.open_folder_button = QPushButton("打开报告目录")
        self.open_folder_button.clicked.connect(self.open_report_folder)
        for button in (self.refresh_button, self.browse_button, self.open_folder_button):
            actions.addWidget(button)
        layout.addLayout(actions)

        summary_group = QGroupBox("研究概览")
        summary_layout = QVBoxLayout(summary_group)
        self.source_label = QLabel("尚未加载报告")
        self.source_label.setTextFormat(Qt.TextFormat.PlainText)
        self.source_label.setWordWrap(True)
        self.source_label.setStyleSheet("font-weight: 600; color: #285c91;")
        self.summary_label = QLabel("重点监控 —　研究股票 —　有效预测 —　已结算 —")
        self.summary_label.setWordWrap(True)
        self.summary_label.setStyleSheet("font-size: 15px; font-weight: 600; padding: 4px 0;")
        self.prediction_note = QLabel("未来 5 个交易日涨跌幅为研究预测；实际收益在到期结算后单独展示。")
        self.prediction_note.setWordWrap(True)
        self.prediction_note.setTextFormat(Qt.TextFormat.PlainText)
        for label in (self.source_label, self.summary_label, self.prediction_note):
            summary_layout.addWidget(label)
        layout.addWidget(summary_group)

        filters = QHBoxLayout()
        self.monitored_only = QCheckBox("仅重点监控")
        self.monitored_only.toggled.connect(self._render_rows)
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("搜索股票代码、名称或监控理由")
        self.search_input.textChanged.connect(self._render_rows)
        self.visible_count = QLabel()
        filters.addWidget(self.monitored_only)
        filters.addWidget(self.search_input, 1)
        filters.addWidget(self.visible_count)
        layout.addLayout(filters)

        self.results_table = QTableWidget(0, 7)
        self.results_table.setHorizontalHeaderLabels([
            "股票代码", "名称", "重点监控", "5日期末目标涨跌（相对基准）", "预测区间", "实际5日收益", "研究结论",
        ])
        self.results_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.results_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.results_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.results_table.setAlternatingRowColors(True)
        self.results_table.verticalHeader().hide()
        self.results_table.setWordWrap(False)
        self.results_table.setMinimumHeight(90)
        self.results_table.setSortingEnabled(True)
        self.results_table.sortItems(0, Qt.SortOrder.AscendingOrder)
        header = self.results_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for index, width in enumerate((105, 92, 76, 85, 145, 108, 145)):
            header.resizeSection(index, width)
        header.setStretchLastSection(True)
        self.results_table.itemSelectionChanged.connect(self._show_selected_details)
        self.detail_output = QPlainTextEdit()
        self.detail_output.setReadOnly(True)
        self.detail_output.setPlaceholderText("选择股票，查看监控理由、预测依据、行情日期、缺失信息和各角色研究结果。")
        self.detail_output.setMinimumHeight(60)
        details_group = QGroupBox("研究详情 · 选择表格中的股票")
        details_layout = QVBoxLayout(details_group)
        details_layout.addWidget(self.detail_output)
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(self.results_table)
        splitter.addWidget(details_group)
        splitter.setSizes([340, 220])
        splitter.setChildrenCollapsible(False)
        layout.addWidget(splitter, 1)
        self.status_label = QLabel("就绪 · 浏览已保存的研究报告")
        self.status_label.setWordWrap(True)
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status_label)

    @staticmethod
    def _validate(report):
        return validate_report(report)

    @classmethod
    def _read_report(cls, path):
        with path.open(encoding="utf-8") as handle:
            return cls._validate(json.load(handle))

    def _failure(self, message):
        self.status_label.setText(f"加载失败：{message}")
        self.status_label.setStyleSheet("color: #b42318;")
        if self.current_report is not None and not self.source_label.text().startswith("历史结果"):
            self.source_label.setText("历史结果（本次加载失败） · " + self.source_label.text())
        return False

    def _candidates(self):
        direct = self.output_dir / "full_analysis.json"
        candidates = [direct] if direct.is_file() else []
        candidates.extend(self.output_dir.glob("*/full_analysis.json"))
        candidates.extend(self.output_dir.glob("history/*/full_analysis.json"))
        candidates.extend(self.output_dir.glob("*/[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9].json"))
        # Scan known report locations only; do not walk arbitrary artifact trees.
        candidates = sorted(set(candidates), key=lambda path: path.stat().st_mtime_ns, reverse=True)[:500]
        if direct in candidates:
            candidates.remove(direct)
            candidates.insert(0, direct)
        return candidates

    def load_latest(self):
        records = []
        seen = set()
        skipped = 0
        try:
            for path in self._candidates():
                try:
                    report = self._read_report(path)
                except (OSError, ValueError, TypeError):
                    skipped += 1
                    continue
                if self.data_identity and report["data_identity"] != self.data_identity:
                    continue
                key = (report.get("task_id") or str(path), report.get("report_kind"),
                       tuple(sorted(stock["symbol"] for stock in report["stocks"])))
                if key in seen:
                    continue
                seen.add(key)
                records.append((path, report))
        except OSError as exc:
            return self._failure(str(exc))
        self.history_combo.blockSignals(True)
        self.history_combo.clear()
        for path, report in records:
            identity = "真实"
            date = report.get("generated_at") or report.get("as_of") or "日期未提供"
            self.history_combo.addItem(f"[{identity}] {date} · {path.parent.name}", str(path))
        self.history_combo.blockSignals(False)
        if not records:
            identity = "真实"
            return self._failure(f"未找到成功的{identity}报告：{self.output_dir}（无效报告 {skipped} 份）")
        path, report = records[0]
        result = self.render_report(report, path)
        if skipped:
            self.status_label.setText(self.status_label.text() + f" · 已忽略 {skipped} 份无效报告")
        return result

    def load_report(self, path):
        try:
            path = Path(path).expanduser().resolve()
            return self.render_report(self._read_report(path), path)
        except (OSError, ValueError, TypeError) as exc:
            return self._failure(str(exc))

    def render_report(self, report, report_path=None):
        try:
            self._validate(report)
        except (ValueError, TypeError) as exc:
            return self._failure(str(exc))
        self.current_report = report
        self.current_report_path = Path(report_path).expanduser().resolve() if report_path else None
        self._load_roles(report)
        self._display_stocks = self._with_settlements(report)
        identity = "真实市场数据"
        generated = str(report.get("generated_at") or "未提供").replace("T", " ")[:19]
        self.source_label.setText(f"{identity}　|　研究日期：{report.get('as_of', '未提供')}　|　生成：{generated}")
        self.source_label.setStyleSheet("font-weight: 600; color: #285c91;")
        stocks = self._display_stocks
        monitored = sum(stock.get("monitor") is True for stock in stocks)
        predicted = sum(_number(stock.get("predicted_return_5d_pct")) for stock in stocks)
        settled = sum(_number(stock.get("actual_return_5d_pct")) for stock in stocks)
        self.summary_label.setText(f"重点监控 {monitored}　研究股票 {len(stocks)}　有效预测 {predicted}　已结算 {settled}")
        is_selection = self._is_selection()
        for column in (3, 4, 5):
            self.results_table.setColumnHidden(column, is_selection)
        if is_selection:
            self.summary_label.setText(selection_pool_summary(report))
        self.prediction_note.setText("大盘与最新新闻选股结果；本阶段未执行五日预测。" if is_selection else
            str(report.get("prediction_note") or "未来 5 个交易日涨跌幅为研究预测；实际收益在到期结算后单独展示。"))
        self._render_rows()
        self.status_label.setStyleSheet("color: #526171;")
        self.status_label.setText("已加载成功报告" + (f"：{self.current_report_path}" if self.current_report_path else "")
                                  + self._artifact_error + self._settlement_note)
        self.report_loaded.emit(report)
        return True

    def _is_selection(self):
        return bool(self.current_report and (self.current_report.get("report_kind") == "selection"
                    or (not self.current_report.get("report_kind") and self.current_report.get("mode") == "select")))

    def _render_rows(self, *_):
        if not self.current_report:
            return
        query = self.search_input.text().strip().casefold()
        stocks = [stock for stock in self._display_stocks
                  if (not self.monitored_only.isChecked() or stock.get("monitor") is True)
                  and (not query or query in " ".join(str(stock.get(key, "")) for key in
                       ("symbol", "name", "monitor_reason", "reason")).casefold())]
        table = self.results_table
        table.setSortingEnabled(False)
        table.setRowCount(len(stocks))
        self.detail_output.clear()
        for row, stock in enumerate(stocks):
            bounds = stock.get("forecast_range_5d_pct", stock.get("range"))
            range_text = " ～ ".join(_percent(value) for value in bounds) if (
                isinstance(bounds, (list, tuple)) and len(bounds) == 2 and all(_number(v) for v in bounds)
            ) else "暂无区间"
            values = [stock["symbol"], stock.get("name", "—"), "是" if stock.get("monitor") is True else "否",
                      _percent(stock.get("predicted_return_5d_pct")), range_text,
                      _percent(stock.get("actual_return_5d_pct"), "待结算"),
                      DECISION_LABELS.get(stock.get("decision"), stock.get("decision", "待研究"))]
            for column, value in enumerate(values):
                item = NumericItem(str(value), stock.get("predicted_return_5d_pct" if column == 3 else
                    "actual_return_5d_pct")) if column in (3, 5) else QTableWidgetItem(str(value))
                item.setData(Qt.ItemDataRole.UserRole, stock)
                item.setToolTip(str(value))
                if column in (3,4):
                    from src.research.forecast_reference import reference_description
                    item.setToolTip(reference_description(stock))
                if column == 2 and stock.get("monitor") is True:
                    item.setForeground(QColor("#13795b"))
                table.setItem(row, column, item)
        table.setSortingEnabled(True)
        self.visible_count.setText(f"显示 {len(stocks)} / {len(self.current_report['stocks'])}")
        if stocks:
            table.selectRow(0)
            self._show_selected_details()

    def _with_settlements(self, report):
        """Join matching archive records into view copies without writing SQLite or JSON."""
        stocks = [dict(stock) for stock in report["stocks"]]
        self._settlement_note = ""
        archive = report.get("archive_db")
        if not archive or self._is_selection():
            return stocks
        if not isinstance(archive, str):
            self._settlement_note = " · 结算档案不可用：路径无效；未结算项保持待结算"
            return stocks
        path = Path(archive).expanduser()
        if not path.is_absolute():
            path = (self.current_report_path.parent if self.current_report_path else self.output_dir) / path
        ignored = 0
        try:
            with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as connection:
                for stock in stocks:
                    prediction_id = stock.get("prediction_id")
                    if not isinstance(prediction_id, str) or not prediction_id:
                        continue
                    row = connection.execute("SELECT payload_json FROM forecast_archives WHERE prediction_id = ?",
                                             (prediction_id,)).fetchone()
                    if row is None:
                        continue
                    try:
                        record = json.loads(row[0])
                    except (ValueError, TypeError):
                        ignored += 1
                        continue
                    if not self._matches_archive(report, stock, record):
                        ignored += 1
                        continue
                    actual_return = record.get("actual_return")
                    if record.get("status") == "settled" and _number(actual_return) and _number(actual_return * 100):
                        stock.update(actual_return_5d_pct=actual_return * 100, settlement_status="settled",
                                     settled_at=record.get("settled_at"))
            if ignored:
                self._settlement_note = f" · 已忽略 {ignored} 条身份不匹配或无效的结算档案"
        except (OSError, ValueError, sqlite3.Error) as exc:
            self._settlement_note = f" · 结算档案不可用：{exc}；未结算项保持待结算"
        return stocks

    @staticmethod
    def _matches_archive(report, stock, record):
        if not isinstance(record, dict) or type(record.get("is_mock")) is not bool:
            return False
        if record["is_mock"] or report["data_identity"] != "real":
            return False
        expected = {"prediction_id": stock.get("prediction_id"), "symbol": stock.get("symbol"),
                    "task_id": report.get("task_id"), "snapshot_id": report.get("snapshot_id")}
        return all(isinstance(value, str) and value and record.get(key) == value for key, value in expected.items())

    def _load_roles(self, report):
        self._artifact_error = ""
        self._role_reports = report.get("role_reports", {})
        artifacts = report.get("research_artifacts")
        if isinstance(artifacts, (dict, list)):
            self._role_reports = artifacts.get("role_reports", artifacts) if isinstance(artifacts, dict) else artifacts
        elif isinstance(artifacts, str):
            path = Path(artifacts).expanduser()
            if not path.is_absolute():
                path = (self.current_report_path.parent if self.current_report_path else self.output_dir) / path
            path = path / "role_reports.json" if path.suffix != ".json" else path
            try:
                self._role_reports = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                self._role_reports = {}
                self._artifact_error = f" · 角色报告不可用：{exc}"

    def _roles_for_symbol(self, symbol):
        reports = self._role_reports
        if isinstance(reports, list):
            return [item for item in reports if isinstance(item, dict) and
                    item.get("symbol", item.get("stock_code", symbol)) == symbol]
        if isinstance(reports, dict):
            selected = {}
            for role, content in reports.items():
                if isinstance(content, dict) and symbol in content:
                    selected[role] = content[symbol]
                elif isinstance(content, dict) and content.get("symbol", content.get("stock_code")) == symbol:
                    selected[role] = content
                elif (isinstance(content, dict) and "symbol" not in content and "stock_code" not in content
                      and not any("." in str(key) for key in content)):
                    selected[role] = content
            return selected
        return reports

    def _show_selected_details(self):
        row = self.results_table.currentRow()
        item = self.results_table.item(row, 0)
        if item is None:
            return
        stock = item.data(Qt.ItemDataRole.UserRole)
        fields = [("股票", f"{stock['symbol']}  {stock.get('name', '')}"),
                  ("报告生成时间", self.current_report.get("generated_at")),
                  ("重点监控", "是" if stock.get("monitor") is True else "否"),
                  ("监控理由", stock.get("monitor_reason", stock.get("reason"))),
                  ("5日预测涨跌幅", _percent(stock.get("predicted_return_5d_pct"))),
                  ("实际5日收益", _percent(stock.get("actual_return_5d_pct"), "待结算")),
                  ("预测状态", stock.get("forecast_status", stock.get("status"))),
                  ("结算状态", stock.get("settlement_status", "待结算")),
                  ("结算日期", stock.get("settled_at")),
                  ("行情日期", stock.get("last_bar_date")), ("预测到期交易日", stock.get("due_trading_day")),
                  ("基准收盘价", stock.get("reference_close")), ("行情来源", stock.get("source")),
                  ("研究结论", stock.get("decision_detail", stock.get("decision"))),
                  ("情景预测", stock.get("scenarios")), ("缺失信息", stock.get("missing_information")),
                  ("研究分歧", stock.get("conflicts")),
                  ("角色智能体", self.current_report.get("role_backends")),
                  ("各角色研究结果", self._roles_for_symbol(stock["symbol"])),
                  ("报告局限", self.current_report.get("limitations"))]
        if self._is_selection():
            prediction_fields = {"5日预测涨跌幅", "实际5日收益", "预测状态", "结算状态", "结算日期",
                                 "预测到期交易日", "基准收盘价", "情景预测"}
            fields = [(name, value) for name, value in fields if name not in prediction_fields]
        self.detail_output.setPlainText("\n\n".join(f"{name}\n{_text(value)}" for name, value in fields))

    def _load_history(self, index):
        path = self.history_combo.itemData(index)
        if path:
            self.load_report(path)

    def browse_report(self):
        path, _ = QFileDialog.getOpenFileName(self, "打开研究报告", str(self.output_dir), "JSON 报告 (*.json)")
        if path:
            self.load_report(path)

    def open_report_folder(self):
        folder = self.current_report_path.parent if self.current_report_path else self.output_dir
        if folder.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
        else:
            self._failure(f"报告目录不存在：{folder}")
