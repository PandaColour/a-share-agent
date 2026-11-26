# 持股分析与逐股并发

用户已授权开发：真实资料，已买入/当天新增/历史观察明确区分；按入池日期、热点、生产或消费端追溯；分析产业两端、入池后金融事件/新闻/社交情绪与股价关系、热点是否启动；结合量化基线给出一周（5交易日）和一月（20交易日）预期。界面保留股票列表，报告显示过去表现、当下状态、一周预测、一月预测及历史/预测K线。

## Global Constraints
- 仅真实行情/证据；缺失明确披露，不以模拟资料替代。旧量化选股引擎保持停用。
- codex/claude/dsh，无 Agent 超时；原有 temp/prompt、temp/skills 渲染与安装协议保持。
- 按股票 ThreadPoolExecutor 并发，config.json holding_max_workers 默认3；各股票独立目录/AgentRuntime/session；单股失败不丢弃其他成功报告；逐股发布，最终报告明确部分失败。
- 来源时间不晚于研究截止；入池来源未知不反推虚构；已买入标记只能来自池子。社会热榜不等同该股票情绪，更不能虚构历史情绪价格相关性。
- 未来K线是模型情景示意，非真实未来OHLC；量化基线透明、样本不足不出数值。 Agent 观点与量化基线分开呈现。
- 不改变选股策略、不修改买入状态、不覆盖历史结论以伪造本次验证；不提交既有未提交工作。

## 接口
股票行新增 holding_analysis 字段，包括 provenance、past_performance、quantitative、research（EVENT产业/热点、FLOW资金/情绪、PRICE双周期、RISK反证）、chart_path、coverage。旧五日字段保留供已有档案结算与旧报告显示。新增报告字段遵循版本化校验，历史报告兼容。
