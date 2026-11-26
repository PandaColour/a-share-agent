# -*- coding: utf-8 -*-
"""
ForecastReport 组装（R-008-AC-07/08）。

禁止多数决伪成功；禁止 -1～1 综合分；概率标未校准。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Optional, Sequence

from src.research.contracts import (
    Direction,
    ForecastReport,
    ForecastScenario,
    ForecastScenarioKind,
    ResearchReport,
)
from src.research.contracts.constants import FORBIDDEN_COMPOSITE_SCORE_FIELDS
from src.research.contracts.validation import SchemaValidationError
from src.research.tracking.constants import DEFAULT_HORIZON_DAYS, ReportStatus
from src.research.tracking.report_utils import reject_trade_actions


@dataclass(frozen=True)
class ForecastRequest:
    """预测组装输入（避免长参数表；字段语义同原 assemble 参数）。"""

    task_id: str
    stock_code: str
    as_of: str
    horizon_trading_days: int = DEFAULT_HORIZON_DAYS


@dataclass(frozen=True)
class ForecastBaseline:
    """可复算点估计与波动带（GR-008；来自 Python 统计）。"""

    predicted_mid: float
    volatility: float


@dataclass(frozen=True)
class ForecastAssemblyResult:
    forecast: Optional[ForecastReport]
    disagreements: Sequence[str] = ()
    failed_agents: Sequence[str] = ()
    status: str = ReportStatus.SUCCESS.value
    notes: Sequence[str] = ()

    def to_dict(self) -> dict[str, Any]:
        data = {
            "forecast": self.forecast.to_dict() if self.forecast else None,
            "disagreements": list(self.disagreements),
            "failed_agents": list(self.failed_agents),
            "status": self.status,
            "notes": list(self.notes),
        }
        reject_trade_actions(data)
        for key in FORBIDDEN_COMPOSITE_SCORE_FIELDS:
            if key in data:
                raise SchemaValidationError(f"forbidden composite score field: {key}")
        return data


def _numeric_bands(
    predicted_mid: Optional[float], volatility: Optional[float]
) -> Optional[dict[str, Any]]:
    if predicted_mid is None or volatility is None:
        return None
    try:
        mid = float(predicted_mid)
        sigma = abs(float(volatility))
    except (TypeError, ValueError):
        return None
    if sigma <= 0:
        return None
    return {
        "mid": mid,
        "upside": (mid + 0.5 * sigma, mid + 1.5 * sigma),
        "range": (mid - 0.5 * sigma, mid + 0.5 * sigma),
        "downside": (mid - 1.5 * sigma, mid - 0.5 * sigma),
    }


def _range_text(
    numeric: Optional[Mapping[str, Any]], label: str, fallback: str
) -> str:
    if numeric is None:
        return fallback
    low, high = numeric[label]
    return f"{low:.4f}~{high:.4f}"


def _forecast_status(failed: Sequence[str], disagreements: Sequence[str]) -> str:
    if failed and disagreements:
        return "REVIEW"
    if failed:
        return "PARTIAL"
    if disagreements:
        return "CONFLICT"
    return ReportStatus.SUCCESS.value


def assemble_forecast(
    request: ForecastRequest,
    reports: Mapping[str, ResearchReport],
    *,
    baseline: Optional[ForecastBaseline] = None,
) -> ForecastAssemblyResult:
    failed = [
        name
        for name, rep in reports.items()
        if str(rep.status) == ReportStatus.FAILED.value
    ]
    directions = {
        name: rep.direction if isinstance(rep.direction, Direction) else Direction(rep.direction)
        for name, rep in reports.items()
        if str(rep.status) != ReportStatus.FAILED.value
    }
    disagreements: list[str] = []
    unique_dirs = {d for d in directions.values() if d != Direction.UNCERTAIN}
    if Direction.BULLISH in unique_dirs and Direction.BEARISH in unique_dirs:
        bull = [n for n, d in directions.items() if d == Direction.BULLISH]
        bear = [n for n, d in directions.items() if d == Direction.BEARISH]
        disagreements.append(f"direction_conflict:bullish={bull};bearish={bear}")

    # 禁止多数决：不把冲突折叠为单一系统方向
    notes: list[str] = []
    if failed:
        notes.append(f"failed_agents_preserved:{failed}")
    if disagreements:
        notes.append("conflicts_preserved_for_downstream")

    missing_deps = list(failed)
    risk_boost = "elevated" if failed or disagreements else "baseline"
    # GR-008：有可复算的统计基线时给三情景数值区间；点估计为 60 日均值漂移基线
    numeric = _numeric_bands(
        baseline.predicted_mid if baseline is not None else None,
        baseline.volatility if baseline is not None else None,
    )
    baseline_note = (
        "historical 60d-mean drift baseline x5 with volatility bands; not calibrated"
        if numeric is not None
        else ""
    )

    scenarios = [
        ForecastScenario(
            kind=ForecastScenarioKind.UPSIDE,
            conditions="continuation of constructive drivers without thesis invalidation",
            return_range=_range_text(numeric, "upside", "positive_short_horizon"),
            main_risks=["failed_agents"] + list(disagreements) if failed or disagreements else ["execution_gap"],
            rationale=(
                "based on non-failed role drivers; conflicts are preserved without vote aggregation"
                + (f"; {baseline_note}" if baseline_note else "")
            ),
            subjective_probability=0.34 if not failed else 0.2,
            calibrated=False,
        ),
        ForecastScenario(
            kind=ForecastScenarioKind.RANGE,
            conditions="mixed signals / incomplete window / degraded flow",
            return_range=_range_text(numeric, "range", "near_flat"),
            main_risks=[risk_boost],
            rationale=(
                "default range when roles disagree or data partial"
                + (f"; {baseline_note}" if baseline_note else "")
            ),
            subjective_probability=0.33,
            calibrated=False,
        ),
        ForecastScenario(
            kind=ForecastScenarioKind.DOWNSIDE,
            conditions="risk flags, holding risk, or bearish role confirmation",
            return_range=_range_text(numeric, "downside", "negative_short_horizon"),
            main_risks=list(disagreements) or ["macro_or_idiosyncratic_shock"],
            rationale=(
                "independent risk view retained; no vote override"
                + (f"; {baseline_note}" if baseline_note else "")
            ),
            subjective_probability=0.33 if not failed else 0.45,
            calibrated=False,
        ),
    ]

    forecast = ForecastReport(
        task_id=request.task_id,
        stock_code=request.stock_code,
        as_of=request.as_of,
        horizon_trading_days=int(request.horizon_trading_days),
        scenarios=scenarios,
    )
    # 触发完整性校验
    forecast.to_dict()

    status = _forecast_status(failed, disagreements)

    if missing_deps:
        notes.append(f"scenario_dependency_gaps:{missing_deps}")

    return ForecastAssemblyResult(
        forecast=forecast,
        disagreements=tuple(disagreements),
        failed_agents=tuple(failed),
        status=status,
        notes=tuple(notes),
    )
