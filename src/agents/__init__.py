"""Public API for conversational coding agents and V2 safe runtime."""

from __future__ import annotations

from typing import Any

from .agent import Agent
from .permissions import CAPABILITY_MATRIX, AgentPermissionConfig, PermissionProfile
from .runtime import AgentRuntime, RuntimeOptions

__all__ = [
    "Agent",
    "AgentRuntime",
    "RuntimeOptions",
    "AgentPermissionConfig",
    "PermissionProfile",
    "CAPABILITY_MATRIX",
    "DeepSeekAdapter",
    "DeepSeekConfig",
    "DEEPSEEK_CAPABILITY_MATRIX",
    "describe_deepseek_capabilities",
    "load_deepseek_config",
]


def __getattr__(name: str) -> Any:
    """Lazy DeepSeek exports — avoid agents↔research circular import via contracts adapters."""
    if name in {
        "DeepSeekAdapter",
        "DeepSeekConfig",
        "DEEPSEEK_CAPABILITY_MATRIX",
        "describe_deepseek_capabilities",
        "load_deepseek_config",
    }:
        from . import deepseek as _deepseek

        return getattr(_deepseek, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
