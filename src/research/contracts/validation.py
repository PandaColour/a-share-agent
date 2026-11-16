# -*- coding: utf-8 -*-
"""JSON Schema 校验与序列化辅助（内部契约权威层）。"""

from __future__ import annotations

import copy
import json
from dataclasses import asdict, is_dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Mapping, MutableMapping

import jsonschema
from jsonschema import Draft202012Validator

from src.research.contracts.constants import FORBIDDEN_COMPOSITE_SCORE_FIELDS

_SCHEMA_DIR = Path(__file__).resolve().parent / "schemas"
_SCHEMA_CACHE: dict[str, dict[str, Any]] = {}


class SchemaValidationError(ValueError):
    """领域对象未通过 Schema 校验。"""


def load_schema(name: str) -> dict[str, Any]:
    """按文件名加载 Schema（不含 .schema.json 后缀亦可）。"""
    key = name if name.endswith(".schema.json") else f"{name}.schema.json"
    if key not in _SCHEMA_CACHE:
        path = _SCHEMA_DIR / key
        with path.open("r", encoding="utf-8") as fh:
            _SCHEMA_CACHE[key] = json.load(fh)
    return _SCHEMA_CACHE[key]


def validate_payload(schema_name: str, payload: Mapping[str, Any]) -> None:
    """对 dict 做 jsonschema 校验；失败抛 SchemaValidationError。"""
    schema = load_schema(schema_name)
    data = dict(payload)
    _reject_forbidden_score_fields(data)
    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(data), key=lambda e: list(e.path))
    if errors:
        messages = "; ".join(
            f"{'/'.join(str(p) for p in err.path) or '<root>'}: {err.message}"
            for err in errors
        )
        raise SchemaValidationError(messages)


def _reject_forbidden_score_fields(data: Mapping[str, Any]) -> None:
    for key in data.keys():
        if key in FORBIDDEN_COMPOSITE_SCORE_FIELDS:
            raise SchemaValidationError(
                f"forbidden composite score field present: {key}"
            )


def to_plain_dict(obj: Any) -> Any:
    """dataclass / Enum → 可 JSON 序列化的纯 dict/list。"""
    if is_dataclass(obj) and not isinstance(obj, type):
        return {k: to_plain_dict(v) for k, v in asdict(obj).items()}
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, list):
        return [to_plain_dict(x) for x in obj]
    if isinstance(obj, dict):
        return {k: to_plain_dict(v) for k, v in obj.items()}
    return obj


def dumps_json(obj: Any, **kwargs: Any) -> str:
    """结构化对象 → JSON 字符串。"""
    return json.dumps(to_plain_dict(obj), ensure_ascii=False, **kwargs)


def loads_json(text: str) -> Any:
    return json.loads(text)


TOKEN_FIELD_HINTS = frozenset(
    {
        "token",
        "api_key",
        "apikey",
        "authorization",
        "secret",
        "password",
        "deepseek_api_key",
        "v2_api_key",
        "tushare_token",
    }
)


def redact_secrets(value: Any, replacement: str = "***REDACTED***") -> Any:
    """递归脱敏 token/api_key 等字段，供日志与序列化样例使用。"""
    if isinstance(value, Mapping):
        out: MutableMapping[str, Any] = {}
        for key, item in value.items():
            key_l = str(key).lower()
            if key_l in TOKEN_FIELD_HINTS or any(
                hint in key_l for hint in ("token", "api_key", "secret", "password")
            ):
                out[str(key)] = replacement if item not in (None, "") else item
            else:
                out[str(key)] = redact_secrets(item, replacement)
        return dict(out)
    if isinstance(value, list):
        return [redact_secrets(item, replacement) for item in value]
    return copy.deepcopy(value) if isinstance(value, (dict, list)) else value
