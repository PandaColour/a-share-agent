# -*- coding: utf-8 -*-
"""分组统计（AC-04；六类指标；DEC-12-05/06）。"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Mapping, Sequence

from src.research.contracts.archive import ForecastArchiveRecord, UNAVAILABLE
from src.research.evaluation.constants import (
    DEFAULT_BENCHMARK_SYMBOL,
    METRIC_VERSION_RISK_BIAS,
    STATUS_SETTLED,
)
from src.research.evaluation.costs import LegacyCostModel, roundtrip_net_return
from src.research.evaluation.store import ForecastArchiveStore


class EvaluationMetricsService:
    """
    默认：仅 settled + record_kind=forward + exclude_post_hoc；
    market_state unknown 默认排除；risk bias unavailable 不进均值分母。
    """

    def __init__(
        self,
        store: ForecastArchiveStore,
        *,
        cost_model: LegacyCostModel | None = None,
        benchmark_symbol: str = DEFAULT_BENCHMARK_SYMBOL,
    ) -> None:
        self._store = store
        self._cost = cost_model or LegacyCostModel()
        self._benchmark = benchmark_symbol

    def query(
        self,
        *,
        group_by: str = "overall",
        as_of: str | None = None,
        exclude_post_hoc: bool = True,
        exclude_unknown_market: bool = True,
        include_replay: bool = False,
    ) -> dict[str, Any]:
        records = self._filter(
            exclude_post_hoc=exclude_post_hoc,
            exclude_unknown_market=exclude_unknown_market,
            include_replay=include_replay,
            as_of=as_of,
        )
        if group_by == "agent_type":
            return self._by_agent(records)
        if group_by == "market_state":
            return self._by_market(records, exclude_unknown_market=exclude_unknown_market)
        return self._overall(records)

    def _filter(
        self,
        *,
        exclude_post_hoc: bool,
        exclude_unknown_market: bool,
        include_replay: bool,
        as_of: str | None,
    ) -> list[ForecastArchiveRecord]:
        out: list[ForecastArchiveRecord] = []
        for r in self._store.list_all():
            if r.status != STATUS_SETTLED:
                continue
            kind = r.record_kind
            if kind == "post_hoc_llm":
                if exclude_post_hoc:
                    continue
            elif kind == "replay":
                if not include_replay:
                    continue
            elif kind != "forward":
                continue
            if as_of and r.settled_at and r.settled_at > as_of:
                continue
            label = str((r.market_state or {}).get("label") or "unknown")
            if exclude_unknown_market and label == "unknown":
                continue
            out.append(r)
        return out

    def _overall(self, records: Sequence[ForecastArchiveRecord]) -> dict[str, Any]:
        return {
            "group_by": "overall",
            "groups": {"all": self._compute_bucket(records)},
            "metadata": self._meta(len(records)),
        }

    def _by_agent(self, records: Sequence[ForecastArchiveRecord]) -> dict[str, Any]:
        buckets: dict[str, list[bool]] = defaultdict(list)
        for r in records:
            for agent, ok in (r.agent_direction_correct or {}).items():
                buckets[agent].append(bool(ok))
        groups = {}
        for agent, flags in buckets.items():
            groups[agent] = {
                "agent_effectiveness": (sum(1 for x in flags if x) / len(flags))
                if flags
                else None,
                "sample_size": len(flags),
            }
        return {
            "group_by": "agent_type",
            "groups": groups,
            "metadata": self._meta(len(records)),
        }

    def _by_market(
        self,
        records: Sequence[ForecastArchiveRecord],
        *,
        exclude_unknown_market: bool,
    ) -> dict[str, Any]:
        buckets: dict[str, list[ForecastArchiveRecord]] = defaultdict(list)
        for r in records:
            label = str((r.market_state or {}).get("label") or "unknown")
            if exclude_unknown_market and label == "unknown":
                continue
            if label in {"bull", "neutral", "bear"}:
                buckets[label].append(r)
            elif not exclude_unknown_market and label == "unknown":
                buckets["unknown"].append(r)
        groups = {k: self._compute_bucket(v) for k, v in buckets.items()}
        return {
            "group_by": "market_state",
            "groups": groups,
            "metadata": self._meta(len(records)),
        }

    def _compute_bucket(self, records: Sequence[ForecastArchiveRecord]) -> dict[str, Any]:
        n = len(records)
        if n == 0:
            return {
                "sample_size": 0,
                "direction_accuracy": None,
                "mean_actual_return": None,
                "mean_excess_return": UNAVAILABLE,
                "mean_risk_forecast_bias": None,
                "mean_net_return_after_cost": None,
                "insufficient": True,
            }
        dir_ok = [r for r in records if r.direction_correct is True]
        returns = [float(r.actual_return) for r in records if isinstance(r.actual_return, (int, float))]
        biases = [
            float(r.risk_forecast_bias)
            for r in records
            if isinstance(r.risk_forecast_bias, (int, float))
            and r.risk_bias_status != UNAVAILABLE
            and r.risk_forecast_bias != UNAVAILABLE
        ]
        nets = [
            roundtrip_net_return(float(r.actual_return), cost_model=self._cost)
            for r in records
            if isinstance(r.actual_return, (int, float))
        ]
        # 超额：无基准序列时 unavailable（DEC-12-02）
        return {
            "sample_size": n,
            "direction_accuracy": len(dir_ok) / n,
            "mean_actual_return": sum(returns) / len(returns) if returns else None,
            "mean_excess_return": UNAVAILABLE,
            "mean_risk_forecast_bias": (sum(biases) / len(biases)) if biases else None,
            "risk_bias_sample_size": len(biases),
            "mean_net_return_after_cost": sum(nets) / len(nets) if nets else None,
            "insufficient": False,
        }

    def _meta(self, sample_size: int) -> dict[str, Any]:
        return {
            "sample_size": sample_size,
            "window": "horizon_trading_days=5",
            "benchmark_id": self._benchmark,
            "cost_model_version": self._cost.version,
            "metric_versions": {
                "risk_forecast_bias": METRIC_VERSION_RISK_BIAS,
            },
        }
