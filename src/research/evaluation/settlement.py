# -*- coding: utf-8 -*-
"""五日交易日结算（AC-02/03；DEC-12-02/03/05）。"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Mapping, Optional, Sequence

from src.research.contracts.archive import ForecastArchiveRecord, UNAVAILABLE
from src.research.contracts.constants import DecisionStatus, Direction
from src.research.evaluation.calendar_utils import (
    add_trading_days,
    align_entry_day,
    next_trading_day,
)
from src.research.evaluation.constants import (
    DIR_DOWN,
    DIR_FLAT,
    DIR_UP,
    FLAT_RETURN_THRESHOLD,
    STATUS_AWAITING,
    STATUS_INVALID,
    STATUS_PENDING,
    STATUS_SETTLED,
)
from src.research.evaluation.price_port import DictPriceSeriesPort, OhlcBar, PriceSeriesPort
from src.research.evaluation.store import ForecastArchiveStore
from src.utils.trading_calendar import TradingCalendar


def map_decision_direction(status: str) -> str:
    """档案级方向：仅由 decision.status 映射（DEC-12-03）。"""
    try:
        st = DecisionStatus(status)
    except ValueError:
        st = status
    if st == DecisionStatus.BUY_CANDIDATE or status == "BUY_CANDIDATE":
        return DIR_UP
    if st in (
        DecisionStatus.SELL_CANDIDATE,
        DecisionStatus.REDUCE_CANDIDATE,
    ) or status in {"SELL_CANDIDATE", "REDUCE_CANDIDATE"}:
        return DIR_DOWN
    return DIR_FLAT


def map_agent_direction(direction: str) -> str:
    d = str(direction).upper()
    if d == Direction.BULLISH.value or d == "BULLISH":
        return DIR_UP
    if d == Direction.BEARISH.value or d == "BEARISH":
        return DIR_DOWN
    return DIR_FLAT


def map_actual_direction(actual_return: float, threshold: float = FLAT_RETURN_THRESHOLD) -> str:
    if actual_return > threshold:
        return DIR_UP
    if actual_return < -threshold:
        return DIR_DOWN
    return DIR_FLAT


def resolve_predicted_downside(
    record: ForecastArchiveRecord,
) -> float | None:
    """优先显式字段；否则取三情景 return_range 下界绝对值最大值。"""
    if record.predicted_downside is not None:
        try:
            return abs(float(record.predicted_downside))
        except (TypeError, ValueError):
            return None
    forecast = record.forecast or {}
    if "predicted_downside" in forecast:
        try:
            return abs(float(forecast["predicted_downside"]))
        except (TypeError, ValueError):
            pass
    scenarios = forecast.get("scenarios") or []
    floors: list[float] = []
    for sc in scenarios:
        if not isinstance(sc, Mapping):
            continue
        rr = sc.get("return_range")
        lo = _parse_range_floor(rr)
        if lo is not None:
            floors.append(abs(lo))
        # 可选数值字段
        for key in ("predicted_downside", "expected_drawdown", "range_low"):
            if key in sc and sc[key] is not None:
                try:
                    floors.append(abs(float(sc[key])))
                except (TypeError, ValueError):
                    continue
    if not floors:
        return None
    return max(floors)


def _parse_range_floor(text: Any) -> float | None:
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text)
    s = str(text).strip()
    # 支持 "-0.08~-0.02" / "-8%~-2%" / "-0.05"
    for sep in ("~", ",", ":", "to", "～"):
        if sep in s:
            left = s.split(sep, 1)[0].strip().replace("%", "")
            try:
                v = float(left)
                return v / 100.0 if "%" in str(text) and abs(v) > 1 else v
            except ValueError:
                return None
    try:
        v = float(s.replace("%", ""))
        return v / 100.0 if "%" in s and abs(v) > 1 else v
    except ValueError:
        return None


class SettlementService:
    """到期识别 + 收益/MFE/MAE/误差/风险偏差/方向。"""

    def __init__(
        self,
        store: ForecastArchiveStore,
        price_port: PriceSeriesPort,
        *,
        calendar: TradingCalendar | None = None,
        flat_threshold: float = FLAT_RETURN_THRESHOLD,
    ) -> None:
        self._store = store
        self._prices = price_port
        self._calendar = calendar or TradingCalendar()
        self._flat = flat_threshold

    def settle_due(self, as_of: str) -> list[str]:
        """结算 due_trading_day<=as_of 且 pending/awaiting_data 的记录；返回变更 id。"""
        changed: list[str] = []
        for rec in self._store.list_by_status(STATUS_PENDING, STATUS_AWAITING):
            if rec.due_trading_day > as_of:
                continue
            new_rec = self._settle_one(rec, as_of=as_of)
            if new_rec is not None and new_rec != rec:
                self._store.replace(new_rec)
                changed.append(new_rec.prediction_id)
        return changed

    def list_forward_pending(self) -> list[ForecastArchiveRecord]:
        return [
            r
            for r in self._store.list_all()
            if r.record_kind == "forward"
            and r.status in {STATUS_PENDING, STATUS_AWAITING}
        ]

    def _settle_one(
        self, rec: ForecastArchiveRecord, *, as_of: str
    ) -> ForecastArchiveRecord | None:
        entry_day = align_entry_day(rec.as_of, self._calendar)
        # 观察窗口：入场次一交易日 … 第 N 交易日（due）
        window_start = next_trading_day(entry_day, self._calendar).strftime("%Y-%m-%d")
        window_end = rec.due_trading_day

        # replay：拒绝窗口外未来 bar（相对 due）——由端口只取窗口；若注入未来则标 invalid
        if rec.record_kind == "replay":
            future = self._detect_future_leak(rec.symbol, window_end)
            if future:
                return replace(
                    rec,
                    status=STATUS_INVALID,
                    meta={**dict(rec.meta), "invalid_reason": "future_bar_leak", "leaked_dates": future},
                )

        entry_bar = self._prices.get_bar(rec.symbol, entry_day)
        exit_bar = self._prices.get_bar(rec.symbol, window_end)
        window_bars = self._prices.get_bars(rec.symbol, window_start, window_end)
        # 需要窗口内每个交易日都有 bar
        expected_days = self._trading_days_inclusive(window_start, window_end)
        if entry_bar is None or exit_bar is None or len(window_bars) < len(expected_days):
            return replace(rec, status=STATUS_AWAITING, settled_at="")

        entry_close = entry_bar.close
        exit_close = exit_bar.close
        actual_return = (exit_close - entry_close) / entry_close
        max_high = max(b.high for b in window_bars)
        min_low = min(b.low for b in window_bars)
        mfe = (max_high - entry_close) / entry_close
        mae = (min_low - entry_close) / entry_close

        predicted_direction = map_decision_direction(rec.decision_status)
        actual_direction = map_actual_direction(actual_return, self._flat)
        direction_correct = predicted_direction == actual_direction

        agent_correct: dict[str, bool] = {}
        for ar in rec.agent_reports:
            atype = str(ar.get("agent_type") or "unknown")
            adir = map_agent_direction(str(ar.get("direction") or "NEUTRAL"))
            agent_correct[atype] = adir == actual_direction

        predicted_downside = resolve_predicted_downside(rec)
        realized_adverse = abs(min(0.0, mae))
        if predicted_downside is None:
            risk_bias: float | str = UNAVAILABLE
            risk_status = UNAVAILABLE
        else:
            risk_bias = realized_adverse - predicted_downside
            risk_status = "ok"

        if rec.predicted_mid is not None:
            try:
                forecast_error: float | str = actual_return - float(rec.predicted_mid)
            except (TypeError, ValueError):
                forecast_error = UNAVAILABLE
        else:
            forecast_error = UNAVAILABLE

        scenario_hit = self._scenario_hit(rec.forecast, actual_direction, actual_return)

        # 幂等：已 settled 且字段相同则保持
        settled = replace(
            rec,
            status=STATUS_SETTLED,
            actual_return=actual_return,
            mfe=mfe,
            mae=mae,
            forecast_error=forecast_error,
            risk_forecast_bias=risk_bias,
            risk_bias_status=risk_status,
            predicted_direction=predicted_direction,
            actual_direction=actual_direction,
            direction_correct=direction_correct,
            agent_direction_correct=agent_correct,
            scenario_hit=scenario_hit,
            settled_at=as_of,
        )
        if rec.status == STATUS_SETTLED:
            # 比较关键结算字段
            same = (
                rec.actual_return == settled.actual_return
                and rec.mfe == settled.mfe
                and rec.mae == settled.mae
                and rec.direction_correct == settled.direction_correct
                and rec.risk_forecast_bias == settled.risk_forecast_bias
            )
            if same:
                return rec
        return settled

    def _trading_days_inclusive(self, start: str, end: str) -> list[str]:
        days: list[str] = []
        cursor = start
        while cursor <= end:
            days.append(cursor)
            if cursor == end:
                break
            nxt = next_trading_day(cursor, self._calendar)
            cursor = nxt.strftime("%Y-%m-%d")
            if cursor > end:
                break
        return days

    def _detect_future_leak(self, symbol: str, due: str) -> list[str]:
        # Dict 端口：扫描所有 bar；其他端口不支持则跳过
        if not isinstance(self._prices, DictPriceSeriesPort):
            return []
        leaked = []
        for (sym, d), _bar in self._prices._bars.items():
            if sym == symbol and d > due:
                leaked.append(d)
        return sorted(leaked)

    @staticmethod
    def _scenario_hit(
        forecast: Mapping[str, Any],
        actual_direction: str,
        actual_return: float,
    ) -> str:
        scenarios = forecast.get("scenarios") or []
        # 简化：按方向粗匹配 UPSIDE/RANGE/DOWNSIDE
        if actual_direction == DIR_UP:
            want = "UPSIDE"
        elif actual_direction == DIR_DOWN:
            want = "DOWNSIDE"
        else:
            want = "RANGE"
        for sc in scenarios:
            if isinstance(sc, Mapping) and str(sc.get("kind")) == want:
                return want
        return ""
