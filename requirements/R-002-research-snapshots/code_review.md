# R-002 研究数据、不可变快照与只读证据工具 — 代码审查

## 本轮结论

- 轮次：code_review 第 2 次；增量复审（优先 BUG-R002-01 / AC-06）
- 模式：增量复审；开放 issue BUG-R002-01；复用首审已通过 AC-01～05/07～08、禁止项、CHECK-01～03/05、DU-R002-01
- 基线：`handoffs/review-input-013.txt`；`develop_report.md`（development 第 2 次返工）；`bug_report.md`；`cache_policy.py` 修复 + `test_bug_r002_01_*`；独立复跑 discover **20 OK**；MarketMonitor 探针
- 结论：**approved**。BUG-R002-01 关闭条件满足；AC-06 通过。ISS-R002-01 全字段真实覆盖仍未验证（合规降级，不阻断）。CAP-02 → **verified**。设备未使用，无需 release。
- 关联文档：`test_report.md`；`bug_report.md`；`develop_report.md`；`../shared_context.md`；`../develop_urge.md`

---

## 本轮范围表

| 检查对象（AC / 流程 / 页面状态） | 本轮原因与影响依据 | 本轮处理 | 结果定位 |
|---|---|---|---|
| BUG-R002-01 / R-002-AC-06 / SC-11 | 返工修复 `rejects_default_market_state` | 补验 | 验收条件；问题复核；bug_report |
| AC-01～05/07～08；NO-*；CHECK-01～03/05 | 本轮仅改 cache_policy + 定向测；调用链未触及 | 复用首审（适用） | 首审结论仍有效；discover 20 回归 |
| CAP-02 | 提供方核验；BUG 闭合后可标 verified | 补验 | 公共能力 |
| DU-R002-01 | 本轮未改 Evidence 接线 | 复用已验证 | 交接表 |
| UI / Android | non_ui | 不适用 | scope_approved |

---

## AC Coverage

AC 总数: 8
已检查: 8
未检查: 0
覆盖率: 100%

## 验收条件逐条核对

| 编号 | 验收条件 | 本轮处理 | 验证结果 | actual_level | 证据及适用依据 | 未通过项 / 关联问题 |
|---|---|---|---|---|---|---|
| R-002-AC-01 | 同任务一致不可变快照；含 as_of/来源/fetched_at/is_mock/evidence_refs | 复用 | 通过 | L2 | 首审 SC-01/02；本轮 discover 回归仍绿 | — |
| R-002-AC-02 | ~60 交易日窗；未来截断；不足明确 | 复用 | 通过 | L2 | 首审 SC-03～05；未改 window/snapshot | — |
| R-002-AC-03 | 研究输入有来源或 missing；备源真实名；无默认零 | 复用 | 通过 | L2 | 首审 SC-06/07；ISS-R002-01 全字段真实未验证 | ISS-R002-01（合规） |
| R-002-AC-04 | Python 可复算特征；相对行业显式对照；禁名称推断 | 复用 | 通过 | L2 | 首审 SC-08/16/17 | — |
| R-002-AC-05 | 资金流口径；无逐笔日频降级；不造订单流 | 复用 | 通过 | L2 | 首审 SC-09/10 | — |
| R-002-AC-06 | 缓存版本/边界可识别；失败≠有效中性 | 补验 | **通过** | L2 | `test_sc11_*`；`test_bug_r002_01_*`；探针 rejects=True / is_valid=False；OK 包默认 payload 仍非有效；非零置信 NEUTRAL 不误杀 | BUG-R002-01 已关闭 |
| R-002-AC-07 | 只读工具；拒写/凭据/越界/交易 | 复用 | 通过 | L2 | 首审 SC-12/13 | — |
| R-002-AC-08 | 免费自动化 + 真实分列；Mock/真实隔离 | 复用+回归 | 通过 | L2（短窗 L3 局部） | 20 OK（19 原 + BUG 测）；SC-15 | 全字段→R-016 |

### 交付门禁

| target | delivery_level | 本轮核对 | 结果 |
|---|---|---|---|
| python-cli | runnable | 包可 import；20 unittest OK；无设备要求 | **门禁可达；整项批准** |

---

## 问题复核表

| ID / 关联 AC | 问题摘要 / 详情定位 | 发现轮次 / 来源 | 上轮状态 → 当前状态 | 本轮实际结果与证据 | 关闭依据或剩余事项 |
|---|---|---|---|---|---|
| BUG-R002-01 / AC-06 | 真实 MarketMonitor 默认不被拒绝 | 第 1 轮；首次发现 | 开放 → **已关闭** | `_default_market_state()`：rejects=True；is_valid=False；OK CacheRecord+默认 payload 无效；confidence=0.7 NEUTRAL 不拒绝；20 OK | 关闭条件 1～3 均满足；见 `bug_report.md` |

开放: 0；待复核: 0；已关闭: 1；经裁决保留: 0

---

## 验证与证据引用

详见 `test_report.md`。摘要：

- `.venv/bin/python -m unittest discover -s test -p 'test_research_snapshot*.py' -v` → **20 OK** / exit 0（含 `test_bug_r002_01_*`）
- Reviewer 探针：`rejects actual default True`；`is_valid actual default False`；live NEUTRAL conf=0.7 → rejects False
- 首审 R-001 28 OK 仍适用（本轮未改 contracts；仅 cache_policy）
- UI：不适用；设备：未使用，无需 release

### UI 复核结果表

| AC / 页面 / 状态 | 适用构建 / 复用依据 | 并排图 | 像素比较结果 | 独立复核结论 | 问题 / 剩余条件 |
|---|---|---|---|---|---|
| N/A non_ui | scope_approved | 空 | comparisons=[] | 不适用 | 无 |

---

## 接口契约审查（内部端口；无 Swagger）

| 检查项 | 结论 | 依据 |
|---|---|---|
| 来源 | verified / N/A HTTP | SRC-001；内部 Protocol；无 OpenAPI（ISS-R002-06） |
| 请求协议 | 不适用 | 无 Method/path |
| DTO/Schema | **通过** | Snapshot/Feature/Tools；AC-06 默认识别已闭合 |
| 业务注释 | 通过（适用） | 模块 docstring / 端口表 |
| 实际接入 | 通过（提供方） | `src/research/data`；Evidence 来自 CAP-01 |
| Stub | 通过 | FakeProvider |
| 契约 | **通过** | BUG-R002-01 关闭；SC-11 + BUG 用例 |
| 真实联调 | 部分 | 短窗 ok；全字段未验证（ISS-R002-01） |

---

## 禁止项独立核验

| NO-ID／原文条目 | 本项适用性及理由 | 实现／调用链／配置位置 | 实际核验与证据 | 结果／缺口及责任 |
|---|---|---|---|---|
| NO-003 | 适用 | ResearchReadTools 拒交易 | 首审 SC-13；本轮未改 gateway | 复用：已核实遵守 |
| NO-004 | 适用 | allowlist + path helper | 同上 | 复用：已核实遵守 |
| NO-005 | 适用 | 相对行业禁名称推断 | 首审 SC-16/17 | 复用：已核实遵守 |
| NO-006 | 适用 | price_features Python 复算 | 首审 SC-08 | 复用：已核实遵守 |
| NO-007 | 适用 | flow 日频降级 | 首审 SC-09/10 | 复用：已核实遵守 |
| NO-009 | 适用 | as_of 截断 | 首审 SC-04 | 复用：已核实遵守 |
| NO-010 | 适用 | is_mock / source_kind | 首审 SC-01/15 | 复用：已核实遵守 |
| NO-012 | 适用 | 测试假值；无打印真实 Token | 套件 | 复用：已核实遵守 |

---

## 强制复核结果

```mandatory-review
{
  "version": 1,
  "checks": [
    {
      "id": "CHECK-01",
      "status": "passed",
      "finding": "本项只读工具网关拒 place_order/写文件/越界路径；研究路径强制 enable_qlib_sync=False；无实盘字段。首审通过；本轮未改 gateway。",
      "evidence": ["test_report.md", "develop_report.md"]
    },
    {
      "id": "CHECK-02",
      "status": "passed",
      "finding": "九类研究输入有 Evidence（CAP-01）或 missing_information；不编造订单/宏观；禁名称推断行业对照。真实全字段覆盖未验证已记 ISS-R002-01。",
      "evidence": ["test_report.md", "bug_report.md"]
    },
    {
      "id": "CHECK-03",
      "status": "passed",
      "finding": "同 snapshot_id 并发一致；~60 交易日窗与未来截断；Flow 无逐笔→daily_ohlcv。首审通过；本轮未改 snapshot/window/flow。",
      "evidence": ["test_report.md"]
    },
    {
      "id": "CHECK-04",
      "status": "not_applicable",
      "finding": "shared_context CHECK-04 applies_to 不含 R-002；本项不承担七状态决策裁决。",
      "evidence": ["../shared_context.md"]
    },
    {
      "id": "CHECK-05",
      "status": "passed",
      "finding": "Mock+真实分列 20 OK；gitignore 白名单；未写用户保护数据；默认中性拒绝已闭合（BUG-R002-01）；不把 Mock 写作全字段真实成功。",
      "evidence": ["test_report.md", "bug_report.md"]
    }
  ]
}
```

强制复核适用项无 failed（CHECK-04 N/A）。整项 **approved**。

---

## 公共能力与交接

| 能力 / 交接 | 本轮动作 | 结果 |
|---|---|---|
| CAP-02 | AC-01～08 与 BUG 闭合已独立核验；提供范围证据充分 | **verified**（未验证边界：全字段真实/宏观/逐笔/公告新闻 → R-016） |
| CAP-01 | 只读消费；本轮未改 | 保持 verified（R-001） |
| DU-R002-01 | Evidence 接线未改 | 保持 **已验证**；证据备注更新 CAP-02 verified |
| develop_urge 跨改代码 | 本轮无改他项源码 | 放行（仅消费） |

### 保守决策核验

CD-R002-01～03 / ISS-R002-01 缺字段→missing、无 Swagger、短窗分列：依据成立。ISS-R002-02 / BUG-R002-01 关闭条件已满足。

### 跨需求代码修改

无改他项源码。DU-R002-01 仅消费 CAP-01（首审已放行，本轮仍适用）。

---

## 修改意见

无开放可修复阻断项。真实全字段联调继续披露为未验证，交 R-016，不要求本轮伪造通过。
