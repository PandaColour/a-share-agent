# 每天 05:00 启动应用

macOS 用户级 LaunchAgent `com.panda.a-share-agent.start` 每天本机时间 05:00 调用项目 `start_win.sh`。当前本机为中国标准时间 UTC+8。不传自动分析参数，应用内 06:15 分析定时不变。

启动脚本使用 pgrep 检查本项目绝对入口路径对应的 Python 进程：存在则退出成功，不再创建应用或 caffeinate；不存在才后台启动。进程查询失败时退出报错，避免把查询失败当作没有进程。不写 PID 文件。此为启动前简单检查，不是跨进程原子锁。

安装或更新：

```sh
.venv/bin/python scripts/install_start_win_schedule.py
```

配置写入 `~/Library/LaunchAgents/com.panda.a-share-agent.start.plist`，安装器加载 GUI 登录会话。配置 AbandonProcessGroup，保证启动脚本返回后 launchd 不清理其后台应用；不设 KeepAlive，手动退出后只在下一次定时启动。

日志：`logs/start_win_schedule.log`、`logs/start_win_schedule.error.log`；应用日志仍为 `logs/win_main.log`。

生效条件：用户已登录，电脑在开机状态；锁屏不影响。该配置不会开机或主动唤醒睡眠中的电脑，睡眠期间错过的日历事件由 macOS 在唤醒后补执行。

验证：sh/bash 隔离进程测试验证首次启动、终端关闭后存活和重复启动跳过；配置通过 plutil 校验。实际 LaunchAgent 触发测试识别现有 PID 99211，成功跳过，错误日志为空。
