# R-004 DeepSeek 接入契约与能力适配 — 代码审查

## 本轮结论

- 轮次：code_review 第 2 次；增量复审（优先 BUG-R004-01 / AC-04 / CHECK-01）
- 模式：增量复审；开放 issue BUG-R004-01；复用首审已通过 AC-01～03/05、契约 Stub、DU 放行结论
- 基线：`handoffs/review-input-013.txt`；返工 `develop_report.md`；`bug_report.md`；`_scrub_secret_text` 修复 + 强化 `test_sc08`；独立复跑 12+28+25 OK；密钥泄漏探针
- 结论：**approved**。BUG-R004-01 关闭条件满足；AC-04 / CHECK-01 / NO-012 通过。AC-06 真实联调仍未验证（合规，不阻断）。CAP-04 → **verified**。设备未使用，无需 release。
- 关联文档：`test_report.md`；`bug_report.md`；`develop_report.md`；`../shared_context.md`；`../develop_urge.md`

---

## 本轮范围表

| 检查对象（AC / 流程 / 页面状态） | 本轮原因与影响依据 | 本轮处理 | 结果定位 |
|---|---|---|---|
| BUG-R004-01 / R-004-AC-04 / SC-08 | 返工 `_scrub_secret_text` + 强化测 | 补验 | 验收条件；问题复核；bug_report |
| CHECK-01；NO-012 | 直接受脱敏修复影响 | 补验 | 强制复核；禁止项 |
| AC-01～03/05；契约 Stub；DU-* | 仅 deepseek 错误路径改动；成功报文未改 | 复用首审（适用）+ discover 回归 | 首审结论仍有效 |
| CAP-04 | BUG 闭合后可 verified | 补验 | 公共能力 |
| UI / Android | non_ui | 不适用 | scope_approved |

---

## AC Coverage

AC 总数: 6
已检查: 6
未检查: 0
覆盖率: 100%

## 验收条件逐条核对

| 编号 | 验收条件 | 本轮处理 | 验证结果 | actual_level | 证据及适用依据 | 未通过项 / 关联问题 |
|---|---|---|---|---|---|---|
| R-004-AC-01 | 能力矩阵如实；API≠CLI Harness | 复用 | **通过** | L2 | 首审 SC-01/02/06；本轮 discover 回归 | — |
| R-004-AC-02 | 权威契约字段；配置门禁；无密钥不发请求 | 复用 | **通过** | L2 | 首审 SC-03/04；DEC-04；未改配置路径 | — |
| R-004-AC-03 | 统一 execute；纯文本/结构化/失败/超时/unsupported | 复用+回归 | **通过** | L2 | 首审 SC-05/05b/05c/06/07；成功路径探针仍 SUCCESS | — |
| R-004-AC-04 | 密钥脱敏；无仓库写/资金；权限边界 | 补验 | **通过** | L2 | `_scrub_secret_text`；`test_sc08` 断言缺席；探针 secret_in_error=False；SC-11 elevated 拒 | BUG-R004-01 **已关闭** |
| R-004-AC-05 | 本地自动化覆盖组装/解析；Mock 标记 | 复用+回归 | **通过** | L2 | 12 OK；fixture Mock | — |
| R-004-AC-06 | 真实联调或明确缺失交接 | 复用披露 | **未验证**（合规） | — | 无 `DEEPSEEK_API_KEY`；交接表仍有效 | R004-ISS-01→R-016 |

### 交付门禁

| target | delivery_level | 本轮核对 | 结果 |
|---|---|---|---|
| python-cli | runnable | 可导入；12 定向测绿；脱敏与安全边界达标 | **已达；整项批准** |

---

## 问题复核表

| ID / 关联 AC | 问题摘要 / 详情定位 | 发现轮次 / 来源 | 上轮状态 → 当前状态 | 本轮实际结果与证据 | 关闭依据或剩余事项 |
|---|---|---|---|---|---|
| BUG-R004-01 / AC-04 | HTTP 错误路径密钥进入 error_message | 第 1 轮；首次发现 | 开放 → **已关闭** | `_scrub_secret_text`；401→`***REDACTED***`；secret_in_error=False；`test_sc08` 断言缺席；12 OK | 关闭条件 1～3 均满足；见 `bug_report.md` |

开放: 0；待复核: 0；已关闭: 1；经裁决保留: 0

---

## 验证与证据引用

详见 `test_report.md`。摘要：

- `test_deepseek*.py` → **12 OK**；R-001 28 OK；R-003 25 OK
- 探针：`secret_in_error=False`；`error` 含 `***REDACTED***`；成功路径仍 SUCCESS
- 首审契约 Stub/报文证据仍适用（成功路径未改）
- UI：不适用；设备：未使用，无需 release

### UI 复核结果表

| AC / 页面 / 状态 | 适用构建 / 复用依据 | 并排图 | 像素比较结果 | 独立复核结论 | 问题 / 剩余条件 |
|---|---|---|---|---|---|
| N/A non_ui | scope_approved | 空 | comparisons=[] | 不适用 | 无 |

---

## 接口契约审查（外部 DeepSeek；无仓库 Swagger）

| 检查项 | 结论 | 依据 |
|---|---|---|
| 来源 | verified | SRC-DS-01～03 已落盘（首审） |
| 请求协议 | **通过** | 首审 SC-05/05b；本轮回归 |
| DTO/Schema | **通过** | 请求/成功响应消费未改 |
| 业务注释 | 通过 | Adapter docstring；DEC |
| 实际接入 | **通过** | Runtime 路由 + 脱敏闭合 |
| Stub | 通过 | Fake/RecordingTransport |
| 契约 | **通过** | 报文断言 + 错误脱敏 |
| 真实联调 | **未验证** | 无密钥 → R-016 |

---

## 禁止项独立核验

| NO-ID | 适用性 | 实现／调用链 | 实际核验与证据 | 结果 |
|---|---|---|---|---|
| NO-002/014 | 适用 | 不写回用户真实 config | 首审；本轮未改 | 复用：已核实遵守 |
| NO-003 | 适用 | trading/funds 空 | 首审 SC-01/11 | 复用：已核实遵守 |
| NO-004 | 适用 | elevated 拒；无 CLI argv | 首审 SC-06/11 | 复用：已核实遵守 |
| NO-012 | 适用 | `_scrub_secret_text` + redact | 本轮探针 + `test_sc08` | **已核实遵守** |
| NO-013 | 适用 | 真实未验证分列 | SC-10 | 复用：已核实遵守 |

---

## 强制复核结果

```mandatory-review
{
  "version": 1,
  "checks": [
    {
      "id": "CHECK-01",
      "status": "passed",
      "finding": "elevated/无交易工具/无 CLI argv 边界仍成立（SC-11）；HTTP 错误路径现经 _scrub_secret_text 值级脱敏，探针与 test_sc08 确认密钥不进入 AgentResult.error_message；BUG-R004-01 已关闭。",
      "evidence": ["test_report.md", "bug_report.md"]
    },
    {
      "id": "CHECK-02",
      "status": "not_applicable",
      "finding": "shared_context CHECK-02 applies_to 不含 R-004。",
      "evidence": ["../shared_context.md"]
    },
    {
      "id": "CHECK-03",
      "status": "not_applicable",
      "finding": "shared_context CHECK-03 applies_to 不含 R-004。",
      "evidence": ["../shared_context.md"]
    },
    {
      "id": "CHECK-04",
      "status": "not_applicable",
      "finding": "shared_context CHECK-04 applies_to 不含 R-004。",
      "evidence": ["../shared_context.md"]
    },
    {
      "id": "CHECK-05",
      "status": "passed",
      "finding": "本项自动化 12 OK；fixture Mock；未宣称真实付费联调成功（AC-06 未验证保留）。",
      "evidence": ["test_report.md", "develop_report.md"]
    }
  ]
}
```

强制复核适用项无 failed/unverified（CHECK-02～04 N/A）。整项 **approved**。

---

## 公共能力与交接

| 能力 / 交接 | 本轮动作 | 结果 |
|---|---|---|
| CAP-04 | AC-01～05 与 BUG 闭合已核验；真实联调边界披露 | **verified**（未验证：真实付费 API→R-016） |
| CAP-01 / CAP-03 | 消费侧未改 | 保持 verified |
| DU-R003-01 / DU-R004-01/02 | 首审已验证；本轮无新跨改 | 保持 **已验证** |

### 跨需求代码修改

本轮无新跨改。首审 DU-R004-01/02 放行结论仍适用。

### 保守决策核验

DEV-R004-03：Adapter 本地值级 scrub、不扩大改 R-001 `redact_secrets` — 依据成立，关闭条件满足。

---

## 修改意见

无开放可修复阻断项。真实联调继续披露未验证，交 R-016。
