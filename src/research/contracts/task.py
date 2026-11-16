# -*- coding: utf-8 -*-
"""统一 Agent 任务 / 结果协议（AC-01）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional

from src.research.contracts.constants import (
    SCHEMA_AGENT_RESULT,
    SCHEMA_AGENT_TASK,
    AgentResultStatus,
)
from src.research.contracts.validation import (
    SchemaValidationError,
    dumps_json,
    loads_json,
    to_plain_dict,
    validate_payload,
)


@dataclass(frozen=True)
class AgentTask:
    """一次研究 Agent 任务的身份与隔离引用。"""

    task_id: str
    role: str
    as_of: str
    snapshot_id: str
    output_dir: str
    stock_code: Optional[str] = None
    agent_type: Optional[str] = None
    snapshot_ref: Optional[str] = None
    timeout_seconds: Optional[int] = None
    metadata: Mapping[str, Any] = field(default_factory=dict)
    schema: str = SCHEMA_AGENT_TASK

    def to_dict(self) -> dict[str, Any]:
        data = to_plain_dict(self)
        validate_payload("agent_task", data)
        return data

    def to_json(self) -> str:
        return dumps_json(self.to_dict())

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AgentTask":
        payload = dict(data)
        validate_payload("agent_task", payload)
        meta = payload.get("metadata") or {}
        return cls(
            task_id=payload["task_id"],
            role=payload["role"],
            as_of=payload["as_of"],
            snapshot_id=payload["snapshot_id"],
            output_dir=payload["output_dir"],
            stock_code=payload.get("stock_code"),
            agent_type=payload.get("agent_type"),
            snapshot_ref=payload.get("snapshot_ref"),
            timeout_seconds=payload.get("timeout_seconds"),
            metadata=dict(meta),
            schema=payload.get("schema", SCHEMA_AGENT_TASK),
        )

    @classmethod
    def from_json(cls, text: str) -> "AgentTask":
        return cls.from_dict(loads_json(text))


@dataclass(frozen=True)
class AgentResult:
    """结构化任务结果；自然语言 stdout 仅作附属字段。"""

    task_id: str
    status: AgentResultStatus
    as_of: str
    payload_ref: Optional[str] = None
    payload: Optional[Mapping[str, Any]] = None
    error_message: Optional[str] = None
    role: Optional[str] = None
    agent_type: Optional[str] = None
    stock_code: Optional[str] = None
    snapshot_id: Optional[str] = None
    output_dir: Optional[str] = None
    raw_text: Optional[str] = None
    session_id: Optional[str] = None
    returncode: Optional[int] = None
    schema: str = SCHEMA_AGENT_RESULT

    def __post_init__(self) -> None:
        status = (
            self.status
            if isinstance(self.status, AgentResultStatus)
            else AgentResultStatus(self.status)
        )
        if status == AgentResultStatus.SUCCESS:
            has_ref = bool((self.payload_ref or "").strip())
            has_payload = self.payload is not None
            if not has_ref and not has_payload:
                raise SchemaValidationError(
                    "SUCCESS requires non-empty payload_ref or non-null payload; "
                    "raw_text alone is not a structured result"
                )
        elif not (self.error_message or "").strip():
            raise SchemaValidationError(
                "error_message must be non-empty when status is not SUCCESS"
            )

    def to_dict(self) -> dict[str, Any]:
        data = to_plain_dict(self)
        validate_payload("agent_result", data)
        return data

    def to_json(self) -> str:
        return dumps_json(self.to_dict())

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AgentResult":
        payload = dict(data)
        validate_payload("agent_result", payload)
        status = AgentResultStatus(payload["status"])
        return cls(
            task_id=payload["task_id"],
            status=status,
            as_of=payload["as_of"],
            payload_ref=payload.get("payload_ref"),
            payload=payload.get("payload"),
            error_message=payload.get("error_message"),
            role=payload.get("role"),
            agent_type=payload.get("agent_type"),
            stock_code=payload.get("stock_code"),
            snapshot_id=payload.get("snapshot_id"),
            output_dir=payload.get("output_dir"),
            raw_text=payload.get("raw_text"),
            session_id=payload.get("session_id"),
            returncode=payload.get("returncode"),
            schema=payload.get("schema", SCHEMA_AGENT_RESULT),
        )

    @classmethod
    def from_json(cls, text: str) -> "AgentResult":
        return cls.from_dict(loads_json(text))
