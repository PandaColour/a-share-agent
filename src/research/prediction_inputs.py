# -*- coding: utf-8 -*-
"""
预测归档输入适配（GR-010；避免 archive_flow / live_path 重复）。

只消费已产出的 opinions/forecasts/research_sources，不复制业务规则。
"""

from __future__ import annotations

from typing import Any, Mapping, Optional, Sequence

from src.research.contracts.archive import AgentReportRef, MarketStateSnapshot


def agent_report_refs(
    opinions: Sequence[Mapping[str, Any]],
    symbol: str,
    *,
    report_ref: str = "",
    fallback_task_id: bool = False,
) -> list[AgentReportRef]:
    """把同标的多角色意见映射为档案 Agent 引用。"""
    refs: list[AgentReportRef] = []
    for opinion in opinions or []:
        if str(opinion.get("stock_code") or "").upper() != symbol.upper():
            continue
        ref = report_ref or (
            str(opinion.get("task_id") or "") if fallback_task_id else ""
        )
        refs.append(
            AgentReportRef(
                agent_type=str(
                    opinion.get("agent_type") or opinion.get("agent") or ""
                ),
                direction=str(opinion.get("direction") or "UNCERTAIN"),
                summary=str(opinion.get("conclusion") or ""),
                report_ref=ref,
            )
        )
    return refs


def market_state_from_market(
    market: Optional[Mapping[str, Any]], *, as_of: str, snapshot_id: str
) -> MarketStateSnapshot:
    """从快照 market 映射档案市场状态；缺失/非法保持 unknown。"""
    payload = dict(market or {})
    label = str(payload.get("label") or "")
    if label in {"bull", "neutral", "bear"}:
        return MarketStateSnapshot(
            label=label,
            source="snapshot",
            as_of=as_of,
            raw_trend=str(payload.get("trend") or ""),
            evidence_ref=snapshot_id,
        )
    return MarketStateSnapshot.missing(as_of)


def market_state_from_research_sources(
    research_sources: Sequence[Mapping[str, Any]],
    *,
    as_of: str,
    snapshot_id: str,
) -> MarketStateSnapshot:
    """从研究来源列表中的 stock_tracking 项解析市场状态。"""
    for source in research_sources or []:
        if source.get("kind") != "stock_tracking":
            continue
        return market_state_from_market(
            source.get("market_state"),
            as_of=as_of,
            snapshot_id=str(source.get("snapshot_id") or snapshot_id),
        )
    return MarketStateSnapshot.missing(as_of)


def forecast_map(
    forecasts: Sequence[Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    """按标的索引完整 ForecastReport 载荷。"""
    out: dict[str, dict[str, Any]] = {}
    for row in forecasts or []:
        code = str(row.get("stock_code") or "")
        payload = row.get("forecast")
        if code and isinstance(payload, Mapping) and payload.get("scenarios"):
            out[code] = dict(payload)
    return out


def forecast_payload_for_symbol(
    forecasts: Sequence[Mapping[str, Any]], symbol: str
) -> Optional[dict[str, Any]]:
    """取指定标的的完整 ForecastReport 载荷。"""
    mapping = forecast_map(forecasts)
    return mapping.get(symbol.upper()) or mapping.get(symbol)
