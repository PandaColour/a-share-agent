# -*- coding: utf-8 -*-
"""
TrackingWorkflow：双池输入 → 同快照四角色 → ForecastReport（R-008）。

可被 CAP-05 DAG 本地直调；不自建第二套调度。
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from src.research.contracts import ResearchReport
from src.research.tracking.agents import (
    run_event_agent,
    run_flow_agent,
    run_price_agent,
    run_risk_agent,
)
from src.research.tracking.constants import (
    AGENT_EVENT,
    AGENT_FLOW,
    AGENT_PRICE,
    AGENT_RISK,
    PROMPT_VERSION,
)
from src.research.tracking.forecast import (
    ForecastAssemblyResult,
    ForecastBaseline,
    ForecastRequest,
    assemble_forecast,
)
from src.research.tracking.pool_input import (
    TrackingUniverse,
    WatchlistReadPort,
    build_tracking_universe,
)
from src.research.tracking.report_utils import attach_meta, reject_trade_actions
from src.research.tracking.snapshot_view import TrackingSnapshotPort, TrackingSnapshotView

# 预测统计基线的最小窗口/样本（GR-008）
MIN_BASELINE_TRADING_DAYS = 6
BASELINE_SAMPLE_DAYS = 5


@dataclass
class SymbolTrackingResult:
    stock_code: str
    snapshot_id: str
    as_of: str
    pool_source: str
    reports: Mapping[str, ResearchReport]
    report_metas: Mapping[str, Mapping[str, Any]]
    forecast: ForecastAssemblyResult
    data_identity: str = "mock"

    def to_dict(self) -> dict[str, Any]:
        data = {
            "stock_code": self.stock_code,
            "snapshot_id": self.snapshot_id,
            "as_of": self.as_of,
            "pool_source": self.pool_source,
            "reports": {k: v.to_dict() for k, v in self.reports.items()},
            "report_metas": dict(self.report_metas),
            "forecast": self.forecast.to_dict(),
            "data_identity": self.data_identity,
            "prompt_version": PROMPT_VERSION,
        }
        reject_trade_actions(data)
        return data


@dataclass
class TrackingWorkflowResult:
    universe: TrackingUniverse
    snapshot_id: str
    as_of: str
    symbols: Sequence[SymbolTrackingResult] = field(default_factory=tuple)
    errors: Sequence[str] = field(default_factory=tuple)
    data_identity: str = "mock"

    def to_dict(self) -> dict[str, Any]:
        data = {
            "universe": self.universe.to_dict(),
            "snapshot_id": self.snapshot_id,
            "as_of": self.as_of,
            "symbols": [s.to_dict() for s in self.symbols],
            "errors": list(self.errors),
            "data_identity": self.data_identity,
            "prompt_version": PROMPT_VERSION,
        }
        reject_trade_actions(data)
        return data


@dataclass
class TrackingWorkflow:
    """日跟踪 Workflow。"""

    watchlist_port: WatchlistReadPort
    snapshot_port: TrackingSnapshotPort
    hold_stock_path: Optional[str | Path] = None
    output_dir: Optional[str | Path] = None
    fail_agents: Sequence[str] = field(default_factory=tuple)
    drafts: Mapping[str, Mapping[str, Mapping[str, Any]]] = field(default_factory=dict)
    # drafts[symbol][agent_type] = draft dict

    def run(
        self,
        *,
        as_of: str,
        hold_stocks: Optional[Sequence[Mapping[str, Any]]] = None,
        data_identity: str = "mock",
        symbols_filter: Optional[Sequence[str]] = None,
    ) -> TrackingWorkflowResult:
        universe = build_tracking_universe(
            self.watchlist_port,
            hold_stock_path=self.hold_stock_path,
            hold_stocks=hold_stocks,
            data_identity=data_identity,
        )
        symbols = list(universe.symbols)
        if symbols_filter:
            allow = {str(s).upper() for s in symbols_filter}
            symbols = [s for s in symbols if s in allow]

        if not symbols:
            return TrackingWorkflowResult(
                universe=universe,
                snapshot_id="",
                as_of=as_of,
                symbols=(),
                errors=("empty_universe",),
                data_identity=data_identity,
            )

        snapshot = self.snapshot_port.get_tracking_snapshot(as_of, symbols)
        results: list[SymbolTrackingResult] = []
        errors: list[str] = []

        for sym in symbols:
            try:
                results.append(
                    self._run_symbol(
                        sym,
                        universe=universe,
                        snapshot=snapshot,
                        data_identity=data_identity,
                    )
                )
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{sym}:{exc}")

        out = TrackingWorkflowResult(
            universe=universe,
            snapshot_id=snapshot.snapshot_id,
            as_of=snapshot.as_of,
            symbols=tuple(results),
            errors=tuple(errors),
            data_identity=data_identity,
        )
        if self.output_dir is not None:
            self._persist(out)
        return out

    def _run_symbol(
        self,
        stock_code: str,
        *,
        universe: TrackingUniverse,
        snapshot: TrackingSnapshotView,
        data_identity: str,
    ) -> SymbolTrackingResult:
        drafts = dict(self.drafts.get(stock_code) or {})
        fail = {a.upper() for a in self.fail_agents}

        price = run_price_agent(
            stock_code=stock_code,
            snapshot=snapshot,
            task_id=f"{stock_code}-PRICE",
            draft=drafts.get(AGENT_PRICE),
        )
        event = run_event_agent(
            stock_code=stock_code,
            snapshot=snapshot,
            task_id=f"{stock_code}-EVENT",
            draft=drafts.get(AGENT_EVENT),
        )
        flow = run_flow_agent(
            stock_code=stock_code,
            snapshot=snapshot,
            task_id=f"{stock_code}-FLOW",
            draft=drafts.get(AGENT_FLOW),
            force_failure=AGENT_FLOW in fail,
        )
        holding = universe.holding_risk.get(stock_code)
        thesis = universe.thesis_refs.get(stock_code) or {}
        peer_bullish = []
        if price.direction.value == "BULLISH":
            peer_bullish.append("price_bullish")
        risk = run_risk_agent(
            stock_code=stock_code,
            snapshot=snapshot,
            task_id=f"{stock_code}-RISK",
            holding_risk=holding,
            thesis_invalidation=list(thesis.get("invalidation_conditions") or []),
            peer_bullish_hints=peer_bullish,
            draft=drafts.get(AGENT_RISK),
        )

        reports = {
            AGENT_PRICE: price,
            AGENT_EVENT: event,
            AGENT_FLOW: flow,
            AGENT_RISK: risk,
        }
        # 同快照一致性：强制 as_of/snapshot 元数据
        metas = {}
        for name, rep in reports.items():
            if rep.as_of != snapshot.as_of:
                raise ValueError(f"{name} as_of mismatch")
            if rep.stock_code.upper() != stock_code.upper():
                raise ValueError(f"{name} stock_code mismatch")
            metas[name] = attach_meta(
                rep,
                snapshot_id=snapshot.snapshot_id,
                agent=name,
                data_identity=data_identity,
                degradation=(
                    (rep.evidence[0].get("degradation") if rep.evidence else None)
                    if name == AGENT_FLOW
                    else None
                ),
            )

        mid, sigma5 = self._forecast_baseline(price)
        baseline = (
            ForecastBaseline(predicted_mid=mid, volatility=sigma5)
            if mid is not None and sigma5 is not None
            else None
        )
        forecast = assemble_forecast(
            ForecastRequest(
                task_id=f"{stock_code}-FORECAST",
                stock_code=stock_code,
                as_of=snapshot.as_of,
            ),
            reports,
            baseline=baseline,
        )
        return SymbolTrackingResult(
            stock_code=stock_code,
            snapshot_id=snapshot.snapshot_id,
            as_of=snapshot.as_of,
            pool_source=str(universe.pool_sources.get(stock_code) or ""),
            reports=reports,
            report_metas=metas,
            forecast=forecast,
            data_identity=data_identity,
        )

    @staticmethod
    def _forecast_baseline(price: ResearchReport) -> tuple[Optional[float], Optional[float]]:
        """60 日平均日收益 × 5（可复算漂移基线）+ 5 日波动；无数据返回 None。"""
        if not price.evidence:
            return None, None
        indicators = price.evidence[0].get("indicators")
        if not isinstance(indicators, Mapping):
            return None, None
        dims = indicators.get("dimensions") or {}
        vol = (dims.get("volatility") or {}).get("value")
        sample = list(indicators.get("returns_sample") or [])
        mean_return = indicators.get("returns_mean")
        trading_days = int(indicators.get("trading_days") or 0)
        if (
            vol is None
            or trading_days < MIN_BASELINE_TRADING_DAYS
            or len(sample) < BASELINE_SAMPLE_DAYS
        ):
            return None, None
        try:
            daily_mean = (
                float(mean_return)
                if mean_return is not None
                else float(sum(float(x) for x in sample)) / len(sample)
            )
            # 60 日平均日收益 × 5 个交易日：可复算的历史漂移基线（非 0 填充）
            mid = daily_mean * BASELINE_SAMPLE_DAYS
            sigma5 = abs(float(vol)) * math.sqrt(BASELINE_SAMPLE_DAYS)
        except (TypeError, ValueError):
            return None, None
        if sigma5 <= 0:
            return None, None
        return mid, sigma5

    def _persist(self, result: TrackingWorkflowResult) -> None:
        root = Path(self.output_dir)  # type: ignore[arg-type]
        root.mkdir(parents=True, exist_ok=True)
        path = root / f"tracking_{result.as_of.replace(':', '').replace('+', '_')}.json"
        path.write_text(
            json.dumps(result.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
