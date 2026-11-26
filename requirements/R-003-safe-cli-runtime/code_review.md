# R-003 Codex、Claude、Cursor 安全运行时 — 代码审查

## 本轮结论

- 轮次：code_review **正式主线第 1 次**（接管临时分支报告；完整核验合并后代码）
- 模式：正式首审；临时 CR approved **不替代**本轮；保留 issue **R003-BUG-001** 历史并在主线复验关闭条件；无上轮正式开放 issue
- 基线：`handoffs/review-input-018.txt`；`requirements_analysis.md` AC-01～07 / SC-01～22；`develop_report.md`（正式集成 merge=`00d7c3b`←candidate `e05adc9`）；临时 `code_review.md`/`bug_report.md`（历史）；`scope_approved.json`（non_ui）；`../shared_context.md` CAP-01/03、CHECK；`../develop_urge.md` DU-R003-01/02
- 结论：**approved**。主线 HEAD=`00d7c3b`：unittest **25 OK**；独立探针真实静默管道 TIMEOUT≈1.006s / CANCELLED≈0.224s；V2 默认/resume argv 无高权限泄漏；隔离/门禁/无交易能力矩阵成立。R003-BUG-001 **保持已关闭**。SC-22 真实 CLI **未验证**（→R-016，合规）。CAP-03 → **verified**。DU-R003-01/02 保持 **待接入**（下游 R-004/005，不关闭）。设备未使用。
- 关联文档：`test_report.md`；`bug_report.md`；`develop_report.md`

### 正式主线标记

| 字段 | 值 |
|---|---|
| 报告身份 | **正式主线** code_review（取代临时分支批准效力） |
| code_root / HEAD | `/Users/panda.colour/github/a-share-agent` / `00d7c3bc2df04e7cf4030551f0bc69db6c233bb6` |
| candidate / merge | `e05adc9…` / `00d7c3b`（develop 记录） |
| 临时 approved | 仅历史参考；本轮独立重验主线构建 |

---

## 本轮范围表

| 检查对象（AC / 流程 / 页面状态） | 本轮原因与影响依据 | 本轮处理 | 结果定位 |
|---|---|---|---|
| R-003-AC-01～07 全量 | 正式首审完整覆盖；合并后主线 | 首次正式检查 | 验收条件逐条核对 |
| R003-BUG-001 / AC-06 | 临时已关；须主线复验 | 补验关闭条件 | 问题复核；bug_report |
| CHECK-01/05；CHECK-02～04 N/A | Break 强制复核 | 首次正式 | 强制复核 JSON |
| CAP-03；DU-R003-01/02 | 本项提供方；下游待接入 | 核验 CAP；不关闭未来交接 | 公共能力 |
| NO-002/003/004/012/013/014 | 分析适用 | 首次正式 | 禁止项 |
| UI / Android / Swagger | non_ui；无 HTTP | 不适用 | scope_approved |

---

## AC Coverage

AC 总数: 7
已检查: 7
未检查: 0
覆盖率: 100%

## 验收条件逐条核对

| 编号 | 验收条件 | 本轮处理 | 验证结果 | actual_level | 证据及适用依据 | 未通过项 / 关联问题 |
|---|---|---|---|---|---|---|
| R-003-AC-01 | 三后端统一 AgentResult；会话恢复；Legacy facade | 正式检查 | **通过** | L2 | `test_sc01_*` 三后端 SUCCESS；`test_sc02_resume_argv`（Claude）；主线探针 Codex/Cursor resume 含 resume/--resume 且无 elevation；`test_sc03_legacy_facade` | — |
| R-003-AC-02 | meta；非零/无效不伪成功 | 正式检查 | **通过** | L2 | `test_sc04/05/06_*`；meta.json + invalid_result 前缀 FAILURE | — |
| R-003-AC-03 | Schema/关联；外部不可提权 | 正式检查 | **通过** | L2 | `test_sc07/08_*`；策略快照不变；CAP-01 AgentResult | 建议：payload 强制 stock_code（非阻断） |
| R-003-AC-04 | 独立目录；越界拒；快照只读；凭据最小 | 正式检查 | **通过** | L2 | `test_sc09/10/11_*`；探针 ESCAPE OK；假凭据覆盖 | — |
| R-003-AC-05 | V2 默认无高权限；resume/retry 同策略；显式授权无交易 | 正式检查 | **通过** | L2 | `test_sc12/13/14/15_*`；探针三后端默认/resume 无 danger/bypass/--force；elevated 未授权→V2_PERMISSION_DENIED；trading_tools=() | Legacy 常量仅旧 facade |
| R-003-AC-06 | 超时/取消；有界重试；无 session 串线；恢复信息 | 正式检查 | **通过** | L2 + 真实静默管道 | Fake SC-16～20；`TestRealSilentPipeBug001`；主线探针 TIMEOUT/CANCELLED | R003-BUG-001 已关闭（主线复验） |
| R-003-AC-07 | 三 Adapter 自动化；真实另记 | 正式检查 | **通过**（Mock+管道）；CLI 未验 | L2；L3 CLI 未验证 | 25 OK；流回归 1 OK；SC-22 未跑 | 真实 CLI→R-016 |

### 交付门禁

| target | delivery_level | 本轮核对 | 结果 |
|---|---|---|---|
| python-cli | runnable | `AgentRuntime` 可导入；25 定向测含真实静默管道超时/取消；安全控制行为达标 | **已达**；真实付费 CLI 联调仍未验证 |

---

## 问题复核表

| ID / 关联 AC | 问题摘要 / 详情定位 | 发现轮次 / 来源 | 上轮状态 → 当前状态 | 本轮实际结果与证据 | 关闭依据或剩余事项 |
|---|---|---|---|---|---|
| R003-BUG-001 / AC-06 | 阻塞 readline → 超时失效、取消变 FAILURE | 临时 CR 第 1 轮；首次发现 | 临时已关闭 → **正式主线确认已关闭** | 读线程+queue；主线探针 TIMEOUT≈1.006、CANCELLED≈0.224；`TestRealSilentPipeBug001` 三用例；25 OK @`00d7c3b` | 关闭条件 1–5 主线满足；见 `bug_report.md` |

开放: 0；待复核: 0；已关闭: 1；经裁决保留: 0

---

## 验证与证据引用

详见 `test_report.md`。摘要（主线 `00d7c3b`）：

- `.venv/bin/python -m unittest discover -s test -p 'test_safe_cli_runtime.py' -v` → **25 OK** / exit 0
- R-001 28 OK；R-002 20 OK；`tests.claude_agent_stream_test` 1 OK
- 独立探针：PIPE_TIMEOUT / PIPE_CANCEL / ARGV / RESUME / ELEV_GATE / ESCAPE / CAP trading=()
- UI：不适用；设备：未使用，无需 release

### UI 复核结果表

| AC / 页面 / 状态 | 适用构建 / 复用依据 | 并排图 | 像素比较结果 | 独立复核结论 | 问题 / 剩余条件 |
|---|---|---|---|---|---|
| N/A non_ui | scope_approved | 空 | comparisons=[] | 不适用 | 无 |

---

## 接口契约审查（内部 Runtime；无 Swagger）

| 检查项 | 结论 | 依据 |
|---|---|---|
| 来源 | verified / N/A HTTP | SRC-001 §5；内部 Protocol；分析 NO-SWAGGER |
| 请求协议 | 不适用 HTTP | argv/env/cwd/result 文件协议 |
| DTO/Schema | **通过** | AgentTask/AgentResult（CAP-01）；meta.json；invalid_result→FAILURE |
| 业务注释 | 通过 | runtime/permissions docstring；DEC-01～03 |
| 实际接入 | 通过（提供方） | `AgentRuntime.execute/cancel`；消费 R-001 contracts |
| Stub | 通过 | FakePopen + 真实 `/bin/sleep` 管道 |
| 契约 | **通过** | argv/隔离/状态机断言 |
| 真实联调 | **未验证** | SC-22；真实 Codex/Claude/Cursor → R-016 |

---

## 禁止项独立核验

| NO-ID | 本项适用性 | 实现／调用链 | 实际核验与证据 | 结果 |
|---|---|---|---|---|
| NO-002 | 适用 | 增量 runtime；未删 Adapter；测试临时目录 | Adapter 源码仍在；测试不改用户 config | 已核实遵守 |
| NO-003 | 适用 | `trading_tools`/`funds_tools` 空 | `test_capabilities_no_trading`；探针 CAP () | 已核实遵守 |
| NO-004 | 核心适用 | V2 argv + workspace | SC-09～15；探针 | 已核实遵守 |
| NO-012 | 适用 | 假凭据 + `redact_secrets` | SC-11 | 已核实遵守 |
| NO-013 | 适用 | 不缩减 AC；真实未验证分列 | SC-22 披露 | 已核实遵守 |
| NO-014 | 适用 | 未破坏性改用户工作树业务配置 | 本项 agents/test/gitignore | 已核实遵守 |

---

## 强制复核结果

```mandatory-review
{
  "version": 1,
  "checks": [
    {
      "id": "CHECK-01",
      "status": "passed",
      "finding": "本项责任：目录隔离（SC-09/10）、V2 默认无 danger-full-access/bypassPermissions/--force（SC-12/13）、resume/retry 同安全策略、凭据最小注入（SC-11）、能力矩阵无交易/资金工具。主线 00d7c3b 测试与探针通过。",
      "evidence": ["test_report.md", "develop_report.md"]
    },
    {
      "id": "CHECK-02",
      "status": "not_applicable",
      "finding": "shared_context CHECK-02 applies_to 不含 R-003。",
      "evidence": ["../shared_context.md"]
    },
    {
      "id": "CHECK-03",
      "status": "not_applicable",
      "finding": "shared_context CHECK-03 applies_to 不含 R-003。",
      "evidence": ["../shared_context.md"]
    },
    {
      "id": "CHECK-04",
      "status": "not_applicable",
      "finding": "shared_context CHECK-04 applies_to 不含 R-003。",
      "evidence": ["../shared_context.md"]
    },
    {
      "id": "CHECK-05",
      "status": "passed",
      "finding": "本项自动化 25 OK（含真实静默管道 3）；Mock/假进程与真实 CLI 分列；未宣称真实 Agent/付费 CLI 成功（SC-22 未验证→R-016）。",
      "evidence": ["test_report.md", "bug_report.md"]
    }
  ]
}
```

强制复核适用项无 failed/unverified（CHECK-02～04 N/A）。整项 **approved**。

---

## 公共能力与交接

| 能力 / 交接 | 本轮动作 | 结果 |
|---|---|---|
| CAP-03 | 主线实现+AC/CHECK 证据充分 | **verified**（未验证边界：真实 CLI 登录/额度 SC-22→R-016） |
| CAP-01 | 消费 AgentTask/Result/redact/validate | 保持 verified；接线经 SC-01/07 证实 |
| DU-R003-01（→R-004） | 本项为来源；接收方未来 | 保持 **待接入**（禁止关闭未来项） |
| DU-R003-02（→R-005） | 同上 | 保持 **待接入** |
| 跨需求改代码 | 无改他项业务源码 | 放行（仅消费 R-001） |

### 保守决策核验

分析 DEC-01～03 与开发 DEV-DEC-01～03：V2 安全默认、invalid_result→FAILURE、Cursor 真实写能力未验证 — 依据成立，实现与披露一致，不因「开发决策」退回。

### 建议（非阻断）

1. SC-02 补 Codex/Cursor resume 的 Fake argv 对等断言（实现与探针已覆盖）。
2. `_correlation_mismatch` 可考虑强制 payload.stock_code（当前 AgentResult 仍从 task 绑定）。
3. 真实静默测偶发 ResourceWarning（未关 stdout）— 清理不影响 AC。

---

## 修改意见

无开放可修复阻断项。真实 CLI 联调继续披露未验证，交 R-016。
