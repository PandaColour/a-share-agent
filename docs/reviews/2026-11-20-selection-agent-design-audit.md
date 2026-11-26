# 选股 Agent 与原始产业链设计的一致性复核

复核日期：2026-11-20。对象是桌面当前实际调用的真实选股链路、源模板、实际暂存 prompt、已安装 skills、选股报告和持股分析输入。此次为代码与已有产物审查，没有重新发起市场分析。

设计来源：[用户提供的重构方向](/Users/panda.colour/.codex/attachments/91328589-2391-4b81-857f-0247b35ebdf8/已粘贴的文本.txt)。附件作为设计参照，不将其中恢复旧多因子、LightGBM 等建议视为新的执行指令；现行约束仍是仅多智能体、真实数据、Tushare 优先、codex/claude/dsh 三种后端、Agent 无超时。

## 结论

当前已实现真实数据输入、热点分组、商业模式描述、独立反证、股票池更新和五日预测的运行闭环。但对照原始设计，实际选股仍偏向“最新新闻关联 + 当日相对强势 + 龙头筛选”，尚未完整实现“产业供需传导 + 兑现时滞 + 尚未定价机会发现”。上一轮运行和 UI 验收通过，不等于这套研究方法已经按原设计验收。

主要问题在研究过程和结构化交接，不是页面缺少几段文字。仅加长 prompt 不足以解决，需要同时调整角色分工、证据能力、输出契约和校验。

## 核查样本与可复核事实

- 最新新版样本：[17:10 真实选股日报](/Users/panda.colour/github/a-share-agent/outputs/verification/report-navigation-20261120/大盘/2026-11-20.json)。6 个热点、5 个提案、4 个通过反证，1 个否决。该文件位于独立验收目录；正式输出根目录的当日选股日报仍为 16:18 旧结构，不能混为同一轮。
- 本轮基础快照有 120 条新闻、5,580 家上市公司，其中 5,572 家已有当日日线。当前新闻采集仅获取所配置快讯源的当前响应，并筛选截止时点前 48 小时的内容，不能据此声称覆盖了所有产业机会。[采集实现](/Users/panda.colour/github/a-share-agent/src/research/market_news.py:262)
- 已核对 INDUSTRY、SKEPTIC 的实际 `temp/prompt` 内容与工作目录副本一致；`temp/skills` 与安装的 Tushare SKILL.md 一致；最后一个二级标题是 `final_answner`。本轮业务偏差不能归因于没有读到新模板。
- INDUSTRY 实际完成 20 次成功补充查询：12 次当日日线、4 次公司概况、4 次当日估值；SKEPTIC 完成 2 次：公司概况和当日估值。没有多期行情、分部业务、订单、产能或供需时间序列的补充查询。
- 4 只入选股票的 `selection_reason` 均使用“相对强势/相对强度”。4 份结果均没有独立的 `thesis_id`、`business_exposure`、`demand_growth_estimate`、`catalyst_horizon_days`、`expectation_gap`、`evidence_quality` 字段。正文有催化与风险描述，但不等于这些属性已被结构化验证。

## 主要发现

### P1：选股方向仍偏向已经表现强的股票

原设计要求识别实体供需变化，在产业传导尚未充分定价时寻找受益公司。当前 [INDUSTRY 模板](/Users/panda.colour/github/a-share-agent/config/prompts/agents/select_industry.md:1) 要求上下游说明和下一阶段催化，却没有强制区分实体需求、供给变化、资本开支、金融事件与纯交易热点，也没有要求验证市场预期差。

实际结果中，牧原股份、中信证券、华泰证券、荣盛石化的入选理由都突出当日抗跌或逆势上涨。网络安全热点的候选缺口又提到“未显示相对强势”。这说明实际研究仍在用已经发生的价格表现参与决定是否纳入研究，存在继续发现偏晚的风险。

回购增持和券商交易活跃可以作为研究事件，但应明确其事件属性，不能自动等同于终端需求扩张和上游订单传导。“市场未反应”也不自动意味着低估，必须另有业务受益证据。

修正方向：以实体受益逻辑作为产业候选的准入基础；价格反应用于判定已定价程度和后续交易观察，不强制以短期上涨作为产业候选门槛。无法判断预期差时明确标记未知。

### P1：产业链仍是说明文字，没有可核对的因果关系图

当前业务模型只要求 production、upstream、downstream、profit_model 四个非空字符串。[字段校验](/Users/panda.colour/github/a-share-agent/src/research/report_narratives.py:10)

[真实输出契约](/Users/panda.colour/github/a-share-agent/src/research/market_selection.py:74) 没有节点、方向边、传导时滞、需求弹性、业务收入/利润暴露度，也没有逐关系绑定证据。因此可以读到“上游是什么、下游是什么”，但不能稳定核查“哪一个变化经过什么路径，在多久后、以多大不确定性影响这家公司的收入与利润”。

实际只有 INDUSTRY 和 SKEPTIC 两个选股角色；热点发现、产业推演、企业映射由 INDUSTRY 一次完成。[角色入口](/Users/panda.colour/github/a-share-agent/src/research/market_selection.py:32)

仓库不是完全没有相关基础：[SupplyChainGraph](/Users/panda.colour/github/a-share-agent/src/research/industry/models.py:86)、[CompanyCandidate](/Users/panda.colour/github/a-share-agent/src/research/industry/company_research.py:42)、[IndustryThesis](/Users/panda.colour/github/a-share-agent/src/research/contracts/models.py:25) 已存在，但没有接入当前 `main.py → run_research_workflow → MarketSelectionAgents` 的真实路径。旧 assembly 中相关组装还使用 Mock 草稿端口，不能直接启用充当真实能力。[组装位置](/Users/panda.colour/github/a-share-agent/src/research/assembly.py:619)

修正方向：将热点发现、产业推演、企业映射、反证审核拆为可审计的阶段/角色；仍由 codex、claude、dsh 三种后端执行。复用已有契约前须核查真实数据身份和调用链，不能直接复用 Mock 组装。

### P1：skills 能查金融数据，但还不能完成产业证据核验

当前可安装的研究技能只有 `tushare-data`，提供行情、公司概况、估值和有限财务指标查询。[技能](/Users/panda.colour/github/a-share-agent/config/skills/tushare-data/SKILL.md:8)、[实际 API 白名单](/Users/panda.colour/github/a-share-agent/src/research/tushare_skill.py:5)

它没有提供公告/年报原文检索、分部收入利润、客户订单、产销库存、产能利用率及产业供需时序的完整研究工具，也没有产业关系建模或预期差研究的操作规范。真实来源的公司简介只能证明一定的业务关联，不能自动证明某项业务的收入暴露度、当前产能或增量订单。

还存在具体的查询资源分配问题：宿主已经采集股票当日日线，但构造 INDUSTRY 输入时仅传代码、名称和行业，未传逐股日线。[输入裁剪](/Users/panda.colour/github/a-share-agent/src/research/market_selection.py:65) Agent 本轮因此又查询了 12 次当日日线，占满额 20 次补充预算的 60%；其余查询用于概况和当日估值。[查询上限](/Users/panda.colour/github/a-share-agent/src/agents/data_skill_service.py:66)

修正方向：提供基础资料的索引/按需读取能力，将补充预算留给尚未核实的产业问题；补充官方公告、财报及行业数据获取能力，并逐一验证账户权限。2000 积分不能作为所有所需资料都可获得的假设。无法获取的数据保留 null、缺口和来源状态，禁止编造业务比例或弹性。

### P1：反证已识别问题，但通过门槛没有落实原设计

[SKEPTIC 模板](/Users/panda.colour/github/a-share-agent/config/prompts/agents/select_skeptic.md:1) 只有宽泛的关联核对、approve 和证据不足否决，没有逐项要求检验产能过剩、库存、替代竞争、需求弹性、提前定价及证据时间先后。

本轮反证确实发挥作用：温氏股份因生猪/禽类业务暴露度等缺口被否决；华为手机热点因为没有可核实的 A 股供应关系没有候选。这些是应保留的行为。

但对另外几只股票，审核已指出新闻在收盘后发布、当日上涨不能归因于该新闻；对券商还指出累计印花税属于滞后指标，不能证明后续成交持续。结果仍为 approve，相关问题主要保存在评语里，没有统一转换为结构化的事实修正、研究等级或补证状态。[实际审核结论](/Users/panda.colour/github/a-share-agent/outputs/verification/report-navigation-20261120/大盘/2026-11-20.json:72)

程序仅确认引用 ID 存在、股票属于目录、字段完整、审核覆盖全部提案，并不验证每个业务主张是否有对应证据。[当前校验](/Users/panda.colour/github/a-share-agent/src/research/market_selection.py:112)

修正方向：区分“事实”“推断”“待验证假设”；对必要证据缺失使用明确的待补证/暂缓入池状态，保留展示但不把它当成已验证产业机会。发现时间因果错误时应修正对应主张，而不只是附加审核评语。

### P1：选股到持股分析的交接没有传递投资假设

选股行的商业模式、催化和失效条件确实写入了 `hold_stock.json`，并非保存时丢失。[保存逻辑](/Users/panda.colour/github/a-share-agent/src/utils/hold_stock_io.py:105)

问题发生在持股 Agent 输入构造：[`_build_context`](/Users/panda.colour/github/a-share-agent/src/research/live_analysis.py:52) 只传公司资料、事件、价格指标、基准价和信息缺口，没有传入已选热点、选股理由、产业路径、兑现周期、失效条件及选股证据。实际 `research_context.json` 也确认如此。

后续又构造 `ThesisView(thesis_valid=True, thesis_id=股票池路径#代码)`，没有读取具体产业假设的有效性。[决策组装](/Users/panda.colour/github/a-share-agent/src/research/live_analysis.py:229) 归档引用同一可被覆盖的股票池路径，也缺少稳定的假设版本身份。[归档关联](/Users/panda.colour/github/a-share-agent/src/research/live_analysis.py:125)

因此，目前实现的是“选股给出代码，持股重新研究”，还没有真正实现“跟踪市场是否验证同一条产业假设”。

修正方向：为每条产业假设保存不可变 thesis_id/version、可验证路径、预期兑现窗口、关键观测指标、反证条件和证据快照；持股 Agent 直接消费这一结构。五日表现评价与长期假设有效性评价分别记录。

### P2：长期假设没有跨日生命周期

新闻入口关注最近 48 小时，选股成功后整体替换当前股票池。整体替换符合用户后续指定的文件流程，但还缺少原始设计中 30–180 天产业假设的延续机制。某条旧新闻退出快讯窗口，不应在研究语义上自动等同于其长期假设失效。

修正方向：保留现行股票池更新流程，同时另存长期假设档案及 active / pending / invalidated 状态、下次检查时间。是否改变股票池成员策略应与当前明确要求一致，不能以旧设计为由直接改掉既有更新规则。

## 建议的最小补齐顺序

1. 先确定真实输出契约：热点类型、产业关系边、企业暴露度、预期差、兑现窗口、逐主张证据、缺口、反证状态及稳定假设 ID。
2. 将四个研究阶段写成独立 prompt；补齐产业证据研究 skills 与真实数据访问。新增的是研究角色/阶段，不是新增智能体后端。
3. 先验证候选映射与入池标准，再把完整假设传入持股分析。不要仅靠添加几个 JSON 字段宣称达标。
4. 用真实资料验收：近期未上涨但有真实产业受益证据的公司不得因弱势被机械淘汰；已经大涨的公司必须解释剩余预期差；业务占比未知必须披露；盘后新闻不得解释盘中涨幅；短期预测偏差不得自动否定长期假设。
5. 保留现有页面、真实数据约束、temp 暂存安装流程、final_answner 协议和 Agent 无超时设置。

这份复核不判断这些股票之后是否会上涨，也不把单轮产出的优劣当作收益有效性的证明；结论限定于原始研究设计与当前实现的一致性。
