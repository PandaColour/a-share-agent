# V2 研究架构说明（R-015 交付）

> **2026-11-18 唯一入口迁移说明**：本文后续 R-015 部分是迁移前架构历史。当前 `main.py` / `win_main.py` 仅支持 V2，Legacy 执行入口已关闭。真实路径为 `live_analysis` → `live_data`（Tushare 2000积分主源、补充公告）→ `LiveResearchAgents`（仅 codex/claude/dsh）→ `TrackingWorkflow` / `DecisionEngine` → `full_analysis.json` / 监控池 / 预测档案。显式 mock 才使用旧 V2 的模拟装配。实际预测为 PRICE Agent 的未校准估计，历史均值/波动仅为输入参考。运行命令以 README 为准；5交易日尚未到期的实际收益保持 pending，不能宣称已验证预测准确率。

本文件满足 SRC-001 §15 十项交付要求。验证基线：macOS arm64 / `.venv/bin/python`。
**Mock 演示 ≠ 真实市场分析成功。** 真实数据/真实 Agent/前向满期联调见 **R-016**（未在本项完成）。

---

## 1. 实际修改文件清单（本批 V2 相关）

| 区域 | 路径 |
|---|---|
| CLI 路由 | `main.py`；`src/research/cli_parser.py` |
| 组合根 | `src/research/bootstrap.py` |
| 生产装配 | `src/research/assembly.py`（真实 Workflow + 标记 Mock 外部边界） |
| E2E 演示 | `src/research/e2e_demo.py` |
| 输出 | `src/output/v2_output_adapter.py`；`src/output/analysis_output_manager.py`（Legacy） |
| Domain | `src/research/contracts/`、`config.py`、`data/`、`industry/`、`tracking/`、`evidence/`、`decision/`、`history/`、`evaluation/`、`orchestration/` |
| 测试 | `test/test_r014_*.py`、`test/test_v2_mock_e2e.py`、`test/test_v2_final_regression.py` 及各功能 `test_*` |
| 文档 | `README.md`（本项更新）；`docs/V2_ARCHITECTURE.md`（本文件）；`requirements/R-014-cli-output-compat/CLI_USAGE.md` |

完整逐文件 diff 以 git 工作树为准；本项不覆盖用户 `hold_stock.json` / `unified_config.json` 真值与 `factor_cache` 既有改动。

---

## 2. 新架构说明

```
main.py (最薄路由)
  ├─ --engine legacy → AShareTradingAgentsSystem（既有选股/持仓/回测/研究）
  └─ --engine v2 → src/research/bootstrap.V2CompositionRoot
         ├─ assembly：R-006 DAG（DurableOrchestrator）→
         │   R-007 IndustryWatchlistWorkflow → R-008 TrackingWorkflow
         ├─ R-009 EvidenceValidator + OpinionMerger → DecisionEngine（七状态）
         ├─ R-012 SettlementService（真实 SQLite 档案；价格端口可注入）
         ├─ R-013 TriggerBinder.tick（--mode tick，唯一调度入口）
         └─ V2OutputSink → v2_session_result.json（data_identity=mock|real）

外部边界（行情快照/Agent 草案/结算价格）默认使用标记 Mock 端口；
内部 Workflow/校验/决策/结算为真实模块。请求 `--data-identity real` 时若研究
外部边界仍为 Mock，实际 `data_identity` 降级为 `mock`，原始请求写入
`extra.requested_data_identity`；不得表述为真实市场分析成功。
预测档案的 `predicted_mid` 为近 5 日动量基线（Python 统计），用于可复算
`forecast_error`；三情景区间由该基线 ± 历史波动带生成，概率仍未校准。

日常生产归档：
  both/tracking/tick 日跟踪 → R-009/R-010 → ForwardValidationService
  → <work-dir>/forecast_archive.db（幂等；池/持仓每标的一条）
  后续 evaluate/tick 到期结算；tick 使用 daily-tracking:<as_of> 幂等键

R-015 MockE2EDemo：在组合根之上编排
  industry → tracking → decide → archive（真实档案）→ settle（真实复算）
  支持 checkpoint / resume（同 task_id，无重复副作用）
```

Python 是唯一调度与最终决策控制层；Agent 最小权限、可写目录隔离（CAP-03/05）。第一版只产出研究建议与模拟信号，**不操作真实账户或资金**。

---

## 3. 新旧模块映射

| Legacy | V2 |
|---|---|
| `PortfolioManager` / AI 因子加权分 | `DecisionEngine` 七状态规则（禁加权终裁） |
| `DynamicStockSelector` 热度池 | `IndustryWatchlistWorkflow` + `WatchlistRepository` |
| 选股/持仓日批 | `TrackingWorkflow` 四角色 + Forecast 三情景 |
| `BacktestDatabase` | `evaluation/` 独立预测档案库（不覆盖 backtest.db） |
| `AnalysisOutputManager` CSV/JSON | 保留；另增 `v2_session_result.json` |
| `main --mode select/hold/both/...` | 默认 `--engine legacy`；V2 用 `--engine v2` + industry/tracking/evaluate |

---

## 4. Agent 任务协议

- 类型与 Schema：`src/research/contracts/`（`AgentTask` / `AgentResult` / `ResearchReport` / `ForecastReport` / `Decision` 等）
- 运行：统一经 `AgentRuntime.execute/cancel`（R-003）；DeepSeek 经 `DeepSeekAdapter`，默认 `backends.deepseek.enabled=false`
- 结果状态：`SUCCESS|FAILURE|TIMEOUT|CANCELLED`；失败/冲突保留，不多数决买入
- Prompt 版本：跟踪侧 `PROMPT_VERSION` 写入产物 `versions.prompt`

---

## 5. 两条 Workflow 执行流程

### 5.1 产业 → 跟踪池（长期）

Hotspot → SupplyChain → Company → Skeptic → Thesis → Watchlist
**入池 ≠ 买入。** CLI：`python main.py --mode industry --engine v2`

### 5.2 日跟踪 → 预测（短期）

Watchlist∪持仓 → 同 snapshot 四角色（Price/Event/Flow/Risk）→ Forecast 五日三情景 → 证据校验/合并 → Decision
CLI：`python main.py --mode tracking --engine v2`
组合：`--mode both --engine v2`（产业+跟踪）
到期结算：`--mode evaluate --engine v2`（`settle_due(as_of)`）

编排恢复：CAP-05 `DurableOrchestrator.resume`；演示层 `MockE2EDemo(resume=True)` 同 `task_id`。

---

## 6. Python 决策规则（摘要）

- 七状态：`BUY|BUY_MORE|HOLD|REDUCE|SELL|OBSERVE|REVIEW_REQUIRED`
- 买入门禁：长期假设有效、短期证据、无关键缺失、可交易、仓位预算、**历史统计优势**；无优势默认观察/复核
- 卖出与买入逻辑分离；风险否决优先于看多
- **禁止**评分相加、多数买入、以 Legacy `weighted_signal`/-1～1 作最终判断
- 无效/未来证据不得进入决策（R-009）

---

## 7. 配置说明

- 命名空间：`system_settings.v2_research`（见 `src/research/config.py`）
- 关键键：`backend`、`concurrency`、`timeout_seconds`、`watchlist_pool_size`、`industry_cycle_days`、`tracking_cycle_days`、`backends.deepseek.*`
- 环境变量入口（不写真实值）：`TUSHARE_TOKEN`、`DEEPSEEK_API_KEY`
- 迁移破坏性写需 `confirm=True`；默认不写回用户配置文件

---

## 8. 运行命令

### Legacy（默认）

```bash
.venv/bin/python main.py --mode select
.venv/bin/python main.py --mode hold
.venv/bin/python main.py --mode both
.venv/bin/python main.py --mode backtest --months 3
.venv/bin/python main.py --mode research --research-generate-factors
```

### V2（Mock 演示）

```bash
.venv/bin/python main.py --mode both --engine v2 --data-identity mock --output-dir /tmp/v2_demo
.venv/bin/python main.py --mode industry --engine v2 --data-identity mock
.venv/bin/python main.py --mode tracking --engine v2 --data-identity mock
.venv/bin/python main.py --mode evaluate --engine v2 --data-identity mock
# 周期/事件触发（生产唯一调度入口；状态目录持久化）
.venv/bin/python main.py --mode tick --engine v2 --data-identity mock \
  --state-dir /tmp/v2_state --events-file events.json --volume-price-file vp.json
# 前向到期结算（真实 SettlementService；mock|real 价格源）
.venv/bin/python main.py --mode evaluate --forward-settle --engine v2 \
  --record-id <prediction_id> --archive-db /tmp/forecast_archive.db --price-source mock
# 真实环境矩阵 + 集成报告（真实不可用时明确降级并保留未验证）
.venv/bin/python main.py --mode both --engine v2 --data-identity real --r016-validate
```

完整 Mock E2E（产业→跟踪→决策→真实档案→结算复算，含恢复）：见 `test/test_v2_mock_e2e.py` / `src/research/e2e_demo.py`。
详细说明：`requirements/R-014-cli-output-compat/CLI_USAGE.md`。

---

## 9. 自动化测试结果（R-015 本项）

| 套件 | 命令 | 预期 |
|---|---|---|
| Mock E2E | `.venv/bin/python -m unittest discover -s test -p 'test_v2_mock_e2e.py' -v` | SC-E2E-01～04 |
| 最终回归 | `.venv/bin/python -m unittest discover -s test -p 'test_v2_final_regression.py' -v` | SC-REG/DOC |
| 合并发现 | `.venv/bin/python -m unittest discover -s test -p 'test_v2_*.py' -v` | 见 develop_report 证据日志 |

十二类证据归属：`requirements/R-015-e2e-delivery/evidence_matrix.json`。

---

## 10. 未完成事项与已知限制

| 项 | 状态 | 责任 |
|---|---|---|
| 真实行情/真实 Agent/真实 DeepSeek 联调 | **未验证** | R-016 |
| 前向满期真实结算 | **未验证** | R-016 |
| 生产装配真实 IndustryWatchlistWorkflow/TrackingWorkflow/EvidenceValidator/SettlementService | 已装配（默认；外部边界 Mock） | GR-001/002 修复；真实 Agent/行情→R-016 |
| 真实 Agent 登录会话 / DeepSeek 付费 / 真实满期样本 | **未验证** | 外部条件；见 R-016 未验证表 |
| 盈利/样本外优势宣传 | **禁止**（无样本外证据不得声称盈利） | NO-013 |
| 实盘交易 | **不做** | NO-003 |

---

## 诚实声明

- 本项交付的 E2E 与回归在 **标记 Mock 外部边界 + 真实内部 Workflow** 下证明组合路径可运行；Fake Runner 仅在测试显式注入时使用。
- 不得将本项结果描述为「真实市场分析成功」或已验证盈利。
- 用户持仓/配置/历史库受保护；演示使用隔离临时目录。
