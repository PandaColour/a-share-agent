#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
A股多智能体研究 - PyQt6图形界面入口
"""
import argparse
import sys
import os

# 添加项目路径
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PyQt6.QtWidgets import QApplication
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QFont, QFontDatabase
from src.qt.main_window import MainWindow


PREFERRED_UI_FONTS = (
    "PingFang SC",
    "Helvetica Neue",
    "Arial",
    "Microsoft YaHei",
    "Noto Sans CJK SC",
    "WenQuanYi Micro Hei",
)


def choose_application_font_family(available_families):
    """从已安装字体里选择一个真实存在的界面字体。"""
    available = set(available_families)
    for family in PREFERRED_UI_FONTS:
        if family in available:
            return family
    return ""


def configure_application_font(app):
    """避免 Qt/Fusion 使用缺失的 Sans Serif 默认别名。"""
    family = choose_application_font_family(QFontDatabase.families())
    if family:
        app.setFont(QFont(family))


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="A股多智能体研究桌面")
    parser.add_argument("--run-full-analysis", action="store_true", help="窗口启动后执行完整分析")
    parser.add_argument("--exit-after-analysis", action="store_true", help="分析完成后按结果退出（同时启动完整分析）")
    parser.add_argument("--output-dir", help="研究报告输出目录")
    parser.add_argument("--resume-selection-run", metavar="PATH",
                        help="启动后从已有真实选股run的冻结快照续跑完整分析")
    parser.add_argument("--symbols", help=argparse.SUPPRESS)
    parser.add_argument("--data-identity", choices=("real",), default="real", help="仅支持真实数据")
    parser.add_argument("--backend", choices=("codex", "claude", "dsh"), default=None,
                        help="覆盖已保存的默认智能体；未指定时使用智能体配置页设置")
    args = parser.parse_args(argv)
    if args.symbols is not None:
        parser.error("--symbols 已停用，股票范围统一使用 outputs/hold_stock.json")
    return args


def main(argv=None):
    """运行仅多智能体研究的桌面应用。"""
    args = parse_args(argv)
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    # 启用高DPI缩放
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

    # 创建应用
    app = QApplication([sys.argv[0]])
    configure_application_font(app)
    app.setApplicationName("A股多智能体研究")
    app.setOrganizationName("A-Share Agent")

    # 设置应用样式
    app.setStyle("Fusion")

    # 创建并显示主窗口
    window = MainWindow(output_dir=args.output_dir, data_identity=args.data_identity, backend=args.backend)
    window.show()

    if args.exit_after_analysis:
        window.research_widget.analysis_finished.connect(app.exit)
    if args.resume_selection_run:
        QTimer.singleShot(0, lambda: window.research_widget.start_analysis(
            "both", resume_selection_run=args.resume_selection_run))
    elif args.run_full_analysis or args.exit_after_analysis:
        QTimer.singleShot(0, lambda: window.research_widget.start_analysis("both"))
    app.aboutToQuit.connect(window.research_widget.shutdown)

    # 运行应用
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
