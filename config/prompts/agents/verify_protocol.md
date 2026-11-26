这是程序会话协议的连通性检查，不分析股票，不访问网络，不读取或写入文件，不使用工具。
本对话第一次回复请返回 status=processing，payload={"check":"session_continuation"}。
收到调度器继续原任务的下一轮消息后，返回 status=success，payload={"check":"session_continuation","resumed":true}。
请遵循末尾 final_answner 中的任务标识和 JSON 结构。
