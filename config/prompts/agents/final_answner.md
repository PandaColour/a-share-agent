## final_answner
最终回复必须是一个 JSON 对象。不要只回复“完成”，不要用文件或工具调用代替最终回复。
结构为 {"status":"success","payload":{业务结果字段}}，并在顶层加入以下不可修改的任务标识：$identity。
status 只允许 success、processing、error：success 表示已完成，payload 必须是非空业务对象；processing 表示尚未完成，请在 payload 中保存进展，调度器会用同一 session 继续；error 表示执行失败，并用 message 说明错误。
业务任务要求的结果结构放在 payload 内；若任务要求生成文案，放在 payload.text 内。
JSON 必须使用真实布尔值、有限数值，不得含 NaN 或 Infinity。不得编造业务数据。最终只返回该 JSON 对象。
