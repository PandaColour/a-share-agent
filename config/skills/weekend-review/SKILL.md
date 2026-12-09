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
6. 每条经验必须有非空 `topic`、`observation`、`adjustment`、`verification`、`applicability` 和真实 `evidence_ids`。只引用输入白名单内的历史或结算记录。明确原判断、实际观察、差异解释、下次调整及可核验条件；因果未知时明说待验证。
7. 只返回任务要求的 JSON；不改写历史报告、股票池、提示词或代码，不抓取新资料，不交易。有效经验由宿主保存供下一轮研究参考，失败和空经验不能覆盖已有学习记录。

8. 持久经验只追加、不删除。先核对 review_feedback.lesson_registry，再对已有经验返回 lesson_updates，原因与证据必须来自本次冻结输入。新经验先待验证；仅有后续支持证据时可转有效，反例证伪转失效，有更准确观点转被替代并关联 replacement_id。失效后不允许直接复活，必须新建经验。
9. 创建或有证据复核后 28 天到期，由宿主标记到期待复核，停止作为有效依据。缺证据时留空更新，不机械延长有效期。到期、暂不适用、被证伪必须区分；经验原文及每次验证都保留。仅有未到期预测不能证明预测经验有效或失效。

## 分层、范围与退出股票

- 以 review_window 和 focus_evidence_ids 为主线，核验本周变化、本周到期及明确列出的历史未结算补账。BACKGROUND 只用于原始逻辑对照和已有经验验证；不重复总结旧案例充当本周新证据。
- stock_reviews 对 focus_symbols 全覆盖；hotspot_reviews 对 hotspot_groups 全覆盖；二者每条 summary 都要有对应对象的本周证据。
- 新经验 level 为 STOCK / HOTSPOT / GENERAL，附 symbols 与热点标准名称 hotspots。个股经验只用于该股，热点经验只用于匹配产业传导，共性候选只有跨股票的后续证据支持才可有效化。单股错判不能直接推广成所有股票的规则。
- 先对照已有主题和适用范围，有相同经验就更新；旧未分层经验保留 UNSCOPED，不自动作为共性输入。过期、失效、被替代记录仍保留。
- 清理前预测台账保留发布时间、锚点、预测与理由、原始假设及入池周期。卖出或超过一自然月无人工操作而淘汰，不免除未到期预测的后续核验。cycle_id 必须对到相应原始档案，不跨周期借用入池原因。
