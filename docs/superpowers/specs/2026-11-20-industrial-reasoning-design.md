# 产业供需研究主链补齐

用户已确认按 `docs/reviews/2026-11-20-selection-agent-design-audit.md` 的方向补齐，分析思路为首要目标。

## 固定约束

- 只执行真实数据和多智能体研究；Tushare 为默认数据源，官方披露补充；任何权限/网络缺口如实返回，禁止模拟替代。
- 仅 codex/claude/dsh 三种执行后端，研究角色与执行后端分开；Agent 不设超时。
- 所有模板与 skills 先暂存 temp/prompt、temp/skills，再安装工作目录；final_answner 为最后一节。
- 保持当前导航和两种分析按钮。选股更新股票池且不预测五日涨跌；持股读取股票池预测并检查长期假设。
- 现有工作树已有大量用户授权变更；不重置、不提交无关文件、不恢复旧 Mock assembly 或量化入口。

## 分析流程

四个顺序选股角色 HOTSPOT → INDUSTRY → COMPANY → SKEPTIC。HOTSPOT 分类变化来源；INDUSTRY 建带证据、时滞、弹性和约束的方向图；COMPANY 核验业务暴露度与预期差；SKEPTIC 逐主张检查及准入。短期相对强弱不作为产业研究门槛，价格反应只用于已定价程度判断；缺数据时明确未知。

新增字段说明：
- 热点 hotspot_type、demand_status、observations、missing_information；仍保留现有 business_model、heat_reason 供页面展示。
- supply_chains 列表，每项 hotspot_id、nodes、edges。边具有 id/from_node/to_node/mechanism/transmission_days/demand_elasticity/constraints/evidence_ids/confidence/status/observables。
- company candidates 保留旧展示字段，新增 chain_refs、business_exposure、expectation_gap、catalyst_horizon_days、verification_plan、key_claims、missing_information、company_roles。
- key_claims：id/claim/kind(FACT/INFERENCE/HYPOTHESIS)/critical/evidence_ids。事实与推断必须分开。业务事实至少绑定同公司真实资料，不能只用大盘涨跌作业务证据。
- 审查 verdict(APPROVE/PENDING/REJECT)、逐项 checks、claim_reviews、counter_evidence、required_followup、reason/evidence_ids。关键主张未支持或硬性检查未过，不可 APPROVE；系统把无法准入的候选保存在 pending/rejected，不进入股票池。

## 组件交接契约

选股最终结果 report_version=3；hotspots 含 selected_symbols；另存 supply_chains、pending_candidates、rejected_candidates、research_theses；只把审核通过者置于 selected_stocks/stocks。

每个 candidate 有 thesis 对象，至少：symbol、hypothesis、hotspot_context、supply_chains、business_exposure、expectation_gap、catalyst_horizon_days、verification_plan、invalidation_conditions、key_claims、review、evidence_catalog、status(ACTIVE/PENDING/REJECTED)。发布时生成稳定 thesis_id 和内容 version，写不可变 outputs/theses/<id>/<version>.json，并记录 thesis_ref。股票池与日报携带同一完整对象。缺席下一轮热点不自动判旧假设失效。

持股 context 显式包含 thesis 及证据目录；旧股票池没有假设时使用缺失状态，不设置有效=true。EVENT/RISK 对原假设分别给 thesis_assessment；五日价格涨跌不能单独判长期假设失效。预测归档引用不可变 thesis_ref，页面展示预期差、兑现周期和验证状态。

## 数据能力

每个选股角色工作目录提供 inputs/base_data.json，格式为原真实市场 snapshot（包含 universe[].daily_quote），由宿主只读查询 base_stock 返回指定股票资料，避免再花网络预算查已采集的日线。

数据服务沿用 skills/tushare-data/scripts/query.py 文件协议和宿主凭证隔离，可扩展真实分部数据/官方公告与正文获取。必须限制代码范围、日期、来源、响应大小；来源失败保留缺口。未知或无法证明的暴露度/弹性用 null，不得补猜。产业研究操作技能负责研究步骤和证据标准，不能把提供了字段误当事实核验完成。

## 验收

- 失败先行的离线契约测试：虚构引用、错误公司、未来时点、缺口伪装成通过、已涨才准入、假设丢失、旧池误设有效、归档被覆盖。
- 四阶段 routing 与现有三后端/temp/无超时回归。
- 真实输入通过新链路，查看实际 prompt、skill 调用、图与证据、预期差、待验证候选及持股收到的完整假设。允许无合格股票，不为验收强行选股。
- 独立代码复核与报告页面截图。
