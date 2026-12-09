# 重大事件传导与盯盘判断 Implementation Plan

> 使用 subagent-driven-development，逐项实现、审查和集成。用户已批准此前审查提出的修复方向；在当前有大量既有改动的工作区中增量修改，不提交既有工作，不修改原始历史结论。

**Goal:** 同一重大新闻在选股、持股、盯盘均作为有时间边界的产业风险证据进入分析，并验证状态转换与行情措辞。

**Architecture:** 独立事件关联模块从真实新闻与公司业务/热点/产业链提取候选传导关系，保留原始 ID/时间/来源与推断边界；不凭关系直接判买卖或认定真实订单影响。下游必须输出逐事件采用/排除理由。盯盘独立契约校验转换依据和时间口径，失败反馈一次修正，仍失败保留上次结果并标识本轮未完成。

**Tech Stack:** Python, existing research runtime / prompt templates, unittest/pytest.

## Global Constraints
- 新闻需真实、来源可追溯、可用时点不晚于输入截止；旧事件标明背景，排除未来新闻和转载重复计票。
- 公司关联依赖业务/产业链证据，不把历史新闻全文误当公司主营。
- 所有新证据包含合法 evidence_id；三条流程不能仅保存未读取的大文件。
- 风险解除或新上升信号由智能体用证据解释；不设统一看跌、机械锁死标签或自动下单。
- 验证使用今天归档资料，独立输出目录，保留原报告以便前后对照。

## Tasks
- [x] 1. 新建 major_events.py 与 test_major_events.py。接口 build_major_events(records, as_of) -> list[dict]；link_stock_events(events, stock, as_of) -> list[dict]；validate_event_assessments(payload, events, allowed_ids) -> None。先用听证→GPU/服务器/光模块/PCB、无关医药、未来数据、传闻、重复转载测试，再实现。
- [x] 2. 接入 market_selection 的显式 major_events 与各角色校验；把选中股票的事件关联写入结论。接入 holding_inputs/holding_context/live_agents，保留未提公司名的产业事件及审查输出。确认 evidence_scope 不会误删有证据的行业风险，也不能将其冒充公司经营事实。
- [x] 3. 独立 monitor_quality.py 构建明确的上一根/昨日/当日均价指标与 transition 证据契约；验证高点卖出退出必须有可核验风险解除说明，单根缩量弱反抽不足；五分钟不能写一分钟，前收只能昨日。新增失败测试，接入 intraday_state/service 与修正重试；补充 monitor/holding/selection 固定 prompt。
- [ ] 4. 跑相关单元/集成测试。使用今日归档新闻、股票业务和 11:20→11:25→11:30 行情回放三阶段输入及真实智能体：检查新闻是否实际解释、各股影响是否区别、状态转换是否有依据、数字基准是否正确。独立保存验证报告和原始输入输出，不冒充新的实时行情。
- [x] 5. 审查跨阶段漏传、时间穿越、历史经营误关联、重试/失败/UI保留与清理兼容；报告验证证据和限制。

## 验证状态
198 项本地测试与 20 子测试通过；今日归档 2 候选、6 持股输入、10 盘中时点已验证。真实 AI 回放因自动审批拒绝资料外发而待用户授权，任务 4 未全部完成。详见 docs/verification/2026-12-04-major-events.md。
