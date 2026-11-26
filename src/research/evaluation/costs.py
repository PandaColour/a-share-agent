# -*- coding: utf-8 -*-
"""Legacy 交易成本口径（对齐 AdvancedBacktestEngine）。"""

from __future__ import annotations

from dataclasses import dataclass

from src.research.evaluation.constants import (
    COST_MODEL_VERSION,
    DEFAULT_COMMISSION_RATE,
    DEFAULT_MIN_COMMISSION,
    DEFAULT_NOTIONAL,
    DEFAULT_STAMP_DUTY_RATE,
)


@dataclass(frozen=True)
class LegacyCostModel:
    """
    与 AdvancedBacktestEngine 相同费率字段：
    commission_rate / min_commission / stamp_duty_rate（卖出印花税）。
    """

    commission_rate: float = DEFAULT_COMMISSION_RATE
    min_commission: float = DEFAULT_MIN_COMMISSION
    stamp_duty_rate: float = DEFAULT_STAMP_DUTY_RATE
    version: str = COST_MODEL_VERSION

    def buy_cost(self, notional: float) -> float:
        return max(notional * self.commission_rate, self.min_commission)

    def sell_cost(self, notional: float) -> float:
        commission = max(notional * self.commission_rate, self.min_commission)
        stamp = notional * self.stamp_duty_rate
        return commission + stamp


def roundtrip_net_return(
    gross_return: float,
    *,
    notional: float = DEFAULT_NOTIONAL,
    cost_model: LegacyCostModel | None = None,
) -> float:
    """
    模拟「开仓+平仓」一轮后的净收益（相对名义本金）。

    entry_notional = notional
    exit_notional = notional * (1 + gross_return)
    net = (exit_notional - sell_cost) - (entry_notional + buy_cost)
    return net / entry_notional
    """
    model = cost_model or LegacyCostModel()
    entry = notional
    exit_value = notional * (1.0 + gross_return)
    buy = model.buy_cost(entry)
    sell = model.sell_cost(exit_value)
    net = (exit_value - sell) - (entry + buy)
    return net / entry
