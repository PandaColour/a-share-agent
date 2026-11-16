# -*- coding: utf-8 -*-
"""将 Legacy AgentRunResult 适配为结构化 AgentResult。"""

from __future__ import annotations

from typing import Any, Mapping, Optional

from src.agents._result import AgentRunResult
from src.research.contracts.constants import AgentResultStatus
from src.research.contracts.task import AgentResult
from src.research.contracts.validation import SchemaValidationError


def reject_stdout_only_success(payload: Mapping[str, Any]) -> None:
    """
    仅有自然语言 text/raw_text、无结构化 payload 时，不得视为完整成功结果。

    SUCCESS（或缺少 status）均要求非空 payload_ref 或非空 payload。
    """
    status = payload.get("status")
    status_value = status.value if isinstance(status, AgentResultStatus) else status
    has_structure = bool(
        (payload.get("payload_ref") or "").strip()
        if isinstance(payload.get("payload_ref"), str)
        else payload.get("payload_ref")
    ) or payload.get("payload") is not None
    if status_value == AgentResultStatus.SUCCESS.value or status_value is None:
        if not has_structure:
            raise SchemaValidationError(
                "stdout/text alone is not a structured AgentResult; "
                "SUCCESS requires payload_ref and/or payload"
            )


def adapt_agent_run_result(
    legacy: AgentRunResult,
    *,
    task_id: str,
    as_of: str,
    role: Optional[str] = None,
    agent_type: Optional[str] = None,
    stock_code: Optional[str] = None,
    snapshot_id: Optional[str] = None,
    output_dir: Optional[str] = None,
    payload_ref: Optional[str] = None,
    payload: Optional[Mapping[str, Any]] = None,
    explicit_status: Optional[AgentResultStatus] = None,
) -> AgentResult:
    """
    AgentRunResult → AgentResult。

    - returncode==0 且有结构字段时 → SUCCESS（或 explicit_status）
    - returncode!=0 → FAILURE（除非 explicit_status 为 TIMEOUT/CANCELLED）
    - 仅 text、无结构 → FAILURE + 可诊断错误，不伪造 SUCCESS
    - raw_text / session_id / returncode 保留为附属字段
    """
    has_structure = bool(payload_ref or payload)
    if explicit_status is not None:
        status = explicit_status
        error_message = legacy.error
        if status != AgentResultStatus.SUCCESS and not (error_message or "").strip():
            error_message = f"legacy returncode={legacy.returncode}"
    elif not has_structure:
        status = AgentResultStatus.FAILURE
        error_message = (
            "structured payload missing; cannot treat stdout as sole success result"
        )
        if legacy.error:
            error_message = f"{error_message}; legacy_error={legacy.error}"
    elif legacy.returncode != 0:
        status = AgentResultStatus.FAILURE
        error_message = legacy.error or f"non-zero returncode={legacy.returncode}"
    else:
        status = AgentResultStatus.SUCCESS
        error_message = None

    return AgentResult(
        task_id=task_id,
        status=status,
        as_of=as_of,
        payload_ref=payload_ref,
        payload=payload,
        error_message=error_message,
        role=role,
        agent_type=agent_type,
        stock_code=stock_code,
        snapshot_id=snapshot_id,
        output_dir=output_dir,
        raw_text=legacy.text,
        session_id=legacy.session_id,
        returncode=legacy.returncode,
    )
