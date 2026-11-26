# -*- coding: utf-8 -*-
"""
V2 跟踪池持久化（R-007-AC-05）。

独立 JSON namespace；幂等 upsert；容量满拒绝；不写 hold_stock / 不下买入。
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from src.research.contracts import StockCandidate
from src.research.contracts.validation import SchemaValidationError
from src.research.industry.thesis import MergedThesisBundle
from src.research.industry.watchlist_constants import (
    POOL_ELIGIBLE_STRENGTHS,
    WATCHLIST_DIR_NAME,
    WATCHLIST_FILE_NAME,
    WatchlistCapacityError,
    WatchlistValidationError,
)
from src.research.industry.validation import reject_trade_fields


def make_idempotency_key(stock_code: str, thesis_id: str) -> str:
    return f"{stock_code}::{thesis_id}"


@dataclass(frozen=True)
class WatchlistMember:
    """池成员快照。"""

    idempotency_key: str
    stock_code: str
    thesis_id: str
    industry: str
    candidate: Mapping[str, Any]
    thesis: Mapping[str, Any]
    snapshot_id: str
    horizon_trading_days: int
    association_strength: str
    status: str
    data_identity: str = "mock"

    def to_dict(self) -> dict[str, Any]:
        return {
            "idempotency_key": self.idempotency_key,
            "stock_code": self.stock_code,
            "thesis_id": self.thesis_id,
            "industry": self.industry,
            "candidate": dict(self.candidate),
            "thesis": dict(self.thesis),
            "snapshot_id": self.snapshot_id,
            "horizon_trading_days": self.horizon_trading_days,
            "association_strength": self.association_strength,
            "status": self.status,
            "data_identity": self.data_identity,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "WatchlistMember":
        return cls(
            idempotency_key=str(data["idempotency_key"]),
            stock_code=str(data["stock_code"]),
            thesis_id=str(data["thesis_id"]),
            industry=str(data.get("industry") or ""),
            candidate=dict(data.get("candidate") or {}),
            thesis=dict(data.get("thesis") or {}),
            snapshot_id=str(data.get("snapshot_id") or ""),
            horizon_trading_days=int(data.get("horizon_trading_days") or 60),
            association_strength=str(data.get("association_strength") or ""),
            status=str(data.get("status") or ""),
            data_identity=str(data.get("data_identity") or "mock"),
        )


class WatchlistRepository:
    """
    文件型 WatchlistRepository。

    布局：{storage_root}/v2_watchlist/watchlist.json
    """

    def __init__(
        self,
        storage_root: str | Path,
        *,
        max_size: int = 50,
        allow_weak: bool = False,
    ) -> None:
        if max_size < 1:
            raise ValueError("max_size must be >= 1")
        self.storage_root = Path(storage_root).expanduser().resolve()
        self.max_size = int(max_size)
        self.allow_weak = bool(allow_weak)
        self._dir = self.storage_root / WATCHLIST_DIR_NAME
        self._path = self._dir / WATCHLIST_FILE_NAME
        self._dir.mkdir(parents=True, exist_ok=True)
        if not self._path.exists():
            self._atomic_write({"schema": "research.watchlist.v1", "members": []})

    def _read(self) -> dict[str, Any]:
        with self._path.open("r", encoding="utf-8") as fh:
            return json.load(fh)

    def _atomic_write(self, payload: Mapping[str, Any]) -> None:
        reject_trade_fields(payload)
        self._dir.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".watchlist_", dir=str(self._dir))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(dict(payload), fh, ensure_ascii=False, indent=2)
                fh.write("\n")
            os.replace(tmp_name, self._path)
        finally:
            if os.path.exists(tmp_name):
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass

    def list(self) -> list[WatchlistMember]:
        data = self._read()
        return [WatchlistMember.from_dict(m) for m in data.get("members") or []]

    def get(self, idempotency_key: str) -> Optional[WatchlistMember]:
        for m in self.list():
            if m.idempotency_key == idempotency_key:
                return m
        return None

    def count(self) -> int:
        return len(self.list())

    def upsert(self, bundle: MergedThesisBundle) -> WatchlistMember:
        """幂等写入；同键更新；新键在满容时拒绝。"""
        reject_trade_fields(bundle.candidate.to_dict())
        reject_trade_fields(bundle.thesis.to_dict())
        # 再次经 CAP-01 校验
        try:
            StockCandidate.from_dict(bundle.candidate.to_dict())
        except SchemaValidationError as exc:
            raise WatchlistValidationError(str(exc), error_code="CANDIDATE_SCHEMA") from exc

        if (
            not self.allow_weak
            and bundle.association_strength not in POOL_ELIGIBLE_STRENGTHS
        ):
            raise WatchlistValidationError(
                f"association_strength={bundle.association_strength} not pool-eligible",
                error_code="WEAK_ASSOCIATION",
            )

        thesis_id = bundle.thesis.thesis_id
        key = make_idempotency_key(bundle.candidate.stock_code, thesis_id)
        member = WatchlistMember(
            idempotency_key=key,
            stock_code=bundle.candidate.stock_code,
            thesis_id=thesis_id,
            industry=bundle.candidate.industry,
            candidate=bundle.candidate.to_dict(),
            thesis=bundle.thesis.to_dict(),
            snapshot_id=bundle.snapshot_id,
            horizon_trading_days=bundle.horizon_trading_days,
            association_strength=bundle.association_strength,
            status=str(bundle.thesis.status),
            data_identity=bundle.data_identity,
        )

        data = self._read()
        members = list(data.get("members") or [])
        existing_idx = next(
            (i for i, m in enumerate(members) if m.get("idempotency_key") == key),
            None,
        )
        if existing_idx is None and len(members) >= self.max_size:
            raise WatchlistCapacityError(
                f"max_size={self.max_size} reached; refusing new symbol "
                f"{bundle.candidate.stock_code}"
            )
        if existing_idx is None:
            members.append(member.to_dict())
        else:
            members[existing_idx] = member.to_dict()
        data["members"] = members
        self._atomic_write(data)
        return member

    def path(self) -> Path:
        return self._path
