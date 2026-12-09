"""Research-role backend selection, independent of legacy model credentials."""
from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import QComboBox, QFormLayout, QGroupBox, QLabel, QPushButton, QVBoxLayout, QWidget

from src.research.agent_settings import (
    DEFAULT_SETTINGS_PATH, RESEARCH_ROLES, SUPPORTED_BACKENDS,
    load_agent_settings, save_agent_settings, validate_agent_settings,
)

ROLE_LABELS = {
    'MONITOR': '盯盘 · 盘中状态与异动',
    'MEDIA': '自媒体 · 公众号写作',
    'HOTSPOT': '选股 · 结构变化发现', 'INDUSTRY': '选股 · 供需传导推演',
    'COMPANY': '选股 · 企业映射与预期差', 'SKEPTIC': '选股 · 独立反证', 'PRICE': '预测 · 价格与情景',
    'EVENT': '预测 · 公告与事件', 'FLOW': '预测 · 量价分析', 'RISK': '预测 · 下行风险',
}


class AgentSettingsWidget(QWidget):
    settings_changed = pyqtSignal(dict)

    def __init__(self, config_path=None, parent=None):
        super().__init__(parent)
        self.config_path = config_path if config_path is not None else DEFAULT_SETTINGS_PATH
        self._load_error = None
        try:
            self._saved_settings = load_agent_settings(self.config_path)
        except (OSError, ValueError) as exc:
            self._load_error = f'配置读取失败：{exc}。请检查下方选择并保存设置后再运行分析。'
            self._saved_settings = validate_agent_settings({})
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        title = QLabel('研究角色与后端设置')
        title.setStyleSheet('font-size: 22px; font-weight: bold;')
        layout.addWidget(title)
        description = QLabel('为每个研究角色选择 codex、claude 或 dsh。选择“跟随默认”时使用下方默认后端。')
        description.setWordWrap(True)
        layout.addWidget(description)
        group = QGroupBox('智能体分配')
        form = QFormLayout(group)
        form.setSpacing(16)
        self.default_combo = QComboBox()
        for backend in SUPPORTED_BACKENDS:
            self.default_combo.addItem(backend, backend)
        self.default_combo.setCurrentText(self._saved_settings['default_backend'])
        form.addRow('默认后端', self.default_combo)
        self.role_combos = {}
        for role in RESEARCH_ROLES:
            combo = QComboBox()
            combo.addItem('跟随默认', None)
            for backend in SUPPORTED_BACKENDS:
                combo.addItem(backend, backend)
            selected = self._saved_settings['role_backends'].get(role)
            combo.setCurrentIndex(combo.findData(selected))
            self.role_combos[role] = combo
            form.addRow(f'{ROLE_LABELS[role]}（{role}）', combo)
        layout.addWidget(group)
        note = QLabel('修改会用于下一次分析；保存后下次启动仍会保留。运行中的任务使用启动时的设置。')
        note.setWordWrap(True)
        layout.addWidget(note)
        self.save_button = QPushButton('保存设置')
        self.save_button.clicked.connect(self.save_settings)
        layout.addWidget(self.save_button)
        self.status_label = QLabel(self._load_error or '设置已载入')
        if self._load_error:
            self.status_label.setStyleSheet('color: #b42318; font-weight: bold;')
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        layout.addStretch()

    def get_settings(self) -> dict:
        if self._load_error:
            raise ValueError(self._load_error)
        return self._selected_settings()

    def _selected_settings(self) -> dict:
        return validate_agent_settings({
            'default_backend': self.default_combo.currentData(),
            'role_backends': {role: combo.currentData() for role, combo in self.role_combos.items()
                              if combo.currentData() is not None},
        })

    def settings(self) -> dict:
        return validate_agent_settings(self._saved_settings)

    def save_settings(self) -> bool:
        try:
            settings = self._selected_settings()
            save_agent_settings(settings, self.config_path)
        except (OSError, ValueError) as exc:
            self.status_label.setText(f'保存失败：{exc}')
            return False
        self._saved_settings = settings
        self._load_error = None
        self.status_label.setStyleSheet('')
        self.status_label.setText('设置已保存，将用于下一次分析。')
        self.settings_changed.emit(self.settings())
        return True
