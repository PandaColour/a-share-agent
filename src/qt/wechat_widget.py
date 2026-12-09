"""Self-media writes and opens only the approved Word document."""
from pathlib import Path
from PyQt6.QtCore import pyqtSignal, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QTextBrowser
from src.research.wechat_article import article_path, default_article_mode
from src.research.wechat_docx import read_article_docx, article_preview


class WechatWidget(QWidget):
    start_requested = pyqtSignal(str)
    stop_requested = pyqtSignal()

    def __init__(self, output_dir, parent=None):
        super().__init__(parent)
        self.output_dir = Path(output_dir)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20,20,20,16)
        header = QHBoxLayout()
        title = QLabel('自媒体')
        title.setStyleSheet('font-size:24px;font-weight:bold;color:#213547;')
        header.addWidget(title); header.addStretch()
        self.refresh_button = QPushButton('刷新文档')
        self.refresh_button.clicked.connect(self.load_latest)
        self.write_button = QPushButton('写公众号')
        self.write_button.setStyleSheet('background:#009e54;color:white;padding:12px 24px;font-weight:bold;')
        self.write_button.clicked.connect(lambda:self.start_requested.emit(default_article_mode()))
        self.weekly_button = QPushButton('写复盘公众号')
        self.weekly_button.clicked.connect(lambda: self.start_requested.emit('weekly_article'))
        self.stop_button = QPushButton('停止写作')
        self.stop_button.setEnabled(False)
        self.docx_button = QPushButton('打开 Word 文档')
        self.docx_button.clicked.connect(self.open_docx)
        self.stop_button.clicked.connect(self.stop_requested)
        for button in (self.refresh_button,self.write_button,self.weekly_button,self.stop_button,self.docx_button):
            header.addWidget(button)
        layout.addLayout(header)
        description = QLabel('竖版 Word · 每个热点独立图解商业模式、生产与消费，最后展示跟踪状态；按内容配色配图，仅保存 DOCX。')
        description.setWordWrap(True); layout.addWidget(description)
        self.status_label = QLabel('尚未生成今天的文档')
        self.status_label.setWordWrap(True); layout.addWidget(self.status_label)
        self.preview = QTextBrowser()
        self.preview.setOpenExternalLinks(False)
        self.preview.setStyleSheet('QTextBrowser {background:white;border:1px solid #d6e2eb;padding:22px;font-size:16px;}')
        layout.addWidget(self.preview,1)
        self.path_label = QLabel('')
        self.path_label.setWordWrap(True); layout.addWidget(self.path_label)
        self.load_latest()

    def load_latest(self):
        weekly = default_article_mode() == 'weekly_article'
        self.write_button.setText('写公众号（复盘）' if weekly else '写公众号')
        path = article_path(self.output_dir)
        self.preview.clear()
        self.docx_button.setEnabled(path.is_file())
        self.path_label.setText('Word 文档：'+str(path))
        if not path.is_file():
            self.status_label.setText('今天是周六，生成复盘公众号；请先完成复盘，使用本周周一原始报告核对结果，无需今天的选股报告。' if weekly else '尚未生成今天的文档；请先完成今天的选股和持股分析。没有需分析股票时可直接写稿。周报请先完成复盘，再点“写复盘公众号”。')
            return
        try:
            report = read_article_docx(path)
            self.preview.setPlainText(article_preview(path))
            self.status_label.setText(f"研究日期 {report['as_of']} · 生成 {report['generated_at']} · DOCX 草稿（未发布）")
        except (OSError,ValueError,KeyError,TypeError) as exc:
            self.status_label.setText('内容预览不可用，可打开 Word 文档查看：'+str(exc))

    def open_docx(self):
        path = article_path(self.output_dir)
        if not path.is_file():
            self.load_latest()
            return
        if QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve()))):
            self.status_label.setText('已打开 Word 文档。')
        else:
            self.status_label.setText('未能打开，请从文档位置打开 DOCX。')

    def set_running(self, running, *, writing=False):
        self.write_button.setEnabled(not running)
        self.weekly_button.setEnabled(not running)
        self.stop_button.setEnabled(running and writing)
        if writing and running:
            self.status_label.setText('正在核验研究或复盘报告并生成 Word 文档，进度见运行日志…')
