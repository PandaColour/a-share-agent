# 可查询接口

通过本轮宿主查询真实资料，不支持交易或任意 URL。所有日期为 YYYYMMDD，不能晚于任务 as_of。公司查询受任务 ts_code 白名单约束。`base_stock`、`fina_mainbz` 和公告接口要求显式白名单，不能跨任务读取其他公司。

| API | 用途 | 参数 |
|---|---|---|
| base_stock | 读取本轮原始快照中指定公司，含已有 daily_quote；不联网 | ts_code |
| trade_cal | 交易日历 | exchange、start_date、end_date、is_open |
| stock_basic | 上市股票目录 | ts_code、exchange、list_status、limit、offset |
| index_daily | 指数日线 | ts_code、trade_date 或 start_date/end_date |
| daily | 股票原始日线 | ts_code、trade_date 或 start_date/end_date |
| adj_factor | 复权因子 | ts_code、trade_date 或 start_date/end_date |
| daily_basic | 换手率、估值、市值 | ts_code、trade_date 或 start_date/end_date |
| stock_company | 主营业务和公司介绍 | ts_code |
| fina_indicator | 财务指标 | ts_code、start_date、end_date |
| fina_mainbz | 主营业务收入、成本、利润分部 | ts_code、period 或 start_date/end_date、type（P产品/D地区/I行业/S销售模式） |
| announcement_search | 巨潮官方公告标题检索 | ts_code、keyword（最多80字符）、start_date/end_date、page（1–20） |
| announcement_text | 读取本角色成功检索返回的同公司 PDF 正文 | ts_code、announcement_id、page_start（1–2000，默认1）、page_count（1–20，默认10） |

行情未给范围时默认为截止日向前180天；分部和公告默认向前730天，公告搜索范围最多1096天。公告每页30条，可以继续搜索或分页，不保证一次目录覆盖所有历史公告。`fina_mainbz` 单次上游最大100行，可能需要按报告期拆分，不应把截断数据当完整业务结构。主营接口请求始终附带 ts_code/end_date 以验证公司与报告期。股票目录默认100行，最多2000行。字段详见渲染生成的 `fields.json`。

`base_stock` 在宿主启动时冻结 `inputs/base_data.json`，要求真实数据身份、相同 as_of、唯一公司、报价日期不晚于截止日；找不到资料明确失败。它只证明已有行情和上市目录信息，不证明产业经营事实。

`fina_mainbz` 官方输出无 ann_date，报告期不是披露时点，修订记录也不能证明历史可得。宿主只接受截止时点覆盖本次采集的当前查询，标记 `point_in_time=false`、`available_at=collected_at`；历史截止日/早于采集的精确时间会失败，使用已公布的年报原文替代。业务收入、利润、成本单位元，curr_type 为币种；空值不能填0。官方文档说明2000积分起，真实账户仍可能权限不足，以实际响应为准。

公告宿主从巨潮官方股票目录解析公司标识，检索结果严格核对证券代码、日期和 PDF 路径。正文仅接受宿主登记的公告编号，不接受 URL、路径、凭证或自报日期。网络仅访问固定 HTTPS 巨潮检索/目录与 static.cninfo.com.cn 原文路径，拒绝所有重定向；JSON上限4MiB，PDF上限16MiB。单次文字上限40000字符，附总页数、节选标志、每页文字、SHA256和原始文件；宿主依赖 pypdf，不做 OCR。原文不可解析必须报告缺口。

`published_at` 来自巨潮官方时间戳。`available_at` 是保守可得时点（日期精度午夜时间戳推迟次日），不得将 `collected_at` 当公告发布时间；未来公告不会进入证据目录。`announcement_search` 仅是目录资料，关键公司事实应引用 `announcement_text` 具体页码。

成功结果包括 ok、id、api、params、rows、source、source_url、available_at、collected_at、data_identity 与 artifact_path；公告原文还有 published_at、search_evidence_id。失败 ok=false 不包含 rows，不产生支持性证据，返回安全 error/error_code，权限失败不泄漏上游响应或 Token。20次补充预算包括失败的联网尝试，基础快照查询不计。

权限、可得性以实际响应为准。行情沿用 Tushare 单位：daily vol 为手、amount 为千元，daily_basic total_mv 为万元。

官方来源：[Tushare 主营业务构成](https://tushare.pro/document/2?doc_id=81)、[巨潮信息披露](https://www.cninfo.com.cn/new/commonUrl?url=disclosure%2Flist%2Fnotice)、[巨潮官方证券目录](https://www.cninfo.com.cn/new/data/szse_stock.json)。
