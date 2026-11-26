# -*- coding: utf-8 -*-
"""
历史相似案例领域类型（CAP-01 扩展供 CAP-11 / R-011 消费）。

进程内契约；无 HTTP/Swagger。字段语义对齐 SRC-001 §10 / DEC-11-04/05。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Sequence, Union

from src.research.contracts.constants import (
    DEFAULT_FEATURE_VERSION,
    FEATURE_MISSING,
    SCHEMA_FEATURE_VECTOR,
    SCHEMA_HISTORICAL_CASE,
)
from src.research.contracts.validation import dumps_json, loads_json, to_plain_dict

# 数值特征或显式 missing
FeatureValue = Union[float, str]


@dataclass(frozen=True)
class FeatureDimension:
    """
    单维可解释特征。

    value: float 或 FEATURE_MISSING（\"missing\"）。
    source_ref: 可追溯原始资料引用。
    available_at: 该维数据可得时间，须 ≤ 查询 as_of。
    """

    name: str
    value: FeatureValue
    source_ref: str
    available_at: str

    @property
    def is_missing(self) -> bool:
        return self.value == FEATURE_MISSING or self.value is None


@dataclass(frozen=True)
class FeatureVector:
    """
    目标或案例的特征向量（含版本）。

    优先维：return_20d / volatility_20d / relative_volume /
    industry_state / market_state / drawdown（DEC-11-04）。
    """

    symbol: str
    as_of: str
    dimensions: Mapping[str, FeatureDimension]
    feature_version: str = DEFAULT_FEATURE_VERSION
    snapshot_id: str = ""
    schema: str = SCHEMA_FEATURE_VECTOR

    def get(self, name: str) -> FeatureDimension | None:
        return self.dimensions.get(name)

    def numeric_map(self) -> dict[str, float]:
        """仅返回非 missing 的数值维（离散状态不纳入距离）。"""
        out: dict[str, float] = {}
        for name, dim in self.dimensions.items():
            if dim.is_missing:
                continue
            if isinstance(dim.value, (int, float)) and not isinstance(dim.value, bool):
                out[name] = float(dim.value)
        return out

    def to_dict(self) -> dict[str, Any]:
        return to_plain_dict(self)

    def to_json(self) -> str:
        return dumps_json(self.to_dict())

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "FeatureVector":
        raw_dims = data.get("dimensions") or {}
        dims: dict[str, FeatureDimension] = {}
        for name, payload in raw_dims.items():
            if isinstance(payload, FeatureDimension):
                dims[name] = payload
                continue
            dims[name] = FeatureDimension(
                name=payload.get("name", name),
                value=payload["value"],
                source_ref=str(payload.get("source_ref") or ""),
                available_at=str(payload.get("available_at") or ""),
            )
        return cls(
            symbol=str(data["symbol"]),
            as_of=str(data["as_of"]),
            dimensions=dims,
            feature_version=str(data.get("feature_version") or DEFAULT_FEATURE_VERSION),
            snapshot_id=str(data.get("snapshot_id") or ""),
            schema=str(data.get("schema") or SCHEMA_FEATURE_VECTOR),
        )

    @classmethod
    def from_json(cls, text: str) -> "FeatureVector":
        return cls.from_dict(loads_json(text))


@dataclass(frozen=True)
class HistoricalCase:
    """
    可追溯历史案例记录。

    真实案例必须带 source_ref 且 is_mock=False；
    Mock 必须 is_mock=True，不得进入真实优势统计集（NO-010）。
    """

    case_id: str
    symbol: str
    event_time: str
    source_ref: str
    is_mock: bool
    features: FeatureVector
    schema: str = SCHEMA_HISTORICAL_CASE
    meta: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return to_plain_dict(self)

    def to_json(self) -> str:
        return dumps_json(self.to_dict())

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "HistoricalCase":
        feats = data["features"]
        features = (
            feats
            if isinstance(feats, FeatureVector)
            else FeatureVector.from_dict(feats)
        )
        return cls(
            case_id=str(data["case_id"]),
            symbol=str(data["symbol"]),
            event_time=str(data["event_time"]),
            source_ref=str(data.get("source_ref") or ""),
            is_mock=bool(data.get("is_mock", False)),
            features=features,
            schema=str(data.get("schema") or SCHEMA_HISTORICAL_CASE),
            meta=dict(data.get("meta") or {}),
        )

    @classmethod
    def from_json(cls, text: str) -> "HistoricalCase":
        return cls.from_dict(loads_json(text))


@dataclass(frozen=True)
class SimilarCaseHit:
    """相似检索命中项（含解释，不含盈利概率）。"""

    case_id: str
    event_time: str
    source_ref: str
    is_mock: bool
    similarity: float
    explanation: Mapping[str, Any]
    features: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return to_plain_dict(self)


@dataclass(frozen=True)
class SimilaritySearchResult:
    """
    SimilaritySearch.query 出参。

    status: ok | insufficient_samples | error
    禁止字段：profit_probability（NO-013）。
    """

    status: str
    cases: Sequence[SimilarCaseHit] = field(default_factory=tuple)
    feature_version: str = DEFAULT_FEATURE_VERSION
    stats_version: str = ""
    sample_size: int = 0
    min_samples_required: int = 5
    reason: str = ""
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return to_plain_dict(self)


@dataclass(frozen=True)
class HistoryEvidence:
    """
    HistoryStatsPort.get_evidence 出参。

    advantage_proven：本项恒为 False（DEC-11-05）；真值裁决归 R-012。
    """

    feature_version: str
    stats_version: str
    sample_size: int
    case_ids: Sequence[str]
    advantage_proven: bool
    advantage_reason: str
    min_samples_required: int = 5
    is_mock_only: bool = False
    status: str = "ok"

    def to_dict(self) -> dict[str, Any]:
        return to_plain_dict(self)
