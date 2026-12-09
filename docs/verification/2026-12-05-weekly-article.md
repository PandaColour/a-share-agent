# 周六复盘公众号验证

## 实现
- 周六成功 review 后自动运行 weekly_article；失败/取消不续写，周日跳过。
- 自媒体新增“写复盘公众号”，共用 MEDIA 后端，独立重试，无需重跑复盘。
- 清理前冻结周一原始选股/逐股预测，实际表现来自同一复盘冻结行情。未来 REVIEW 和文章共用周一对照，周一样本统计与历史结算分开。
- 原文件被保留策略删除后可从冻结档案重写，冻结档案/行情哈希仍核验。
- 缺证据不得确认产业逻辑兑现；缺失预测、未到期、排除评分分开标示。原始理由缺失不得补造。
- DOCX 竖版，原生表格，包含股票名称、原预测基准、原区间、实际结果与原因，仅发布最终 DOCX。

## 验证
`QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest test/test_weekly_baseline.py test/test_weekly_article.py test/test_weekly_article_desktop.py test/test_weekend_review.py test/test_review_prompt.py test/test_review_page.py test/test_wechat_desktop.py test/test_wechat_article.py test/test_wechat_cards.py test/test_real_desktop_flow.py -q`

123 passed，7 subtests passed。git diff --check 通过。字体缺失通过临时 fontconfig 引用系统中文字体修正（只影响本次 bundled LibreOffice 验证，不改系统配置）。完整数据排版探针为临时测试件，未作为真实文章发布。

## 今天的实际资料
2026-12-05 review-571f2b76b9da 已成功，基线为 2026-11-30，行情截止 2026-12-04。选股 4 只，周一持股 12 只；周预测 12 项已到期，方向命中 8 项、区间命中 3 项；月预测 12 项未到期。缺少部分季度基准价格，逐股显示不可计算。

## 未完成项
真实 MEDIA 执行被自动审批拒绝：要求用户明确允许向已配置的 DSH 发送周一研究与今日复盘资料。确认项已发出，未绕过拒绝、未发布今日 DOCX。应用需重启才能加载新的调度和按钮代码。

## 12:27 手动执行排查及周六入口修正
- 用户启动的 `weekly-article-2b93f197cb34` 第一轮耗时 138.95 秒，DSH 退出码 1；底层日志显示 DeepSeek models 请求不可达、`DeepSeek Messages transport failed`（TRANSPORT），未生成文案。
- 第二轮留下 RUNNING 状态和启动提示文件；检查时已无 DSH / weekly_article 进程，也无当天 DOCX，不能将残留状态视为仍在执行。
- 普通写作按钮与后台 `run_article` 现在均在上海时间周六分流到复盘公众号，不再读取当天不存在的选股报告；周六空态提示同步修正。周日定时跳过逻辑及非周六手动入口保持原规则。
- 新增周六按钮点击分流及后台不读取日选股报告的回归测试；先复现两项失败，修复后相关五个测试文件 61 passed、7 subtests passed，`git diff --check` 通过。
