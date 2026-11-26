# 基础采集与 Agent 补充查询

用户明确要求两种采集方式并存，按此直接实施。

- 每次运行先创建 outputs/上海日期/runs/任务ID，渲染 prompt 模板、Tushare skill 和运行说明，再由 Python 采集基础资料至 base/。大盘和个股成功日报仍沿用既有同日覆盖路径。
- 输出根目录和每个实际 Agent 工作目录均安装工作区 skill：.agents/skills/tushare-data、.claude/skills/tushare-data，以及通用 skills/tushare-data。每次 CLI 启动前刷新托管文件，保留其他用户文件。
- Skill 提供标准库 Python 查询脚本。脚本在当前任务目录提交 JSON 请求，宿主 Python 执行真实 Tushare 查询并返回文件；Agent 无需接触令牌或突破 CLI 网络限制。
- 支持现有 trade_cal、stock_basic、index_daily、daily、adj_factor、stock_company、daily_basic、fina_indicator。限制请求参数、任务股票范围和数据截止日。请求/结果/错误/来源存盘，不以空值或 Mock 冒充成功。
- 宿主采集到的补充证据才能进入 evidence_ids 校验；模型自写同名证据文件不构成可信来源。选股反证可读取提案用到的补充证据。个股角色保持独立查询。
- 每轮 prompt 加入技能入口和基础资料说明，final_answner 保持最后一节。原 JSON/session/no-timeout 协议不变。

## 验证

- [x] 先写失败测试：启动前渲染、可刷新、当天基础资料、真实查询桥接/错误、补充引用、三后端调用。
- [x] 实现工作区渲染与 Tushare skill/宿主查询服务。
- [x] 接入基础采集存盘和选股/预测证据验证。
- [x] 完整回归、skill 验证、三后端实际技能调用及真实接口结果记录。

## 验证记录

- 全量回归：501 passed，433 subtests passed，3个既有第三方弃用警告，20.69秒；compileall、git diff --check 通过。
- 源 skill 和输出目录实际渲染 skill 均通过 skill-creator quick_validate。验证器的 PyYAML 仅安装在 /tmp/a-share-skill-validator，未修改项目依赖。
- Codex、DSH 实际调用记录：outputs/data_skill_verification/20261118_190717。Claude 初次因非交互 Bash 权限未执行，增加精确脚本许可后在 outputs/data_skill_verification/claude_20261118_190955 复测成功。
- 三后端均读取 skill 并调用脚本，宿主实际取得 Tushare trade_cal 的 20261118 SSE 交易日数据；记录含真实响应、来源、采集时间、证据 ID。验收再次对照了宿主写出的 evidence 文件，不只相信模型的 skill_called 声明。汇总：outputs/data_skill_verification/acceptance_summary.json。
- 实际通过 win_main.py 启动全分析：outputs/hybrid_full_verification。渲染及按日目录创建成功，真实基础采集在 index_daily 返回 code=50101 后失败，程序退出1；未用 Mock，未进入 Agent 分析或修改正式股票池。这不是股票全分析成功验收。
- 定向验证包含渲染前置、更新托管文件并保留用户文件、发现新增技能、脚本端到端请求、查询范围/日期/接口约束、错误脱敏、取消后停止排队查询、拒绝模型伪造来源、选股反证共享补充证据和逐股证据归属。
