# 周六复盘公众号接入 Implementation Plan

> **For agentic workers:** Use subagent-driven-development for the independent baseline task and review. User approved implementation on 2026-12-05. Preserve the current dirty workspace; do not commit unrelated changes.

**Goal:** 周六复盘成功后生成公众号 DOCX，支持单独重试，并生成今天的文章。
**Architecture:** 清理前冻结周一原报告；从复盘冻结历史与行情构建周一对照。独立 weekly_article 模式复用 MEDIA runtime、DOCX metadata、Qt controller；不重新运行选股/持股或改写经验。
**Tech Stack:** Python, PyQt6, python-docx, existing AgentRuntime.

## Global Constraints
- 周六成功复盘后才接续文章；周日不运行；日常文章流程不变。
- 选股和持股都以本周周一最后成功原报告为基线，保留待验证、已卖出及淘汰股票；周中新增不混入评分。
- 收益由程序计算；未到期预测不评分；缺失价格/基线明确标注，不补造。
- 对今天已完成的复盘只补建可追溯基线并写稿，不再次清理与复盘。
- 对外只保留 DOCX；冻结输入与复盘证据留在复盘档案，临时写稿文件删除。

## Tasks
- [x] 1. `weekly_baseline.py`: `capture_monday_baseline(root, as_of)` 在清理前冻结周一选股/持股；`build_weekly_article_inputs(root, day)` 消费成功复盘与固定证据，输出 selection_rows、holding_rows、hotspots、lessons、metrics、sources。先写离线测试覆盖缺失周一、到期/未到期、晚发布、同日多报告、哈希冲突，再实现并运行。
- [x] 2. `weekly_article.py`, `weekly_docx.py`, `weekly_article.md`: MEDIA 只返回短文解释，schema 校验代码/样本全集和证据；程序把原预测、实际涨跌及状态写进竖版表格；原子发布并嵌入 DOCX metadata。测试拒绝缺行/多行及篡改数字、无新选股也可写周报。
- [x] 3. CLI/workflow/controller/widget: `weekly_article` 模式，周六 review 成功后调用；自媒体单独按钮，读取今天 DOCX 显示；失败保留复盘。先测试周六成功/失败/取消和周日跳过，再接入。
- [ ] 4. 回归相关测试，用 2026-12-05 真实成功复盘运行 MEDIA 生成文章，渲染并逐页检查 DOCX。记录验证结果及运行限制。

## 验证进度

代码及离线完整链路已验证，123 项测试及 7 项子测试通过。今日真实写稿因 DSH 数据外发审批被阻止，等待用户明确确认；未用排版测试稿冒充今日公众号。
