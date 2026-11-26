# 注意力选股 Implementation Plan

> **For agentic workers:** Use subagent-driven-development for isolated data collection task and independent review; root integrates contracts, prompts and UI.

**Goal:** 新闻/社交注意力归纳主题 → 生产输入/当前热点/消费输出 → 下一热点 → 两端股票及季度情景。

**Architecture:** 复用四角色流程，扩展v4契约与源采集；季度情景与观察准入独立；报告统一显示过程。

**Tech Stack:** Python/PyQt6/pytest/requests，Tushare主行情源。

## Global Constraints

仅真实数据，codex/claude/dsh，无Agent超时，源HTTP可以超时；保留temp渲染安装、持续池增量，旧量化停用，不自动交易。不回滚他人改动，不提交代码。

### Task 1: 社交注意力数据

- [x] 新建 social_attention.py，市场数据 provider 调用并存 raw/status；测试成功解析、损坏/失效/不可用、未来观察排除。
- [x] 快照新增 social_attention/attention_sources；日期请求冻结完成时点，明确timestamp请求不回填动态热榜。
- [x] 小范围真实公开源读取，记录可用性；无token/账号绕过。说明源适用范围。

### Task 2: 过程及季度契约

- [x] 基于spec共享字段更新测试fixture，添加缺关注依据、主题两端、错公司/错基准价、五日混入、季度不足不影响观察等失败测试。
- [x] 新增独立 attention_contracts/quarter_outlook 模块，selection_contracts接入；market_selection上下文携带社交数据，版本4；selection_evidence保留所有过程与季度字段。
- [x] 同步四角色prompt与industry skill，消除旧“禁止所有收益预测”冲突；最终final_answner仍最后。

### Task 3: UI与报告

- [x] 移除观察结果计数；增加三列真实关系表、注意力证据与下一热点推演；候选先显示主题/端/业务映射再理由，再三个月区间/理由。
- [x] 历史无字段不补造；Markdown同步核心过程；桌面v4校验拒绝伪完整。
- [x] 相关Qt/数据/契约回归、独立审查，修复阻断项；更新方法与验收；按可得真实资料验证显示，不把fixture报告标为真实产出。

真实联网选股与当前代码重放验证均已完成，12个主题、14条下一热点推演、2只持续观察股票；最终状态、数据覆盖与截图见 docs/reviews/2026-11-21-attention-selection-acceptance.md。
