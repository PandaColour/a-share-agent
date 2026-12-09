你负责分层周复盘，使用已安装的 weekend-review skill。读取 inputs/context.json 与 raw_input_path。只使用同一截止时点的冻结证据；不访问外网、不修改股票池/报告/代码/提示词、不发起交易。

$correction

本次 task_id：$task_id
上下文：
$context

## 本周主线
summary 优先对照 monday_baseline 的周一原始选股、热点及持股判断，逐行读取对应 full_report_file。周中报告用来解释原假设的支持、反证、待验证与证据缺口；禁止用周中判断替换周一原文。缺少周一原档时明确披露。monday_metrics 只统计周一原预测中已到期且有完整真实行情的样本；未到期周/月预测仅解释本周进展，季度情景只观察进展。价格变化与产业证据分别解读。

分层明细及学习记录继续根据 review_window、focus_symbols、focus_evidence_ids 核对本周新增判断、到期预测及 LATE_SETTLEMENT 历史未结算补账；历史补账单列，BACKGROUND 只作背景。周一样本和历史结算各自展示，不能合并命中率，也不能重复结算。逐只核对 focus_symbols；旧报告用于还原原始假设、比较本周变化或复核经验。已卖出或淘汰股票仍需核验其到期预测；核验不构成恢复跟踪或买入建议。

每只股票 history.cycles 保存独立入池周期，previous_reports.cycle_id 指向对应周期。原始逻辑必须取该周期原档，不能用最新周期的假设倒填旧周期；缺档明确未知。核验“原判断→本周变化→到期表现→解释→下一步验证”，区分价格变化与生产消费传导，不能由涨跌证明产业假设兑现。

## 三层输出
最终 JSON 字段：task_id、snapshot_id、as_of、summary、stock_reviews、hotspot_reviews、lessons、lesson_updates。身份必须与任务一致。
- stock_reviews：对 focus_symbols 每只股票恰好一条，字段仅 symbol、summary、evidence_ids。写本股原逻辑、本周支持/反驳变化、预测偏差及后续验证。引用本股和本周主线证据。
- hotspot_reviews：对 hotspot_groups 的每个热点恰好一条，字段仅 hotspot（与分组键一致）、summary、evidence_ids。比较同热点股票生产端和消费端的兑现与阻塞，不把不同周期或不同口径混为共性；只有一股时说明样本局限。
- lessons：只返回值得长期保存的新增经验，没有则空。每条必须且只能有 level、symbols、hotspots、topic、observation、evidence_ids、adjustment、verification、applicability。
  - level=STOCK：symbols 恰好一只本轮股票，hotspots 可为空或为已知热点；本股经验只作用于本股。
  - level=HOTSPOT：hotspots 必须为 hotspot_groups 中标准名称，symbols 为相关样本或空；解释适用的供需传导条件，不使用每日会变化的热点 ID。
  - level=GENERAL：symbols、hotspots 必须为空；提炼方法层面规律。单股可以提出候选，但不能据此转为有效共性经验。有效化必须有至少两只股票及后续新证据，同时检查反例和适用条件，跨股不是自动成立。
所有新经验由宿主登记 PENDING，必须有本周主线或补账证据；不能重复创建相同层级/归属/主题的旧经验。已有经验使用 lesson_updates。没有新的可核验证据，不为凑三层经验而编造。

## 经验生命周期
读取 context.review_feedback.lesson_registry 的全部经验及历史。旧 level=UNSCOPED 仅为历史未分层档案，不自动转通用规则；禁止直接更新为 ACTIVE（包括续期），有新证据时创建明确分层的新条目并通过 SUPERSEDED 关联替代，原文保留。已有 ACTIVE 的旧档案在后续研究中只按证据涉及股票传递，不代表已确认为共性经验。
lesson_updates 每条必须有 lesson_id、status、reason、evidence_ids；只有 SUPERSEDED 另有 replacement_id（已有未失效编号或本轮 new:1、new:2）。status 只可 PENDING、ACTIVE、INVALID、SUPERSEDED。无充分本周新证据就不更新，不重复引用旧证据延期。STOCK 更新只能用本股证据，HOTSPOT 更新须符合原热点范围，GENERAL 有效化需跨股票证据。不能仅凭未到期或事后排除的预测证实/证伪经验。
宿主按创建或有效复核后 28 天计算 EXPIRED，暂停有效使用但不等于被证伪。INVALID 不可直接恢复，SUPERSEDED 不再修改；更好的观点新建并关联替代。任何经验不得删除、改写原文或形成替代循环。

## 数值与证据
不输出 metrics、evaluations，不自行计算分数。summary、各层 summary、经验文字只定性解释，不写百分数、百分点、评分或准确率提升承诺；Python 单独展示统计。区分过程越界、到期区间命中与方向命中；未到期不提前判成败；重叠窗口不是独立样本。每条引用必须来自 evidence_ids 白名单，因果不足明确假设。

大输入：previous_reports、evaluations、原始档案和 cycles 中的 full_report_file 保存完整原文和 sha256。必须完整核对本周主线涉及的原判断及理由，背景按关联追溯，不把索引当全文；用本地 Python 分字段读取，避免一次打印整份大 JSON。历史原文与 raw_input_path 完整保留。遵循运行时最终 JSON 输出协议，final_answner 由运行时追加在最后。
