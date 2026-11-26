# 持续观察职责修正 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task.

**Goal:** 放宽观察软门槛、保留长期跟踪任务，保持选股与五日预测分离。

**Architecture:** 在现有四角色契约内区分硬缺口和观察备注；发布时增量合并池；选股报告仍只记录本轮结果，持股阶段读持续池。

**Tech Stack:** Python、pytest、PyQt6。

## Global Constraints

真实数据，不启用旧量化，后端仅 codex/claude/dsh，无 Agent 超时。沿用 temp/prompt、temp/skills 渲染。已有未提交工作不回滚、不提交无关内容。用户已批准方向，不重复询问；本次不提交代码。

### Task 1: 长期池与流程

文件：src/utils/hold_stock_io.py、src/research/daily_reports.py、workflow.py、live_analysis.py（仅必要时）、src/qt/report_repository.py/report_pages.py（仅池读取与统计）、相关 test 文件。

接口：replace_selected_stocks 保留名字兼容，但改为验证后增量合并；report.stocks 仍本轮批准项。新增 report.tracking_pool_count 与本轮/旧池统计（若有），both 应读取实际合并后的池决定是否预测。明确不允许更新统计时污染归档/报告事务。

- [x] 先写失败测试：空入选保留旧池，新旧并集合并，人工 cost/purchase_date/buy_flag 与首次加入时间保留，both 零新选仍预测旧池，select 从不预测。
- [x] 执行 `.venv/bin/python -m pytest test/test_real_workflow.py test/test_daily_research_storage.py -q --tb=short` 确认行为失败。
- [x] 实施最小合并，复用校验与原子写入；旧条目完整保留；新批准条目保留人工信息，记录首次与最近选中时间；明示总池与本轮不同。
- [x] 调整过时测试断言，运行相关池/流程/报告读取测试，记录测试结果。

### Task 2: 观察门槛、提示词与展示

文件：selection_contracts.py、selection_evidence.py、selection_shapes.py；select_company.md/select_skeptic.md、market_selection.md、industry-research/SKILL.md；report_pages.py/report_narratives.py；test_industrial_selection.py/test_research_report_pages.py。

- [x] 测试 unknown 预期差、单日行情、未知日期不阻止有事实基础的 APPROVE；注入 observation_notes/priority，不编数；核心业务缺证/未来证据/反证仍不能批准；PENDING 建议不被强制改为通过。
- [x] 跑测试见红后，把 `_expectation_gaps` 返回值变为备注；日期未知入备注；硬检查仅业务/传导/时序；审核预期差 UNKNOWN/FAIL 为备注。最终通过仍要求 Agent APPROVE 且无硬缺口。
- [x] prompt/skill 明确观察不是交易，不要仅为软缺口阻止观察；输出/假设保留备注及优先级；UI展示同一字段并保留旧报告兼容。
- [x] 运行产业选择、假设交接及报告测试。

### Task 3: 整合、审查和证据

- [x] 更新方法说明、README、验收记录，说明增量维护及独立退出边界。
- [x] 独立审查两项改动及测试覆盖，修复阻断问题。
- [x] 运行选择/池/持股/报告/桌面/协议/渲染相关回归，git diff --check；必要时 Qt offscreen 验证报告，记录实际验证范围，不宣称真实 Agent 重跑。

最终结果：396 passed、35 subtests；独立审查117 passed、5 subtests，规格/质量通过。四角色生产 prompt/skills 渲染安装哈希一致，未真实运行 Agent；历史产物和正式池不变。详见 docs/reviews/2026-11-21-watchlist-boundary-acceptance.md。
