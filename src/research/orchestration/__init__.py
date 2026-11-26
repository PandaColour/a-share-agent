# -*- coding: utf-8 -*-
"""
CAP-05：Durable DAG 编排与任务恢复（R-005）。

Python 为唯一调度者；Runtime / 快照 / 配置经端口注入。
"""

from src.research.orchestration.dag import DagDefinition, DagValidationError, build_dag
from src.research.orchestration.idempotency import (
    FileIdempotentSink,
    MemoryIdempotentSink,
    make_idempotency_key,
)
from src.research.orchestration.orchestrator import DurableOrchestrator, OrchestratorError
from src.research.orchestration.runtime_adapter import AgentRuntimeAdapter
from src.research.orchestration.state_store import (
    EventRecord,
    NodeRecord,
    RunRecord,
    SqliteTaskStateStore,
    TaskStateStore,
)
from src.research.orchestration.types import (
    DEFAULT_MAX_CONCURRENCY,
    SCHEMA_VERSION,
    DagNodeSpec,
    IdempotentSink,
    NodeExecutionContext,
    NodeExecutionResult,
    NodeStatus,
    OrchestratorRuntime,
    RunStatus,
    map_agent_result_to_node_status,
)
from src.research.orchestration.workspace import (
    allocate_node_workdir,
    orchestrator_store_path,
)
from src.research.orchestration.triggers import TriggerBinder, TriggerConfig, needs_conflict_review
from src.research.orchestration.trigger_state import TriggerStateStore
from src.research.orchestration.trigger_ports import (
    ConflictOpinionView,
    FixedClock,
    MemoryEventSource,
    MemoryEvidenceReviewPort,
    MemoryVolumePricePort,
    StaticSymbolPort,
    TriggerEvent,
    VolumePriceBar,
)

__all__ = [
    "SCHEMA_VERSION",
    "DEFAULT_MAX_CONCURRENCY",
    "NodeStatus",
    "RunStatus",
    "DagNodeSpec",
    "DagDefinition",
    "DagValidationError",
    "build_dag",
    "NodeExecutionContext",
    "NodeExecutionResult",
    "OrchestratorRuntime",
    "IdempotentSink",
    "map_agent_result_to_node_status",
    "TaskStateStore",
    "SqliteTaskStateStore",
    "NodeRecord",
    "RunRecord",
    "EventRecord",
    "allocate_node_workdir",
    "orchestrator_store_path",
    "make_idempotency_key",
    "MemoryIdempotentSink",
    "FileIdempotentSink",
    "DurableOrchestrator",
    "OrchestratorError",
    "AgentRuntimeAdapter",
    "TriggerBinder",
    "TriggerConfig",
    "TriggerStateStore",
    "needs_conflict_review",
    "FixedClock",
    "StaticSymbolPort",
    "MemoryEventSource",
    "MemoryVolumePricePort",
    "MemoryEvidenceReviewPort",
    "TriggerEvent",
    "VolumePriceBar",
    "ConflictOpinionView",
]
