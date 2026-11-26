# -*- coding: utf-8 -*-
"""预测档案写入（AC-01；DEC-12-01/06）。"""

from __future__ import annotations

import hashlib
import uuid
from typing import Any, Mapping, Optional

from src.research.contracts.archive import (
    AgentReportRef,
    ForecastArchiveInput,
    ForecastArchiveRecord,
    MarketStateSnapshot,
    RECORD_KINDS,
)
from src.research.contracts.constants import DecisionStatus
from src.research.evaluation.calendar_utils import add_trading_days
from src.research.evaluation.constants import HORIZON_TRADING_DAYS_DEFAULT
from src.research.evaluation.store import ForecastArchiveStore
from src.utils.trading_calendar import TradingCalendar


class ArchiveRejectError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


class ForecastArchiveWriter:
    """完整字段校验 + 幂等建档。"""

    def __init__(
        self,
        store: ForecastArchiveStore,
        *,
        calendar: TradingCalendar | None = None,
    ) -> None:
        self._store = store
        self._calendar = calendar or TradingCalendar()

    def save(self, payload: ForecastArchiveInput | Mapping[str, Any]) -> str:
        inp = (
            payload
            if isinstance(payload, ForecastArchiveInput)
            else self._from_mapping(payload)
        )
        self._validate(inp)
        key = self._idempotency_key(inp)
        existing = self._store.get_by_idempotency(key)
        if existing is not None:
            return existing.prediction_id

        market = inp.market_state or MarketStateSnapshot.missing(inp.as_of)
        if isinstance(market, Mapping):
            market = MarketStateSnapshot.from_dict(market)

        horizon = int(inp.horizon_trading_days or HORIZON_TRADING_DAYS_DEFAULT)
        due = add_trading_days(inp.as_of, horizon, self._calendar)
        decision = (
            inp.decision_status.value
            if isinstance(inp.decision_status, DecisionStatus)
            else str(inp.decision_status)
        )
        agents = [
            a.to_dict() if isinstance(a, AgentReportRef) else dict(a)
            for a in inp.agent_reports
        ]
        prediction_id = f"pred_{uuid.uuid4().hex[:16]}"
        record = ForecastArchiveRecord(
            prediction_id=prediction_id,
            task_id=inp.task_id,
            symbol=inp.symbol,
            as_of=inp.as_of,
            generated_at=inp.generated_at,
            snapshot_id=inp.snapshot_id,
            industry_thesis_ref=inp.industry_thesis_ref,
            agent_reports=agents,
            forecast=dict(inp.forecast),
            decision_status=decision,
            model_versions=dict(inp.model_versions),
            prompt_versions=dict(inp.prompt_versions),
            market_state=market.to_dict(),
            horizon_trading_days=horizon,
            record_kind=inp.record_kind,
            forecast_schema_version=inp.forecast_schema_version,
            prompt_bundle_version=inp.prompt_bundle_version,
            due_trading_day=due,
            status="pending",
            is_mock=bool(inp.is_mock),
            predicted_mid=inp.predicted_mid,
            predicted_downside=inp.predicted_downside,
            price_adjustment=str(inp.meta.get("price_adjustment") or "raw"),
            meta=dict(inp.meta),
        )
        self._store.put(record, idempotency_key=key)
        return prediction_id

    def get(self, prediction_id: str) -> ForecastArchiveRecord | None:
        return self._store.get(prediction_id)

    def _validate(self, inp: ForecastArchiveInput) -> None:
        required = {
            "task_id": inp.task_id,
            "symbol": inp.symbol,
            "as_of": inp.as_of,
            "generated_at": inp.generated_at,
            "snapshot_id": inp.snapshot_id,
            "industry_thesis_ref": inp.industry_thesis_ref,
        }
        for name, value in required.items():
            if value is None or str(value).strip() == "":
                raise ArchiveRejectError("missing_field", name)
        if not inp.agent_reports:
            raise ArchiveRejectError("missing_field", "agent_reports")
        if not inp.forecast:
            raise ArchiveRejectError("missing_field", "forecast")
        if inp.decision_status is None or str(inp.decision_status).strip() == "":
            raise ArchiveRejectError("missing_field", "decision_status")
        if inp.record_kind not in RECORD_KINDS:
            raise ArchiveRejectError("invalid_record_kind", inp.record_kind)
        # market_state：缺失对象时 save 会补 unknown；若传入则结构校验
        if inp.market_state is not None:
            ms = inp.market_state
            if isinstance(ms, Mapping):
                MarketStateSnapshot.from_dict(ms)
            elif not isinstance(ms, MarketStateSnapshot):
                raise ArchiveRejectError("invalid_market_state", type(ms).__name__)

    def _idempotency_key(self, inp: ForecastArchiveInput) -> str:
        # DEC-12-01
        if inp.task_id:
            return "|".join(
                [
                    inp.task_id,
                    inp.symbol,
                    inp.as_of[:10],
                    inp.forecast_schema_version,
                    inp.prompt_bundle_version,
                ]
            )
        blob = (
            f"{inp.symbol}|{inp.as_of}|{inp.generated_at}|"
            f"{inp.forecast_schema_version}|{inp.prompt_bundle_version}"
        )
        return "hash:" + hashlib.sha256(blob.encode("utf-8")).hexdigest()[:24]

    @staticmethod
    def _from_mapping(data: Mapping[str, Any]) -> ForecastArchiveInput:
        agents_raw = data.get("agent_reports") or []
        agents = [
            a if isinstance(a, AgentReportRef) else AgentReportRef.from_dict(a)
            for a in agents_raw
        ]
        ms = data.get("market_state")
        market = None
        if ms is not None:
            market = (
                ms
                if isinstance(ms, MarketStateSnapshot)
                else MarketStateSnapshot.from_dict(ms)
            )
        return ForecastArchiveInput(
            task_id=str(data.get("task_id") or ""),
            symbol=str(data.get("symbol") or ""),
            as_of=str(data.get("as_of") or ""),
            generated_at=str(data.get("generated_at") or ""),
            snapshot_id=str(data.get("snapshot_id") or ""),
            industry_thesis_ref=str(data.get("industry_thesis_ref") or ""),
            agent_reports=agents,
            forecast=dict(data.get("forecast") or {}),
            decision_status=data.get("decision_status") or "",
            model_versions=dict(data.get("model_versions") or {}),
            prompt_versions=dict(data.get("prompt_versions") or {}),
            market_state=market,
            horizon_trading_days=int(
                data.get("horizon_trading_days") or HORIZON_TRADING_DAYS_DEFAULT
            ),
            record_kind=str(data.get("record_kind") or "forward"),
            forecast_schema_version=str(
                data.get("forecast_schema_version") or "forecast.v1"
            ),
            prompt_bundle_version=str(
                data.get("prompt_bundle_version") or "prompt.v1"
            ),
            predicted_mid=data.get("predicted_mid"),
            predicted_downside=data.get("predicted_downside"),
            is_mock=bool(data.get("is_mock", True)),
            meta=dict(data.get("meta") or {}),
        )
