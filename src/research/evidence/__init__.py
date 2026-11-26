# -*- coding: utf-8 -*-
"""
CAP-09：证据校验、观点合并与复核信号（R-009）。

决策前校验层：Schema/状态/时点/来源/存在/未来/矛盾/缺失；
合并保留独立观点；禁止 score 求和与多数买入。
"""

from src.research.evidence.merger import OpinionMerger
from src.research.evidence.models import (
    CHECK_FAIL,
    CHECK_MISSING,
    CHECK_PASS,
    CheckResult,
    MergedOpinion,
    ReportValidationOutcome,
    ReviewSignal,
    ValidationResult,
)
from src.research.evidence.rules import (
    CHK_CONTRADICTION,
    CHK_CRITICAL_GAP,
    CHK_DATA_TIME,
    CHK_EVIDENCE_EXISTS,
    CHK_FUTURE_INFO,
    CHK_SCHEMA,
    CHK_SOURCE,
    CHK_TASK_STATUS,
    REASON_AGENT_CONFLICT,
    REASON_CRITICAL_DATA_MISSING,
    REASON_TASK_FAILED,
)
from src.research.evidence.validator import (
    DictSnapshotContext,
    EvidenceValidator,
    SnapshotEvidencePort,
)

__all__ = [
    "EvidenceValidator",
    "OpinionMerger",
    "DictSnapshotContext",
    "SnapshotEvidencePort",
    "ValidationResult",
    "MergedOpinion",
    "ReviewSignal",
    "ReportValidationOutcome",
    "CheckResult",
    "CHECK_PASS",
    "CHECK_FAIL",
    "CHECK_MISSING",
    "CHK_SCHEMA",
    "CHK_TASK_STATUS",
    "CHK_DATA_TIME",
    "CHK_SOURCE",
    "CHK_EVIDENCE_EXISTS",
    "CHK_FUTURE_INFO",
    "CHK_CONTRADICTION",
    "CHK_CRITICAL_GAP",
    "REASON_AGENT_CONFLICT",
    "REASON_CRITICAL_DATA_MISSING",
    "REASON_TASK_FAILED",
]
