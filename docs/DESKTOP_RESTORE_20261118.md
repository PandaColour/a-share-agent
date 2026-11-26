# 桌面恢复与多智能体接线验收

## 实施范围

恢复主窗口原180像素深色侧栏、右侧工作区、文件/视图/帮助菜单和 Ctrl+1～6、F5、Ctrl+Q；新增 Ctrl+7 智能体配置。保留股票分析、持股跟踪、自媒体、股票对比的原位置。原历史回测位置改为预测记录，原因子研究位置改为产业研究。

股票分析保留原绿/蓝/橙色选股分析、持股分析、全分析按钮，停止按钮、定时时间输入、立即执行及暗色日志。新增结果标签。UI 的旧操作名称映射到候选池/未卖出持仓/两者并集的 V2 命令；不会执行旧 select/hold/backtest/research CLI。定时默认不启动，手动启动后只执行多智能体全分析，窗口需保持打开。

智能体配置支持默认后端、INDUSTRY/SKEPTIC/PRICE/EVENT/FLOW/RISK 六角色分别选择 codex/claude/dsh。保存位置 config/research_agents.json，不含密钥。配置损坏会显示错误并阻止分析，用户显式保存后恢复。角色选择在任务启动时固定，配置变化不影响正在运行的任务；实际后端映射写入报告与预测档案。

结果页支持自动恢复最近真实报告、历史选择、搜索、仅监控筛选、百分比数值排序，显示预测点估计/区间与实际收益。详情保留监控理由、行情日期和来源、到期日、独立角色结论、缺口与分歧。已结算结果从 SQLite 只读获取，按 prediction_id/task_id/snapshot_id/symbol/身份匹配；未到期显示待结算。真实与 Mock 明确区分。失败/损坏报告不能作为成功输出，旧报告保持历史身份。

持股页面布局及手工操作保留，价格优先读取 Tushare 完整日线，AkShare 补充；缺失行情显示缺失，不再以成本价冒充现价。自媒体可消费 full_analysis.json，明确区分研究监控和买入、预测和实际收益，不从旧回测补充推荐。

## 软件与界面验证

- 全量回归：367 passed、417 subtests passed（3 条依赖弃用警告）。最后边界改动后，桌面/配置/结果定向回归31项通过。
- git diff --check、Python compileall 通过。
- win_main.py --run-full-analysis --exit-after-analysis --data-identity mock 真实启动桌面与 QProcess，退出码0；此项仅为软件链路测试。
- 原生 Qt 检查默认启动加载此前真实报告：16股票、7监控、16预测、0已结算。截图位于 outputs/restored_desktop_acceptance/。
- 成功报告保存至输出目录 history/<task-id>/full_analysis.json，方便后续回看。
- 配置重启持久化、未知后端拒绝、逐角色 AgentTask 路由、过期报告拒绝、损坏报告失败、停止子进程、股票范围和结算显示均有回归覆盖。

## 外部后端验证

以恢复后的主窗口实际点击全分析按钮，使用独立临时输出及监控状态目录，验证真实 Tushare 数据与六角色调度。混合配置中5个DSH角色成功，Claude价格角色在300秒超时；界面返回退出码1，没有回退或伪造成功。混合选择确实传入实际角色运行元数据。

默认 DSH 路径完成真实单股六角色全分析：000938.SZ，Tushare 行情，6/6 角色 SUCCESS，主窗口展示完成，退出码0。记录保存在 outputs/restored_desktop_acceptance/live_dsh 与 live_dsh.log。独立验证使用临时监控目录，没有替换此前16股分析的真实监控池。混合测试失败证据保存在同目录 live_mixed。复制的运行元数据保留原始运行路径。
