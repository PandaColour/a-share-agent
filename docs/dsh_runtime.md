# DSH 研究任务启动

本项目使用已安装的官方 `@deepseek-ai/dsh-headless` runner。`config/dsh/research.patch.yml` 仅在项目进程启动时启用官方 startup/runner、禁用 headless profile 中的 cmd-starter 两个入口，不修改用户全局 profile 或插件源码。

官方命令使用 `--json`，恢复会话使用 `--session-id`。继续由 AgentRuntime 从 temp/prompt 读取真实输入，在配置输出目录运行，使用 workspace-write，不设置 Agent 超时。现有大输入分段读取机制仍保留。

2026-11-30 本机官方版本 0.2.2-rc.5；cmd-starter 0.2.0 面向早期 0.2.1-rc.2 接口。已实证两个兼容问题：

- cmd-starter 禁用 headless-startup，但官方 sandbox-policy 仍依赖 headlessStartup，导致本地文件和命令工具不加载。
- 恢复工具后，插件调用 `subagents.waitForChildren()` 报错退出；当前官方使用 `waitForTreeWork()`。即使模型已完成任务，也没有最终成功事件。

官方已具备精确 Session 恢复、JSON 流、stdin、权限预设和附加目录参数。cmd-starter 的额外 CLI 能力是别名、继续最近会话、临时追加系统提示词及模型参数快捷覆盖；这些暂不被本项目依赖。
