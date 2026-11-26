# -*- coding: utf-8 -*-
"""
结果标签隔离（R-016-AC-05）。

将 AC-05 四类标签映射到 CAP-12 record_kind + is_mock，禁止污染写入。
"""

from __future__ import annotations

from typing import Any, Mapping

from src.research.validation.constants import (
    META_EVIDENCE_TIER,
    META_RESULT_LABEL,
    RESULT_LABEL_HISTORICAL_REPLAY,
    RESULT_LABEL_MOCK,
    RESULT_LABEL_POST_HOC_LLM,
    RESULT_LABEL_REAL_FORWARD,
    RESULT_LABELS,
)


class LabelConflictError(ValueError):
    """互斥标签冲突或试图把污染结果标为真实前向成功。"""


def normalize_result_label(label: str) -> str:
    value = str(label or "").strip()
    if value not in RESULT_LABELS:
        raise LabelConflictError(f"invalid result_label={label!r}")
    return value


def to_archive_fields(result_label: str) -> dict[str, Any]:
    """映射到 CAP-12 档案字段 + meta。"""
    label = normalize_result_label(result_label)
    if label == RESULT_LABEL_REAL_FORWARD:
        return {
            "record_kind": "forward",
            "is_mock": False,
            "meta": {
                META_RESULT_LABEL: label,
                META_EVIDENCE_TIER: "real",
            },
        }
    if label == RESULT_LABEL_HISTORICAL_REPLAY:
        return {
            "record_kind": "replay",
            "is_mock": False,
            "meta": {
                META_RESULT_LABEL: label,
                META_EVIDENCE_TIER: "real",
            },
        }
    if label == RESULT_LABEL_POST_HOC_LLM:
        return {
            "record_kind": "post_hoc_llm",
            "is_mock": False,
            "meta": {
                META_RESULT_LABEL: label,
                META_EVIDENCE_TIER: "post_hoc",
            },
        }
    # mock
    return {
        "record_kind": "forward",
        "is_mock": True,
        "meta": {
            META_RESULT_LABEL: RESULT_LABEL_MOCK,
            META_EVIDENCE_TIER: "mock",
        },
    }


def extract_result_label(
    *,
    record_kind: str | None = None,
    is_mock: bool = False,
    meta: Mapping[str, Any] | None = None,
) -> str:
    """从档案字段还原结果标签；meta 优先。"""
    meta = dict(meta or {})
    tagged = meta.get(META_RESULT_LABEL)
    if tagged:
        return normalize_result_label(str(tagged))
    if is_mock:
        return RESULT_LABEL_MOCK
    kind = str(record_kind or "forward")
    if kind == "post_hoc_llm":
        return RESULT_LABEL_POST_HOC_LLM
    if kind == "replay":
        return RESULT_LABEL_HISTORICAL_REPLAY
    return RESULT_LABEL_REAL_FORWARD


def assert_writable_as_real_forward_success(
    *,
    result_label: str,
    claim_success: bool,
) -> None:
    """禁止 post_hoc / mock 写入真实前向成功（AC-05 / NO-009/010）。"""
    label = normalize_result_label(result_label)
    if claim_success and label in {
        RESULT_LABEL_MOCK,
        RESULT_LABEL_POST_HOC_LLM,
    }:
        raise LabelConflictError(
            f"cannot claim real_forward success for result_label={label}"
        )


def merge_label_meta(
    base_meta: Mapping[str, Any] | None,
    result_label: str,
) -> dict[str, Any]:
    fields = to_archive_fields(result_label)
    merged = dict(base_meta or {})
    merged.update(fields["meta"])
    return merged
