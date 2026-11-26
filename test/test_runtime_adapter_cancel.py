"""Cancellation across the async adapter and a delayed synchronous runtime."""
import asyncio
import threading
import unittest
from types import SimpleNamespace

from src.research.contracts.constants import AgentResultStatus
from src.research.orchestration.runtime_adapter import AgentRuntimeAdapter
from src.research.orchestration.types import NodeExecutionContext, NodeStatus


class ControlledRuntime:
    def __init__(self):
        self.entered = threading.Event()
        self.registration = threading.Event()
        self.registration.set()
        self.active = {}
        self.tasks = []
        self.cancel_calls = []
        self.released = threading.Event()

    def execute(self, task, **kwargs):
        self.tasks.append(task)
        self.entered.set()
        self.registration.wait()
        cancelled = threading.Event()
        self.active[task.task_id] = cancelled
        while not cancelled.wait(0.005) and not self.released.is_set():
            pass
        self.active.pop(task.task_id, None)
        return SimpleNamespace(status=AgentResultStatus.CANCELLED if cancelled.is_set() else AgentResultStatus.SUCCESS,
                               session_id=None, returncode=0, payload=None, payload_ref=None, error_message=None)

    def cancel(self, task_id):
        self.cancel_calls.append(task_id)
        event = self.active.get(task_id)
        if event is not None:
            event.set()
            return True
        return False


def context(node):
    return NodeExecutionContext(run_id="run-one", node_id=node, role=node, task_id="research-task",
                                snapshot_id="snapshot", work_dir="/tmp/unused-adapter-test",
                                attempt=0, timeout_sec=None)


async def until(predicate):
    async with asyncio.timeout(2):
        while not predicate():
            await asyncio.sleep(0.005)


class RuntimeAdapterCancelTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.runtime = ControlledRuntime()
        self.adapter = AgentRuntimeAdapter(self.runtime)
        self.executions = []

    async def asyncTearDown(self):
        self.runtime.registration.set()
        self.runtime.released.set()
        if self.executions:
            await asyncio.wait_for(asyncio.gather(*self.executions, return_exceptions=True), 2)

    def execute(self, node):
        task = asyncio.create_task(self.adapter.execute(context(node)))
        self.executions.append(task)
        return task

    async def test_cancel_uses_unique_runtime_id_and_leaves_other_node_running(self):
        price = self.execute("PRICE")
        event = self.execute("EVENT")
        await until(lambda: len(self.runtime.tasks) == 2)
        self.assertEqual(len({task.task_id for task in self.runtime.tasks}), 2)
        await until(lambda: len(self.runtime.active) == 2)
        self.assertTrue(await self.adapter.cancel("PRICE"))
        result = await asyncio.wait_for(price, 2)
        self.assertEqual(result.status, NodeStatus.CANCELLED)
        self.assertFalse(event.done())
        for task in self.runtime.tasks:
            self.assertIn("run-one", task.task_id)
            self.assertIn("research-task", task.task_id)
            self.assertIn(task.role, task.task_id)
            self.assertIsNone(task.timeout_seconds)
        self.assertFalse(await self.adapter.cancel("MISSING"))

    async def test_cancel_waits_through_runtime_registration_race(self):
        self.runtime.registration.clear()
        execution = self.execute("PRICE")
        await until(self.runtime.entered.is_set)
        cancellation = asyncio.create_task(self.adapter.cancel("PRICE"))
        self.executions.append(cancellation)
        await until(lambda: bool(self.runtime.cancel_calls))
        self.assertFalse(cancellation.done(), "A not-yet-registered task must not lose cancellation")
        self.runtime.registration.set()
        self.assertTrue(await asyncio.wait_for(cancellation, 2))
        self.assertEqual((await asyncio.wait_for(execution, 2)).status, NodeStatus.CANCELLED)

    async def test_cancel_after_natural_completion_is_false(self):
        self.runtime.released.set()
        execution = self.execute("PRICE")
        self.assertEqual((await asyncio.wait_for(execution, 2)).status, NodeStatus.SUCCESS)
        self.assertFalse(await self.adapter.cancel("PRICE"))

    async def test_cancelling_async_execute_also_stops_synchronous_worker(self):
        execution = self.execute("PRICE")
        await until(lambda: bool(self.runtime.active))
        execution.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(execution, 2)
        self.assertFalse(self.runtime.active, "Async cancellation must not leave the runtime thread running")


if __name__ == "__main__":
    unittest.main()
