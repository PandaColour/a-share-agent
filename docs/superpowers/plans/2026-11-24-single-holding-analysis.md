# 单股立刻分析 Implementation Plan

**Goal:** 在持股列表每只股票右侧增加立刻分析，重新生成其持股报告。

**Architecture:** 复用 AnalysisController 的 QProcess 后台生命周期，新增受股票池约束的 holding-symbol 入口。单股任务只发布个股日报，不覆盖全池汇总和进度。桌面共享线程安全内存占用表覆盖单股与批量持股入口，任务结束释放；不写锁文件。

**Tech Stack:** Python / PyQt6 / 现有真实多智能体研究。

## Constraints
- 仅真实数据，无 Agent 超时，沿用配置后端、prompt、skills 和历史报告。
- 不同股票可并行，同股拒绝重复。关闭窗口停止所属子进程。
- 无用户数据迁移，不更改观察/买入状态。

## Steps
- [x] test/test_single_holding_analysis.py：先验证单股 CLI 范围、独立发布、控制器重复占用与释放、界面按钮与刷新。
- [x] src/research/cli_parser.py、workflow.py、live_analysis.py：新增 --holding-symbol，仅 hold 可用，必须是当前 eligible 股票，publish=False 后仅写本股日报。
- [x] src/qt/analysis_controller.py、analysis_jobs.py：在启动前原子占用代码，所有结束路径释放；单股读取自己的日报，隔离批量进度。
- [x] src/qt/report_pages.py、single_stock_analysis.py、main_window.py：按钮、独立控制器集合、带代码日志、完成刷新及关闭取消。
- [x] 跑针对性测试及桌面/持股回归，离屏真实报告截图，git diff --check。

## 验证结果

- 新增 10 项单股回归：仅 hold CLI、目标范围、仅更新个股日报、同股排重、不同股并行、批量冲突、取消释放、启动失败释放、按钮点击刷新、跨日完成。
- 相关回归 136 项通过，5 个子测试通过；仅已有 anyio pytest 弃用警告。
- 独立代码评审发现跨午夜报告路径问题，已修复并完成先失败后通过的回归验证。
- 以现有真实 9 股报告离屏验证列表按钮布局和单股运行状态；截图 outputs/verification/single-holding-button-20261124/holding-page.png。截图中的分析中状态为界面验证设置，未启动新的金融研究。
- git diff --check 与修改模块 compileall 通过。本次未重复运行真实 Agent 分析；后台启动、回调、取消使用真实 QProcess 和临时测试目录验证。
