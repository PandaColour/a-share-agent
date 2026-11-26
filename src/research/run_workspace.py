"""Date-organized run artifacts, rendered before collecting base information."""
from datetime import datetime
import json
import threading
from pathlib import Path
from zoneinfo import ZoneInfo

from src.agents.skill_workspace import render_workspace
from src.utils.hold_stock_io import atomic_write_text

_ROOT_RENDER_LOCK = threading.Lock()


def create_run_workspace(root, task_id, *, as_of, mode):
    root = Path(root).resolve()
    day = datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()
    with _ROOT_RENDER_LOCK:
        render_workspace(root)
    work = root/day/'runs'/task_id
    render_workspace(work, startup_prompt=
        f'本次任务：{mode}\n研究日期：{as_of}\n运行日期：{day}\n'
        '先由 Python 采集 base/ 基础资料，再启动研究 Agent；Agent 可按需使用已安装的 Tushare skill。\n')
    manifest = {'task_id':task_id, 'as_of':as_of, 'mode':mode, 'run_date':day,
                'stage':'rendered', 'base_dir':str(work/'base')}
    atomic_write_text(work/'run_manifest.json', json.dumps(manifest, ensure_ascii=False, indent=2))
    return work


def save_base(work, name, value):
    path = Path(work)/'base'/name
    atomic_write_text(path, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))
    return path
