# -*- coding: utf-8 -*-
"""ForecastReport 独立类型（AC-03）；禁止 -1～1 综合分字段。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Sequence

from src.research.contracts.constants import (
    SCHEMA_FORECAST_REPORT,
    ForecastScenarioKind,
)
from src.research.contracts.validation import (
    SchemaValidationError,
    dumps_json,
    loads_json,
    to_plain_dict,
    validate_payload,
)


@dataclass(frozen=True)
class ForecastScenario:
    """单一情景：条件、收益范围、主要风险、依据。"""

    kind: ForecastScenarioKind
    conditions: str
    return_range: str
    main_risks: Sequence[str] = field(default_factory=list)
    rationale: str = ""
    subjective_probability: Optional[float] = None
    calibrated: bool = False

    def to_dict(self) -> dict[str, Any]:
        data = to_plain_dict(self)
        # 未校准标记：存在主观概率时 calibrated 必须为 false（字段可显式）
        if data.get("subjective_probability") is not None:
            data["calibrated"] = bool(data.get("calibrated", False))
            data["uncalibrated"] = not data["calibrated"]
        return data


@dataclass(frozen=True)
class ForecastReport:
    """五日情景预测报告（独立于 ResearchReport）。"""

    task_id: str
    stock_code: str
    as_of: str
    horizon_trading_days: int
    scenarios: Sequence[ForecastScenario]
    schema: str = SCHEMA_FORECAST_REPORT

    def _assert_scenario_kinds_complete(self) -> None:
        kinds: set[ForecastScenarioKind] = set()
        for s in self.scenarios:
            if isinstance(s, ForecastScenario):
                kinds.add(
                    s.kind
                    if isinstance(s.kind, ForecastScenarioKind)
                    else ForecastScenarioKind(s.kind)
                )
            elif isinstance(s, Mapping):
                kinds.add(ForecastScenarioKind(s["kind"]))
            else:
                kinds.add(ForecastScenarioKind(getattr(s, "kind")))
        required = {
            ForecastScenarioKind.UPSIDE,
            ForecastScenarioKind.RANGE,
            ForecastScenarioKind.DOWNSIDE,
        }
        if not required.issubset(kinds):
            missing = sorted(k.value for k in required - kinds)
            raise SchemaValidationError(
                f"ForecastReport scenarios must cover UPSIDE/RANGE/DOWNSIDE; missing={missing}"
            )

    def to_dict(self) -> dict[str, Any]:
        self._assert_scenario_kinds_complete()
        data = {
            "schema": self.schema,
            "task_id": self.task_id,
            "stock_code": self.stock_code,
            "as_of": self.as_of,
            "horizon_trading_days": self.horizon_trading_days,
            "scenarios": [
                s.to_dict() if isinstance(s, ForecastScenario) else to_plain_dict(s)
                for s in self.scenarios
            ],
        }
        validate_payload("forecast_report", data)
        return data

    def to_json(self) -> str:
        return dumps_json(self.to_dict())

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ForecastReport":
        payload = dict(data)
        validate_payload("forecast_report", payload)
        scenarios = []
        for item in payload["scenarios"]:
            kind = ForecastScenarioKind(item["kind"])
            scenarios.append(
                ForecastScenario(
                    kind=kind,
                    conditions=item["conditions"],
                    return_range=item["return_range"],
                    main_risks=list(item.get("main_risks") or []),
                    rationale=item.get("rationale") or "",
                    subjective_probability=item.get("subjective_probability"),
                    calibrated=bool(item.get("calibrated", False)),
                )
            )
        return cls(
            task_id=payload["task_id"],
            stock_code=payload["stock_code"],
            as_of=payload["as_of"],
            horizon_trading_days=int(payload["horizon_trading_days"]),
            scenarios=scenarios,
            schema=payload.get("schema", SCHEMA_FORECAST_REPORT),
        )

    @classmethod
    def from_json(cls, text: str) -> "ForecastReport":
        return cls.from_dict(loads_json(text))
