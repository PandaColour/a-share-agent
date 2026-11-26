# -*- coding: utf-8 -*-
"""
将 R-003 同步 AgentRuntime 桥接到编排异步端口（CAP-03 消费）。

单元测试默认使用 FakeRuntime；本适配器供组合根 / 集成注入真实 Runtime。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Optional
from uuid import uuid4

from src.agents.runtime import AgentRuntime
from src.research.contracts.task import AgentTask
from src.research.orchestration.types import (
    NodeExecutionContext,
    NodeExecutionResult,
    NodeStatus,
    map_agent_result_to_node_status,
)


@dataclass
class _ActiveExecution:
    task_id: str
    worker: asyncio.Task


class AgentRuntimeAdapter:
    """OrchestratorRuntime ← AgentRuntime（asyncio.to_thread）。"""

    def __init__(
        self,
        runtime: AgentRuntime,
        *,
        message: str = "research node",
        system_prompt: Optional[str] = None,
        as_of: Optional[str] = None,
    ) -> None:
        self.runtime = runtime
        self.message = message
        self.system_prompt = system_prompt
        self.as_of = as_of or datetime.now(timezone.utc).isoformat()
        self._active: dict[str, _ActiveExecution] = {}

    async def execute(self, ctx: NodeExecutionContext) -> NodeExecutionResult:
        if ctx.node_id in self._active:
            raise ValueError(f"Node already executing in this adapter: {ctx.node_id}")
        task = AgentTask(
            task_id=f"{ctx.run_id}:{ctx.task_id}:{ctx.node_id}:{uuid4().hex}",
            role=ctx.role,
            as_of=self.as_of,
            snapshot_id=ctx.snapshot_id,
            output_dir=ctx.work_dir,
            agent_type=(ctx.metadata or {}).get("agent_type"),
            timeout_seconds=None,
            metadata={"node_id": ctx.node_id, "attempt": ctx.attempt},
        )

        def _call() -> Any:
            return self.runtime.execute(
                task,
                message=self.message,
                system_prompt=self.system_prompt,
            )

        worker = asyncio.create_task(asyncio.to_thread(_call))
        active = _ActiveExecution(task.task_id, worker)
        self._active[ctx.node_id] = active

        def _finished(_worker):
            if self._active.get(ctx.node_id) is active:
                self._active.pop(ctx.node_id, None)

        worker.add_done_callback(_finished)
        try:
            # Cancelling the awaiting coroutine does not stop a to_thread worker.
            # Keep its handle until the actual synchronous execution has ended.
            result = await asyncio.shield(worker)
        except asyncio.CancelledError:
            await self.cancel(ctx.node_id)
            await asyncio.shield(worker)
            raise
        status = map_agent_result_to_node_status(result.status)
        meta: Mapping[str, Any] = {
            "session_id": result.session_id,
            "exit_code": result.returncode,
            "model": (result.payload or {}).get("model") if result.payload else None,
            "cli_version": (result.payload or {}).get("cli_version")
            if result.payload
            else None,
            "log_ref": f"{ctx.work_dir}/execution.log",
        }
        return NodeExecutionResult(
            status=status,
            result_ref=result.payload_ref,
            error=result.error_message,
            runtime_meta=dict(meta),
        )

    async def cancel(self, node_id: str) -> bool:
        active = self._active.get(node_id)
        if active is None:
            return False
        # execute() may be queued in the thread pool or still preparing its
        # workspace. Retry registration races; this is not an execution deadline.
        while not active.worker.done():
            if await asyncio.to_thread(self.runtime.cancel, active.task_id):
                return True
            await asyncio.sleep(0.01)
        return False
