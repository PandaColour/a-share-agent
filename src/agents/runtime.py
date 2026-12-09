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
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Mapping, Optional, Sequence

from src.research.contracts.constants import AgentResultStatus
from src.research.contracts.task import AgentResult, AgentTask
from src.research.contracts.validation import (
    redact_secrets,
)

from src.utils.app_config import load_app_config
from src.utils.hold_stock_io import atomic_write_text
from .json_protocol import extract_json_object
from .payload_file import allows_payload_file, read_payload_file
from .prompts import final_answer_prompt, render_prompt
from .skill_workspace import prepare_workspace, workspace_instructions, claude_skill_permission
from .data_skill_service import DataSkillService

from . import claude as claude_mod
from . import codex as codex_mod
from . import dsh as dsh_mod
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

META_FILENAME = "meta.json"
LOG_FILENAME = "execution.log"
RAW_OUTPUT_FILENAME = "raw_stdout.txt"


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
        if deepseek_adapter is not None:
            raise ValueError("DeepSeek HTTP backend retired; use dsh")

    def describe_capabilities(self) -> dict[str, Any]:
        caps = dict(CAPABILITY_MATRIX)
        caps["trading_tools"] = list(caps.get("trading_tools") or ())
        caps["funds_tools"] = list(caps.get("funds_tools") or ())
        caps["tools"] = list(caps.get("tools") or ())
        caps["backends"] = list(caps.get("backends") or ())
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

        max_retries = (task.metadata or {}).get('max_retries', load_app_config()['agent_max_retries'])
        if type(max_retries) is not int or not 0 <= max_retries <= 20:
            return self._failure_result(task, 'invalid max_retries', status=AgentResultStatus.FAILURE)
        handle = _RunningTask(task.task_id, threading.Event(), profile=profile)
        with self._lock:
            if task.task_id in self._running:
                return self._failure_result(task, 'task already running', status=AgentResultStatus.FAILURE)
            self._running[task.task_id] = handle
        try:
            with DataSkillService(output_dir, as_of=task.as_of,
                                  symbols=(task.metadata or {}).get('research_symbols'),
                                  allow_current_observation=(task.metadata or {}).get('live_research', False)) as service:
                result = self._run_dialogue(task, backend, profile, handle, message,
                                           system_prompt or self._system_prompt, session_id, add_dirs, max_retries)
                if result.status == AgentResultStatus.SUCCESS:
                    payload = dict(result.payload or {}, supplemental_evidence=service.evidence())
                    atomic_write_text(output_dir/'result.json', json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))
                    result = replace(result, payload=payload)
                return result
        finally:
            with self._lock:
                self._running.pop(task.task_id, None)

    def _run_dialogue(self, task, backend, profile, handle, original, system_prompt,
                      session_id, add_dirs, max_retries):
        current_session, message = session_id, original
        errors, attempt = 0, 0
        while True:
            if handle.cancel_event.is_set():
                return self._failure_result(task, 'cancelled', status=AgentResultStatus.CANCELLED)
            attempt += 1
            result = self._run_once(task, backend=backend, profile=clone_profile(profile),
                message=message, system_prompt=system_prompt, session_id=current_session,
                add_dirs=add_dirs, timeout_seconds=task.timeout_seconds, attempt=attempt,
                max_retries=max_retries, handle=handle)
            if handle.cancel_event.is_set() and result.status != AgentResultStatus.CANCELLED:
                result = replace(result, status=AgentResultStatus.CANCELLED,
                                 error_message='cancelled', payload=None, payload_ref=None)
            self._save_session(task, result.session_id, attempt,
                               'PROCESSING' if result.error_message == 'processing' else result.status.value)
            if result.status in (AgentResultStatus.SUCCESS, AgentResultStatus.CANCELLED):
                return result
            processing = result.error_message == 'processing'
            empty = result.error_message == 'empty_response'
            if (processing or empty) and not result.session_id:
                result = replace(result, error_message='无法续跑：CLI 未返回 session_id，需新建会话')
                processing = empty = False
            if processing or empty:
                current_session = result.session_id
                message = render_prompt('continue_processing' if processing else 'repair_empty')
            else:
                # CLI/API/JSON errors always start a fresh conversation.
                current_session = None
                message = render_prompt('restart_error') + '\n\n' + original
            if not processing:
                if errors >= max_retries:
                    return result
                errors += 1
            print(f'[{task.role}/{backend}] ' + ('原会话继续' if current_session else '错误后新建会话')
                  + f' · 第 {attempt + 1} 轮', flush=True)

    def _save_session(self, task, session_id, attempt, status):
        atomic_write_text(Path(task.output_dir) / 'session.json', json.dumps({
            'task_id': task.task_id, 'backend': task.agent_type, 'session_id': session_id,
            'attempt': attempt, 'status': status}, ensure_ascii=False, indent=2))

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
        timeout_seconds: Optional[int],
        attempt: int,
        max_retries: int,
        handle: _RunningTask,
    ) -> AgentResult:
        started = datetime.now(timezone.utc)
        output_dir = resolve_path(task.output_dir)
        log_path = output_dir / LOG_FILENAME
        cancel_event = handle.cancel_event
        turn_dir = output_dir / 'turns' / f'{attempt:04d}'
        turn_dir.mkdir(parents=True, exist_ok=True)
        self._save_session(task, session_id, attempt, 'RUNNING')

        prompt, _unused_stdin, append_prompt_arg = self._prepare_prompt(
            backend, message, system_prompt, session_id, add_dirs
        )
        prompt = prompt.rstrip() + '\n\n' + workspace_instructions(output_dir) + '\n\n' + final_answer_prompt(task)
        prepared = prepare_workspace(output_dir, prompt=prompt, system_prompt=system_prompt)
        prompt_path = prepared.prompt_dir/'prompt.md'
        system_prompt_path = prepared.prompt_dir/'system_prompt.md'
        # CLI inputs must come from staged files, not the in-memory renderer or installed copies.
        prompt = prompt_path.read_text(encoding='utf-8')
        system_prompt = system_prompt_path.read_text(encoding='utf-8')
        from .prompt_audit import prompt_audit
        audit = prompt_audit(task.role, message, prompt, system_prompt, prepared.prompt_dir / 'templates')
        audit.update(task_id=task.task_id, snapshot_id=task.snapshot_id,
                     as_of=task.as_of, prompt_path=str(prompt_path),
                     system_prompt_path=str(system_prompt_path))
        atomic_write_text(turn_dir / 'prompt_audit.json', json.dumps(audit, ensure_ascii=False, indent=2))
        atomic_write_text(turn_dir / 'prompt.md', prompt)
        atomic_write_text(output_dir / 'prompt.md', prompt)
        atomic_write_text(turn_dir / 'system_prompt.md', system_prompt)
        atomic_write_text(output_dir / 'system_prompt.md', system_prompt)

        cmd = build_v2_command(
            profile,
            session_id=session_id,
            add_dirs=None if session_id else add_dirs,
        )
        if backend == "claude" and system_prompt:
            cmd = list(cmd) + ["--append-system-prompt", system_prompt]
        if backend == 'claude':
            cmd = list(cmd) + ['--allowedTools', claude_skill_permission()]
        # 契约自检：默认不得含高权限旗标
        if not profile.elevated:
            assert_command_respects_profile(cmd, profile)

        if append_prompt_arg:
            launch_prompt = prompt
            if backend == 'dsh' and len(prompt.encode('utf-8')) > 128 * 1024:
                # DSH's Node launcher can overflow its stack processing a large
                # argv string. The staged prompt stays exact and immutable for
                # this turn; only the transport instruction is small.
                launch_prompt = render_prompt('large_input',
                    prompt_file=f'turns/{attempt:04d}/prompt.md')
                launch_prompt += '\n\n' + final_answer_prompt(task)
            atomic_write_text(turn_dir / 'launch_prompt.md', launch_prompt)
            cmd = list(cmd) + [launch_prompt]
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
            previous_session = stream_state.get('session_id')
            parsed = self._parse_line(backend, line, stream_state)
            if stream_state.get('session_id') != previous_session:
                self._save_session(task, stream_state.get('session_id'), attempt, 'RUNNING')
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
                timeout_seconds=float(timeout_seconds) if timeout_seconds is not None else None,
                line_callback=on_line,
                stdin_text=stdin_text if use_stdin else None,
            )
            returncode = outcome.returncode
            timed_out = outcome.timed_out
            cancelled = outcome.cancelled or cancel_event.is_set()
            # Preserve an explicitly empty final reply: CLI event JSON is not
            # the model's business result and must never be parsed as one.
            raw_text = stream_state.get('result_text', ''.join(text_parts))
            outcome_error = outcome.error
        except FileNotFoundError as exc:
            outcome_error = str(exc)
            returncode = -1
        except Exception as exc:  # noqa: BLE001 — 转为失败态，不伪成功
            outcome_error = str(exc)
            returncode = -1
        finally:
            handle.process = None

        finished = datetime.now(timezone.utc)
        atomic_write_text(output_dir / RAW_OUTPUT_FILENAME, raw_text or '')
        atomic_write_text(turn_dir / RAW_OUTPUT_FILENAME, raw_text or '')

        policy_after = profile.to_dict()

        status, error_message, payload, payload_ref = self._resolve_structured_result(
            task,
            returncode=returncode,
            timed_out=timed_out,
            cancelled=cancelled,
            raw_text=raw_text,
            outcome_error=outcome_error,
            backend_error=stream_state.get("backend_error"),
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
            "timeout_seconds": timeout_seconds,
            "elapsed_seconds": (finished - started).total_seconds(),
            "backend": backend,
            "permission_profile": policy_after,
            "attempt": attempt,
            "prompt_path": str(prompt_path),
            "system_prompt_path": str(system_prompt_path),
            "skills_staging_dir": str(prepared.skills_dir),
            "max_retries": max_retries,
            "protocol_status": 'processing' if error_message == 'processing' else status.value.lower(),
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
        atomic_write_text(turn_dir / META_FILENAME, (output_dir / META_FILENAME).read_text(encoding='utf-8'))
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
        if backend == "dsh":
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
        return dsh_mod.parse_stream(line, stream_state) or ""

    def _resolve_cli_version(self, backend: str) -> str:
        if self.options.cli_version_provider:
            return self.options.cli_version_provider(backend)
        return f"{executable_name(backend)}:version-not-probed"

    def _resolve_structured_result(
        self,
        task: AgentTask,
        *,
        returncode: int,
        timed_out: bool,
        cancelled: bool,
        raw_text: str,
        outcome_error: Optional[str],
        backend_error: Optional[str] = None,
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
        if backend_error:
            # CLI/API failure text is diagnostic evidence, not a local deadline.
            # A prewritten result file cannot turn an explicit backend error into success.
            return AgentResultStatus.FAILURE, f'backend_error: {backend_error}', None, None

        if returncode != 0:
            return AgentResultStatus.FAILURE, f'process_error: {outcome_error or f"non-zero exit {returncode}"}', None, None
        try:
            envelope = extract_json_object(raw_text)
        except ValueError as exc:
            return AgentResultStatus.FAILURE, f'invalid_result: {exc}', None, None
        if envelope is None:
            return AgentResultStatus.FAILURE, 'empty_response', None, None
        state = envelope.get('status')
        if not isinstance(state, str) or state.lower() not in {'success', 'processing', 'error'}:
            return AgentResultStatus.FAILURE, 'invalid_result: status must be success/processing/error', None, None
        if state.lower() == 'processing':
            return AgentResultStatus.FAILURE, 'processing', None, None
        if state.lower() == 'error':
            detail = redact_secrets({'message': str(envelope.get('message') or 'agent returned error')})['message']
            return AgentResultStatus.FAILURE, f'agent_error: {detail}', None, None
        mismatch = self._correlation_mismatch(task, envelope)
        if mismatch:
            return AgentResultStatus.FAILURE, f'invalid_result: {mismatch}', None, None
        file_result = 'payload_file' in envelope or 'payload_sha256' in envelope
        if file_result:
            if not allows_payload_file(task):
                return AgentResultStatus.FAILURE, 'invalid_result: file payload not enabled', None, None
            try:
                payload = read_payload_file(output_dir, envelope)
            except ValueError as exc:
                return AgentResultStatus.FAILURE, f'invalid_result: {exc}', None, None
        else:
            payload = envelope.get('payload')
        if not isinstance(payload, dict) or not payload:
            return AgentResultStatus.FAILURE, 'invalid_result: success payload must be non-empty object', None, None
        # Preserve business identity if supplied so mismatches cannot be hidden.
        payload = dict(payload)
        if not file_result:
            for key in ('task_id', 'snapshot_id', 'as_of', 'stock_code'):
                if key in envelope:
                    payload.setdefault(key, envelope[key])
        payload_ref = str(output_dir / 'result.json')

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

        try:
            atomic_write_text(payload_ref, json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))
        except (UnicodeEncodeError, RecursionError):
            if not file_result:
                raise
            return AgentResultStatus.FAILURE, 'invalid_result: payload_file cannot be serialized as UTF-8 JSON', None, None
        return AgentResultStatus.SUCCESS, None, payload, payload_ref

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
