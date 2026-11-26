# 多智能体唯一入口实施计划

**Goal:** 停用旧量化执行链路，从 win_main.py 运行真实全分析，展示监控结论及未来五交易日预测。
**Architecture:** 保留现有研究协议、隔离 AgentRuntime、TrackingWorkflow 和历史资料；主入口只路由 V2。真实行情快照与六个独立研究角色构成 real 路径，显式 mock 路径仅作自动化验证。Python 校验监控条件、预测有限值/范围和角色覆盖，不允许失败回退模拟成功。
**Tech Stack:** Python / PyQt6 / existing AgentRuntime / requests / unittest。

- [x] 入口停旧：main.py 精简为 V2 CLI，默认 both/real；拒绝 legacy/select/hold/backtest/research；不导入旧因素模块。测试默认、拒绝和模块隔离。
- [x] 真实数据：live_data.py 读取候选池及持仓并集，收集最近约60交易日真实行情与来源；缺项、未来数据、过期数据明确处理；测试与真实探测。
- [x] 真实研究：live_agents.py 使用既有 AgentRuntime，六角色隔离目录、同一快照；结构化关联字段、每股覆盖、数值/证据校验。live_analysis.py 接入 TrackingWorkflow，保留独立意见、监控决定和预测；失败非零返回。
- [x] 桌面：MainWindow 只装配研究页面；QProcess 运行 V2，支持取消、进度、结果表及自动全分析验收参数；offscreen 测试。
- [x] 集成：显式 mock 端到端回归、真实 CLI/GUI 全分析，验证所有股票有结果、角色证据、监控清单及五日预测，记录未到期实际收益；更新 README。

约束：不改写持仓/真实账户；保留已有用户改动；不提交密钥；预测和实际严格分列；真实外部失败不可用 Mock 冒充；日期按 Asia/Shanghai。
