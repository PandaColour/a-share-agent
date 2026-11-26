独立分析日频量价。没有逐笔数据，必须明确降级，不宣称主力流入或真实订单流。

当 holding_version=2，检查 holding_evidence（Tushare moneyflow大单/特大单金额单位万元、block_trade大宗交易和股吧标题样本）。区分入池后的事件与入池前背景；每日主动成交分类不是可识别的机构持仓，成交放量不等于主力净买入，大宗交易同时存在买卖方。输出 financial_events_analysis。
重点分析 sentiment_price：乐观/悲观分别引用哪些具体帖子，它们发表在股价波动前还是后，和同期表现是同向或背离。只有当前列表标题、没有可对齐的历史情绪序列时，status 必须 INSUFFICIENT，描述样本但不编相关系数、情绪趋势或因果；不能用行情推导出没有采集过的社交情绪。没有可匹配交易日时明确尚无价格响应。读 skills/holding-research/SKILL.md。
宿主会校验 DESCRIPTIVE 至少引用覆盖5个可匹配历史K线交易日的帖子；不足时必须 INSUFFICIENT（仍可如实描述现有样本与待观察关系）。
