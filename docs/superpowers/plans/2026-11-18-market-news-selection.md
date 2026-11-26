# 真实大盘选股与持股预测实施计划

**Goal:** 按用户已明确的设计完成真实选股→更新 outputs/hold_stock.json→逐股预测，移除运行界面和公开入口的 Mock 路径。

**Architecture:** 独立 MarketNewsProvider 采集真实指数、全市场行情、股票基本信息和最新新闻；选股 Agent 与反证 Agent 生成并审查股票池。只在完整校验后原子更新股票池。预测阶段从该文件重新读取股票，仅执行 PRICE/EVENT/FLOW/RISK，不再选股。Qt 三按钮对应 select/hold/both；both 严格顺序。

**Tech Stack:** Python、PyQt6、Tushare HTTPS、补充新闻 HTTP、现有三后端 AgentRuntime。

## Global Constraints

- 真实数据失败直接报错，生产 CLI/UI/报告展示均拒绝 Mock，不允许自动降级到模拟。
- Agent 不设置执行时限；保留手动取消，仅支持 codex/claude/dsh，沿用 CLI 模型/推理强度。
- outputs/hold_stock.json 为统一股票池；旧 config/hold_stock.json 首次迁移保留原文件，不再作为活跃读写路径。
- 选股不生成五日预测。预测读取整个股票池，不能被旧动态候选或监控池替代。
- 大盘报告 outputs/大盘/YYYY-MM-DD.json 与 .md；个股报告 outputs/<symbol>/YYYY-MM-DD.json 与 .md；日期为实际运行上海日期，同日覆盖。内部执行证据保留独立运行目录。
- 选股结果校验通过才替换名单；失败保留名单；both 的选股失败后不得进入预测。选股可合法为空，不伪造候选。
- 新入选标记 watch（研究名单，不冒充实际买入）；同代码保留已有手工成本/日期/状态，保存真实选股理由及证据。
- 不重启旧量化、因子、回测。当前脏工作区保留，不提交凭证。

## Task 1: 真实大盘与新闻采集

Files: src/research/market_news.py; test/test_market_news.py。
Interface: MarketNewsProvider(output_dir).collect(as_of) -> dict with data_identity='real', snapshot_id, as_of, collected_at, market, news, universe, evidence_ids, sources. market contains dated indices and market breadth; news contains id/title/content/published_at/source/url; universe contains ts_code/name/industry and optional actual daily quote. Mandatory categories missing/stale/future-dated must fail; supplementary failures are explicit.

- [x] 先测新闻空/过期/伪数据、指数空失败；保留来源和时间。
- [x] Tushare 2000积分可用指数/日线/股票信息；新闻采用可用真实补充源，保存响应。
- [x] 注入HTTP测试边界并运行一次真实采集，不输出令牌。

## Task 2: Qt 与公开真实入口

Files: src/qt/{analysis_widget,analysis_controller,main_window,research_results_widget,agent_settings_widget}.py; win_main.py; src/research/desktop_report.py; desktop tests。
- [x] 移除模拟下拉框与股票范围覆盖输入（选股自动获取全市场资料；持股一律从股票池读）。三个按钮直接传 select/hold/both，固定真实；默认 outputs 根目录。
- [x] 产业页映射大盘选股；配置角色说明明确选股两角色、预测四角色。
- [x] 真实报告展示与按日期发现；模拟报告拒绝。状态区按阶段说明，不把选股成功写成预测已更新。
- [x] 桌面测试覆盖三个命令、禁止mock、取消/失败保留历史、日期报告发现。

## Task 3: 股票池与按日文件

Files: src/utils/hold_stock_io.py; src/research/daily_reports.py; test/test_daily_research_storage.py。
Interfaces: ensure_hold_stock_file(output_dir=None) -> Path; replace_selected_stocks(stocks, *, output_dir, selection_metadata) -> Path; write_daily_report(report, output_dir, *, symbol=None) -> Path。
- [x] 统一默认 outputs/hold_stock.json；首次迁移不破坏旧配置；原子写；支持独立测试目录。
- [x] 替换选股名单只在输入完整验证后；保留幸存股票手工字段，新入选watch；输入失败不改变文件。
- [x] 大盘/每股票JSON和Markdown按上海实际运行日期覆盖；拒绝路径穿越；临时文件原子replace。
- [x] 现有持股/对比页统一消费新路径，不读取旧动态选股结果代替新研究结果。

## Task 4: 选股与预测编排（主代理）

Files: src/research/market_selection.py, src/research/workflow.py, src/research/live_analysis.py, main.py, cli_parser.py, relevant tests。
- [x] 选股从真实市场新闻快照出发，模型选择代码必须属于真实股票目录且引用真实新闻与大盘证据，反证校验后保存名单和大盘报告。不调用 PRICE。
- [x] 预测只从 outputs/hold_stock.json 读列表，执行四角色并按股票保存报告、五日预测归档。预测不得改选股池。
- [x] 全分析先选股保存，再重新读文件预测；空名单给明确成功空结果或无股票状态，不跑旧名单。
- [x] CLI移除mock/隐式mock装配；公共数据身份固定real，旧入口别名明确映射或拒绝。
- [x] 完整回归、win_main.py 实际启动及真实数据失败保护验证。
- [ ] 真实选股→预测完整成功验收：当前被 Tushare trade_cal 错误码 50101 阻断，尚未通过。

## Progress

- 用户已经直接给定流程并要求实施；按此授权执行，不额外等待设计确认。
- CodeGraph 索引本会话两次失败 unresolved_refs 缺表，后续直接读取代码。

## 验证记录（2026-11-18）

- 全量回归：`QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q test`，456 passed，433 subtests passed，3 个第三方弃用警告，12.22 秒。
- `compileall` 和 `git diff --check` 通过。最终代码复核确认全分析无提交后重复写摘要，空名单不会进入预测。
- 真实补充新闻采集成功：新浪 100 条、同花顺 20 条；财联社补充接口失败有来源记录。
- 实际启动 `win_main.py` 和 Qt/QProcess 全分析入口。Tushare trade_cal 返回 code=50101，退出码 1；未进入 Agent 选股与预测，股票池保持不变，未生成成功日报。未用 Mock 补足失败数据。
- 桌面证据：`outputs/real_flow_ui_verification/desktop_acceptance.json`、`analysis-page.png`、`analysis-failure.png`。已检查移除模拟选项及股票范围覆盖输入，原导航布局和三个彩色按钮保留。
- 默认股票池已迁移至 `outputs/hold_stock.json`，保留原有 16 只股票及旧配置文件。
- 回归包含股票池/日报/摘要写入失败回滚、多只股票日报成组回滚、失败不宣称入池、全分析重新读取名单、自定义输出目录和禁止 Mock 等边界。
- 当前实现只支持 codex、claude、dsh，未设置 Agent 执行超时。此次真实数据在调用 Agent 前失败，因此不能据此宣称三个后端已完成新流程的真实全分析。
