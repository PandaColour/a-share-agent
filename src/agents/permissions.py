# -*- coding: utf-8 -*-
"""
V2 CLI 权限策略（CAP-03 / R-003-AC-05）。

默认最小权限；显式配置才升高权限；永不开放交易/资金工具。
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Mapping, Optional, Sequence

from ._cli import executable_name

# 能力矩阵：研究写结果，不含交易/资金（NO-003）
# deepseek 为 HTTP API 后端（R-004），非 CLI Harness
CAPABILITY_MATRIX: dict[str, Any] = {
    "backends": ("codex", "claude", "cursor", "deepseek"),
    "supports_execute": True,
    "supports_cancel": True,
    "supports_resume": True,
    "supports_structured_result": True,
    "tools": ("workspace_read", "workspace_write"),
    "trading_tools": (),
    "funds_tools": (),
    "deepseek_cli_session_resume": "unsupported",
    "deepseek_workspace_file_harness": "unsupported",
}

FORBIDDEN_ELEVATION_KEYS = frozenset(
    {
        "danger-full-access",
        "dangerously-bypass-approvals-and-sandbox",
        "bypassPermissions",
        "dangerously-skip-permissions",
        "--force",
        "--yolo",
    }
)


@dataclass(frozen=True)
class PermissionProfile:
    """一次执行的权限快照；重试/恢复必须复用同一 profile。"""

    backend: str
    elevated: bool = False
    sandbox_mode: str = ""
    permission_mode: str = ""
    allow_force: bool = False
    profile_id: str = "v2-safe-default"
    notes: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "backend": self.backend,
            "elevated": self.elevated,
            "sandbox_mode": self.sandbox_mode,
            "permission_mode": self.permission_mode,
            "allow_force": self.allow_force,
            "profile_id": self.profile_id,
            "notes": list(self.notes),
            "trading_tools": list(CAPABILITY_MATRIX["trading_tools"]),
        }


@dataclass(frozen=True)
class AgentPermissionConfig:
    """来自 v2_research.agents.* 的显式授权开关（可选扩展键）。"""

    allow_danger_full_access: bool = False
    allow_bypass_permissions: bool = False
    allow_force: bool = False
    max_retries: int = 1
    default_timeout_seconds: int = 300

    @classmethod
    def from_mapping(cls, raw: Optional[Mapping[str, Any]]) -> "AgentPermissionConfig":
        data = dict(raw or {})
        agents = data.get("agents") if isinstance(data.get("agents"), Mapping) else data
        agents = agents if isinstance(agents, Mapping) else {}
        codex = agents.get("codex") if isinstance(agents.get("codex"), Mapping) else {}
        claude = agents.get("claude") if isinstance(agents.get("claude"), Mapping) else {}
        cursor = agents.get("cursor") if isinstance(agents.get("cursor"), Mapping) else {}
        return cls(
            allow_danger_full_access=bool(
                codex.get("allow_danger_full_access", False)
            ),
            allow_bypass_permissions=bool(
                claude.get("allow_bypass_permissions", False)
                or claude.get("allow_dangerously_skip_permissions", False)
            ),
            allow_force=bool(cursor.get("allow_force", False)),
            max_retries=int(agents.get("max_retries", data.get("max_retries", 1)) or 1),
            default_timeout_seconds=int(
                data.get("timeout_seconds", agents.get("timeout_seconds", 300)) or 300
            ),
        )


class PermissionDeniedError(PermissionError):
    """调用方请求高权限但配置未授权（fail-closed）。"""

    def __init__(self, message: str) -> None:
        self.error_code = "V2_PERMISSION_DENIED"
        super().__init__(f"[{self.error_code}] {message}")


def resolve_backend(agent_type: Optional[str]) -> str:
    backend = (agent_type or "").strip().lower()
    if backend not in CAPABILITY_MATRIX["backends"]:
        raise ValueError(
            f"Unknown backend '{agent_type}'. "
            f"Available: {list(CAPABILITY_MATRIX['backends'])}"
        )
    return backend


def build_permission_profile(
    backend: str,
    *,
    config: AgentPermissionConfig,
    request_elevated: bool = False,
) -> PermissionProfile:
    """
    构造 V2 权限快照。

    - 默认：Codex workspace-write / Claude default / Cursor sandbox enabled 且无 --force
    - request_elevated 且配置未授权 → fail-closed
    """
    backend = resolve_backend(backend)
    if backend == "deepseek":
        if request_elevated:
            raise PermissionDeniedError(
                "deepseek API backend does not support elevated CLI permissions"
            )
        return PermissionProfile(
            backend=backend,
            elevated=False,
            profile_id="v2-deepseek-api",
            notes=("R-004: Chat Completions API; no CLI harness",),
        )

    if request_elevated:
        allowed = {
            "codex": config.allow_danger_full_access,
            "claude": config.allow_bypass_permissions,
            "cursor": config.allow_force,
        }[backend]
        if not allowed:
            raise PermissionDeniedError(
                f"elevated permission requested for {backend} but not authorized in config"
            )

    if backend == "codex":
        if request_elevated and config.allow_danger_full_access:
            return PermissionProfile(
                backend=backend,
                elevated=True,
                sandbox_mode="danger-full-access",
                profile_id="v2-elevated-codex",
                notes=("explicit allow_danger_full_access",),
            )
        return PermissionProfile(
            backend=backend,
            elevated=False,
            sandbox_mode="workspace-write",
            profile_id="v2-safe-codex",
            notes=("DEC-01: workspace-write default",),
        )

    if backend == "claude":
        if request_elevated and config.allow_bypass_permissions:
            return PermissionProfile(
                backend=backend,
                elevated=True,
                permission_mode="bypassPermissions",
                profile_id="v2-elevated-claude",
                notes=("explicit allow_bypass_permissions",),
            )
        return PermissionProfile(
            backend=backend,
            elevated=False,
            permission_mode="default",
            profile_id="v2-safe-claude",
            notes=("DEC-02: permission-mode default",),
        )

    # cursor
    if request_elevated and config.allow_force:
        return PermissionProfile(
            backend=backend,
            elevated=True,
            sandbox_mode="enabled",
            allow_force=True,
            profile_id="v2-elevated-cursor",
            notes=("explicit allow_force; trading still forbidden",),
        )
    return PermissionProfile(
        backend=backend,
        elevated=False,
        sandbox_mode="enabled",
        allow_force=False,
        profile_id="v2-safe-cursor",
        notes=("DEC-03: omit --force; sandbox enabled",),
    )


def build_v2_command(
    profile: PermissionProfile,
    *,
    session_id: Optional[str] = None,
    binary: Optional[str] = None,
    add_dirs: Optional[Sequence[str]] = None,
) -> list[str]:
    """按权限快照组装 argv（不含最终 prompt / stdin 标记）。"""
    backend = profile.backend
    add_dirs = list(add_dirs or [])
    if backend == "deepseek":
        raise ValueError("deepseek uses HTTP Chat Completions; no CLI argv")

    if backend == "codex":
        if session_id:
            # resume 路径同样不滑回 danger-full-access
            cmd = [
                binary or executable_name("codex"),
                "exec",
                "resume",
                "--json",
                session_id,
            ]
            return cmd
        cmd = [
            binary or executable_name("codex"),
            "exec",
            "-c",
            "shell_environment_policy.inherit=all",
            "--sandbox",
            profile.sandbox_mode or "workspace-write",
            "--json",
        ]
        for directory in add_dirs:
            cmd.extend(["--add-dir", directory])
        return cmd

    if backend == "claude":
        cmd = [
            binary or executable_name("claude"),
            "--permission-mode",
            profile.permission_mode or "default",
            "--output-format=stream-json",
            "--verbose",
        ]
        if session_id:
            cmd.extend(["--resume", session_id])
        for directory in add_dirs:
            cmd.extend(["--add-dir", directory])
        return cmd

    # cursor / agent CLI
    cmd = [
        binary or executable_name("agent"),
        "-p",
        "--output-format",
        "stream-json",
        "--stream-partial-output",
        "--sandbox",
        profile.sandbox_mode or "enabled",
    ]
    if profile.allow_force:
        cmd.insert(2, "--force")
    if session_id:
        cmd.extend(["--resume", session_id])
    return cmd


def assert_command_respects_profile(cmd: Sequence[str], profile: PermissionProfile) -> None:
    """测试/自检用：默认 profile 不得含高权限旗标。"""
    joined = " ".join(cmd)
    if profile.elevated:
        return
    for token in FORBIDDEN_ELEVATION_KEYS:
        if token in joined:
            # workspace-write 含 write 字样但不在禁止集；danger-full-access 在集内
            if token == "danger-full-access" and "danger-full-access" in joined:
                raise AssertionError(f"safe profile leaked elevated flag: {token}")
            if token != "danger-full-access" and token in joined:
                raise AssertionError(f"safe profile leaked elevated flag: {token}")


def clone_profile(profile: PermissionProfile) -> PermissionProfile:
    """重试时复用同一策略对象语义。"""
    return replace(profile)
