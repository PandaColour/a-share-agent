# -*- coding: utf-8 -*-
"""
预测档案领域类型（CAP-01 扩展供 CAP-12 / R-012 消费）。

进程内契约；无 HTTP/Swagger。字段语义对齐 SRC-001 §10 / DEC-12-*。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Sequence, Union

from src.research.contracts.constants import DecisionStatus
from src.research.contracts.validation import dumps_json, loads_json, to_plain_dict

UNAVAILABLE = "unavailable"

MARKET_LABELS = frozenset({"bull", "neutral", "bear", "unknown"})
RECORD_KINDS = frozenset({"forward", "replay", "post_hoc_llm"})
ARCHIVE_STATUSES = frozenset(
    {"pending", "awaiting_data", "settled", "invalid"}
)


@dataclass(frozen=True)
class MarketStateSnapshot:
    """
    归档时市场状态（DEC-12-06）。

    label: bull|neutral|bear|unknown
    source: snapshot|market_port|missing
    禁止将 MarketMonitor 默认中性写入有效 bull/neutral/bear。
    """

    label: str
    source: str
    as_of: str
    raw_trend: str = ""
    evidence_ref: str = ""

    def __post_init__(self) -> None:
        if self.label not in MARKET_LABELS:
            raise ValueError(f"invalid market_state.label: {self.label}")
        if self.source not in {"snapshot", "market_port", "missing"}:
            raise ValueError(f"invalid market_state.source: {self.source}")

    def to_dict(self) -> dict[str, Any]:
        return to_plain_dict(self)

    @classmethod
    def missing(cls, as_of: str) -> "MarketStateSnapshot":
        return cls(label="unknown", source="missing", as_of=as_of)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "MarketStateSnapshot":
        return cls(
            label=str(data["label"]),
            source=str(data["source"]),
            as_of=str(data["as_of"]),
            raw_trend=str(data.get("raw_trend") or ""),
            evidence_ref=str(data.get("evidence_ref") or ""),
        )


@dataclass(frozen=True)
class AgentReportRef:
    """归档内 Agent 结论引用（方向用于 Agent 有效性，不抢档案主方向）。"""

    agent_type: str
    direction: str  # BULLISH|BEARISH|NEUTRAL|UNCERTAIN
    summary: str = ""
    report_ref: str = ""

    def to_dict(self) -> dict[str, Any]:
        return to_plain_dict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AgentReportRef":
        return cls(
            agent_type=str(data["agent_type"]),
            direction=str(data["direction"]),
            summary=str(data.get("summary") or ""),
            report_ref=str(data.get("report_ref") or ""),
        )


@dataclass(frozen=True)
class ForecastArchiveInput:
    """
    ForecastArchiveWriter.save 入参（必填校验由 evaluation 执行）。

    horizon_trading_days 默认 5；record_kind 默认 forward。
    market_state 不得省略（缺失须 unknown/missing）。
    """

    task_id: str
    symbol: str
    as_of: str
    generated_at: str
    snapshot_id: str
    industry_thesis_ref: str
    agent_reports: Sequence[AgentReportRef]
    forecast: Mapping[str, Any]
    decision_status: Union[DecisionStatus, str]
    model_versions: Mapping[str, str] = field(default_factory=dict)
    prompt_versions: Mapping[str, str] = field(default_factory=dict)
    market_state: Optional[MarketStateSnapshot] = None
    horizon_trading_days: int = 5
    record_kind: str = "forward"
    forecast_schema_version: str = "forecast.v1"
    prompt_bundle_version: str = "prompt.v1"
    predicted_mid: Optional[float] = None
    predicted_downside: Optional[float] = None
    is_mock: bool = True
    meta: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return to_plain_dict(self)


@dataclass(frozen=True)
class ForecastArchiveRecord:
    """完整预测档案（含结算字段；settled 后幂等保持）。"""

    prediction_id: str
    task_id: str
    symbol: str
    as_of: str
    generated_at: str
    snapshot_id: str
    industry_thesis_ref: str
    agent_reports: Sequence[Mapping[str, Any]]
    forecast: Mapping[str, Any]
    decision_status: str
    model_versions: Mapping[str, str]
    prompt_versions: Mapping[str, str]
    market_state: Mapping[str, Any]
    horizon_trading_days: int
    record_kind: str
    forecast_schema_version: str
    prompt_bundle_version: str
    due_trading_day: str
    status: str = "pending"
    is_mock: bool = True
    predicted_mid: Optional[float] = None
    predicted_downside: Optional[float] = None
    # 结算字段
    actual_return: Optional[Union[float, str]] = None
    mfe: Optional[float] = None
    mae: Optional[float] = None
    forecast_error: Optional[Union[float, str]] = None
    risk_forecast_bias: Optional[Union[float, str]] = None
    risk_bias_status: str = ""
    predicted_direction: str = ""
    actual_direction: str = ""
    direction_correct: Optional[bool] = None
    agent_direction_correct: Mapping[str, bool] = field(default_factory=dict)
    scenario_hit: str = ""
    settled_at: str = ""
    price_adjustment: str = "raw"
    meta: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return to_plain_dict(self)

    def to_json(self) -> str:
        return dumps_json(self.to_dict())

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ForecastArchiveRecord":
        return cls(
            prediction_id=str(data["prediction_id"]),
            task_id=str(data["task_id"]),
            symbol=str(data["symbol"]),
            as_of=str(data["as_of"]),
            generated_at=str(data["generated_at"]),
            snapshot_id=str(data["snapshot_id"]),
            industry_thesis_ref=str(data["industry_thesis_ref"]),
            agent_reports=list(data.get("agent_reports") or []),
            forecast=dict(data.get("forecast") or {}),
            decision_status=str(data["decision_status"]),
            model_versions=dict(data.get("model_versions") or {}),
            prompt_versions=dict(data.get("prompt_versions") or {}),
            market_state=dict(data["market_state"]),
            horizon_trading_days=int(data.get("horizon_trading_days") or 5),
            record_kind=str(data.get("record_kind") or "forward"),
            forecast_schema_version=str(
                data.get("forecast_schema_version") or "forecast.v1"
            ),
            prompt_bundle_version=str(
                data.get("prompt_bundle_version") or "prompt.v1"
            ),
            due_trading_day=str(data["due_trading_day"]),
            status=str(data.get("status") or "pending"),
            is_mock=bool(data.get("is_mock", True)),
            predicted_mid=data.get("predicted_mid"),
            predicted_downside=data.get("predicted_downside"),
            actual_return=data.get("actual_return"),
            mfe=data.get("mfe"),
            mae=data.get("mae"),
            forecast_error=data.get("forecast_error"),
            risk_forecast_bias=data.get("risk_forecast_bias"),
            risk_bias_status=str(data.get("risk_bias_status") or ""),
            predicted_direction=str(data.get("predicted_direction") or ""),
            actual_direction=str(data.get("actual_direction") or ""),
            direction_correct=data.get("direction_correct"),
            agent_direction_correct=dict(
                data.get("agent_direction_correct") or {}
            ),
            scenario_hit=str(data.get("scenario_hit") or ""),
            settled_at=str(data.get("settled_at") or ""),
            price_adjustment=str(data.get("price_adjustment") or "raw"),
            meta=dict(data.get("meta") or {}),
        )

    @classmethod
    def from_json(cls, text: str) -> "ForecastArchiveRecord":
        return cls.from_dict(loads_json(text))
