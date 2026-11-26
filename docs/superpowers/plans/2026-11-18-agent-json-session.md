# 三后端 JSON 与会话协议

用户已明确指定实现，按此设计直接执行。

- 三后端统一由 AgentRuntime 解析最终回复。正则定位 fenced JSON / 对象起点，JSON 解码器处理嵌套及字符串转义，拒绝非法结构、非有限数值与冲突任务标识。Python 保存成功结果，不依赖模型写出的旧文件。
- final_answner 为每轮 prompt 的最后一节，定义 status=success/processing/error、任务标识、payload。空回复或空对象续原会话修正；processing 续原会话，不计错误预算；其他错误新建会话。错误/空回复最多重试 config.json 中 agent_max_retries 次，手动取消贯穿所有轮次，无 Agent 期限。
- session.json 保存当前真实 CLI session ID，turns/ 下保存每轮 prompt、回复和元数据。新会话不得继承旧会话 ID；无 session 时不能假装恢复。
- config/prompts/agents/ 存放公共协议、续跑/修正说明、选股和各研究角色提示词；动态快照和格式插值后存入每轮 prompt.md。
- 根 config.json 的 output_dir 控制 GUI、CLI、股票池与 Agent 工作目录根；默认 outputs，允许绝对路径或项目相对路径，显式 --output-dir 优先。Agent 工作目录为该根下独立任务目录。

## 实施与验证

- [x] 新增 JSON 提取、三个后端续原/新建/processing、取消、陈旧结果拒绝、目录配置和 prompt 顺序的失败测试。
- [x] 实现统一 JSON 协议及会话状态机，移除独立 Codex/Claude 执行回路。
- [x] 提示词外置并统一输出根目录，所有角色取消 max_retries=0 硬编码。
- [x] 运行定向与全量回归；三后端真实小任务验证会话及 JSON，失败如实记录。

## 验证结果

- 全量回归：491 passed、433 subtests passed，3个第三方弃用警告，15.77秒；compileall 和 git diff --check 通过。
- 新增测试覆盖三个后端的空回复续跑、processing 不耗重试预算、错误后新会话、session ID 更新、手动取消、陈旧文件拒绝、嵌套 JSON/转义/非有限数值/标识冲突、可编辑 prompt、自定义输出目录贯穿 CLI/Qt/股票池。
- 真实 CLI：codex、claude、dsh 均以第一轮 processing、第二轮 success 完成；各后端两轮 session ID 一致，timeout_seconds 均为 null，最终 JSON 校验成功。
- 实测记录：outputs/protocol_verification/20261118_183521/acceptance.json；各后端目录 turns/0001 和 turns/0002 中保留实际 prompt、原始输出、命令和元数据。
- 上述真实测试验证会话协议与连接能力，不涉及股票行情或预测，未使用模拟行情生成业务报告。Tushare 接口可用性需要独立验证。
- 目录配置默认 outputs，显式 --output-dir 优先；修改配置后重新启动 GUI，切换目录不自动复制旧股票池。保留既有工作区改动，未提交。
