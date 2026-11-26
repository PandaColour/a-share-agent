# -*- coding: utf-8 -*-
"""
生产决策装配与预测归档（GR-009 / R-012 / R-013）。

供 V2CompositionRoot（both/tracking）与 run_production_tick 复用：
- decide_tracking_symbols：R-009 结果 → R-010 七状态（不重复实现门禁）
- archive_predictions：真实 ForwardValidationService / SQLite 档案写入
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Sequence

from src.research.decision.engine import DecisionEngine
from src.research.decision.ports import (
    DecisionInput,
    EvidenceBundle,
    HistoricalEdgePort,
    PositionView,
    RiskSnapshot,
    ThesisView,
)
from src.research.evaluation.forecast_mid import (
    derive_predicted_downside,
    derive_predicted_mid,
)
from src.research.evaluation.store import ForecastArchiveStore
from src.research.prediction_inputs import agent_report_refs, market_state_from_market
from src.research.validation.constants import (
    RESULT_LABEL_MOCK,
    RESULT_LABEL_REAL_FORWARD,
)
from src.research.validation.forward import ForwardValidationService


def _thesis_view(thesis: Mapping[str, Any]) -> ThesisView:
    thesis_id = str(thesis.get("thesis_id") or "")
    status = str(thesis.get("status") or "ACTIVE")
    return ThesisView(
        thesis_valid=bool(thesis_id and status.upper() == "ACTIVE"),
        thesis_id=thesis_id,
        status=status,
    )


@dataclass(frozen=True)
class DecisionRequest:
    """R-009 → R-010 决策输入。"""

    symbols: Sequence[str]
    per_symbol_review: Mapping[str, Mapping[str, Any]]
    thesis_map: Mapping[str, Mapping[str, Any]]
    as_of: str
    historical_edge: HistoricalEdgePort
    decision_engine: DecisionEngine
    risk_parameters: Optional[Mapping[str, Any]] = None
    aggregate_review: Optional[Mapping[str, Any]] = None
    data_identity: str = "mock"


def decide_tracking_symbols(
    request: DecisionRequest,
) -> tuple[list[dict[str, Any]], list[str]]:
    """按 R-009 per-symbol 结果执行真实 DecisionEngine；返回决策与限制。"""
    decisions: list[dict[str, Any]] = []
    limitations: list[str] = []
    for code in dict.fromkeys(str(s) for s in request.symbols if s):
        edge = request.historical_edge.evaluate(
            stock_code=code, as_of=request.as_of
        )
        symbol_review = dict(request.per_symbol_review.get(code) or {})
        thesis = dict(request.thesis_map.get(code) or {})
        thesis_view = _thesis_view(thesis)
        evidence_refs = [f"edge:{code}"]
        if thesis_view.thesis_id:
            evidence_refs.append(f"thesis:{thesis_view.thesis_id}")
        for fact in symbol_review.get("verified_facts") or []:
            if fact.get("evidence_id"):
                evidence_refs.append(str(fact["evidence_id"]))
        aggregate = dict(request.aggregate_review or {})
        evidence = EvidenceBundle(
            has_verified_short_edge=False,
            critical_gaps=list(
                symbol_review.get("critical_gaps")
                or aggregate.get("critical_gaps")
                or []
            ),
            contradictions=list(
                symbol_review.get("conflicts") or aggregate.get("conflicts") or []
            ),
            conflicts=list(
                symbol_review.get("conflicts") or aggregate.get("conflicts") or []
            ),
            review_recommended=bool(
                symbol_review.get("review_recommended")
                or aggregate.get("review_recommended")
            ),
            evidence_refs=evidence_refs,
            verified_facts=list(symbol_review.get("verified_facts") or []),
            agent_opinions=dict(symbol_review.get("agent_opinions") or {}),
        )
        outcome = request.decision_engine.decide(
            DecisionInput(
                stock_code=code,
                data_identity=request.data_identity,
                as_of=request.as_of,
                thesis=thesis_view,
                evidence=evidence,
                position=PositionView(has_position=False),
                risk=RiskSnapshot(risk_level="medium", source="production"),
                tradable=True,
                config=(
                    {"risk_parameters": dict(request.risk_parameters)}
                    if request.risk_parameters
                    else {}
                ),
                # 故意传入 legacy 分以证明引擎忽略（SC-05）
                legacy_scores={"weighted_signal": 0.95, "legacy_score_neg1_1": 0.9},
            )
        )
        decision = outcome.to_dict()
        if (
            decision.get("status") in {"BUY", "BUY_MORE"}
            and edge.advantage_proven is False
        ):
            limitations.append(f"unexpected_buy_without_edge:{code}")
        decision["historical_edge"] = edge.to_dict()
        decision["ignored_legacy_scores"] = True
        decision["thesis_ref"] = thesis_view.thesis_id
        decisions.append(decision)
    return decisions, limitations


@dataclass
class PredictionArchiveOutcome:
    records: list[dict[str, Any]] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "records": list(self.records),
            "skipped": list(self.skipped),
            "errors": list(self.errors),
            "count": len(self.records),
        }


@dataclass(frozen=True)
class ArchiveRequest:
    """生产预测归档输入（task/as_of/symbol 为幂等键组成部分）。"""

    archive_db: str
    task_id: str
    as_of: str
    tracking_result: Mapping[str, Any]
    decisions: Sequence[Mapping[str, Any]]
    thesis_map: Mapping[str, Mapping[str, Any]]
    result_label: str = RESULT_LABEL_MOCK
    source: str = "production"


def archive_predictions(request: ArchiveRequest) -> PredictionArchiveOutcome:
    """把每只已决策标的的预测写入真实 V2 档案；幂等键由 task/as_of/symbol 决定。"""
    outcome = PredictionArchiveOutcome()
    tracking_result = request.tracking_result
    if not tracking_result or not request.decisions:
        return outcome
    store = ForecastArchiveStore(request.archive_db)
    service = ForwardValidationService(store)
    from src.research.prediction_inputs import forecast_map

    forecasts = forecast_map(tracking_result.get("forecasts") or [])
    universe = dict(tracking_result.get("universe") or {})
    pool_sources = dict(universe.get("pool_sources") or {})
    snapshot_id = str(tracking_result.get("snapshot_id") or "")
    report_ref = str(tracking_result.get("result_ref") or "")
    generated_at = f"{request.as_of}T15:00:00"
    is_real = request.result_label == RESULT_LABEL_REAL_FORWARD
    for decision in request.decisions:
        code = str(decision.get("stock_code") or "")
        forecast = forecasts.get(code)
        agents = agent_report_refs(
            tracking_result.get("opinions") or [], code, report_ref=report_ref
        )
        thesis = dict(request.thesis_map.get(code) or {})
        thesis_ref = str(thesis.get("thesis_id") or "")
        if not thesis_ref:
            if "holding" in str(pool_sources.get(code) or ""):
                thesis_ref = f"holding::{request.as_of}::{code}"
            else:
                outcome.skipped.append(
                    {
                        "stock_code": code,
                        "reason": "no_industry_thesis_for_explicit_or_unpooled_symbol",
                    }
                )
                continue
        if forecast is None:
            outcome.skipped.append(
                {"stock_code": code, "reason": "forecast_missing"}
            )
            continue
        if not agents:
            outcome.skipped.append(
                {"stock_code": code, "reason": "agent_reports_missing"}
            )
            continue
        result = service.register_prediction(
            task_id=request.task_id,
            symbol=code,
            as_of=request.as_of,
            generated_at=generated_at,
            snapshot_id=snapshot_id,
            decision_status=str(decision.get("status") or "OBSERVE"),
            forecast=forecast,
            agent_reports=agents,
            industry_thesis_ref=thesis_ref,
            result_label=request.result_label,
            predicted_mid=derive_predicted_mid(forecast),
            predicted_downside=derive_predicted_downside(forecast),
            market_state=market_state_from_market(
                tracking_result.get("market_state"),
                as_of=request.as_of,
                snapshot_id=snapshot_id,
            ),
            model_versions={"model": "v2-production-tracking"},
            prompt_versions={
                "prompt": str(
                    tracking_result.get("prompt_version") or "tracking-prompt-v1"
                )
            },
            meta={
                "source": request.source,
                "task_id": request.task_id,
                "workspace_task_id": str(tracking_result.get("task_id") or ""),
            },
            claim_real_success=is_real,
        )
        if not result.ok:
            outcome.errors.append(f"{code}:{result.error}")
            continue
        record = store.get(str(result.prediction_id)) if result.prediction_id else None
        outcome.records.append(
            {
                "prediction_id": result.prediction_id,
                "stock_code": code,
                "status": result.status,
                "is_mock": record.is_mock if record is not None else not is_real,
                "due_trading_day": record.due_trading_day if record is not None else "",
                "recovery": result.recovery.recovery_command if result.recovery else "",
            }
        )
    return outcome
