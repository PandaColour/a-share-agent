# -*- coding: utf-8 -*-
"""缓存版本/时间边界状态（AC-06）；失败≠中性市场事实。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Optional

from src.research.data.models import CacheStatus

__all__ = [
    "CacheStatus",
    "CacheRecord",
    "evaluate_cache",
    "is_valid_market_evidence",
    "FORBIDDEN_DEFAULT_MARKET_MARKER",
    "rejects_default_market_state",
]


@dataclass(frozen=True)
class CacheRecord:
    key: str
    status: CacheStatus
    version: str
    as_of_upper: str
    source: str
    payload: Optional[Mapping[str, Any]] = None
    detail: str = ""


def evaluate_cache(
    *,
    key: str,
    version: str,
    expected_version: str,
    as_of_upper: str,
    request_as_of: str,
    source: str,
    expected_source: str | None = None,
    expired: bool = False,
    error: str | None = None,
    payload: Mapping[str, Any] | None = None,
) -> CacheRecord:
    if error:
        return CacheRecord(
            key=key,
            status=CacheStatus.ERROR,
            version=version,
            as_of_upper=as_of_upper,
            source=source,
            detail=error,
        )
    if expired:
        return CacheRecord(
            key=key,
            status=CacheStatus.EXPIRED,
            version=version,
            as_of_upper=as_of_upper,
            source=source,
        )
    if payload is None:
        return CacheRecord(
            key=key,
            status=CacheStatus.MISSING,
            version=version,
            as_of_upper=as_of_upper,
            source=source,
        )
    if version != expected_version or as_of_upper < request_as_of[:10]:
        return CacheRecord(
            key=key,
            status=CacheStatus.EXPIRED,
            version=version,
            as_of_upper=as_of_upper,
            source=source,
            payload=payload,
            detail="version_or_as_of_stale",
        )
    if expected_source and source != expected_source:
        return CacheRecord(
            key=key,
            status=CacheStatus.SOURCE_MISMATCH,
            version=version,
            as_of_upper=as_of_upper,
            source=source,
            payload=payload,
        )
    return CacheRecord(
        key=key,
        status=CacheStatus.OK,
        version=version,
        as_of_upper=as_of_upper,
        source=source,
        payload=payload,
    )


def is_valid_market_evidence(cache_or_state: CacheRecord | Mapping[str, Any]) -> bool:
    """仅 OK 且非默认中性回退可作为有效市场证据；禁止把失败/默认映射为事实。"""
    if isinstance(cache_or_state, CacheRecord):
        if cache_or_state.status != CacheStatus.OK:
            return False
        if cache_or_state.payload is not None and rejects_default_market_state(
            cache_or_state.payload
        ):
            return False
        return True
    return not rejects_default_market_state(cache_or_state)


# Marker: MarketMonitor default NEUTRAL must never be treated as valid evidence.
FORBIDDEN_DEFAULT_MARKET_MARKER = {
    "trend": "NEUTRAL",
    "confidence": 0,
    "source": "_default_market_state",
}

# MarketTrend.NEUTRAL.value in src/market/market_state.py
_NEUTRAL_TREND_TOKENS = frozenset(
    {
        "NEUTRAL",
        "震荡整理",
    }
)


def _trend_is_neutral(trend: Any) -> bool:
    if trend is None:
        return False
    name = getattr(trend, "name", None)
    if name is not None and str(name).upper() == "NEUTRAL":
        return True
    value = getattr(trend, "value", trend)
    text = str(value).strip()
    return text.upper() == "NEUTRAL" or text in _NEUTRAL_TREND_TOKENS


def _is_zero_number(value: Any) -> bool:
    try:
        return float(value) == 0.0
    except (TypeError, ValueError):
        return False


def rejects_default_market_state(obj: Mapping[str, Any]) -> bool:
    """
    若对象形似 MarketMonitor 默认中性回退，则拒绝作为有效证据。

    真实 `_default_market_state` 形态：`trend=MarketTrend.NEUTRAL`（value「震荡整理」）、
    `confidence==0`，且日/5日/20日收益均为 0；通常无 `source`/`is_default` 标记。
    """
    if not isinstance(obj, Mapping):
        return False
    if obj.get("source") == "_default_market_state":
        return True
    if not _trend_is_neutral(obj.get("trend")):
        return False
    if not _is_zero_number(obj.get("confidence", 1)):
        return False
    if obj.get("is_default") is True:
        return True
    # Fingerprint of MarketMonitor._default_market_state (market_state.py:295+)
    if (
        _is_zero_number(obj.get("daily_return"))
        and _is_zero_number(obj.get("returns_5d"))
        and _is_zero_number(obj.get("returns_20d"))
    ):
        return True
    return False
