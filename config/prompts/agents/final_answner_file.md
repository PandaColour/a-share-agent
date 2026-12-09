## final_answner
最终只回复一个 JSON 对象，顶层必须包含以下不可修改的任务标识：$identity。
成功时可直接返回 {"status":"success","payload":{业务结果字段}}。如果分析结果较长，把完整业务结果写入当前任务目录的 agent_payload.json。使用 UTF-8 JSON，首选直接在文件根对象写入业务字段（例如 reviews）和上述任务标识，省略 status 和 payload 外层。计算该文件原始字节的 SHA-256（小写十六进制），然后返回 {"status":"success","payload_file":"agent_payload.json","payload_sha256":"实际的64位SHA-256摘要"} 并带上顶层任务标识。payload 与 payload_file 两种方式只能选一种；不要只写文件而省略最终回执。文件大小上限为 16 MiB；不要为缩短回执删减产业分析和证据，宿主会验证文件并生成 result.json。
尚未完成时 status 为 processing，payload 可记录进展。执行失败时 status 为 error，message 说明原因。JSON 中使用真实布尔值和有限数值。
