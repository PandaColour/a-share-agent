# 自媒体公众号草稿接入验证

新增自媒体页面与 MEDIA 角色。仅复用当天真实研究结果生成本地草稿，不连接公众号发布接口。

- 导航：选股分析、持股分析、持股跟踪、自媒体、智能体配置、运行日志。
- 默认定时链路：选股 → 全部持股成功 → 公众号。选择“持股后写公众号”亦串联写稿；单独选股、普通手动持股和单股按钮不自动写稿。
- 写稿前核验当天选股、当前有效股票池及逐股报告；空有效池跳过持股。报告不得早于选股、入池或跟踪状态修改。
- 旧失败尝试由更新的成功逐股报告覆盖；未恢复的最新失败仍阻止写作。
- 新闻热点必须有入选股票。第三段覆盖当天首次入池的选股（含当天早一轮）；第四段仅 buy/watch 且结论为“上升买入”“高点卖出”，按代码排除第三段。
- 生成过程冻结来源原始 bytes 与 SHA256；写作中输入变化或跨日即失败。JSON/Markdown 发布失败会回滚；不覆盖研究 full_analysis.json。

## 真实验证

2026-11-25 使用已有真实报告，经 DSH 写作成功，任务 article-2b2b3200d197。

- 草稿：outputs/自媒体/2026-11-25.md 与同名 JSON。
- 第一段95字，第二段126字；新增英维克，明确观察中期待爆发，保留“下探等待”。第四段无符合条件的股票。
- temp/prompt/attempt-1-acc11ed6e620/20261125T102409862482-5c506bf8/prompt.md 是执行元数据记录的输入文件，和工作区安装内容一致；final_answner 在最后。
- 当前4项研究 skills 均从 temp/skills 安装成功；本任务沿用既有 AgentRuntime 会话/JSON协议且无超时。
- 页面预览：outputs/verification/wechat-20261125/wechat-page.png。

## 回归

以下针对性测试92通过，另19个子测试通过（仅第三方 pytest 弃用提示）：

test_wechat_article、test_wechat_desktop、test_agent_settings、test_restored_desktop、test_research_report_pages、test_real_workflow、test_supported_backends、test_staged_agent_inputs、test_holding_parallel、test_live_analysis。

覆盖空池、今日新增但无watch/buy、缺失/过期/早于选股的报告、跟踪状态变更、旧失败后成功、当天多轮新增、第三段优先、写作期间变化、落盘失败回滚、调度成功/失败/停止分支与手动持股不联动。角色路由旧测试补入已有财务核验fixture，避免单元测试意外访问真实服务。

独立评审提出的4项问题已修正并复核。三种后端沿用通用运行时与配置路由，本轮真实写作验收使用DSH；未重新运行整套选股与持股，未发布公众号。
