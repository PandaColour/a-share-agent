# -*- coding: utf-8 -*-
"""
任务工作目录隔离（R-003-AC-04 / NO-004）。

唯一可写结果目录 = 任务 output_dir；共享快照只读打开。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable, Optional, Union

PathLike = Union[str, os.PathLike[str]]


class WorkspaceIsolationError(PermissionError):
    """路径越界或试图写只读快照。"""

    def __init__(self, message: str) -> None:
        self.error_code = "V2_WORKSPACE_ISOLATION"
        super().__init__(f"[{self.error_code}] {message}")


def resolve_path(path: PathLike) -> Path:
    return Path(path).expanduser().resolve()


def ensure_task_workspace(output_dir: PathLike) -> Path:
    """创建并返回任务可写结果目录。"""
    root = resolve_path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    return root


def is_within(child: PathLike, parent: PathLike) -> bool:
    child_r = resolve_path(child)
    parent_r = resolve_path(parent)
    try:
        child_r.relative_to(parent_r)
        return True
    except ValueError:
        return False


def assert_writable_under_task(
    target: PathLike,
    output_dir: PathLike,
    *,
    forbidden_roots: Optional[Iterable[PathLike]] = None,
) -> Path:
    """
    写路径必须落在本任务 output_dir 内，且不得落入禁止根（如源码树）。
    """
    target_r = resolve_path(target)
    output_r = resolve_path(output_dir)
    if not is_within(target_r, output_r):
        raise WorkspaceIsolationError(
            f"write path escapes task output_dir: {target_r} not under {output_r}"
        )
    for forbidden in forbidden_roots or ():
        forbidden_r = resolve_path(forbidden)
        if is_within(target_r, forbidden_r) and not is_within(output_r, forbidden_r):
            # 仅当 output_dir 本身不在 forbidden 内时拦截「写到源码树」
            raise WorkspaceIsolationError(
                f"write path under forbidden root: {target_r} within {forbidden_r}"
            )
        if target_r == forbidden_r or (
            is_within(target_r, forbidden_r) and not is_within(forbidden_r, output_r)
        ):
            # 目标在源码树内且 output 不包含该源码路径作为合法子树时拒绝
            if not is_within(target_r, output_r):
                raise WorkspaceIsolationError(
                    f"refusing write into forbidden tree: {target_r}"
                )
    return target_r


def open_snapshot_readonly(snapshot_path: PathLike) -> bytes:
    """以只读方式读取共享快照；调用方不得用写模式打开。"""
    path = resolve_path(snapshot_path)
    if not path.is_file():
        raise FileNotFoundError(f"snapshot not found: {path}")
    # 显式 rb，不创建、不 truncate
    with path.open("rb") as handle:
        return handle.read()


def assert_snapshot_unchanged(snapshot_path: PathLike, expected_digest: str) -> None:
    import hashlib

    data = open_snapshot_readonly(snapshot_path)
    digest = hashlib.sha256(data).hexdigest()
    if digest != expected_digest:
        raise WorkspaceIsolationError(
            f"snapshot mutated: expected {expected_digest}, got {digest}"
        )


def build_task_env(
    base_env: Optional[dict[str, str]],
    *,
    backend: str,
    credentials: Optional[dict[str, str]] = None,
) -> dict[str, str]:
    """
    仅注入该 backend 所需凭据环境变量；其余密钥不进入子进程 env。
    """
    env = dict(base_env or os.environ)
    creds = credentials or {}
    # 先剥离常见密钥，再按需注入假值
    for key in list(env.keys()):
        upper = key.upper()
        if any(
            token in upper
            for token in ("TOKEN", "API_KEY", "SECRET", "PASSWORD", "CREDENTIAL")
        ):
            env.pop(key, None)

    allow_map = {
        "codex": ("CODEX_API_KEY", "OPENAI_API_KEY"),
        "claude": ("ANTHROPIC_API_KEY", "CLAUDE_API_KEY"),
        "dsh": ("DEEPSEEK_API_KEY",),
    }
    allowed = allow_map.get(backend, ())
    for key, value in creds.items():
        if key in allowed:
            env[key] = value
    if backend == "dsh":
        env["DSH_PERMISSION_MODE"] = "workspace-write"
    return env
