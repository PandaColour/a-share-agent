# 新闻注意力驱动的选股过程与季度情景

用户已要求开始实施：删除选股页“本轮观察结果”，以新闻和社交媒体识别当前注意力产业主题，展示生产/消费推演，标注候选属于哪个主题的生产端或消费端，并给出未来一个季度的价格波动情景。继续多智能体与真实数据，五日预测仍只在持股分析；本次明确新增季度情景，覆盖此前选股禁止所有价格预测的限制，但不允许选股五日预测或自动交易。

## 主链与展示

HOTSPOT 从新闻与社交热榜归纳产业/消费主题，不能把单条个股公告标题直接当宏观板块。主题 attention 包含 summary、why_now、news_evidence_ids、social_evidence_ids；coverage 由宿主推导 NEWS_AND_SOCIAL 或 NEWS_ONLY。不把报道条数/热榜排名当真实订单，也不把无法比较历史的热榜当“热度上升”。社交缺失须明确披露范围，严禁捏造数据或声称已覆盖。

INDUSTRY 继续构造真实供需图，增加生产输入与消费输出两列说明，以及下一阶段热点推演。UI 当前热点列显示主题、注意力依据、为什么热；两端显示供给/需求、传导条件和证据。下方顺序展示下一热点、所在端、扩散路径、触发条件、验证方法及风险，不只堆叠公告。

COMPANY 每项候选输出 hotspot_roles，说明对应热点及 PRODUCTION/CONSUMPTION 端、具体业务关系和证据，然后说明为什么选择。季度情景独立于观察资格：真实基准日/收盘价、研究日期起三自然月、期末相对收益区间、方向、催化/风险/假设、证据、推导理由。不得捏造确定价格，证据不足输出 INSUFFICIENT_EVIDENCE/null；该缺口不阻止产业观察资格。审核者可要求隐藏无依据数值，不因此剥夺合理观察任务。

## 共享 schema（新增必填字段；真实新报告 version=4）

- hotspot.attention = {summary, why_now, news_evidence_ids:[], social_evidence_ids:[]}；宿主补 coverage。
- graph.production_inputs / consumption_outputs = [{name, mechanism, evidence_ids:[]}]；允许真实缺口时空列表并说明 missing_information。
- graph.next_hotspots = [{name, side:PRODUCTION|CONSUMPTION, transmission_path, trigger, verification, risks:[], evidence_ids:[]}]；没有合理推演可空，不造结果。
- candidate.hotspot_roles = [{hotspot_id, side:PRODUCTION|CONSUMPTION, business_link, evidence_ids:[]}]；覆盖候选关联全部主题，允许同时两端，禁止重复主题+端；需同公司真实业务证据。
- candidate.quarter_outlook = {status:SCENARIO|INSUFFICIENT_EVIDENCE, reference_date:null, reference_close:null, direction:UP|DOWN|RANGE|UNCERTAIN, return_range_pct:null, reason, assumptions:[], catalysts:[], risks:[], evidence_ids:[]}；宿主注入 horizon_months=3/start_date/end_date/price_range。SCENARIO 必须有真实同股日线与收盘价一致、多期价格和业务依据、条件/风险；期末相对区间大于-100%、有序有限数。数值不足时必须 null，不冒充模型校准概率。
- review.quarter_review = {status:PASS|INSUFFICIENT_EVIDENCE, reason, evidence_ids:[]}；降级时保留原提案作审计，最终 quarter_outlook 数值清空并标注审核原因。季度不参与 observation gate。

## 数据边界

新增独立社交热榜采集模块，保留来源URL、原始响应、标题、平台排名/热度（仅源实际提供）、observed_at、available_at、真实身份和错误审计；不伪造发布时间。snapshot.social_attention 为条目数组，attention_sources 为来源状态。普通当日采集以资料采集完成时冻结 as_of，确保动态观察实际可得；显式历史时间不能把后来热榜回填，必须排除并披露。新闻仍保留各源公开时间校验。源不可用不得造数据；报告只能标注实际覆盖。

## 兼容与验收

不改写旧报告，不复活已移除导航，不改长期池增量逻辑。旧版 v1/v2/v3 可读，新增字段缺失明确显示旧版未提供，不能生成新预测。新增流程的必填契约缺失应反馈 Agent 修正，不发布伪完整 v4。离线测试与真实外部源小范围采集验证分别记录；若完整 Agent 运行较长，必须持续跟进，不设置 Agent 超时。
