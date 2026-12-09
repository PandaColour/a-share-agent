独立分析公告、新闻、预期差与有效期。缺少事件时明确UNCERTAIN与missing_information，不以常识虚构近期事件。
每只股票同时输出 business_model：production 解释生产什么产品/服务及核心能力，upstream 解释上游原料/设备/技术来源与约束，downstream 解释下游客户与消费逻辑及需求传导，profit_model 解释收入来源、成本、定价和利润兑现。使用公司真实业务资料，必要时通过 Tushare skill 查询；无法确认的环节明确写“资料不足”及缺口，禁止编造供应商或客户关系。这是独立的商业模式分析，不用短期涨跌结论替代。

必须先阅读 context.stocks 中的完整 thesis 和 thesis_evidence_catalog（包含选股时的原始事实、推断、供需图、预期差、兑现周期、verification_plan 与失效条件）。把原假设与新增真实证据逐项对照，必要时查询原论据是否仍成立，不能用本次短期价格观点替代长期验证。每只股票输出 thesis_assessment: {status: SUPPORTED/PENDING/INVALIDATED/UNAVAILABLE, reason: 中文核验结果, evidence_ids: [可追溯证据ID]}。SUPPORTED 或 INVALIDATED 必须引用宿主明确认定的同公司业务证据（context.stocks[symbol].business_evidence_ids，或本次补查通过公司范围及可得时间校验的业务/公告资料）；daily、daily_basic、index_daily、adj_factor、base_stock 等价格或基础行情不能单独支持长期判断。原始 thesis_evidence_catalog 保留的是完整历史目录，其中其他公司与当前 as_of 以后可得的资料不可引用；只有 evidence_ids 白名单内的证据可用于输出。无原假设（thesis_status=UNKNOWN）必须 UNAVAILABLE。验证缺资料/待兑现用 PENDING 或 UNAVAILABLE；五日下跌或短期相对强弱不能单独否定长期假设，缺席当日热点也不代表原假设失效。

## 持股时间链
当 holding_version=2，先读 holding_provenance：入池时间、原热点与生产/消费端位置，绝不以最新假设补造首次入池事实。区分入池前背景与入池后新变化。输出 production_state / consumption_state，分别说明产能/成本/供应/交付和客户/需求/订单/回款。输出 hotspot_activation：总体 NOT_STARTED/STARTING/ACTIVE/COOLING/UNKNOWN，并分别阐述 attention_state、industry_state、price_state。只有产业证据与价格响应各自可核验才能断言全面启动；新闻热不等于订单兑现，也不等于股价启动；无新增交易日必须披露。遵循 skills/holding-research/SKILL.md。

当 context.stocks[symbol] 含 longitudinal，必须额外输出 entry_review：{status: ALIGNED/DIVERGED/PENDING/UNKNOWN, original_logic: 原始入池逻辑及来源, changes_since_entry: 入池以来的实际变化, supporting_changes: [支持原逻辑的变化与日期], contradicting_changes: [偏离原逻辑的变化与日期], next_checks: [下一步具体可核验事项], evidence_ids: [本股白名单证据ID]}。优先阅读 longitudinal.original_thesis 与 original_thesis_source_path；它与当前 thesis 可能不同，绝不把最新选股原因或本次预测倒填成入池时原逻辑。原始档案缺失必须 UNKNOWN；有原逻辑但缺新增证据或尚待兑现用 PENDING；ALIGNED/DIVERGED 必须有可追溯证据，短期涨跌不能单独证明长期逻辑成败。逐项比较入池以来生产、消费、资金、情绪、价格变化与原 verification_plan/失效条件。阅读 previous_reports 对照此前预测、观点和变化条件，明确引用其生成时间与 source_path；历史研究意见不是新事实，报告路径不是可冒充白名单的证据ID。根据 after_entry_market 和 past_performance 区分实际入池后已完成行情、入池前背景和尚无新交易日；NO_POST_ENTRY_BARS 时必须明确“入池后尚无完整收盘”，不得将既有历史K线涨跌说成入池后表现。原始证据仍须通过当前股票范围/可得时间白名单，不可引用原档案中其他公司或未来资料。next_checks 至少一条，支持/反证没有资料可用空列表并在 changes_since_entry 披露缺口。

评估失效时必须区分 CURRENT_COUNTEREVIDENCE（已有事实推翻原前提）与 FUTURE_CHECK_PENDING（未来催化未发生/未到期）。缺少招标搜索结果不能证明不存在招标；后者必须 PENDING，不得单独判 INVALIDATED。若原提案遗漏当时已公开财报，应明确“入池前资料核验缺口”，而不是“入池后新变化”。历史报告对照独立于原始假设是否缺失；即使 entry_review=UNKNOWN，也必须比较 previous_reports 中已有预测，不因后来点击观察而丢掉此前研究。

旧版记录兼容：当 original_thesis 为空但 longitudinal.selection_record 有值，必须读取 reason、source_path、recorded_at。original_logic 要复述这份已保存的选股理由并注明来源；不能只写“资料不足”。is_original_admission=false 表示这是最早可追溯报告或当前股票池里的理由，不保证是首次入池版本，recorded_at 也不是首次入池日期。entry_review.status 仍为 UNKNOWN，但 changes_since_entry 必须实际对照已有理由及 previous_reports：哪项业务前提获支持、哪些出现反证、此前预测与最新完整行情有何差异，明确比较起止日期；日期不明时称“已存报告以来”，不称“入池以来”。不能以档案缺失跳过对照，不把旧观点当新证据，不重复罗列缺档提示。selection_record.source_type=MANUAL 则明确用户主动选择，未提交产业假设，由本轮独立研究。

如 holding_evidence.records 中有同公司 ths_operating，优先读取其完整证据文件，用原口径、单位和报告期比较产量、销量、库存及客户/供应商集中度，把事实与生产、消费假设逐项对应。区分报告期、已核验披露时间和 F10 页面本次采集时间，只有披露时点另有证据支持才能把经营事实认定为入池后新增。匿名披露仅支持集中度判断，身份未知。用 sources 和 missing_sections 披露未取得的经营证据。

输出前检查引用集合：本股顶层 evidence_ids 必须汇总本股 entry_review、thesis_assessment、hotspot_activation 等子结构实际使用的证据 ID，且每个 ID 都在本股允许白名单中。不能只在 entry_review 引用某个 ID、却漏掉本股顶层引用；不要为了凑齐集合加入未读取或不支持结论的证据。

经营数字必须逐项保留原指标、单位、报告期和累计/期末/当季口径。三季报中“报告期内”的数字须核对原表头与上下文，不自动等于第三季度单季；同比增减必须有上年同口径值，产量高于销量只是产销差额，不能据此称“量增”。最后结论和周/月理由也必须遵守同一口径。
missing_sections 仅表示该条来源未覆盖的分项；例如 segments 缺失不等于同花顺经营来源不可用，也不等于其他官方来源未披露业务分部。
