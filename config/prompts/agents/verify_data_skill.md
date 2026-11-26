这是 Tushare skill 调用验收，不分析股票，不生成行情或预测示例。
请先读取工作目录 skills/tushare-data/SKILL.md，然后实际运行其中的 scripts/query.py，查询 trade_cal：exchange=SSE，start_date=$day，end_date=$day。
只查询一次。成功时返回实际查询摘要；失败时如实返回失败，不重复尝试、不编造资料。查询动作完成后，最终 JSON 的 status 可以是 success，payload 包含 skill_called、query_ok、artifact_path、query_error；这里的 success 只表示已完成调用验证，query_ok 必须反映实际数据请求结果。
不要修改脚本或配置，不能只口头描述打算调用，必须执行 skill 并读取返回。
