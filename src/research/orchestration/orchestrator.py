# -*- coding: utf-8 -*-
"""
DurableOrchestrator：Python 独占 DAG 调度、并发闸门、持久化与恢复。

节点不得调度兄弟节点；同步 CAP-03 Adapter 经 asyncio.to_thread 执行。
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Dict, Mapping, Optional, Set

from src.research.orchestration.dag import DagDefinition, DagValidationError
from src.research.orchestration.idempotency import make_idempotency_key
from src.research.orchestration.state_store import (
    NodeRecord,
    RunRecord,
    SqliteTaskStateStore,
    TaskStateStore,
)
from src.research.orchestration.types import (
    DEFAULT_MAX_CONCURRENCY,
    IdempotentSink,
    NodeExecutionContext,
    NodeExecutionResult,
    NodeStatus,
    OrchestratorRuntime,
    RunStatus,
    SUCCESS_DEPENDENCY_STATUSES,
    TERMINAL_NODE_STATUSES,
)
from src.research.orchestration.workspace import (
    allocate_node_workdir,
    orchestrator_store_path,
    resolve_workspace_root,
)

logger = logging.getLogger(__name__)


class OrchestratorError(RuntimeError):
    def __init__(self, message: str, *, error_code: str = "ORCHESTRATOR_ERROR") -> None:
        self.error_code = error_code
        super().__init__(f"[{error_code}] {message}")


class DurableOrchestrator:
    """进程内 durable DAG 编排器。"""

    def __init__(
        self,
        runtime: OrchestratorRuntime,
        *,
        max_concurrency: int = DEFAULT_MAX_CONCURRENCY,
        state_store: Optional[TaskStateStore] = None,
        idempotent_sink: Optional[IdempotentSink] = None,
    ) -> None:
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be >= 1")
        self.runtime = runtime
        self.max_concurrency = int(max_concurrency)
        self.state_store = state_store
        self.idempotent_sink = idempotent_sink
        self._cancel_runs: Set[str] = set()
        self._active_executes: Dict[str, Set[str]] = {}
        self._peak_running: Dict[str, int] = {}
        self._lock = asyncio.Lock()

    @property
    def peak_running(self) -> Mapping[str, int]:
        return dict(self._peak_running)

    def active_execute_count(self, run_id: str, node_id: str) -> int:
        return 1 if node_id in self._active_executes.get(run_id, set()) else 0

    async def run(
        self,
        dag: DagDefinition,
        *,
        run_id: str,
        snapshot_id: str,
        workspace_root: str,
        task_id: str,
    ) -> RunRecord:
        """启动新 run；拒绝环/未知依赖（DagDefinition 构造时已校验）。"""
        try:
            dag.validate()
        except DagValidationError:
            raise
        workspace = str(resolve_workspace_root(workspace_root))
        store = self._ensure_store(workspace, run_id)
        if store.get_run(run_id) is not None:
            raise OrchestratorError(
                f"run already exists: {run_id}", error_code="RUN_EXISTS"
            )
        now = time.time()
        nodes: list[NodeRecord] = []
        for spec in dag.nodes:
            work_dir = str(
                allocate_node_workdir(workspace, task_id=task_id, role=spec.role)
            )
            key = make_idempotency_key(
                run_id, spec.node_id, spec.idempotency_product_kind
            )
            initial = (
                NodeStatus.READY if not spec.depends_on else NodeStatus.PENDING
            )
            nodes.append(
                NodeRecord(
                    run_id=run_id,
                    node_id=spec.node_id,
                    role=spec.role,
                    depends_on=tuple(spec.depends_on),
                    status=initial,
                    attempt=0,
                    max_retries=int(spec.max_retries),
                    timeout_sec=spec.timeout_sec,
                    work_dir=work_dir,
                    idempotency_key=key,
                    updated_at=now,
                )
            )
        run = RunRecord(
            run_id=run_id,
            dag_id=dag.dag_id,
            snapshot_id=snapshot_id,
            workspace_root=workspace,
            task_id=task_id,
            status=RunStatus.RUNNING,
            created_at=now,
            updated_at=now,
            max_concurrency=self.max_concurrency,
        )
        store.create_run(run, nodes)
        return await self._drive(run_id, dag=dag)

    async def resume(self, run_id: str, *, dag: Optional[DagDefinition] = None) -> RunRecord:
        """
        断点续跑。

        D-05：落盘 RUNNING → INTERRUPTED → READY/FAILED（attempt+=1），禁止双执行。
        SUCCESS 节点不重跑。
        """
        store = self.state_store
        if store is None:
            raise OrchestratorError(
                "state_store required for resume", error_code="NO_STORE"
            )
        run = store.get_run(run_id)
        if run is None:
            raise OrchestratorError(f"unknown run: {run_id}", error_code="RUN_NOT_FOUND")
        self._cancel_runs.discard(run_id)
        for node in store.list_nodes(run_id):
            if node.status == NodeStatus.RUNNING:
                new_attempt = node.attempt + 1
                store.transition_node(
                    run_id,
                    node.node_id,
                    to_status=NodeStatus.INTERRUPTED,
                    detail={"reason": "process_interrupted"},
                )
                if new_attempt > node.max_retries:
                    store.transition_node(
                        run_id,
                        node.node_id,
                        to_status=NodeStatus.FAILED,
                        attempt=new_attempt,
                        error="interrupted and retries exhausted",
                        detail={"reason": "interrupted_retries_exhausted"},
                    )
                else:
                    store.transition_node(
                        run_id,
                        node.node_id,
                        to_status=NodeStatus.READY,
                        attempt=new_attempt,
                        detail={"reason": "interrupted_reschedule"},
                    )
        store.update_run_status(run_id, RunStatus.RUNNING)
        return await self._drive(run_id, dag=dag)

    async def cancel(self, run_id: str, node_id: Optional[str] = None) -> None:
        """取消整个 run 或单个节点。"""
        self._cancel_runs.add(run_id)
        store = self._require_store()
        targets = []
        if node_id:
            targets = [node_id]
        else:
            targets = [
                n.node_id
                for n in store.list_nodes(run_id)
                if n.status in {NodeStatus.RUNNING, NodeStatus.READY, NodeStatus.PENDING}
            ]
        for nid in targets:
            try:
                await self.runtime.cancel(nid)
            except Exception as exc:  # noqa: BLE001 — 取消尽力而为
                logger.warning("runtime.cancel failed for %s: %s", nid, exc)
            node = store.get_node(run_id, nid)
            if node and node.status not in TERMINAL_NODE_STATUSES:
                store.transition_node(
                    run_id,
                    nid,
                    to_status=NodeStatus.CANCELLED,
                    error="cancelled",
                    detail={"reason": "cancel_requested"},
                )
        self._mark_blocked_successors(run_id)
        store.update_run_status(run_id, RunStatus.CANCELLED)

    def get_nodes(self, run_id: str) -> list[NodeRecord]:
        return self._require_store().list_nodes(run_id)

    def get_events(self, run_id: str, node_id: Optional[str] = None):
        return self._require_store().list_events(run_id, node_id=node_id)

    def _ensure_store(self, workspace: str, run_id: str) -> TaskStateStore:
        if self.state_store is None:
            path = orchestrator_store_path(workspace, run_id)
            self.state_store = SqliteTaskStateStore(path)
        return self.state_store

    def _require_store(self) -> TaskStateStore:
        if self.state_store is None:
            raise OrchestratorError("state_store not initialized", error_code="NO_STORE")
        return self.state_store

    async def _drive(
        self, run_id: str, *, dag: Optional[DagDefinition] = None
    ) -> RunRecord:
        store = self._require_store()
        run = store.get_run(run_id)
        if run is None:
            raise OrchestratorError(f"unknown run: {run_id}", error_code="RUN_NOT_FOUND")
        sem = asyncio.Semaphore(self.max_concurrency)
        self._active_executes.setdefault(run_id, set())
        self._peak_running.setdefault(run_id, 0)
        in_flight: Set[asyncio.Task[Any]] = set()

        while True:
            if run_id in self._cancel_runs:
                break
            self._promote_ready(run_id)
            self._mark_blocked_successors(run_id)
            nodes = store.list_nodes(run_id)
            ready = [n for n in nodes if n.status == NodeStatus.READY]
            pendingish = [
                n
                for n in nodes
                if n.status
                in {
                    NodeStatus.PENDING,
                    NodeStatus.READY,
                    NodeStatus.RUNNING,
                    NodeStatus.INTERRUPTED,
                }
            ]
            if not pendingish and not in_flight:
                break

            slots = max(0, self.max_concurrency - len(in_flight))
            scheduled = 0
            for node in ready[:slots]:
                if run_id in self._cancel_runs:
                    break
                store.transition_node(
                    run_id,
                    node.node_id,
                    to_status=NodeStatus.RUNNING,
                    detail={"reason": "schedule"},
                )
                task = asyncio.create_task(
                    self._execute_node(run_id, node.node_id, run.snapshot_id, sem)
                )
                in_flight.add(task)
                scheduled += 1

            if in_flight:
                done, _pending = await asyncio.wait(
                    in_flight, return_when=asyncio.FIRST_COMPLETED
                )
                for task in done:
                    in_flight.discard(task)
                    try:
                        task.result()
                    except Exception as exc:  # noqa: BLE001
                        logger.exception("node task crashed: %s", exc)
                continue

            if pendingish and not scheduled:
                # 仅剩被阻塞的 PENDING：标记后退出
                self._mark_blocked_successors(run_id)
                nodes = store.list_nodes(run_id)
                if not any(
                    n.status in {NodeStatus.READY, NodeStatus.RUNNING}
                    for n in nodes
                ):
                    break
                await asyncio.sleep(0.01)
                continue
            break

        if in_flight:
            await asyncio.gather(*in_flight, return_exceptions=True)

        return self._finalize_run(run_id)

    def _promote_ready(self, run_id: str) -> None:
        store = self._require_store()
        nodes = {n.node_id: n for n in store.list_nodes(run_id)}
        for node in list(nodes.values()):
            if node.status != NodeStatus.PENDING:
                continue
            deps_ok = True
            for dep in node.depends_on:
                dep_node = nodes.get(dep)
                if dep_node is None or dep_node.status not in SUCCESS_DEPENDENCY_STATUSES:
                    deps_ok = False
                    break
            if deps_ok:
                store.transition_node(
                    run_id,
                    node.node_id,
                    to_status=NodeStatus.READY,
                    detail={"reason": "dependencies_satisfied"},
                )

    def _mark_blocked_successors(self, run_id: str) -> None:
        store = self._require_store()
        nodes = {n.node_id: n for n in store.list_nodes(run_id)}
        failed_like = {
            NodeStatus.FAILED,
            NodeStatus.TIMED_OUT,
            NodeStatus.CANCELLED,
            NodeStatus.SKIPPED_BLOCKED,
        }
        changed = True
        while changed:
            changed = False
            nodes = {n.node_id: n for n in store.list_nodes(run_id)}
            for node in list(nodes.values()):
                if node.status in TERMINAL_NODE_STATUSES:
                    continue
                blocked = False
                for dep in node.depends_on:
                    dep_node = nodes.get(dep)
                    if dep_node is None:
                        blocked = True
                        break
                    if dep_node.status in failed_like:
                        blocked = True
                        break
                if blocked:
                    store.transition_node(
                        run_id,
                        node.node_id,
                        to_status=NodeStatus.SKIPPED_BLOCKED,
                        error="dependency not successful",
                        detail={"reason": "dependency_blocked"},
                    )
                    changed = True

    async def _execute_node(
        self,
        run_id: str,
        node_id: str,
        snapshot_id: str,
        sem: asyncio.Semaphore,
    ) -> None:
        async with sem:
            store = self._require_store()
            run = store.get_run(run_id)
            node = store.get_node(run_id, node_id)
            if run is None or node is None:
                return
            async with self._lock:
                active = self._active_executes.setdefault(run_id, set())
                if node_id in active:
                    # 禁止同一 node 并行双执行
                    return
                active.add(node_id)
                self._peak_running[run_id] = max(
                    self._peak_running.get(run_id, 0), len(active)
                )
            try:
                if run_id in self._cancel_runs:
                    store.transition_node(
                        run_id,
                        node_id,
                        to_status=NodeStatus.CANCELLED,
                        error="cancelled before execute",
                        detail={"reason": "cancel_before_execute"},
                    )
                    return
                ctx = NodeExecutionContext(
                    run_id=run_id,
                    node_id=node_id,
                    role=node.role,
                    task_id=run.task_id,
                    snapshot_id=snapshot_id,
                    work_dir=node.work_dir,
                    attempt=node.attempt,
                    timeout_sec=node.timeout_sec,
                    metadata={},
                )
                timeout = node.timeout_sec
                result: NodeExecutionResult
                try:
                    if timeout is not None and timeout > 0:
                        result = await asyncio.wait_for(
                            self.runtime.execute(ctx), timeout=float(timeout)
                        )
                    else:
                        result = await self.runtime.execute(ctx)
                except asyncio.TimeoutError:
                    try:
                        await self.runtime.cancel(node_id)
                    except Exception:  # noqa: BLE001
                        pass
                    result = NodeExecutionResult(
                        status=NodeStatus.TIMED_OUT,
                        error=f"timed out after {timeout}s",
                        runtime_meta={
                            "exit_code": None,
                            "log_ref": f"{node.work_dir}/timeout.log",
                        },
                    )
                except asyncio.CancelledError:
                    store.transition_node(
                        run_id,
                        node_id,
                        to_status=NodeStatus.CANCELLED,
                        error="cancelled",
                        detail={"reason": "task_cancelled"},
                    )
                    raise
                except Exception as exc:  # noqa: BLE001
                    result = NodeExecutionResult(
                        status=NodeStatus.FAILED,
                        error=str(exc),
                    )
                await self._apply_result(run_id, node_id, result)
            finally:
                async with self._lock:
                    self._active_executes.get(run_id, set()).discard(node_id)

    async def _apply_result(
        self, run_id: str, node_id: str, result: NodeExecutionResult
    ) -> None:
        store = self._require_store()
        node = store.get_node(run_id, node_id)
        if node is None:
            return
        status = result.status
        # 取消优先：避免 unblock 后 SUCCESS 覆盖 CANCELLED
        if status == NodeStatus.CANCELLED or run_id in self._cancel_runs:
            store.transition_node(
                run_id,
                node_id,
                to_status=NodeStatus.CANCELLED,
                error=result.error or "cancelled",
                runtime_meta=result.runtime_meta,
                detail={"reason": "execute_cancelled"},
            )
            return

        if status == NodeStatus.SUCCESS:
            result_ref = result.result_ref
            if self.idempotent_sink is not None:
                record = self.idempotent_sink.commit(
                    node.idempotency_key,
                    {
                        "run_id": run_id,
                        "node_id": node_id,
                        "result_ref": result_ref,
                        "runtime_meta": dict(result.runtime_meta),
                    },
                )
                result_ref = str(record.get("result_ref") or result_ref or "")
            store.transition_node(
                run_id,
                node_id,
                to_status=NodeStatus.SUCCESS,
                result_ref=result_ref,
                error=None,
                runtime_meta=result.runtime_meta,
                detail={"reason": "execute_success"},
            )
            return

        # 超时 / 失败：有限重试
        retryable = status in {NodeStatus.TIMED_OUT, NodeStatus.FAILED}
        if retryable and node.attempt < node.max_retries:
            store.transition_node(
                run_id,
                node_id,
                to_status=status,
                error=result.error,
                runtime_meta=result.runtime_meta,
                detail={"reason": "attempt_failed_will_retry"},
            )
            store.transition_node(
                run_id,
                node_id,
                to_status=NodeStatus.READY,
                attempt=node.attempt + 1,
                detail={"reason": "retry_scheduled"},
            )
            return

        terminal = (
            NodeStatus.TIMED_OUT
            if status == NodeStatus.TIMED_OUT
            else NodeStatus.FAILED
        )
        store.transition_node(
            run_id,
            node_id,
            to_status=terminal,
            error=result.error or status.value,
            runtime_meta=result.runtime_meta,
            detail={"reason": "retries_exhausted" if retryable else "execute_failed"},
        )

    def _finalize_run(self, run_id: str) -> RunRecord:
        store = self._require_store()
        nodes = store.list_nodes(run_id)
        statuses = {n.status for n in nodes}
        if run_id in self._cancel_runs or NodeStatus.CANCELLED in statuses:
            final = RunStatus.CANCELLED
        elif statuses and statuses.issubset({NodeStatus.SUCCESS}):
            final = RunStatus.SUCCESS
        elif NodeStatus.SUCCESS in statuses and statuses & {
            NodeStatus.FAILED,
            NodeStatus.TIMED_OUT,
            NodeStatus.SKIPPED_BLOCKED,
        }:
            final = RunStatus.PARTIAL
        else:
            final = RunStatus.FAILED
        store.update_run_status(run_id, final)
        run = store.get_run(run_id)
        assert run is not None
        return run
