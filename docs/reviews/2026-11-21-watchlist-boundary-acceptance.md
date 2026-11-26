# 选股观察资格与长期跟踪修正验收

日期：2026-11-21（Asia/Shanghai）。用户确认继续多智能体方案，修正选股门槛、保留长期跟踪任务，五日预测仅在持股分析。旧量化继续停用；未引入机器学习训练、自动交易或新的 Agent 后端。

## 最终行为

1. 选股 APPROVE 表示有事实依据、潜在传导合理、值得持续观察，不是买入信号。预期差 UNKNOWN/PRICED_IN、市场反应样本不足、催化日期未知归入 observation_notes，tracking_priority 降为 LOW；不编造收益或催化日期。Agent 明确 PENDING/REJECT 不会被程序自动提升为通过。
2. 关键公司事实缺证、关系未核实、证据时点不可得仍不能新增入池；关键反证、业务/传导失败仍否决。业务推断的支持表示推导和条件合理，不要求未来订单先实现。候选嵌套预测字段也会被拒绝。
3. hold_stock.json 增量合并：新股票新增、再次入选更新研究，保留人工成本/日期/持仓状态和首次记录时间；未再次入选或本轮零入选不删除旧任务，新提案否决也不自动判旧假设失效。旧记录原本缺时间时不追溯虚构历史加入日，首次重新记录时建立时间。
4. select 不调用预测。both 在选股成功后读取实际合并池，零新增但旧池非空仍进入持股分析；持续池完全为空才无预测任务。持股预测不修改池，长期任务退出需显式管理或独立假设审查。
5. 日报、汇总、CLI 和 Qt 报告区分本轮批准列表、发布时持续池总量、新增、再次入选及保留任务。观察优先级、软缺口及非买入语义显示在报告中。持股报告按持续池代码读取最新个股报告，不受本轮空选股隐藏。

## 验证

- 先运行失败测试再实施：产业选择 7 个失败暴露旧软门槛和预测字段遗漏；报告展示 3 个失败与池统计展示 1 个失败证明新语义缺失；持续池任务测试暴露空选择清池、未合并、统计缺失及事务失败泄露统计。均已修正。
- 最终相关回归：**396 passed，35 subtests passed**。覆盖产业选择/取证/假设交接/续跑、池生命周期/事务回滚、持股/桌面/报告、三后端协议、暂存安装、真实数据身份及无 Agent 超时。唯一警告为既有 anyio pytest 插件弃用提示。
- 独立只读审查：117 passed、5 subtests passed，规格与代码质量审查通过；核对软硬边界、显式 PENDING、持续池保留、报告统计事务和 select/both 读取路径。
- `git diff --check` 通过。
- 四个生产选股模板实际渲染到项目 temp/prompt/temp/skills，再安装到隔离验证工作目录。所有受管文件的暂存源/安装目标/manifest SHA256 一致，最终标题为 `## final_answner`；新版观察资格文案与行业技能已包含在暂存文件中。

## 验收产物与边界

`outputs/verification/watchlist-boundary-20261121/regression-tests.log` 保存完整测试结果；`render-verification.json` 保存四角色暂存路径，`render-only/` 为渲染安装验证目录。没有调用外部 Agent，没有生成新的市场分析报告；本次不能作为 Codex/Claude/DSH 联网分析成功的新增证明。

历史真实报告、原始 Agent 返回及正式股票池未改写；旧报告中的 PENDING/REJECT 保持当时结论，不按新规则静默提升。下一次正常分析将读取新 prompt 与 skills，并执行新的观察资格和持续池逻辑。

研究方法全文见 `docs/industrial-research-method.md`；设计与实施计划位于 `docs/superpowers/specs/2026-11-21-watchlist-boundary-design.md` 和 `docs/superpowers/plans/2026-11-21-watchlist-boundary.md`。
