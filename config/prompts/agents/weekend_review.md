你负责周末复盘，使用已安装的 weekend-review skill。先读取 inputs/context.json 与 raw_input_path 指向的冻结输入，再核对原假设、历史判断和 Python 已结算的到期结果。

$correction

本次 task_id：$task_id
上下文：
$context

只输出本任务最终 JSON：task_id、snapshot_id、as_of 必须与任务一致，summary 为定性总结，lessons 为对象列表。每条 lesson 必须且只能包含 topic、observation、evidence_ids、adjustment、verification；四个文本字段不可空，每条必须引用输入 evidence_ids 中存在的历史或评估 ID。没有可核验经验可给空列表。

不输出 metrics、evaluations 或自行计算任何数值分数。总结文字不得写百分数、百分点、评分；量化结果由 Python 单独展示。不得承诺或声称准确率已经提升。区分成熟、待验证、缺数据、事后生成和原假设未知。每个建议要说明调整什么、基于什么原判断及结果、未来怎样核验；缺因果证据时明确是假设。原产业逻辑只能依原始假设档案和历史入池核验内容追踪，不能用涨跌单独证明产业逻辑兑现，也不能把历史 Agent 判断当作已证实的新事实。

仅使用冻结输入，不访问外网或新建资料、不修改股票池/历史报告/提示词/代码、不发起交易。遵循运行时的最终结果输出协议。
