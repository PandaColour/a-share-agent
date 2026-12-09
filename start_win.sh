#!/bin/sh
set -eu

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PYTHON_BIN="${PYTHON_BIN:-$SCRIPT_DIR/.venv/bin/python}"

cd "$SCRIPT_DIR"

# 匹配本项目的 Python 入口，避免其他 Python 任务或 pgrep 自身被误认。
ENTRY_PATTERN=$(printf '%s' "$SCRIPT_DIR/win_main.py" | sed 's/[][\\.^$*+?(){}|]/\\&/g')
APP_PATTERN="^[^[:space:]]*[Pp]ython[^[:space:]]*[[:space:]]+(-u[[:space:]]+)?${ENTRY_PATTERN}([[:space:]]|$)"
if EXISTING_PIDS=$(pgrep -f "$APP_PATTERN"); then
    printf '应用已运行，PID：%s；跳过重复启动。\n' "$EXISTING_PIDS"
    exit 0
else
    CHECK_STATUS=$?
    if [ "$CHECK_STATUS" -ne 1 ]; then
        printf '无法检查应用进程，停止启动以避免重复进程。\n' >&2
        exit 1
    fi
fi

if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
    printf '找不到 Python：%s\n' "$PYTHON_BIN" >&2
    exit 1
fi

mkdir -p "$SCRIPT_DIR/logs"
LOG_FILE="$SCRIPT_DIR/logs/win_main.log"

# 脱离终端输入输出，并忽略终端关闭时发送的 SIGHUP。
nohup "$PYTHON_BIN" -u "$SCRIPT_DIR/win_main.py" "$@" </dev/null >>"$LOG_FILE" 2>&1 &
APP_PID=$!

if command -v caffeinate >/dev/null 2>&1; then
    # 允许锁屏/熄屏；应用退出后自动释放防睡眠断言（-s 仅在接电时生效）。
    nohup caffeinate -is -w "$APP_PID" </dev/null >>"$LOG_FILE" 2>&1 &
fi

printf '已提交后台启动，PID：%s\n日志：%s\n停止命令：kill %s\n' "$APP_PID" "$LOG_FILE" "$APP_PID"
