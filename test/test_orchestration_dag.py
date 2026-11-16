# -*- coding: utf-8 -*-
"""R-005 DAG/并发/目录/快照定向测试（SC-01～04；无真实模型）。"""

from __future__ import annotations

import asyncio
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.research.orchestration import (
    DagDefinition,
    DagNodeSpec,
    DagValidationError,
    DurableOrchestrator,
    NodeExecutionContext,
    NodeExecutionResult,
    NodeStatus,
    SqliteTaskStateStore,
)


class FakeRuntime:
    """可控 FakeRuntime：记录顺序、并发峰值、入参。"""

    def __init__(
        self,
        *,
        delays: Optional[Dict[str, float]] = None,
        hold_until: Optional[threading.Event] = None,
        hold_nodes: Optional[set[str]] = None,
    ) -> None:
        self.delays = delays or {}
        self.hold_until = hold_until
        self.hold_nodes = hold_nodes or set()
        self.started_at: Dict[str, float] = {}
        self.finished_at: Dict[str, float] = {}
        self.contexts: Dict[str, NodeExecutionContext] = {}
        self.execute_order: List[str] = []
        self.cancel_calls: List[str] = []
        self._lock = threading.Lock()
        self._running = 0
        self.peak_running = 0
        self.execute_counts: Dict[str, int] = {}

    async def execute(self, ctx: NodeExecutionContext) -> NodeExecutionResult:
        with self._lock:
            self.execute_order.append(ctx.node_id)
            self.execute_counts[ctx.node_id] = self.execute_counts.get(ctx.node_id, 0) + 1
            self.contexts[ctx.node_id] = ctx
            self.started_at[ctx.node_id] = time.time()
            self._running += 1
            self.peak_running = max(self.peak_running, self._running)
        try:
            if self.hold_until is not None and ctx.node_id in self.hold_nodes:
                while not self.hold_until.is_set():
                    await asyncio.sleep(0.01)
            delay = float(self.delays.get(ctx.node_id, 0.02))
            if delay > 0:
                await asyncio.sleep(delay)
            log_ref = str(Path(ctx.work_dir) / "execution.log")
            Path(ctx.work_dir).mkdir(parents=True, exist_ok=True)
            Path(log_ref).write_text(f"ok:{ctx.node_id}\n", encoding="utf-8")
            return NodeExecutionResult(
                status=NodeStatus.SUCCESS,
                result_ref=str(Path(ctx.work_dir) / "result.json"),
                runtime_meta={
                    "model": "fake-model",
                    "cli_version": "fake-cli-0",
                    "session_id": f"sess-{ctx.node_id}",
                    "exit_code": 0,
                    "log_ref": log_ref,
                },
            )
        finally:
            with self._lock:
                self._running -= 1
                self.finished_at[ctx.node_id] = time.time()

    async def cancel(self, node_id: str) -> bool:
        self.cancel_calls.append(node_id)
        if self.hold_until is not None:
            self.hold_until.set()
        return True


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


class TestOrchestrationDag(unittest.TestCase):
    def test_sc01_dependency_order(self) -> None:
        """SC-01：A→B→C 严格先后。"""
        runtime = FakeRuntime(delays={"A": 0.05, "B": 0.05, "C": 0.01})
        dag = DagDefinition(
            dag_id="chain",
            nodes=(
                DagNodeSpec("A", role="rA"),
                DagNodeSpec("B", role="rB", depends_on=("A",)),
                DagNodeSpec("C", role="rC", depends_on=("B",)),
            ),
        )
        with tempfile.TemporaryDirectory() as tmp:
            orch = DurableOrchestrator(runtime, max_concurrency=2)
            run = _run(
                orch.run(
                    dag,
                    run_id="run-sc01",
                    snapshot_id="S1",
                    workspace_root=tmp,
                    task_id="task-1",
                )
            )
            self.assertEqual(run.status.value, "SUCCESS")
            self.assertLessEqual(runtime.started_at["B"], runtime.finished_at["B"])
            self.assertGreaterEqual(runtime.started_at["B"], runtime.finished_at["A"])
            self.assertGreaterEqual(runtime.started_at["C"], runtime.finished_at["B"])
            nodes = {n.node_id: n for n in orch.get_nodes("run-sc01")}
            self.assertEqual(nodes["A"].status, NodeStatus.SUCCESS)
            self.assertEqual(nodes["B"].status, NodeStatus.SUCCESS)
            self.assertEqual(nodes["C"].status, NodeStatus.SUCCESS)

    def test_sc02_parallel_cap(self) -> None:
        """SC-02：三独立节点 max_concurrency=2，峰值≤2。"""
        hold = threading.Event()
        runtime = FakeRuntime(
            hold_until=hold,
            hold_nodes={"X", "Y", "Z"},
            delays={"X": 0.01, "Y": 0.01, "Z": 0.01},
        )
        dag = DagDefinition(
            dag_id="parallel",
            nodes=(
                DagNodeSpec("X", role="rx"),
                DagNodeSpec("Y", role="ry"),
                DagNodeSpec("Z", role="rz"),
            ),
        )

        async def _scenario() -> None:
            orch = DurableOrchestrator(runtime, max_concurrency=2)
            task = asyncio.create_task(
                orch.run(
                    dag,
                    run_id="run-sc02",
                    snapshot_id="S1",
                    workspace_root=tmp,
                    task_id="task-2",
                )
            )
            # 等待至少两个进入执行
            for _ in range(200):
                if runtime.peak_running >= 2:
                    break
                await asyncio.sleep(0.01)
            self.assertLessEqual(runtime.peak_running, 2)
            hold.set()
            run = await task
            self.assertEqual(run.status.value, "SUCCESS")
            self.assertLessEqual(runtime.peak_running, 2)
            self.assertLessEqual(orch.peak_running.get("run-sc02", 0), 2)

        with tempfile.TemporaryDirectory() as tmp:
            _run(_scenario())

    def test_sc03_directory_isolation(self) -> None:
        """SC-03：同 task_id 不同 role 目录隔离。"""
        runtime = FakeRuntime()
        dag = DagDefinition(
            dag_id="dirs",
            nodes=(
                DagNodeSpec("N1", role="price"),
                DagNodeSpec("N2", role="flow"),
            ),
        )
        with tempfile.TemporaryDirectory() as tmp:
            orch = DurableOrchestrator(runtime, max_concurrency=2)
            _run(
                orch.run(
                    dag,
                    run_id="run-sc03",
                    snapshot_id="S1",
                    workspace_root=tmp,
                    task_id="T100",
                )
            )
            p1 = Path(runtime.contexts["N1"].work_dir)
            p2 = Path(runtime.contexts["N2"].work_dir)
            self.assertIn("T100", str(p1))
            self.assertIn("price", str(p1))
            self.assertIn("flow", str(p2))
            self.assertNotEqual(p1, p2)
            # 互不写入对方目录
            marker = p1 / "only_price.txt"
            marker.write_text("x", encoding="utf-8")
            self.assertFalse((p2 / "only_price.txt").exists())

    def test_sc04_snapshot_and_runtime_meta(self) -> None:
        """SC-04：固定 snapshot_id + runtime_meta 可追踪。"""
        runtime = FakeRuntime()
        dag = DagDefinition(
            dag_id="snap",
            nodes=(
                DagNodeSpec("P", role="price"),
                DagNodeSpec("E", role="event"),
            ),
        )
        with tempfile.TemporaryDirectory() as tmp:
            store = SqliteTaskStateStore(Path(tmp) / "state.sqlite")
            orch = DurableOrchestrator(
                runtime, max_concurrency=2, state_store=store
            )
            _run(
                orch.run(
                    dag,
                    run_id="run-sc04",
                    snapshot_id="S1",
                    workspace_root=tmp,
                    task_id="task-4",
                )
            )
            self.assertEqual(runtime.contexts["P"].snapshot_id, "S1")
            self.assertEqual(runtime.contexts["E"].snapshot_id, "S1")
            for nid in ("P", "E"):
                node = store.get_node("run-sc04", nid)
                assert node is not None
                meta = dict(node.runtime_meta)
                for key in ("model", "cli_version", "session_id", "exit_code", "log_ref"):
                    self.assertIn(key, meta)
                    self.assertIsNotNone(meta[key])

    def test_cycle_rejected(self) -> None:
        with self.assertRaises(DagValidationError):
            DagDefinition(
                dag_id="cycle",
                nodes=(
                    DagNodeSpec("A", role="r", depends_on=("B",)),
                    DagNodeSpec("B", role="r", depends_on=("A",)),
                ),
            )


if __name__ == "__main__":
    unittest.main()
