# 智能体执行时限调整与真实后端验收

## 调整

按用户要求，研究智能体不设置执行超时。Codex、Claude、DSH 的真实研究任务均传递 `timeout_seconds=None`，Runtime 不再使用默认时限补齐空值。CLI 移除 `--agent-timeout`，旧配置与旧持久化编排节点的执行时限不再生效。

保留手动停止、关闭窗口时清理子进程、任务目录权限与结构化结果校验。行情请求自身的网络超时和限频仍用于数据源故障处理，与智能体执行时限无关。模型与推理强度沿用用户各 CLI 配置。

## Claude 原超时原因

此前混合桌面验收中，Claude PRICE 在 300 秒被应用终止。原日志显示它在第 277 秒左右已写入结果，但仍在继续生成，尚未正常退出。程序没有把中途写入的文件误判为成功。

本机 Claude 2.1.195 使用 `claude-sonnet-5-5`，用户配置开启 thinking，effort 为 `max`。隔离对照实验中，仅临时将一次探针的 effort 改为 medium 后，单股 PRICE 在约 34 秒成功；移除额外 MCP 或缩短系统提示的探针仍在旧 300 秒边界被终止。这说明旧执行时限不足以覆盖该配置下的实际运行时间，不能把耗时等同于登录失败或死锁。生产代码未调整用户 effort、模型或全局 Claude 配置。

## 软件验证

- 全量测试：380 passed、417 subtests passed；3 条第三方依赖弃用警告。
- 新增覆盖：空时限不回退、三后端任务无时限且无推理覆盖、旧配置失效、旧持久任务恢复忽略历史时限。
- 编排恢复、手动取消、进程树清理及桌面相关测试通过。
- 修复旧编排适配器取消时 node_id 与实际 task_id 不一致、并行节点共用 task_id 的问题。每节点独立执行标识，取消覆盖同步 Runtime 注册前的竞态，异步执行取消会等待同步工作线程清理。
- Claude 的明确 `result.is_error=true` 现在保留 API 错误原因；即便已有结果文件或 CLI 退出码为 0，也不能转为成功。API 错误归为后端失败，与本地执行超时区分，手动取消优先。
- Python compileall 与 git diff --check 通过。

## 真实分析验收方法

三后端各自运行完整六角色、16 股票分析，复用同一份真实 Tushare 快照：`outputs/live_acceptance_dsh_20261118/live-063825abcbe9`。这不是 Mock；复用已冻结的真实行情与财务、公告输入，避免重复消耗数据接口配额，并确保后端输入可比较。各轮使用独立输出及状态目录，不替换正式监控池。

验收要求：六角色进程退出码均为 0、状态 SUCCESS、每角色覆盖全部 16 股、元数据时限为 null；全分析成功、16 个数值预测、16 条真实预测归档。仅写出 result.json 而进程尚未正常退出，不算成功。

可复用命令：

```bash
.venv/bin/python test/run_backend_acceptance.py \
  --backend claude \
  --snapshot-dir outputs/live_acceptance_dsh_20261118/live-063825abcbe9 \
  --output-dir outputs/backend_diagnostics/<新的目录>
```

## 本轮运行

三轮均使用无执行时限版本，各轮结果见 `full_analysis.json`，运行验证见下列摘要文件。

- Codex：`outputs/backend_diagnostics/codex-full-unlimited-900b336e5a/diagnostic_summary.json`。已成功，647.49 秒，16 条预测、8 只监控，六角色全通过。INDUSTRY 单角色 301.92 秒，超过旧时限后仍正常完成。
- Claude：`outputs/backend_diagnostics/claude-full-unlimited-20261118/acceptance.json`。本轮耗时 1398.04 秒，INDUSTRY/SKEPTIC/PRICE 成功；EVENT 的 CLI 自身返回 `API Error: The operation timed out.`（600.31 秒），FLOW 返回 `API Error: Unable to connect to API (ECONNRESET)`（768.30 秒），RISK 返回连接丢失 ECONNRESET（330.47 秒）。六角色应用端时限均为 null；整体 ok=false，不能计为完整成功。独立恢复实验位于 `outputs/backend_diagnostics/claude-event-recovery-20261118`。
- DSH：`outputs/backend_diagnostics/dsh-full-unlimited-f9b050f967/validation_summary.json`。已成功，491.97 秒，16 条预测、5 只监控，六角色全通过。

此前为了切换执行策略而手动取消的有时限诊断轮次保留取消记录，不计入成功验收。

## Claude 剩余外部阻塞

独立 EVENT 恢复轮使用同一真实 16 股输入、原模型和推理强度，提示中要求写完后仅回复“完成”，不再自跑校验或复述结果。CLI 内置 API 重试耗尽后，229.73 秒自然退出，exit=1、应用时限=null，明确错误仍为 `API Error: Unable to connect to API (ECONNRESET)`。证据：`outputs/backend_diagnostics/claude-event-recovery-20261118/recovery.json`。

当前 Claude 配置的 API 主机为 `subs.findyapi.com`，请求继承本地代理 `127.0.0.1:7897`。无凭证根路径 HEAD 检查：经代理得到 CONNECT 200 后 TLS 握手失败（curl exit 35，约 5 秒）；直连无 HTTP 响应（curl exit 28，12 秒探测结束）。未关闭 TLS 校验，未更改代理、账号、密钥或全局 Claude 设置。没有证据支持直接去掉代理即可恢复。

本机 CLI 的内部 HTTP 请求也有自身超时与重试机制；这是后端网络行为，不是应用施加的 Agent 执行期限。没有将 `API_TIMEOUT_MS=0` 当作无限，也没有新增这类配置。需要恢复当前 Claude 中转/代理连接或提供可用的 Claude 接口后，才能继续完成 Claude 六角色整轮验收；目前不能声称三后端全部通过。
