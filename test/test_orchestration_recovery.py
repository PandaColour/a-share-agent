# -*- coding: utf-8 -*-
"""R-005 恢复/超时/取消/幂等定向测试（SC-05～11、SC-09/10；无真实模型）。"""

from __future__ import annotations

import asyncio
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from src.research.orchestration import (
    DagDefinition,
    DagNodeSpec,
    DurableOrchestrator,
    MemoryIdempotentSink,
    NodeExecutionContext,
    NodeExecutionResult,
    NodeStatus,
    SqliteTaskStateStore,
    make_idempotency_key,
)
from src.research.orchestration.state_store import NodeRecord, RunRecord, RunStatus
from src.research.orchestration.types import SCHEMA_VERSION


class ScriptedRuntime:
    """按节点脚本返回成功/失败/超时行为；可阻塞以便取消。"""

    def __init__(
        self,
        scripts: Optional[Dict[str, List[str]]] = None,
        *,
        block_nodes: Optional[Set[str]] = None,
    ) -> None:
        self.scripts = scripts or {}
        self.block_nodes = block_nodes or set()
        self._release = threading.Event()
        self.execute_order: List[str] = []
        self.execute_counts: Dict[str, int] = {}
        self.cancel_calls: List[str] = []
        self._lock = threading.Lock()
        self._running: Set[str] = set()
        self.peak_per_node: Dict[str, int] = {}
        self.contexts: Dict[str, List[NodeExecutionContext]] = {}

    def release(self) -> None:
        self._release.set()

    async def execute(self, ctx: NodeExecutionContext) -> NodeExecutionResult:
        with self._lock:
            self.execute_order.append(ctx.node_id)
            self.execute_counts[ctx.node_id] = self.execute_counts.get(ctx.node_id, 0) + 1
            self.contexts.setdefault(ctx.node_id, []).append(ctx)
            self._running.add(ctx.node_id)
            self.peak_per_node[ctx.node_id] = max(
                self.peak_per_node.get(ctx.node_id, 0),
                sum(1 for x in self._running if x == ctx.node_id),
            )
        try:
            if ctx.node_id in self.block_nodes and not self._release.is_set():
                while not self._release.is_set():
                    await asyncio.sleep(0.02)
            plan = list(self.scripts.get(ctx.node_id, ["success"]))
            idx = max(0, self.execute_counts[ctx.node_id] - 1)
            action = plan[idx] if idx < len(plan) else plan[-1]
            if action == "sleep_long":
                await asyncio.sleep(5.0)
                action = "success"
            if action == "fail":
                return NodeExecutionResult(
                    status=NodeStatus.FAILED,
                    error="scripted failure",
                    runtime_meta={
                        "model": "fake",
                        "cli_version": "0",
                        "session_id": f"s-{ctx.node_id}-{ctx.attempt}",
                        "exit_code": 1,
                        "log_ref": f"{ctx.work_dir}/err.log",
                    },
                )
            if action == "timeout":
                return NodeExecutionResult(
                    status=NodeStatus.TIMED_OUT,
                    error="scripted timeout",
                    runtime_meta={
                        "model": "fake",
                        "cli_version": "0",
                        "session_id": f"s-{ctx.node_id}-{ctx.attempt}",
                        "exit_code": None,
                        "log_ref": f"{ctx.work_dir}/timeout.log",
                    },
                )
            Path(ctx.work_dir).mkdir(parents=True, exist_ok=True)
            ref = str(Path(ctx.work_dir) / "result.json")
            Path(ref).write_text("{}", encoding="utf-8")
            return NodeExecutionResult(
                status=NodeStatus.SUCCESS,
                result_ref=ref,
                runtime_meta={
                    "model": "fake",
                    "cli_version": "0",
                    "session_id": f"s-{ctx.node_id}-{ctx.attempt}",
                    "exit_code": 0,
                    "log_ref": f"{ctx.work_dir}/execution.log",
                },
            )
        finally:
            with self._lock:
                self._running.discard(ctx.node_id)

    async def cancel(self, node_id: str) -> bool:
        self.cancel_calls.append(node_id)
        self._release.set()
        return True


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


class TestOrchestrationRecovery(unittest.TestCase):
    def test_sc05_timeout_retry_then_fail(self) -> None:
        """SC-05：超时后有限重试，耗尽→TIMED_OUT/FAILED，attempt 正确。"""
        runtime = ScriptedRuntime(scripts={"A": ["timeout", "timeout"]})
        dag = DagDefinition(
            dag_id="timeout",
            nodes=(DagNodeSpec("A", role="r", max_retries=1, timeout_sec=30),),
        )
        with tempfile.TemporaryDirectory() as tmp:
            store = SqliteTaskStateStore(Path(tmp) / "s.sqlite")
            orch = DurableOrchestrator(runtime, max_concurrency=1, state_store=store)
            run = _run(
                orch.run(
                    dag,
                    run_id="run-sc05",
                    snapshot_id="S1",
                    workspace_root=tmp,
                    task_id="t",
                )
            )
            node = store.get_node("run-sc05", "A")
            assert node is not None
            self.assertEqual(runtime.execute_counts["A"], 2)
            self.assertEqual(node.attempt, 1)
            self.assertIn(node.status, {NodeStatus.TIMED_OUT, NodeStatus.FAILED})
            self.assertIn(run.status, {RunStatus.FAILED, RunStatus.PARTIAL})

    def test_sc05b_timeout_retry_then_success(self) -> None:
        runtime = ScriptedRuntime(scripts={"A": ["timeout", "success"]})
        dag = DagDefinition(
            dag_id="timeout-ok",
            nodes=(DagNodeSpec("A", role="r", max_retries=1, timeout_sec=30),),
        )
        with tempfile.TemporaryDirectory() as tmp:
            store = SqliteTaskStateStore(Path(tmp) / "s.sqlite")
            orch = DurableOrchestrator(runtime, max_concurrency=1, state_store=store)
            run = _run(
                orch.run(
                    dag,
                    run_id="run-sc05b",
                    snapshot_id="S1",
                    workspace_root=tmp,
                    task_id="t",
                )
            )
            node = store.get_node("run-sc05b", "A")
            assert node is not None
            self.assertEqual(node.status, NodeStatus.SUCCESS)
            self.assertEqual(node.attempt, 1)
            self.assertEqual(run.status, RunStatus.SUCCESS)

    def test_sc06_cancel(self) -> None:
        """SC-06：运行中 cancel → CANCELLED，runtime.cancel 被调用。"""
        runtime = ScriptedRuntime(block_nodes={"A"})
        dag = DagDefinition(
            dag_id="cancel",
            nodes=(
                DagNodeSpec("A", role="rA", timeout_sec=30),
                DagNodeSpec("B", role="rB", depends_on=("A",), timeout_sec=30),
            ),
        )

        async def _scenario() -> None:
            store = SqliteTaskStateStore(Path(tmp) / "s.sqlite")
            orch = DurableOrchestrator(runtime, max_concurrency=1, state_store=store)
            task = asyncio.create_task(
                orch.run(
                    dag,
                    run_id="run-sc06",
                    snapshot_id="S1",
                    workspace_root=tmp,
                    task_id="t",
                )
            )
            for _ in range(200):
                node = store.get_node("run-sc06", "A")
                if node and node.status == NodeStatus.RUNNING:
                    break
                await asyncio.sleep(0.01)
            await orch.cancel("run-sc06")
            run = await task
            self.assertEqual(run.status, RunStatus.CANCELLED)
            self.assertIn("A", runtime.cancel_calls)
            nodes = {n.node_id: n for n in store.list_nodes("run-sc06")}
            self.assertEqual(nodes["A"].status, NodeStatus.CANCELLED)
            self.assertNotEqual(nodes["B"].status, NodeStatus.SUCCESS)

        with tempfile.TemporaryDirectory() as tmp:
            _run(_scenario())

    def test_sc07_failed_dependency_blocks(self) -> None:
        """SC-07：A FAILED → B SKIPPED_BLOCKED。"""
        runtime = ScriptedRuntime(scripts={"A": ["fail"]})
        dag = DagDefinition(
            dag_id="block",
            nodes=(
                DagNodeSpec("A", role="rA", max_retries=0),
                DagNodeSpec("B", role="rB", depends_on=("A",)),
            ),
        )
        with tempfile.TemporaryDirectory() as tmp:
            store = SqliteTaskStateStore(Path(tmp) / "s.sqlite")
            orch = DurableOrchestrator(runtime, max_concurrency=2, state_store=store)
            _run(
                orch.run(
                    dag,
                    run_id="run-sc07",
                    snapshot_id="S1",
                    workspace_root=tmp,
                    task_id="t",
                )
            )
            nodes = {n.node_id: n for n in store.list_nodes("run-sc07")}
            self.assertEqual(nodes["A"].status, NodeStatus.FAILED)
            self.assertEqual(nodes["B"].status, NodeStatus.SKIPPED_BLOCKED)
            self.assertNotIn("B", runtime.execute_counts)

    def test_sc08_resume_skips_success(self) -> None:
        """SC-08：A 已 SUCCESS 落盘后 resume，A 不重跑。"""
        with tempfile.TemporaryDirectory() as tmp:
            store = SqliteTaskStateStore(Path(tmp) / "s.sqlite")
            work_a = Path(tmp) / "tasks" / "t" / "rA"
            work_b = Path(tmp) / "tasks" / "t" / "rB"
            work_a.mkdir(parents=True)
            work_b.mkdir(parents=True)
            now = time.time()
            store.create_run(
                RunRecord(
                    run_id="run-sc08",
                    dag_id="resume",
                    snapshot_id="S1",
                    workspace_root=tmp,
                    task_id="t",
                    status=RunStatus.RUNNING,
                    created_at=now,
                    updated_at=now,
                    schema_version=SCHEMA_VERSION,
                    max_concurrency=2,
                ),
                [
                    NodeRecord(
                        run_id="run-sc08",
                        node_id="A",
                        role="rA",
                        depends_on=(),
                        status=NodeStatus.SUCCESS,
                        attempt=0,
                        max_retries=1,
                        timeout_sec=30,
                        work_dir=str(work_a),
                        idempotency_key=make_idempotency_key("run-sc08", "A", "default"),
                        result_ref=str(work_a / "result.json"),
                        updated_at=now,
                    ),
                    NodeRecord(
                        run_id="run-sc08",
                        node_id="B",
                        role="rB",
                        depends_on=("A",),
                        status=NodeStatus.PENDING,
                        attempt=0,
                        max_retries=1,
                        timeout_sec=30,
                        work_dir=str(work_b),
                        idempotency_key=make_idempotency_key("run-sc08", "B", "default"),
                        updated_at=now,
                    ),
                ],
            )
            runtime = ScriptedRuntime()
            orch = DurableOrchestrator(runtime, max_concurrency=2, state_store=store)
            dag = DagDefinition(
                dag_id="resume",
                nodes=(
                    DagNodeSpec("A", role="rA"),
                    DagNodeSpec("B", role="rB", depends_on=("A",)),
                ),
            )
            run = _run(orch.resume("run-sc08", dag=dag))
            self.assertEqual(run.status, RunStatus.SUCCESS)
            self.assertNotIn("A", runtime.execute_counts)
            self.assertEqual(runtime.execute_counts.get("B"), 1)
            self.assertEqual(store.get_node("run-sc08", "B").status, NodeStatus.SUCCESS)

    def test_sc11_running_interrupted_resume(self) -> None:
        """SC-11：RUNNING 落盘中断后 resume → INTERRUPTED→READY，attempt+1，无双执行。"""
        with tempfile.TemporaryDirectory() as tmp:
            store = SqliteTaskStateStore(Path(tmp) / "s.sqlite")
            work = Path(tmp) / "tasks" / "t" / "r"
            work.mkdir(parents=True)
            now = time.time()
            store.create_run(
                RunRecord(
                    run_id="run-sc11",
                    dag_id="intr",
                    snapshot_id="S1",
                    workspace_root=tmp,
                    task_id="t",
                    status=RunStatus.RUNNING,
                    created_at=now,
                    updated_at=now,
                    schema_version=SCHEMA_VERSION,
                    max_concurrency=1,
                ),
                [
                    NodeRecord(
                        run_id="run-sc11",
                        node_id="A",
                        role="r",
                        depends_on=(),
                        status=NodeStatus.RUNNING,
                        attempt=0,
                        max_retries=2,
                        timeout_sec=30,
                        work_dir=str(work),
                        idempotency_key=make_idempotency_key("run-sc11", "A", "default"),
                        updated_at=now,
                    ),
                ],
            )
            sink = MemoryIdempotentSink()
            runtime = ScriptedRuntime(scripts={"A": ["success"]})
            orch = DurableOrchestrator(
                runtime, max_concurrency=1, state_store=store, idempotent_sink=sink
            )
            dag = DagDefinition(
                dag_id="intr",
                nodes=(DagNodeSpec("A", role="r", max_retries=2),),
            )
            run = _run(orch.resume("run-sc11", dag=dag))
            self.assertEqual(run.status, RunStatus.SUCCESS)
            node = store.get_node("run-sc11", "A")
            assert node is not None
            self.assertEqual(node.status, NodeStatus.SUCCESS)
            self.assertEqual(node.attempt, 1)
            self.assertEqual(runtime.execute_counts["A"], 1)
            self.assertEqual(runtime.peak_per_node.get("A", 0), 1)
            events = store.list_events("run-sc11", "A")
            transitions = [(e.from_status, e.to_status) for e in events]
            self.assertIn((NodeStatus.RUNNING.value, NodeStatus.INTERRUPTED.value), transitions)
            self.assertIn(
                (NodeStatus.INTERRUPTED.value, NodeStatus.READY.value), transitions
            )
            key = make_idempotency_key("run-sc11", "A", "default")
            self.assertEqual(sink.write_count(key), 1)

    def test_sc11_interrupted_retries_exhausted(self) -> None:
        """SC-11：中断后 attempt 耗尽 → FAILED，不得伪造成功。"""
        with tempfile.TemporaryDirectory() as tmp:
            store = SqliteTaskStateStore(Path(tmp) / "s.sqlite")
            work = Path(tmp) / "tasks" / "t" / "r"
            work.mkdir(parents=True)
            now = time.time()
            store.create_run(
                RunRecord(
                    run_id="run-sc11f",
                    dag_id="intr",
                    snapshot_id="S1",
                    workspace_root=tmp,
                    task_id="t",
                    status=RunStatus.RUNNING,
                    created_at=now,
                    updated_at=now,
                    schema_version=SCHEMA_VERSION,
                    max_concurrency=1,
                ),
                [
                    NodeRecord(
                        run_id="run-sc11f",
                        node_id="A",
                        role="r",
                        depends_on=(),
                        status=NodeStatus.RUNNING,
                        attempt=1,
                        max_retries=1,
                        timeout_sec=30,
                        work_dir=str(work),
                        idempotency_key=make_idempotency_key("run-sc11f", "A", "default"),
                        updated_at=now,
                    ),
                ],
            )
            runtime = ScriptedRuntime()
            orch = DurableOrchestrator(runtime, max_concurrency=1, state_store=store)
            run = _run(orch.resume("run-sc11f"))
            node = store.get_node("run-sc11f", "A")
            assert node is not None
            self.assertEqual(node.status, NodeStatus.FAILED)
            self.assertNotEqual(node.status, NodeStatus.SUCCESS)
            self.assertNotIn("A", runtime.execute_counts)
            self.assertEqual(run.status, RunStatus.FAILED)
            events = store.list_events("run-sc11f", "A")
            transitions = [(e.from_status, e.to_status) for e in events]
            self.assertIn((NodeStatus.RUNNING.value, NodeStatus.INTERRUPTED.value), transitions)
            self.assertIn((NodeStatus.INTERRUPTED.value, NodeStatus.FAILED.value), transitions)

    def test_sc09_idempotent_side_effects(self) -> None:
        """SC-09：重复 resume 同 key，sink.write 仅 1 次。"""
        with tempfile.TemporaryDirectory() as tmp:
            store = SqliteTaskStateStore(Path(tmp) / "s.sqlite")
            sink = MemoryIdempotentSink()
            runtime = ScriptedRuntime()
            dag = DagDefinition(
                dag_id="idem",
                nodes=(DagNodeSpec("A", role="r", idempotency_product_kind="watchlist"),),
            )
            orch = DurableOrchestrator(
                runtime, max_concurrency=1, state_store=store, idempotent_sink=sink
            )
            _run(
                orch.run(
                    dag,
                    run_id="run-sc09",
                    snapshot_id="S1",
                    workspace_root=tmp,
                    task_id="t",
                )
            )
            key = make_idempotency_key("run-sc09", "A", "watchlist")
            self.assertEqual(sink.write_count(key), 1)
            # 再次 commit 同 key（模拟重复提交）
            again = sink.commit(key, {"dup": True})
            self.assertEqual(sink.write_count(key), 1)
            node = store.get_node("run-sc09", "A")
            assert node is not None
            self.assertEqual(node.status, NodeStatus.SUCCESS)
            self.assertEqual(again["result_ref"], node.result_ref or again["result_ref"])

    def test_sc10_diagnostics_on_failure(self) -> None:
        """SC-05/10：失败保留 error 与 runtime_meta 诊断字段；无网络。"""
        runtime = ScriptedRuntime(scripts={"A": ["fail"]})
        dag = DagDefinition(
            dag_id="diag",
            nodes=(DagNodeSpec("A", role="r", max_retries=0),),
        )
        with tempfile.TemporaryDirectory() as tmp:
            store = SqliteTaskStateStore(Path(tmp) / "s.sqlite")
            orch = DurableOrchestrator(runtime, max_concurrency=1, state_store=store)
            _run(
                orch.run(
                    dag,
                    run_id="run-sc10",
                    snapshot_id="S1",
                    workspace_root=tmp,
                    task_id="t",
                )
            )
            node = store.get_node("run-sc10", "A")
            assert node is not None
            self.assertEqual(node.status, NodeStatus.FAILED)
            self.assertTrue(node.error)
            self.assertIn("log_ref", node.runtime_meta)
            events = store.list_events("run-sc10", "A")
            self.assertTrue(any(e.to_status == NodeStatus.FAILED.value for e in events))


if __name__ == "__main__":
    unittest.main()
