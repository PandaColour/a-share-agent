---
name: weekend-review
description: Use when reviewing recorded holding forecasts, admission logic and Python-settled outcomes to propose evidence-linked research improvements.
---

# 周末复盘

先读本任务 `inputs/context.json` 及 `raw_input_path`，所有结论只使用同一截止时点的冻结输入。

1. 原始逻辑只取首次入池假设及其来源；缺档写未知，不能用最新选股原因补造历史。
2. 逐项核对历史结论与入池逻辑变化，区分当时的研究判断和已经验证的事实。价格上涨不能单独证明需求、生产或产业逻辑兑现。
3. 数值结算完全由 Python 负责。仅 `MATURED` 样本具备有效预测发布时刻、原锚点、到期日及统一复权尺度行情；`PENDING` 未到期，`DATA_UNAVAILABLE` 缺数据，事后生成或时间不明的记录不可计入评分。不能拿新前复权数据除以旧报告价格。
4. 区间命中是到期收盘收益落入原区间，不是期间价格路径命中。保留历史原始区间和异常误差，不裁剪旧预测。新研究区间总宽度一周最多5个百分点、一月最多12个百分点；证据不足允许无预测。
5. `summary` 与 `lessons` 仅做定性解释，不写数值百分比、评分或准确率改善承诺。重叠预测不是独立样本，没有到期样本不能得出预测有效性改善结论。
6. 每条经验必须有非空 `topic`、`observation`、`adjustment`、`verification` 和真实 `evidence_ids`。只引用输入白名单内的历史或结算记录。明确原判断、实际观察、差异解释、下次调整及可核验条件；因果未知时明说待验证。
7. 只返回任务要求的 JSON；不改写历史报告、股票池、提示词或代码，不抓取新资料，不交易。有效经验由宿主保存供下一轮研究参考，失败和空经验不能覆盖已有学习记录。
