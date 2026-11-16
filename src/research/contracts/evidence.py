# -*- coding: utf-8 -*-
"""Evidence 引用骨架（供 R-002/R-009 充实）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Optional

from src.research.contracts.constants import SCHEMA_EVIDENCE
from src.research.contracts.validation import dumps_json, loads_json, to_plain_dict, validate_payload


@dataclass(frozen=True)
class Evidence:
    """证据引用：id / 来源 / 时点 / 载荷引用 / 有效性标记。"""

    evidence_id: str
    source: str
    as_of_or_available_at: str
    payload_ref: Optional[str] = None
    summary: Optional[str] = None
    is_valid: bool = True
    schema: str = SCHEMA_EVIDENCE

    def to_dict(self) -> dict[str, Any]:
        data = to_plain_dict(self)
        validate_payload("evidence", data)
        return data

    def to_json(self) -> str:
        return dumps_json(self.to_dict())

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Evidence":
        payload = dict(data)
        validate_payload("evidence", payload)
        return cls(
            evidence_id=payload["evidence_id"],
            source=payload["source"],
            as_of_or_available_at=payload["as_of_or_available_at"],
            payload_ref=payload.get("payload_ref"),
            summary=payload.get("summary"),
            is_valid=bool(payload.get("is_valid", True)),
            schema=payload.get("schema", SCHEMA_EVIDENCE),
        )

    @classmethod
    def from_json(cls, text: str) -> "Evidence":
        return cls.from_dict(loads_json(text))
