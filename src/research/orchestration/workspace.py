# -*- coding: utf-8 -*-
"""任务目录分配：{workspace}/tasks/{task_id}/{role}/。"""

from __future__ import annotations

from pathlib import Path
from typing import Union

from src.research.orchestration.types import ORCHESTRATOR_DIR_NAME, TASKS_DIR_NAME

PathLike = Union[str, Path]


def resolve_workspace_root(workspace_root: PathLike) -> Path:
    root = Path(workspace_root).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def allocate_node_workdir(
    workspace_root: PathLike,
    *,
    task_id: str,
    role: str,
) -> Path:
    """
    为节点分配独立可写目录。

    布局对齐 SRC-001 §5.2 / 分析 F1：tasks/{task_id}/{role}/
    """
    if not task_id or not str(task_id).strip():
        raise ValueError("task_id must be non-empty")
    if not role or not str(role).strip():
        raise ValueError("role must be non-empty")
    root = resolve_workspace_root(workspace_root)
    path = root / TASKS_DIR_NAME / str(task_id) / str(role)
    path.mkdir(parents=True, exist_ok=True)
    return path.resolve()


def orchestrator_store_path(workspace_root: PathLike, run_id: str) -> Path:
    """默认 SQLite 路径：{workspace}/_orchestrator/{run_id}.sqlite。"""
    root = resolve_workspace_root(workspace_root)
    store_dir = root / ORCHESTRATOR_DIR_NAME
    store_dir.mkdir(parents=True, exist_ok=True)
    safe_id = str(run_id).replace("/", "_").replace("\\", "_")
    return (store_dir / f"{safe_id}.sqlite").resolve()
