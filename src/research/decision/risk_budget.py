# -*- coding: utf-8 -*-
"""仓位预算与 RiskManager 适配（DEC-05 / DEC-06 配置）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Optional

import pandas as pd

from src.research.decision.ports import RiskSnapshot

# DEC-06 内嵌默认（position_exit_source=builtin_default）
DEFAULT_POSITION_EXIT: dict[str, Any] = {
    "sell_risk_levels": ["极高"],
    "reduce_risk_levels": ["高"],
    "sell_min_risk_score": 0.8,
    "reduce_min_risk_score": 0.6,
    "major_risk_forces_sell": True,
    "thesis_invalid_action": "REVIEW_REQUIRED",
}

DEFAULT_MAX_POSITION_SIZE = 0.12


@dataclass(frozen=True)
class PositionExitConfig:
    sell_risk_levels: tuple[str, ...]
    reduce_risk_levels: tuple[str, ...]
    sell_min_risk_score: float
    reduce_min_risk_score: float
    major_risk_forces_sell: bool
    thesis_invalid_action: str
    source: str = "builtin_default"

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any] | None) -> "PositionExitConfig":
        data = dict(DEFAULT_POSITION_EXIT)
        source = "builtin_default"
        if raw:
            data.update(dict(raw))
            source = "config"
        # 禁止默认下调放宽：若配置低于内嵌默认，钳制回默认
        sell_min = float(data.get("sell_min_risk_score", 0.8))
        reduce_min = float(data.get("reduce_min_risk_score", 0.6))
        sell_min = max(sell_min, float(DEFAULT_POSITION_EXIT["sell_min_risk_score"]))
        reduce_min = max(reduce_min, float(DEFAULT_POSITION_EXIT["reduce_min_risk_score"]))
        return cls(
            sell_risk_levels=tuple(data.get("sell_risk_levels") or ["极高"]),
            reduce_risk_levels=tuple(data.get("reduce_risk_levels") or ["高"]),
            sell_min_risk_score=sell_min,
            reduce_min_risk_score=reduce_min,
            major_risk_forces_sell=bool(data.get("major_risk_forces_sell", True)),
            thesis_invalid_action=str(
                data.get("thesis_invalid_action") or "REVIEW_REQUIRED"
            ),
            source=source,
        )


def resolve_max_position_size(config: Mapping[str, Any] | None) -> float:
    """V2 risk_parameters.max_position_size 或默认 0.12。"""
    if not config:
        return DEFAULT_MAX_POSITION_SIZE
    risk = config.get("risk_parameters") if isinstance(config.get("risk_parameters"), Mapping) else config
    if isinstance(risk, Mapping) and risk.get("max_position_size") is not None:
        return float(risk["max_position_size"])
    return DEFAULT_MAX_POSITION_SIZE


def resolve_position_exit(config: Mapping[str, Any] | None) -> PositionExitConfig:
    if not config:
        return PositionExitConfig.from_mapping(None)
    risk = config.get("risk_parameters") if isinstance(config.get("risk_parameters"), Mapping) else {}
    exit_cfg = None
    if isinstance(risk, Mapping):
        exit_cfg = risk.get("position_exit")
    if exit_cfg is None and isinstance(config.get("position_exit"), Mapping):
        exit_cfg = config.get("position_exit")
    return PositionExitConfig.from_mapping(exit_cfg if isinstance(exit_cfg, Mapping) else None)


def stricter_position(
    *,
    config_max: float,
    risk_recommendation: Optional[float],
    remaining_budget: float,
    suggested: Optional[float] = None,
) -> float:
    """取配置上限、RiskManager 建议、剩余预算、显式建议的更严值。"""
    candidates = [float(config_max), float(remaining_budget)]
    if risk_recommendation is not None:
        candidates.append(float(risk_recommendation))
    if suggested is not None:
        candidates.append(float(suggested))
    return max(0.0, min(candidates))


def wrap_risk_manager_assess(
    data: pd.DataFrame,
    *,
    indicators: Mapping[str, Any] | None = None,
    symbol: str | None = None,
) -> RiskSnapshot:
    """包装 RiskManager.assess_risk；不把其当最终状态机。"""
    from src.agents.risk_manager import RiskManager

    rm = RiskManager()
    result = rm.assess_risk(data, indicators=dict(indicators or {}), symbol=symbol)
    return RiskSnapshot(
        risk_level=result.get("risk_level"),
        risk_score=float(result["risk_score"]) if result.get("risk_score") is not None else None,
        position_recommendation=(
            float(result["position_recommendation"])
            if result.get("position_recommendation") is not None
            else None
        ),
        risk_factors=list(result.get("risk_factors") or []),
        source="risk_manager.assess_risk",
    )
