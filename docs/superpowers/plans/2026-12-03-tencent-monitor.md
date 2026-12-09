# 腾讯五分钟盯盘实施计划

Goal: 替换受限的 Tushare 分钟接口，保留五分钟盯盘，完成后自动更新界面。
Architecture: 统一腾讯五分钟行情适配器，按股票/五分钟时间槽内存缓存；盯盘与页面复用。保留交易日历及停牌检查。只消费已完成 K 线，缺成交额显式为空。
Tech Stack: Python requests, PyQt6, pytest。

用户已批准先替换并实际运行。保留已有新闻/社交任务、固定 MONITOR prompt 和动态输入。页面闭市可用日线收盘，不再发起一分钟或独立快照请求。无自动证券交易。

- [x] 适配器测试：时间过滤、OHLC、量单位、缺成交额、异常隔离、缓存去重。
- [x] 接入 service 和 tracking_quotes，保留每股完成即推送；失败逐股提示。
- [x] 验证 Qt 完成信号自动更新理由/变化及详情，不依赖手动刷新。
- [x] 离线回归后运行真实 watch/buy 盯盘；记录结果、必要时重启旧 GUI 加载新代码。

验证：46 项针对性回归通过（既有 anyio 弃用警告）；真实 11 股全部完成，明细见 temp/tencent-monitor/live-verification.json。桌面进程已经重启加载新代码。
