# -*- coding: utf-8 -*-
"""
编排层类型与端口（CAP-05 / R-005）。

节点生命周期状态为本项本地枚举（含 INTERRUPTED），与 R-001 AgentResultStatus
通过映射层对齐；不复制平行业务 Schema。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping, Optional, Protocol, Sequence, runtime_checkable

from src.research.contracts.constants import AgentResultStatus

SCHEMA_VERSION = 1
DEFAULT_MAX_CONCURRENCY = 2
DEFAULT_MAX_RETRIES = 1
DEFAULT_TIMEOUT_SEC = None

ORCHESTRATOR_DIR_NAME = "_orchestrator"
TASKS_DIR_NAME = "tasks"


class NodeStatus(str, Enum):
    """节点生命周期状态（schema 一等公民，含 INTERRUPTED）。"""

    PENDING = "PENDING"
    READY = "READY"
    RUNNING = "RUNNING"
    INTERRUPTED = "INTERRUPTED"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    TIMED_OUT = "TIMED_OUT"
    CANCELLED = "CANCELLED"
    SKIPPED_BLOCKED = "SKIPPED_BLOCKED"


class RunStatus(str, Enum):
    """一次编排运行的聚合状态。"""

    PENDING = "PENDING"
    RUNNING = "RUNNING"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    PARTIAL = "PARTIAL"


TERMINAL_NODE_STATUSES = frozenset(
    {
        NodeStatus.SUCCESS,
        NodeStatus.FAILED,
        NodeStatus.TIMED_OUT,
        NodeStatus.CANCELLED,
        NodeStatus.SKIPPED_BLOCKED,
    }
)

SUCCESS_DEPENDENCY_STATUSES = frozenset({NodeStatus.SUCCESS})


def map_agent_result_to_node_status(status: AgentResultStatus | str) -> NodeStatus:
    """将 R-001 AgentResultStatus 映射为本项节点状态。"""
    value = status.value if isinstance(status, AgentResultStatus) else str(status)
    mapping = {
        AgentResultStatus.SUCCESS.value: NodeStatus.SUCCESS,
        AgentResultStatus.FAILURE.value: NodeStatus.FAILED,
        AgentResultStatus.TIMEOUT.value: NodeStatus.TIMED_OUT,
        AgentResultStatus.CANCELLED.value: NodeStatus.CANCELLED,
    }
    return mapping.get(value, NodeStatus.FAILED)


@dataclass(frozen=True)
class DagNodeSpec:
    """声明式 DAG 节点。"""

    node_id: str
    role: str
    depends_on: Sequence[str] = field(default_factory=tuple)
    max_retries: int = DEFAULT_MAX_RETRIES
    timeout_sec: Optional[float] = DEFAULT_TIMEOUT_SEC
    idempotency_product_kind: str = "default"
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "depends_on", tuple(self.depends_on or ()))
        object.__setattr__(self, "metadata", dict(self.metadata or {}))


@dataclass(frozen=True)
class NodeExecutionContext:
    """注入 Runtime 的节点执行上下文。"""

    run_id: str
    node_id: str
    role: str
    task_id: str
    snapshot_id: str
    work_dir: str
    attempt: int
    timeout_sec: Optional[float]
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class NodeExecutionResult:
    """Runtime 回填结果；编排据此迁移状态。"""

    status: NodeStatus
    result_ref: Optional[str] = None
    error: Optional[str] = None
    runtime_meta: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        status = (
            self.status
            if isinstance(self.status, NodeStatus)
            else NodeStatus(str(self.status))
        )
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "runtime_meta", dict(self.runtime_meta or {}))


@runtime_checkable
class OrchestratorRuntime(Protocol):
    """编排层 Runtime 端口（对齐 CAP-03 execute/cancel 语义）。"""

    async def execute(self, ctx: NodeExecutionContext) -> NodeExecutionResult:
        """执行节点；同步 Adapter 由实现方用 to_thread 桥接。"""
        ...

    async def cancel(self, node_id: str) -> bool:
        """取消进行中的节点执行。"""
        ...


@runtime_checkable
class IdempotentSink(Protocol):
    """业务产物幂等守卫端口（真实仓库由 R-007/012 接入）。"""

    def commit(self, key: str, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        """首次写入并返回记录；同 key 重复调用跳过副作用并返回已有记录。"""
        ...

    def write_count(self, key: str) -> int:
        """返回该 key 实际副作用写入次数（验收用）。"""
        ...
