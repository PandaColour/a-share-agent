# -*- coding: utf-8 -*-
"""Legacy 成本后对照（AC-05；不反向写入 Decision）。"""

from __future__ import annotations

from typing import Any, Mapping, Optional

from src.research.contracts.archive import ForecastArchiveRecord
from src.research.evaluation.costs import LegacyCostModel, roundtrip_net_return
from src.research.evaluation.store import ForecastArchiveStore


class LegacyBaselineCompare:
    """
    同标的同时点成本后收益对照。

    输出含 comparability_limits；**不**产出决策指令或买入分数。
    """

    def __init__(
        self,
        store: ForecastArchiveStore,
        *,
        cost_model: LegacyCostModel | None = None,
    ) -> None:
        self._store = store
        self._cost = cost_model or LegacyCostModel()

    def compare(
        self,
        prediction_id: str,
        *,
        legacy_gross_return: float | None = None,
    ) -> dict[str, Any]:
        rec = self._store.get(prediction_id)
        if rec is None:
            return {"error": "not_found", "prediction_id": prediction_id}
        if not isinstance(rec.actual_return, (int, float)):
            return {
                "error": "not_settled",
                "prediction_id": prediction_id,
                "status": rec.status,
            }
        v2_net = roundtrip_net_return(float(rec.actual_return), cost_model=self._cost)
        legacy_gross = (
            float(legacy_gross_return)
            if legacy_gross_return is not None
            else float(rec.actual_return)
        )
        legacy_net = roundtrip_net_return(legacy_gross, cost_model=self._cost)
        return {
            "prediction_id": prediction_id,
            "symbol": rec.symbol,
            "as_of": rec.as_of,
            "v2_gross_return": float(rec.actual_return),
            "v2_net_return_after_cost": v2_net,
            "legacy_gross_return": legacy_gross,
            "legacy_net_return_after_cost": legacy_net,
            "cost_model_version": self._cost.version,
            "cost_rates": {
                "commission_rate": self._cost.commission_rate,
                "min_commission": self._cost.min_commission,
                "stamp_duty_rate": self._cost.stamp_duty_rate,
            },
            "comparability_limits": [
                "same_symbol_same_as_of_window",
                "cost_formula_aligned_AdvancedBacktestEngine",
                "not_a_trading_signal",
                "does_not_write_decision",
            ],
            # 明确禁止字段
            "decision_instruction": None,
            "buy_score": None,
        }
