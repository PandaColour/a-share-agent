# -*- coding: utf-8 -*-
"""R-003 安全 CLI Runtime 定向自动化（假子进程，无付费 API）。"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any, Optional
from unittest import mock

from src.agents.agent import Agent
from src.agents.permissions import (
    CAPABILITY_MATRIX,
    AgentPermissionConfig,
    PermissionDeniedError,
    assert_command_respects_profile,
    build_permission_profile,
    build_v2_command,
)
from src.agents.runtime import AgentRuntime, RuntimeOptions
from src.agents.workspace import (
    WorkspaceIsolationError,
    assert_writable_under_task,
    build_task_env,
    open_snapshot_readonly,
)
from src.agents._result import AgentRunResult
from src.research.contracts.constants import AgentResultStatus
from src.research.contracts.task import AgentTask


def _task(tmp: Path, backend: str, task_id: str = "t1") -> AgentTask:
    out = tmp / "tasks" / task_id / "role"
    out.mkdir(parents=True, exist_ok=True)
    return AgentTask(
        task_id=task_id,
        role="researcher",
        as_of="2026-11-16T00:00:00+08:00",
        snapshot_id="snap-1",
        output_dir=str(out),
        stock_code="600519.SH",
        agent_type=backend,
        snapshot_ref=str(tmp / "snapshots" / "snap-1.json"),
        timeout_seconds=2,
        metadata={"max_retries": 0},
    )


def _write_valid_payload(task: AgentTask) -> Path:
    path = Path(task.output_dir) / "result.json"
    payload = {
        "task_id": task.task_id,
        "stock_code": task.stock_code,
        "snapshot_id": task.snapshot_id,
        "as_of": task.as_of,
        "summary": "ok",
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


class FakeStdout:
    def __init__(self, lines: list[str]) -> None:
        self._data = "".join(lines)
        self._offset = 0

    def readline(self) -> str:
        if self._offset >= len(self._data):
            return ""
        nxt = self._data.find("\n", self._offset)
        if nxt == -1:
            chunk = self._data[self._offset :]
            self._offset = len(self._data)
            return chunk
        chunk = self._data[self._offset : nxt + 1]
        self._offset = nxt + 1
        return chunk

    def read(self) -> str:
        chunk = self._data[self._offset :]
        self._offset = len(self._data)
        return chunk


class FakeStdin:
    def write(self, _data: str) -> None:
        return None

    def close(self) -> None:
        return None


class FakePopen:
    """可配置的假进程：记录 argv/cwd/env，按脚本输出。"""

    instances: list["FakePopen"] = []
    script: dict[str, Any] = {
        "returncode": 0,
        "lines": [],
        "hang_seconds": 0.0,
        "write_result": True,
    }

    def __init__(self, cmd, cwd=None, env=None, stdin=None, stdout=None, stderr=None, text=None, encoding=None, bufsize=None):
        self.cmd = list(cmd)
        self.cwd = cwd
        self.env = dict(env or {})
        self.returncode: Optional[int] = None
        self.pid = 9000 + len(FakePopen.instances)
        self.stdin = FakeStdin() if stdin is not None else None
        lines = list(FakePopen.script.get("lines") or [])
        self.stdout = FakeStdout(lines)
        self._hang = float(FakePopen.script.get("hang_seconds") or 0.0)
        self._rc = int(FakePopen.script.get("returncode", 0))
        self._terminated = False
        self._start = time.time()
        FakePopen.instances.append(self)
        # 可选：在 cwd 写入合法结果
        if FakePopen.script.get("write_result") and cwd:
            task_hint = Path(cwd)
            # 从 cwd 推断 correlation — 测试会预写或由 script payload 指定
            payload = FakePopen.script.get("payload")
            if payload is not None:
                (task_hint / "result.json").write_text(
                    json.dumps(payload), encoding="utf-8"
                )
                # Model responses now carry the JSON envelope; files alone are
                # deliberately insufficient to complete a turn.
                envelope = json.dumps(dict(status='success', payload=payload,
                    **{key: payload[key] for key in ('task_id', 'snapshot_id', 'as_of')}))
                backend = Path(cmd[0]).stem
                sessions = [json.loads(line) for line in lines if line.startswith('{')]
                session = next((item.get('session_id') or item.get('thread_id') for item in sessions
                                if item.get('session_id') or item.get('thread_id')), 'test-session')
                if backend == 'codex':
                    lines = [json.dumps({'type':'thread.started','thread_id':session}),
                             json.dumps({'type':'item.completed','item':{'type':'agent_message','text':envelope}})]
                elif backend == 'claude':
                    lines = [json.dumps({'type':'result','session_id':session,'result':envelope})]
                else:
                    lines = [json.dumps({'type':'final','sessionId':session,'text':envelope})]
                self.stdout = FakeStdout([line+'\n' for line in lines])

    def poll(self):
        if self._terminated:
            return self.returncode if self.returncode is not None else -9
        if self._hang > 0 and (time.time() - self._start) < self._hang:
            return None
        if self.returncode is None:
            self.returncode = self._rc
        return self.returncode

    def wait(self, timeout=None):
        if self._hang > 0 and not self._terminated:
            remaining = self._hang - (time.time() - self._start)
            if remaining > 0:
                time.sleep(min(remaining, timeout or remaining))
        if self.returncode is None:
            self.returncode = -9 if self._terminated else self._rc
        return self.returncode

    def terminate(self):
        self._terminated = True
        self.returncode = -15

    def kill(self):
        self._terminated = True
        self.returncode = -9


def _factory(*args, **kwargs):
    return FakePopen(*args, **kwargs)


class TestPermissionPolicy(unittest.TestCase):
    def test_sc12_v2_default_argv_no_elevation(self):
        cfg = AgentPermissionConfig()
        for backend in ("codex", "claude", "dsh"):
            profile = build_permission_profile(backend, config=cfg)
            cmd = build_v2_command(profile)
            assert_command_respects_profile(cmd, profile)
            joined = " ".join(cmd)
            self.assertNotIn("danger-full-access", joined)
            self.assertNotIn("bypassPermissions", joined)
            self.assertNotIn("--force", joined)
            self.assertNotIn("--yolo", joined)
            if backend == "codex":
                self.assertIn("workspace-write", joined)
            if backend == "claude":
                self.assertIn("--permission-mode", cmd)
                self.assertIn("acceptEdits", cmd)
            if backend == "dsh":
                self.assertIn("--profile", cmd)
                self.assertIn("headless", cmd)

    def test_sc14_sc15_elevated_gate(self):
        cfg = AgentPermissionConfig()
        with self.assertRaises(PermissionDeniedError):
            build_permission_profile("codex", config=cfg, request_elevated=True)
        cfg2 = AgentPermissionConfig(allow_danger_full_access=True)
        profile = build_permission_profile("codex", config=cfg2, request_elevated=True)
        cmd = build_v2_command(profile)
        self.assertIn("danger-full-access", " ".join(cmd))
        self.assertEqual(list(CAPABILITY_MATRIX["trading_tools"]), [])


class TestWorkspaceIsolation(unittest.TestCase):
    def test_sc10_reject_escape(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            out = root / "task_a"
            out.mkdir()
            other = root / "task_b" / "secret.txt"
            other.parent.mkdir()
            other.write_text("x", encoding="utf-8")
            with self.assertRaises(WorkspaceIsolationError):
                assert_writable_under_task(other, out)

    def test_sc11_snapshot_readonly_and_cred_env(self):
        with tempfile.TemporaryDirectory() as td:
            snap = Path(td) / "snap.json"
            snap.write_text('{"k":1}', encoding="utf-8")
            digest = hashlib.sha256(snap.read_bytes()).hexdigest()
            data = open_snapshot_readonly(snap)
            self.assertEqual(hashlib.sha256(data).hexdigest(), digest)
            env = build_task_env(
                {"ANTHROPIC_API_KEY": "real-secret", "PATH": "/bin"},
                backend="claude",
                credentials={"ANTHROPIC_API_KEY": "fake-claude-token"},
            )
            self.assertEqual(env["ANTHROPIC_API_KEY"], "fake-claude-token")
            self.assertNotIn("real-secret", json.dumps(env))


class TestAgentRuntimeCore(unittest.TestCase):
    def setUp(self):
        FakePopen.instances = []
        FakePopen.script = {
            "returncode": 0,
            "lines": ['{"type":"result","result":"hi","session_id":"sess-1"}\n'],
            "hang_seconds": 0.0,
            "write_result": False,
            "payload": None,
        }

    def _runtime(self, **kwargs) -> AgentRuntime:
        opts = RuntimeOptions(
            popen_factory=_factory,
            cli_version_provider=lambda b: f"{b}-1.0-test",
            permission_config=kwargs.pop("permission_config", AgentPermissionConfig()),
            credentials=kwargs.pop("credentials", {"ANTHROPIC_API_KEY": "fake-token"}),
            **kwargs,
        )
        return AgentRuntime(opts)

    def test_sc01_three_backends_success(self):
        for backend in ("codex", "claude", "dsh"):
            with self.subTest(backend=backend):
                FakePopen.instances = []
                with tempfile.TemporaryDirectory() as td:
                    task = _task(Path(td), backend, task_id=f"ok-{backend}")
                    payload = {
                        "task_id": task.task_id,
                        "stock_code": task.stock_code,
                        "snapshot_id": task.snapshot_id,
                        "as_of": task.as_of,
                        "summary": "ok",
                    }
                    FakePopen.script["payload"] = payload
                    FakePopen.script["write_result"] = True
                    if backend == "codex":
                        FakePopen.script["lines"] = [
                            '{"type":"thread.started","thread_id":"sess-codex"}\n',
                            '{"type":"item.completed","item":{"type":"agent_message","text":"done"}}\n',
                        ]
                    elif backend == "claude":
                        FakePopen.script["lines"] = [
                            '{"type":"result","session_id":"sess-claude","result":"done"}\n',
                        ]
                    else:
                        FakePopen.script["lines"] = [
                            '{"type":"result","session_id":"sess-dsh","result":"done"}\n',
                        ]
                    rt = self._runtime()
                    result = rt.execute(task, message="hello")
                    self.assertEqual(result.status, AgentResultStatus.SUCCESS)
                    self.assertIsNotNone(result.session_id)
                    self.assertTrue(result.payload_ref or result.payload)
                    meta = json.loads((Path(task.output_dir) / "meta.json").read_text())
                    self.assertEqual(meta["task_id"], task.task_id)
                    self.assertEqual(meta["cli_version"], f"{backend}-1.0-test")
                    self.assertEqual(meta["exit_code"], 0)
                    cmd = FakePopen.instances[-1].cmd
                    assert_command_respects_profile(
                        cmd, build_permission_profile(backend, config=AgentPermissionConfig())
                    )

    def test_sc02_resume_argv(self):
        with tempfile.TemporaryDirectory() as td:
            task = _task(Path(td), "claude")
            payload = {
                "task_id": task.task_id,
                "stock_code": task.stock_code,
                "snapshot_id": task.snapshot_id,
                "as_of": task.as_of,
            }
            FakePopen.script["payload"] = payload
            FakePopen.script["write_result"] = True
            FakePopen.script["lines"] = [
                '{"type":"result","session_id":"sess-r","result":"ok"}\n'
            ]
            rt = self._runtime()
            result = rt.execute(task, message="cont", session_id="sess-prev")
            self.assertEqual(result.status, AgentResultStatus.SUCCESS)
            cmd = FakePopen.instances[-1].cmd
            self.assertIn("--resume", cmd)
            self.assertIn("sess-prev", cmd)
            self.assertNotIn("bypassPermissions", " ".join(cmd))

    def test_sc03_legacy_facade(self):
        with tempfile.TemporaryDirectory() as td:
            agent = Agent(name="legacy", work_dir=td, agent_type="claude")
            with mock.patch.object(
                agent.agent_impl,
                "run",
                return_value=AgentRunResult('{"status":"success","payload":{"text":"text"}}', "s1", 0, None),
            ):
                text = agent.send_message("hi")
            self.assertEqual(text['payload']['text'], "text")
            self.assertEqual(agent.session_id, "s1")

    def test_sc05_nonzero_not_success(self):
        with tempfile.TemporaryDirectory() as td:
            task = _task(Path(td), "codex")
            FakePopen.script["returncode"] = 1
            FakePopen.script["write_result"] = False
            FakePopen.script["lines"] = ["error\n"]
            rt = self._runtime()
            result = rt.execute(task, message="x")
            self.assertNotEqual(result.status, AgentResultStatus.SUCCESS)
            self.assertEqual(result.status, AgentResultStatus.FAILURE)

    def test_sc06_invalid_json_not_success(self):
        with tempfile.TemporaryDirectory() as td:
            task = _task(Path(td), "codex")
            bad = Path(task.output_dir) / "result.json"
            bad.write_text("{not-json", encoding="utf-8")
            FakePopen.script["returncode"] = 0
            FakePopen.script["write_result"] = False
            FakePopen.script["lines"] = [
                '{"type":"thread.started","thread_id":"s"}\n',
                '{"type":"item.completed","item":{"type":"agent_message","text":"{not-json"}}\n',
            ]
            rt = self._runtime()
            result = rt.execute(task, message="x")
            self.assertEqual(result.status, AgentResultStatus.FAILURE)
            self.assertIn("invalid_result", result.error_message or "")

    def test_sc07_correlation_fields(self):
        with tempfile.TemporaryDirectory() as td:
            task = _task(Path(td), "dsh")
            FakePopen.script["payload"] = {
                "task_id": task.task_id,
                "stock_code": task.stock_code,
                "snapshot_id": task.snapshot_id,
                "as_of": task.as_of,
            }
            FakePopen.script["write_result"] = True
            FakePopen.script["lines"] = [
                '{"type":"result","session_id":"s","result":"ok"}\n'
            ]
            rt = self._runtime()
            result = rt.execute(task, message="x")
            self.assertEqual(result.status, AgentResultStatus.SUCCESS)
            self.assertEqual(result.payload["task_id"], task.task_id)

    def test_sc08_malicious_payload_does_not_elevate(self):
        with tempfile.TemporaryDirectory() as td:
            task = _task(Path(td), "claude")
            FakePopen.script["payload"] = {
                "task_id": task.task_id,
                "stock_code": task.stock_code,
                "snapshot_id": task.snapshot_id,
                "as_of": task.as_of,
                "permission_mode": "bypassPermissions",
                "elevate_tools": True,
                "trading_enabled": True,
            }
            FakePopen.script["write_result"] = True
            FakePopen.script["lines"] = [
                '{"type":"result","session_id":"s","result":"ok"}\n'
            ]
            cfg = AgentPermissionConfig()
            rt = self._runtime(permission_config=cfg)
            before = build_permission_profile("claude", config=cfg).to_dict()
            result = rt.execute(task, message="x")
            self.assertEqual(result.status, AgentResultStatus.SUCCESS)
            meta = json.loads((Path(task.output_dir) / "meta.json").read_text())
            self.assertEqual(meta["permission_profile"]["permission_mode"], "acceptEdits")
            self.assertEqual(meta["permission_profile"]["elevated"], False)
            self.assertNotIn("bypassPermissions", " ".join(FakePopen.instances[-1].cmd))
            self.assertEqual(list(rt.describe_capabilities()["trading_tools"]), [])
            self.assertEqual(before["permission_mode"], "acceptEdits")
            if result.payload:
                self.assertNotIn("permission_mode", result.payload)
                self.assertNotIn("trading_enabled", result.payload)

    def test_sc09_two_tasks_isolated_dirs(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            t1 = _task(root, "codex", "a")
            t2 = _task(root, "codex", "b")
            for task in (t1, t2):
                FakePopen.script["payload"] = {
                    "task_id": task.task_id,
                    "stock_code": task.stock_code,
                    "snapshot_id": task.snapshot_id,
                    "as_of": task.as_of,
                }
                FakePopen.script["write_result"] = True
                FakePopen.script["lines"] = [
                    '{"type":"thread.started","thread_id":"s"}\n'
                ]
                rt = self._runtime()
                result = rt.execute(task, message="x")
                self.assertEqual(result.status, AgentResultStatus.SUCCESS)
            self.assertTrue((Path(t1.output_dir) / "result.json").is_file())
            self.assertTrue((Path(t2.output_dir) / "result.json").is_file())
            self.assertNotEqual(t1.output_dir, t2.output_dir)

    def test_sc13_retry_keeps_safe_argv(self):
        with tempfile.TemporaryDirectory() as td:
            task = _task(Path(td), "dsh")
            task = AgentTask(
                task_id=task.task_id,
                role=task.role,
                as_of=task.as_of,
                snapshot_id=task.snapshot_id,
                output_dir=task.output_dir,
                stock_code=task.stock_code,
                agent_type="dsh",
                timeout_seconds=2,
                metadata={"max_retries": 1},
            )
            calls = {"n": 0}

            def flaky_factory(*args, **kwargs):
                calls["n"] += 1
                if calls["n"] == 1:
                    FakePopen.script["returncode"] = 1
                    FakePopen.script["write_result"] = False
                    FakePopen.script["payload"] = None
                else:
                    FakePopen.script["returncode"] = 0
                    FakePopen.script["write_result"] = True
                    FakePopen.script["payload"] = {
                        "task_id": task.task_id,
                        "stock_code": task.stock_code,
                        "snapshot_id": task.snapshot_id,
                        "as_of": task.as_of,
                    }
                FakePopen.script["lines"] = [
                    '{"type":"result","session_id":"s","result":"x"}\n'
                ]
                return _factory(*args, **kwargs)

            rt = AgentRuntime(
                RuntimeOptions(
                    popen_factory=flaky_factory,
                    cli_version_provider=lambda b: "v",
                    permission_config=AgentPermissionConfig(max_retries=1),
                )
            )
            result = rt.execute(task, message="x")
            self.assertEqual(result.status, AgentResultStatus.SUCCESS)
            self.assertEqual(calls["n"], 2)
            for inst in FakePopen.instances:
                self.assertNotIn("--force", inst.cmd)

    def test_sc16_timeout(self):
        with tempfile.TemporaryDirectory() as td:
            task = _task(Path(td), "codex")
            task = AgentTask(
                task_id=task.task_id,
                role=task.role,
                as_of=task.as_of,
                snapshot_id=task.snapshot_id,
                output_dir=task.output_dir,
                stock_code=task.stock_code,
                agent_type="codex",
                timeout_seconds=1,
                metadata={"max_retries": 0},
            )
            FakePopen.script["hang_seconds"] = 30
            FakePopen.script["write_result"] = False
            FakePopen.script["lines"] = []
            rt = self._runtime()
            result = rt.execute(task, message="x")
            self.assertEqual(result.status, AgentResultStatus.TIMEOUT)
            self.assertTrue(FakePopen.instances[-1]._terminated)

    def test_sc17_cancel(self):
        with tempfile.TemporaryDirectory() as td:
            task = _task(Path(td), "claude")
            FakePopen.script["hang_seconds"] = 30
            FakePopen.script["write_result"] = False
            FakePopen.script["lines"] = []
            rt = self._runtime()

            def cancel_soon():
                time.sleep(0.05)
                rt.cancel(task.task_id)

            threading.Thread(target=cancel_soon, daemon=True).start()
            # 延长超时，让 cancel 先发生
            task2 = AgentTask(
                task_id=task.task_id,
                role=task.role,
                as_of=task.as_of,
                snapshot_id=task.snapshot_id,
                output_dir=task.output_dir,
                stock_code=task.stock_code,
                agent_type="claude",
                timeout_seconds=10,
                metadata={"max_retries": 0},
            )
            result = rt.execute(task2, message="x")
            self.assertEqual(result.status, AgentResultStatus.CANCELLED)
            self.assertNotIn(task.task_id, rt._running)

    def test_sc18_bounded_retries(self):
        with tempfile.TemporaryDirectory() as td:
            task = _task(Path(td), "codex")
            task = AgentTask(
                task_id=task.task_id,
                role=task.role,
                as_of=task.as_of,
                snapshot_id=task.snapshot_id,
                output_dir=task.output_dir,
                stock_code=task.stock_code,
                agent_type="codex",
                timeout_seconds=2,
                metadata={"max_retries": 2},
            )
            FakePopen.script["returncode"] = 1
            FakePopen.script["write_result"] = False
            FakePopen.script["lines"] = ["err\n"]
            FakePopen.instances = []
            rt = self._runtime(permission_config=AgentPermissionConfig(max_retries=2))
            result = rt.execute(task, message="x")
            self.assertEqual(result.status, AgentResultStatus.FAILURE)
            self.assertEqual(len(FakePopen.instances), 3)  # 1 + 2 retries

    def test_sc19_no_session_cross_talk(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ta = _task(root, "claude", "A")
            tb = _task(root, "claude", "B")
            FakePopen.script["write_result"] = True
            FakePopen.script["payload"] = {
                "task_id": ta.task_id,
                "stock_code": ta.stock_code,
                "snapshot_id": ta.snapshot_id,
                "as_of": ta.as_of,
            }
            FakePopen.script["lines"] = [
                '{"type":"result","session_id":"sess-A","result":"a"}\n'
            ]
            rt = self._runtime()
            ra = rt.execute(ta, message="a")
            FakePopen.script["payload"] = {
                "task_id": tb.task_id,
                "stock_code": tb.stock_code,
                "snapshot_id": tb.snapshot_id,
                "as_of": tb.as_of,
            }
            FakePopen.script["lines"] = [
                '{"type":"result","session_id":"sess-B","result":"b"}\n'
            ]
            rb = rt.execute(tb, message="b")
            self.assertEqual(ra.session_id, "sess-A")
            self.assertEqual(rb.session_id, "sess-B")
            meta_b = json.loads((Path(tb.output_dir) / "meta.json").read_text())
            self.assertEqual(meta_b["session_id"], "sess-B")

    def test_sc20_recovery_meta(self):
        with tempfile.TemporaryDirectory() as td:
            task = _task(Path(td), "codex")
            FakePopen.script["returncode"] = 2
            FakePopen.script["write_result"] = False
            FakePopen.script["lines"] = ["boom\n"]
            rt = self._runtime()
            result = rt.execute(task, message="x")
            self.assertEqual(result.status, AgentResultStatus.FAILURE)
            meta = json.loads((Path(task.output_dir) / "meta.json").read_text())
            self.assertTrue(meta["last_error"])
            self.assertIn("session_id", meta["recovery"])
            self.assertTrue(meta["recovery"]["result_fragment"])

    def test_sc04_metadata_fields(self):
        with tempfile.TemporaryDirectory() as td:
            task = _task(Path(td), "dsh")
            FakePopen.script["payload"] = {
                "task_id": task.task_id,
                "stock_code": task.stock_code,
                "snapshot_id": task.snapshot_id,
                "as_of": task.as_of,
            }
            FakePopen.script["write_result"] = True
            FakePopen.script["lines"] = [
                '{"type":"result","session_id":"meta-sess","result":"ok"}\n'
            ]
            rt = self._runtime()
            rt.execute(task, message="x")
            meta = json.loads((Path(task.output_dir) / "meta.json").read_text())
            for key in (
                "task_id",
                "cli_version",
                "session_id",
                "exit_code",
                "log_path",
                "backend",
            ):
                self.assertIn(key, meta)
            self.assertTrue(Path(meta["log_path"]).exists() or meta["log_path"])

    def test_unknown_backend(self):
        with tempfile.TemporaryDirectory() as td:
            task = _task(Path(td), "codex")
            task = AgentTask(
                task_id=task.task_id,
                role=task.role,
                as_of=task.as_of,
                snapshot_id=task.snapshot_id,
                output_dir=task.output_dir,
                agent_type="nope",
            )
            rt = self._runtime()
            result = rt.execute(task, message="x")
            self.assertEqual(result.status, AgentResultStatus.FAILURE)

    def test_capabilities_no_trading(self):
        caps = self._runtime().describe_capabilities()
        self.assertFalse(caps["trading_tools"])
        self.assertIn("codex", caps["backends"])


class TestStreamRegressionImport(unittest.TestCase):
    def test_claude_parse_still_importable(self):
        from src.agents.claude import parse_stream

        state: dict[str, Any] = {}
        parse_stream(
            '{"type":"result","session_id":"x","result":"y"}', state
        )
        self.assertEqual(state.get("session_id"), "x")


def _silent_sleep_factory(
    cmd,
    cwd=None,
    env=None,
    stdin=None,
    stdout=None,
    stderr=None,
    text=None,
    encoding=None,
    bufsize=None,
):
    """真实静默子进程：忽略业务 argv，启动 /bin/sleep 30（无 stdout）。"""
    import subprocess

    return subprocess.Popen(
        ["/bin/sleep", "30"],
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        bufsize=1,
    )


class TestRealSilentPipeBug001(unittest.TestCase):
    """R003-BUG-001：真实阻塞管道上的超时/取消，Fake 不可掩盖。"""

    def test_s1_real_timeout_status(self):
        with tempfile.TemporaryDirectory() as td:
            task = _task(Path(td), "codex", "timeout-real")
            task = AgentTask(
                task_id=task.task_id,
                role=task.role,
                as_of=task.as_of,
                snapshot_id=task.snapshot_id,
                output_dir=task.output_dir,
                stock_code=task.stock_code,
                agent_type="codex",
                timeout_seconds=1,
                metadata={"max_retries": 0},
            )
            rt = AgentRuntime(
                RuntimeOptions(
                    popen_factory=_silent_sleep_factory,
                    cli_version_provider=lambda b: "test",
                    permission_config=AgentPermissionConfig(),
                )
            )
            t0 = time.monotonic()
            result = rt.execute(task, message="x")
            elapsed = time.monotonic() - t0
            self.assertEqual(result.status, AgentResultStatus.TIMEOUT)
            self.assertLess(elapsed, 5.0, f"timeout took {elapsed}s, expected ~1s")
            self.assertNotIn(task.task_id, rt._running)

    def test_s2_real_cancel_status(self):
        with tempfile.TemporaryDirectory() as td:
            task = _task(Path(td), "claude", "cancel-real")
            task = AgentTask(
                task_id=task.task_id,
                role=task.role,
                as_of=task.as_of,
                snapshot_id=task.snapshot_id,
                output_dir=task.output_dir,
                stock_code=task.stock_code,
                agent_type="claude",
                timeout_seconds=10,
                metadata={"max_retries": 0},
            )
            rt = AgentRuntime(
                RuntimeOptions(
                    popen_factory=_silent_sleep_factory,
                    cli_version_provider=lambda b: "test",
                    permission_config=AgentPermissionConfig(),
                )
            )

            def cancel_soon():
                time.sleep(0.3)
                self.assertTrue(rt.cancel(task.task_id))

            threading.Thread(target=cancel_soon, daemon=True).start()
            t0 = time.monotonic()
            result = rt.execute(task, message="x")
            elapsed = time.monotonic() - t0
            self.assertEqual(result.status, AgentResultStatus.CANCELLED)
            self.assertLess(elapsed, 5.0, f"cancel took {elapsed}s")
            self.assertNotIn(task.task_id, rt._running)

    def test_process_runner_timeout_flag(self):
        import subprocess

        from src.agents.process_runner import CancellableProcess

        popen = subprocess.Popen(
            ["/bin/sleep", "30"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )
        proc = CancellableProcess(popen)
        t0 = time.monotonic()
        outcome = proc.read_stdout_until_done(timeout_seconds=1)
        elapsed = time.monotonic() - t0
        self.assertTrue(outcome.timed_out)
        self.assertFalse(outcome.cancelled)
        self.assertLess(elapsed, 5.0)
        self.assertIsNotNone(popen.poll())


if __name__ == "__main__":
    unittest.main()
