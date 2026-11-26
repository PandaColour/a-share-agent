# R-014 CLI 使用说明（供 R-015 文档收口引用）

本机基线：macOS arm64 / `.venv/bin/python`。不写真实 Token。

## Legacy（默认，兼容 Qt）

```bash
.venv/bin/python main.py --mode select
.venv/bin/python main.py --mode hold
.venv/bin/python main.py --mode both
.venv/bin/python main.py --mode backtest --months 3
.venv/bin/python main.py --mode backtest --start-date YYYY-MM-DD --end-date YYYY-MM-DD
.venv/bin/python main.py --mode research --research-generate-factors
```

- `--engine` 默认 `legacy`，可省略。
- Qt：`analysis_widget` → `--mode select|hold|both`；`backtest_widget` → `--mode backtest`；`research_mode_widget` → `--mode research --research-generate-factors`。

## V2 研究引擎

```bash
.venv/bin/python main.py --mode industry --engine v2 --data-identity mock
.venv/bin/python main.py --mode tracking --engine v2 --data-identity mock
.venv/bin/python main.py --mode both --engine v2 --data-identity mock
.venv/bin/python main.py --mode evaluate --engine v2 --data-identity mock
```

可选：`--as-of YYYY-MM-DD`、`--output-dir <dir>`、`--task-id <id>`、
`--work-dir <dir>`（持久状态目录）、`--archive-db <sqlite>`、`--symbols A,B`、
`--hold-stock-path <json>`（只读持仓）、`--price-source auto|mock|real`。

### 触发与结算（GR-003 / GR-002）

```bash
# 周期/事件/冲突/到期触发；状态目录持久化、去重、可恢复
.venv/bin/python main.py --mode tick --engine v2 --data-identity mock \
  --state-dir /tmp/v2_state --events-file events.json --volume-price-file vp.json

# 前向到期结算（真实 SettlementService + 真实档案）
.venv/bin/python main.py --mode evaluate --forward-settle --engine v2 \
  --record-id <prediction_id> --archive-db /tmp/forecast_archive.db --price-source mock

# 真实环境矩阵 + 集成报告（外部不足时降级并写 unverified）
.venv/bin/python main.py --mode both --engine v2 --data-identity real --r016-validate
```

默认组合根装配真实 R-006/007/008/009/012/013 工作流；行情/Agent 草案/结算价格
为标记 Mock 外部边界，不得描述为真实市场分析成功。

### 生产预测归档（GR-009）

`--mode both|tracking` 与 `--mode tick` 的每日跟踪会把每只池/持仓标的的预测写入
`<work-dir>/forecast_archive.db`（真实 `ForwardValidationService`；字段含 snapshot_id、
industry_thesis_ref、四 Agent report_ref、三情景、decision_status、versions、predicted_mid）。
同 task/as_of 幂等；tick 使用 `daily-tracking:<as_of>` 幂等键避免同日重复。
后续 `--mode evaluate --archive-db <db>` 或 tick 的到期触发会结算这些记录。

- `both` + `v2` = 产业扫描 + 日跟踪（顺序）。
- `both` + `legacy` = 选股 + 持仓（现网语义）。
- V2 **不**初始化全量 Legacy 因子系统。

## 环境变量入口（无真实值）

| 变量 / 配置键 | 用途 |
|---|---|
| `TUSHARE_TOKEN` | 行情（Legacy/数据源）；测试勿写入仓库 |
| `DEEPSEEK_API_KEY` | DeepSeek；`v2_research.backends.deepseek.enabled` 默认 false |
| `system_settings.v2_research.*` | V2 命名空间（见 R-001 `config.py`） |

## Mock / 真实标签

- `--data-identity mock`（默认）：产物 `data_identity=mock`；自动化与本地演示用。
- `--data-identity real`：请求真实身份；当外部研究边界仍为标记 Mock 时，产物
  `data_identity` **降级为 mock**，并在 `extra.requested_data_identity` 记录 `real`、
  limitations 写 `real_requested_but_external_boundary_mock`。Mock 跑出不得标 real。
- 结算 `evaluate` 仅在 `--price-source real|auto` 时使用真实行情；`--price-source mock`
  且请求 real 时降级为 mock。真实触网联调归 **R-016**。

产物主文件：`<output-dir>/v2_session_result.json`（含来源、版本、观点、预测、决策、局限）。

## 常见错误

| 现象 | 原因 |
|---|---|
| `engine=v2 不支持 mode=select` | V2 仅 industry/tracking/both/evaluate |
| `engine=legacy 不支持 mode=industry` | 加 `--engine v2` |
| 非法 `--engine` / `--mode` | argparse choices 拒绝；非 0 |
| DeepSeek 未启用 | 默认关闭；能力表见 R-004；不编造 HTTP |
