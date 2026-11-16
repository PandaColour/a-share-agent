# -*- coding: utf-8 -*-
"""
将 R-003 同步 AgentRuntime 桥接到编排异步端口（CAP-03 消费）。

单元测试默认使用 FakeRuntime；本适配器供组合根 / 集成注入真实 Runtime。
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Mapping, Optional

from src.agents.runtime import AgentRuntime
from src.research.contracts.task import AgentTask
from src.research.orchestration.types import (
    NodeExecutionContext,
    NodeExecutionResult,
    NodeStatus,
    map_agent_result_to_node_status,
)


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

    async def execute(self, ctx: NodeExecutionContext) -> NodeExecutionResult:
        task = AgentTask(
            task_id=ctx.task_id,
            role=ctx.role,
            as_of=self.as_of,
            snapshot_id=ctx.snapshot_id,
            output_dir=ctx.work_dir,
            agent_type=(ctx.metadata or {}).get("agent_type"),
            timeout_seconds=int(ctx.timeout_sec) if ctx.timeout_sec else None,
            metadata={"node_id": ctx.node_id, "attempt": ctx.attempt},
        )

        def _call() -> Any:
            return self.runtime.execute(
                task,
                message=self.message,
                system_prompt=self.system_prompt,
            )

        result = await asyncio.to_thread(_call)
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
        # AgentRuntime.cancel 按 task_id；编排将 node 执行绑定到 task_id 时由组合根约定。
        # 此处按 node_id 透传，调用方可用 metadata 对齐。
        return await asyncio.to_thread(self.runtime.cancel, node_id)
