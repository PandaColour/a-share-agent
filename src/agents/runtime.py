# -*- coding: utf-8 -*-
"""
统一安全 Agent Runtime（CAP-03 / R-003）。

提供 execute / cancel / 能力声明；假进程可注入；不复制业务调度。
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Mapping, Optional, Sequence

from src.research.contracts.constants import AgentResultStatus
from src.research.contracts.task import AgentResult, AgentTask
from src.research.contracts.validation import (
    SchemaValidationError,
    redact_secrets,
    validate_payload,
)

from . import claude as claude_mod
from . import codex as codex_mod
from . import cursor as cursor_mod
from ._cli import executable_name
from .permissions import (
    CAPABILITY_MATRIX,
    AgentPermissionConfig,
    PermissionDeniedError,
    PermissionProfile,
    assert_command_respects_profile,
    build_permission_profile,
    build_v2_command,
    clone_profile,
    resolve_backend,
)
from .process_runner import PopenFactory, start_process
from .workspace import (
    WorkspaceIsolationError,
    assert_writable_under_task,
    build_task_env,
    ensure_task_workspace,
    open_snapshot_readonly,
    resolve_path,
)

if TYPE_CHECKING:
    from .deepseek import DeepSeekAdapter

logger = logging.getLogger(__name__)

RESULT_FILENAMES = ("agent_result.json", "result.json")
META_FILENAME = "meta.json"
LOG_FILENAME = "execution.log"
RAW_OUTPUT_FILENAME = "raw_stdout.txt"
INVALID_PAYLOAD_FILENAME = "invalid_payload.json"


@dataclass
class _RunningTask:
    task_id: str
    cancel_event: threading.Event
    process: Any = None
    profile: Optional[PermissionProfile] = None


@dataclass
class RuntimeOptions:
    permission_config: AgentPermissionConfig = field(
        default_factory=AgentPermissionConfig
    )
    credentials: dict[str, str] = field(default_factory=dict)
    source_tree_roots: tuple[str, ...] = field(default_factory=tuple)
    popen_factory: Optional[PopenFactory] = None
    cli_version_provider: Optional[Callable[[str], str]] = None
    clock: Callable[[], float] = time.time


class AgentRuntime:
    """三后端统一 execute/cancel 入口。"""

    def __init__(
        self,
        options: Optional[RuntimeOptions] = None,
        *,
        deepseek_adapter: Optional["DeepSeekAdapter"] = None,
    ) -> None:
        self.options = options or RuntimeOptions()
        self._lock = threading.RLock()
        self._running: dict[str, _RunningTask] = {}
        self._system_prompt: str = ""
        self._deepseek = deepseek_adapter

    def describe_capabilities(self) -> dict[str, Any]:
        from .deepseek import describe_deepseek_capabilities

        caps = dict(CAPABILITY_MATRIX)
        caps["trading_tools"] = list(caps.get("trading_tools") or ())
        caps["funds_tools"] = list(caps.get("funds_tools") or ())
        caps["tools"] = list(caps.get("tools") or ())
        caps["backends"] = list(caps.get("backends") or ())
        caps["deepseek"] = describe_deepseek_capabilities()
        return caps

    def cancel(self, task_id: str) -> bool:
        with self._lock:
            handle = self._running.get(task_id)
            if handle is None:
                return False
            handle.cancel_event.set()
            if handle.process is not None:
                handle.process.terminate()
            return True

    def execute(
        self,
        task: AgentTask,
        *,
        message: str,
        system_prompt: Optional[str] = None,
        session_id: Optional[str] = None,
        add_dirs: Optional[Sequence[str]] = None,
        request_elevated: bool = False,
    ) -> AgentResult:
        try:
            backend = resolve_backend(task.agent_type)
        except ValueError as exc:
            return self._failure_result(task, str(exc), status=AgentResultStatus.FAILURE)

        # R-004：DeepSeek 经统一 execute，走 HTTP Adapter，不复制 subprocess
        if backend == "deepseek":
            return self._execute_deepseek(
                task,
                message=message,
                system_prompt=system_prompt,
                request_elevated=request_elevated
                or bool((task.metadata or {}).get("request_elevated")),
            )

        try:
            profile = build_permission_profile(
                backend,
                config=self.options.permission_config,
                request_elevated=request_elevated
                or bool((task.metadata or {}).get("request_elevated")),
            )
        except PermissionDeniedError as exc:
            return self._failure_result(task, str(exc), status=AgentResultStatus.FAILURE)

        try:
            output_dir = ensure_task_workspace(task.output_dir)
            assert_writable_under_task(output_dir, output_dir)
            for root in self.options.source_tree_roots:
                # 禁止把源码树当作结果目录之外的写入目标；结果目录本身可在仓库内临时区
                resolved_out = resolve_path(output_dir)
                resolved_root = resolve_path(root)
                if resolved_out == resolved_root:
                    raise WorkspaceIsolationError(
                        f"output_dir must not be source tree root: {resolved_out}"
                    )
        except (OSError, WorkspaceIsolationError) as exc:
            return self._failure_result(task, str(exc), status=AgentResultStatus.FAILURE)

        # 恶意外部字段不得改写策略：权限只来自 Python profile
        policy_before = profile.to_dict()
        max_retries = int(
            (task.metadata or {}).get(
                "max_retries", self.options.permission_config.max_retries
            )
        )
        max_retries = max(0, min(max_retries, 5))
        timeout = task.timeout_seconds or self.options.permission_config.default_timeout_seconds

        last_result: Optional[AgentResult] = None
        attempt = 0
        current_session = session_id
        while attempt <= max_retries:
            attempt += 1
            # 重试复用同一安全策略
            profile = clone_profile(profile)
            if profile.to_dict() != policy_before:
                return self._failure_result(
                    task,
                    "permission profile mutated across retry; aborting",
                    status=AgentResultStatus.FAILURE,
                )
            last_result = self._run_once(
                task,
                backend=backend,
                profile=profile,
                message=message,
                system_prompt=system_prompt or self._system_prompt,
                session_id=current_session,
                add_dirs=add_dirs,
                timeout_seconds=timeout,
                attempt=attempt,
                max_retries=max_retries,
            )
            if last_result.status == AgentResultStatus.SUCCESS:
                return last_result
            if last_result.status == AgentResultStatus.CANCELLED:
                return last_result
            if attempt > max_retries:
                break
            # 仅失败/超时重试；保留 session 供恢复但不跨任务
            current_session = last_result.session_id or current_session

        assert last_result is not None
        return last_result

    def _execute_deepseek(
        self,
        task: AgentTask,
        *,
        message: str,
        system_prompt: Optional[str],
        request_elevated: bool,
    ) -> AgentResult:
        from .deepseek import DeepSeekAdapter

        try:
            build_permission_profile(
                "deepseek",
                config=self.options.permission_config,
                request_elevated=request_elevated,
            )
        except PermissionDeniedError as exc:
            return self._failure_result(task, str(exc), status=AgentResultStatus.FAILURE)

        try:
            ensure_task_workspace(task.output_dir)
        except (OSError, WorkspaceIsolationError) as exc:
            return self._failure_result(task, str(exc), status=AgentResultStatus.FAILURE)

        adapter = self._deepseek or DeepSeekAdapter()
        requested = (task.metadata or {}).get("requested_capability")
        cancel_event = threading.Event()
        with self._lock:
            self._running[task.task_id] = _RunningTask(
                task_id=task.task_id, cancel_event=cancel_event
            )
        try:
            if cancel_event.is_set():
                return self._failure_result(
                    task, "cancelled before deepseek request", status=AgentResultStatus.CANCELLED
                )
            return adapter.execute(
                task,
                message=message,
                system_prompt=system_prompt or self._system_prompt,
                requested_capability=str(requested) if requested else None,
            )
        finally:
            with self._lock:
                self._running.pop(task.task_id, None)

    def _run_once(
        self,
        task: AgentTask,
        *,
        backend: str,
        profile: PermissionProfile,
        message: str,
        system_prompt: str,
        session_id: Optional[str],
        add_dirs: Optional[Sequence[str]],
        timeout_seconds: int,
        attempt: int,
        max_retries: int,
    ) -> AgentResult:
        started = datetime.now(timezone.utc)
        output_dir = resolve_path(task.output_dir)
        log_path = output_dir / LOG_FILENAME
        cancel_event = threading.Event()
        handle = _RunningTask(task_id=task.task_id, cancel_event=cancel_event, profile=profile)
        with self._lock:
            self._running[task.task_id] = handle

        cmd = build_v2_command(
            profile,
            session_id=session_id,
            add_dirs=None if session_id else add_dirs,
        )
        if backend == "claude" and system_prompt:
            cmd = list(cmd) + ["--append-system-prompt", system_prompt]
        # 契约自检：默认不得含高权限旗标
        if not profile.elevated:
            assert_command_respects_profile(cmd, profile)

        prompt, _unused_stdin, append_prompt_arg = self._prepare_prompt(
            backend, message, system_prompt, session_id, add_dirs
        )
        if append_prompt_arg:
            cmd = list(cmd) + [prompt]
            stdin_text = None
            use_stdin = False
        else:
            if backend == "codex":
                cmd = list(cmd) + ["-"]
            elif backend == "claude":
                cmd = list(cmd) + ["-p"]
            stdin_text = prompt
            use_stdin = True

        env = build_task_env(
            None,
            backend=backend,
            credentials=self.options.credentials,
        )
        cli_version = self._resolve_cli_version(backend)
        stream_state: dict[str, Any] = {"session_id": session_id}
        text_parts: list[str] = []

        def on_line(line: str) -> None:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open("a", encoding="utf-8") as log_fh:
                safe_line = redact_secrets({"line": line}).get("line", line)
                log_fh.write(safe_line if safe_line.endswith("\n") else safe_line + "\n")
            parsed = self._parse_line(backend, line, stream_state)
            if parsed:
                text_parts.append(parsed)

        outcome_error: Optional[str] = None
        returncode = -1
        timed_out = False
        cancelled = False
        raw_text = ""

        try:
            process = start_process(
                cmd,
                cwd=str(output_dir),
                env=env,
                stdin_pipe=use_stdin,
                popen_factory=self.options.popen_factory,
                cancel_event=cancel_event,
            )
            handle.process = process
            outcome = process.read_stdout_until_done(
                timeout_seconds=float(timeout_seconds),
                line_callback=on_line,
                stdin_text=stdin_text if use_stdin else None,
            )
            returncode = outcome.returncode
            timed_out = outcome.timed_out
            cancelled = outcome.cancelled
            raw_text = (
                stream_state.get("result_text")
                or "".join(text_parts)
                or outcome.stdout_text
            )
            outcome_error = outcome.error
        except FileNotFoundError as exc:
            outcome_error = str(exc)
            returncode = -1
        except Exception as exc:  # noqa: BLE001 — 转为失败态，不伪成功
            outcome_error = str(exc)
            returncode = -1
        finally:
            with self._lock:
                self._running.pop(task.task_id, None)

        finished = datetime.now(timezone.utc)
        (output_dir / RAW_OUTPUT_FILENAME).write_text(raw_text or "", encoding="utf-8")

        policy_after = profile.to_dict()

        status, error_message, payload, payload_ref = self._resolve_structured_result(
            task,
            returncode=returncode,
            timed_out=timed_out,
            cancelled=cancelled,
            raw_text=raw_text,
            outcome_error=outcome_error,
        )

        result = AgentResult(
            task_id=task.task_id,
            status=status,
            as_of=task.as_of,
            payload_ref=payload_ref,
            payload=payload,
            error_message=error_message,
            role=task.role,
            agent_type=backend,
            stock_code=task.stock_code,
            snapshot_id=task.snapshot_id,
            output_dir=str(output_dir),
            raw_text=raw_text,
            session_id=stream_state.get("session_id") or session_id,
            returncode=returncode,
        )

        meta = {
            "task_id": task.task_id,
            "role": task.role,
            "model_name": (task.metadata or {}).get("model_name"),
            "cli_version": cli_version,
            "session_id": result.session_id,
            "exit_code": returncode,
            "log_path": str(log_path),
            "started_at": started.isoformat(),
            "finished_at": finished.isoformat(),
            "backend": backend,
            "permission_profile": policy_after,
            "attempt": attempt,
            "max_retries": max_retries,
            "remaining_retries": max(0, max_retries - attempt),
            "last_error": error_message,
            "status": status.value,
            "recovery": {
                "session_id": result.session_id,
                "result_fragment": str(output_dir / RAW_OUTPUT_FILENAME),
                "payload_ref": payload_ref,
            },
            "cmd": cmd,
        }
        (output_dir / META_FILENAME).write_text(
            json.dumps(redact_secrets(meta), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return result

    def _prepare_prompt(
        self,
        backend: str,
        message: str,
        system_prompt: str,
        session_id: Optional[str],
        add_dirs: Optional[Sequence[str]],
    ) -> tuple[str, bool, bool]:
        """返回 (prompt, use_stdin_unused, append_as_argv)。"""
        if backend == "cursor":
            if session_id:
                return message, False, True
            prompt = message
            if add_dirs:
                directories = "\n".join(f"- {directory}" for directory in add_dirs)
                prompt = (
                    f"{prompt}\n\n[ADDITIONAL DIRECTORIES]\n{directories}\n"
                    f"[/ADDITIONAL DIRECTORIES]"
                )
            if system_prompt:
                prompt = (
                    f"[SYSTEM PROMPT]\n{system_prompt}\n[/SYSTEM PROMPT]\n\n"
                    f"[USER PROMPT]\n{prompt}"
                )
            return prompt, False, True

        if backend == "codex":
            if session_id:
                prompt = message
                if add_dirs:
                    directories = "\n".join(f"- {directory}" for directory in add_dirs)
                    prompt = (
                        f"{prompt}\n\n[ADDITIONAL DIRECTORIES]\n{directories}\n"
                        f"[/ADDITIONAL DIRECTORIES]"
                    )
                return prompt, True, False
            prompt = message
            if system_prompt:
                prompt = (
                    f"[SYSTEM PROMPT]\n{system_prompt}\n[/SYSTEM PROMPT]\n\n"
                    f"[USER PROMPT]\n{message}"
                )
            return prompt, True, False

        # claude
        return message, True, False

    def _parse_line(
        self, backend: str, line: str, stream_state: dict[str, Any]
    ) -> str:
        if backend == "codex":
            return codex_mod.parse_stream(line, stream_state) or ""
        if backend == "claude":
            return claude_mod.parse_stream(line, stream_state) or ""
        return cursor_mod.parse_stream(line, stream_state) or ""

    def _resolve_cli_version(self, backend: str) -> str:
        if self.options.cli_version_provider:
            return self.options.cli_version_provider(backend)
        return f"{executable_name(backend if backend != 'cursor' else 'agent')}:mock"

    def _resolve_structured_result(
        self,
        task: AgentTask,
        *,
        returncode: int,
        timed_out: bool,
        cancelled: bool,
        raw_text: str,
        outcome_error: Optional[str],
    ) -> tuple[
        AgentResultStatus,
        Optional[str],
        Optional[Mapping[str, Any]],
        Optional[str],
    ]:
        output_dir = resolve_path(task.output_dir)

        if cancelled:
            return AgentResultStatus.CANCELLED, outcome_error or "cancelled", None, None
        if timed_out:
            return AgentResultStatus.TIMEOUT, outcome_error or "timeout", None, None

        payload, payload_ref, invalid_reason = self._load_result_payload(task, output_dir)

        if returncode != 0:
            return (
                AgentResultStatus.FAILURE,
                outcome_error or f"non-zero exit {returncode}",
                payload,
                payload_ref,
            )

        if invalid_reason:
            return (
                AgentResultStatus.FAILURE,
                f"invalid_result: {invalid_reason}",
                None,
                None,
            )

        if payload is None and not payload_ref:
            return (
                AgentResultStatus.FAILURE,
                "structured payload missing; cannot treat stdout as sole success result",
                None,
                None,
            )

        # 关联字段必须与 task 一致
        if payload is not None:
            mismatch = self._correlation_mismatch(task, payload)
            if mismatch:
                return (
                    AgentResultStatus.FAILURE,
                    f"invalid_result: {mismatch}",
                    None,
                    None,
                )
            # 外部字段试图改权限时忽略（策略只在 Python）
            for bad_key in (
                "permission_mode",
                "sandbox",
                "system_prompt_override",
                "elevate_tools",
                "trading_enabled",
            ):
                if bad_key in payload:
                    # 不提升权限；剥离后仍可作为业务载荷
                    payload = {k: v for k, v in payload.items() if k != bad_key}

        return AgentResultStatus.SUCCESS, None, payload, payload_ref

    def _load_result_payload(
        self, task: AgentTask, output_dir: Path
    ) -> tuple[Optional[dict[str, Any]], Optional[str], Optional[str]]:
        for name in RESULT_FILENAMES:
            path = output_dir / name
            if not path.is_file():
                continue
            try:
                assert_writable_under_task(path, output_dir)
                text = path.read_text(encoding="utf-8")
                data = json.loads(text)
            except (OSError, json.JSONDecodeError, WorkspaceIsolationError) as exc:
                bad = output_dir / INVALID_PAYLOAD_FILENAME
                try:
                    bad.write_text(path.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")
                except OSError:
                    pass
                return None, None, f"failed to parse {name}: {exc}"

            if not isinstance(data, dict):
                return None, None, f"{name} root must be object"

            # 若文件本身是 AgentResult，抽取 payload
            if data.get("schema") == "research.agent_result.v1":
                try:
                    validate_payload("agent_result", data)
                except SchemaValidationError as exc:
                    return None, None, str(exc)
                inner = data.get("payload")
                ref = data.get("payload_ref") or str(path)
                if isinstance(inner, dict):
                    return inner, ref, None
                if ref:
                    return None, ref, None
                return None, None, "agent_result.json missing payload/payload_ref"

            # 业务结构化对象：要求关联字段
            return data, str(path), None

        return None, None, None

    def _correlation_mismatch(
        self, task: AgentTask, payload: Mapping[str, Any]
    ) -> Optional[str]:
        checks = {
            "task_id": task.task_id,
            "snapshot_id": task.snapshot_id,
            "as_of": task.as_of,
        }
        if task.stock_code is not None:
            checks["stock_code"] = task.stock_code
        for key, expected in checks.items():
            if key in payload and payload.get(key) != expected:
                return f"payload.{key}={payload.get(key)!r} != task.{key}={expected!r}"
        # 若载荷声明了字段则必须一致；若完全缺失关联字段也拒绝（防无关文件冒充）
        missing = [k for k in ("task_id", "snapshot_id", "as_of") if k not in payload]
        if missing:
            return f"payload missing correlation fields: {missing}"
        return None

    def _failure_result(
        self,
        task: AgentTask,
        error: str,
        *,
        status: AgentResultStatus,
    ) -> AgentResult:
        return AgentResult(
            task_id=task.task_id,
            status=status,
            as_of=task.as_of,
            error_message=error,
            role=task.role,
            agent_type=task.agent_type,
            stock_code=task.stock_code,
            snapshot_id=task.snapshot_id,
            output_dir=task.output_dir,
        )


def read_snapshot_bytes(path: str) -> bytes:
    """供测试/调用方只读打开快照。"""
    return open_snapshot_readonly(path)
