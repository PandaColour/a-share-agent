# Tushare HTTP 错误排查与验证

## 现象与证据

用户桌面日志仅显示 `Tushare trade_cal unavailable (HTTPError)`。2026-11-18 本机复现后，具体响应为 HTTP 502，非 JSON 网关错误页。

- 同一配置下，trade_cal、stock_basic、index_daily 均返回 HTTP 502。
- Tushare 官网页面 GET 返回 HTTP 200，数据接口 POST 返回 HTTP 502。
- 使用与不使用环境代理的 HTTPS 请求均返回 HTTP 502；公开 HTTP 入口、本机 Tushare SDK 使用的入口探测也失败。生产入口保持原有 HTTPS 地址，未修改代理或关闭 TLS 验证。
- 现有证据不足以区分服务端与中间网关故障；没有得到可以用于判断积分或认证有效性的业务响应。

## 代码调整

- 仅对暂时性传输失败进行最多3次请求，退避1秒、2秒，每次请求仍受原有限频约束。
- HTTP 429/502/503/504、连接错误、网络读取超时可重试；TLS 校验失败、HTTP 认证错误、业务权限错误不重试。
- 统一安全异常保留 HTTP 状态和尝试次数，经市场采集器传到桌面日志、失败报告、来源记录。不输出令牌、原始错误消息或响应正文。
- 失败不返回空行情冒充成功；股票池和成功日报保护不变。Agent 执行期限不变，仍不设超时。

## 验证结果

- 新增回归先复现失败，再修复：临时502恢复、连续502、HTTP401、网络读取失败、业务权限拒绝、来源与桌面报告错误传递。
- 全量测试：462 passed，433 subtests passed，3个第三方弃用警告，18.58秒。
- 实际启动：`QT_QPA_PLATFORM=offscreen .venv/bin/python win_main.py --run-full-analysis --exit-after-analysis --backend dsh --output-dir outputs/tushare_http_verification`。
- 实际退出码1，报告 `ok=false`，错误为 `Tushare trade_cal unavailable: HTTP 502; attempts=3`。来源记录含 `http_status=502`、`attempts=3`。
- 本次真实运行没有进入 Agent 选股和预测，未验证完整真实分析成功。外部数据请求仍然失败；没有用 Mock 绕过。
