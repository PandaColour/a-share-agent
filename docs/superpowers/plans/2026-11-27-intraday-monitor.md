# 盘中盯盘实施计划

**目标：** watch/buy 每五分钟判断；新闻与社交独立采集；跟踪表格和个股详情顶部同步；固定规则与动态输入可审计。
**架构：** Python 负责交易日、分钟行情、原始资料和时序验证，MONITOR 负责短判断；Qt 只调度异步工作和展示。
**约束：** 真实数据；Asia/Shanghai；仅 codex/claude/dsh；无 Agent 超时；内存去重；不改股票池、不执行交易。历史日级报告保持原样。

1. `test/test_intraday_monitor.py` 先定义交易时段/日历缓存/分钟时效/池过滤/快照冻结/结果协议测试，运行看到缺失实现，再实现 `src/research/intraday_state.py`。
2. `src/research/intraday_feeds.py` 复用真实新闻及社交解析器；独立采集，保存原始响应和来源错误，基线不足不声称异动；完成后原子发布快照。
3. `src/research/intraday_service.py` 批量 rt_min、每日 trade_cal/suspend_d、每股独立 MONITOR，冻结输入、并发和取消；新增固定 `config/prompts/agents/monitor.md`。
4. `src/agents/prompt_audit.py` 在 Runtime 记录模板哈希、输入哈希、实际 temp/prompt 文件哈希，验证规则稳定与动态输入变化。
5. `src/qt/intraday_controller.py` 三个独立时钟，后台线程防重；`src/qt/intraday_view.py` 纯展示。主窗口连接到持股跟踪表格和个股详情顶部；增加暂停/启动盯盘入口。
6. 运行独立单测、Qt 异步回归、Runtime 协议回归，实测当前权限、采集和 MONITOR 一次；记录真实失败或覆盖限制。

默认新闻两分钟、社交五分钟、盯盘五分钟；9:20–15:00 采集，交易时段盯盘；9:30/13:00 无完整新分钟时显示等待。只用已完成快照。采集失败不推断没有异动。晚于下一槽完成的判断展示为历史判断，继续保留其行情时点。下一轮无排队补跑。

实施记录：上述六项已落地。真实日历/分钟行情/新闻/社交及 DSH 并发链路已验证；Qt 两处展示截图在 temp/intraday-capability。连续轮暴露的历史分钟证据白名单问题已按失败用例修复；详细范围和验证边界见 docs/intraday_monitor.md。
