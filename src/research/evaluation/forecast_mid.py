# -*- coding: utf-8 -*-
"""
预测点估计与 downside 派生（GR-008 / R-012 forecast_error）。

预测三情景在 TrackingWorkflow 中以 Python 统计基线给出数值区间；
本模块只解析已归档 forecast 的数值区间，不编造缺失值。
"""

from __future__ import annotations

from typing import Any, Mapping, Optional, Sequence


def _normalize_percent(value: float, *, percent: bool) -> float:
    if percent and abs(value) > 1:
        return value / 100.0
    return value


def _parse_pair(normalized: str, *, percent: bool) -> Optional[tuple[float, float]]:
    for sep in ("~", "～", ",", " to "):
        if sep not in normalized:
            continue
        left, right = normalized.split(sep, 1)
        try:
            low = _normalize_percent(float(left.strip()), percent=percent)
            high = _normalize_percent(float(right.strip()), percent=percent)
        except ValueError:
            return None
        return (high, low) if low > high else (low, high)
    return None


def parse_interval(text: Any) -> Optional[tuple[float, float]]:
    """解析 'a~b'/'a～b'/'a to b' 数值区间；支持百分号。"""
    if text in (None, ""):
        return None
    if isinstance(text, (int, float)):
        return float(text), float(text)
    raw = str(text).strip()
    percent = "%" in raw
    normalized = raw.replace("%", "")
    pair = _parse_pair(normalized, percent=percent)
    if pair is not None:
        return pair
    try:
        value = _normalize_percent(float(normalized), percent=percent)
    except ValueError:
        return None
    return value, value


def _scenario_kind(scenario: Mapping[str, Any]) -> str:
    kind = str(scenario.get("kind") or scenario.get("label") or "").upper()
    return {
        "BULL": "UPSIDE",
        "BASE": "RANGE",
        "BEAR": "DOWNSIDE",
        "UPSIDE": "UPSIDE",
        "RANGE": "RANGE",
        "DOWNSIDE": "DOWNSIDE",
    }.get(kind, kind)


def _scenario_items(forecast: Mapping[str, Any]) -> Sequence[Mapping[str, Any]]:
    scenarios = forecast.get("scenarios")
    if isinstance(scenarios, Mapping):
        return [
            dict(value, kind=key)
            for key, value in scenarios.items()
            if isinstance(value, Mapping)
        ]
    if isinstance(scenarios, Sequence) and not isinstance(scenarios, (str, bytes)):
        return [item for item in scenarios if isinstance(item, Mapping)]
    return []


def _explicit_number(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def derive_predicted_mid(forecast: Mapping[str, Any]) -> Optional[float]:
    """优先显式 predicted_mid；否则取 RANGE 中点或概率加权三情景中点。"""
    explicit = _explicit_number(forecast.get("predicted_mid"))
    if explicit is not None:
        return explicit
    explicit = _explicit_number(forecast.get("expected_return"))
    if explicit is not None:
        return explicit

    midpoints: dict[str, float] = {}
    weights: dict[str, float] = {}
    for scenario in _scenario_items(forecast):
        kind = _scenario_kind(scenario)
        interval = parse_interval(scenario.get("return_range"))
        if interval is None:
            continue
        midpoints[kind] = (interval[0] + interval[1]) / 2.0
        weight = _explicit_number(scenario.get("subjective_probability"))
        if weight is not None and weight > 0:
            weights[kind] = weight
    if "RANGE" in midpoints:
        return midpoints["RANGE"]
    if not midpoints:
        return None
    if all(kind in weights for kind in midpoints):
        total = sum(weights[kind] for kind in midpoints)
        if total > 0:
            return sum(midpoints[k] * weights[k] for k in midpoints) / total
    return sum(midpoints.values()) / len(midpoints)


def derive_predicted_downside(forecast: Mapping[str, Any]) -> Optional[float]:
    """DOWNSIDE 区间下界的绝对值（risk_forecast_bias 用）。"""
    explicit = _explicit_number(forecast.get("predicted_downside"))
    if explicit is not None:
        return abs(explicit)
    for scenario in _scenario_items(forecast):
        if _scenario_kind(scenario) != "DOWNSIDE":
            continue
        interval = parse_interval(scenario.get("return_range"))
        if interval is not None:
            return abs(interval[0])
    return None
