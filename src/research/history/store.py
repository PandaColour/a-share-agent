# -*- coding: utf-8 -*-
"""历史案例存储（独立 V2 namespace；禁止覆盖 backtest.db）。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Iterable, List, Optional, Sequence

from src.research.contracts.history import FeatureVector, HistoricalCase
from src.research.history.constants import REJECT_FABRICATED_REAL, REJECT_MISSING_SOURCE


class StoreRejectError(ValueError):
    """非法入库（编造真实案例等）。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


class HistoricalCaseStore:
    """
    内存 + 可选独立 SQLite 持久化。

    - 真实案例（is_mock=False）必须提供非空 source_ref（NO-010）。
    - 默认路径不得指向 Legacy backtest/backtest.db（NO-002）。
    """

    FORBIDDEN_LEGACY_SUFFIXES = ("backtest/backtest.db", "backtest.db")

    def __init__(self, db_path: str | Path | None = None) -> None:
        self._cases: dict[str, HistoricalCase] = {}
        self._db_path: Path | None = None
        if db_path is not None:
            path = Path(db_path)
            self._assert_not_legacy(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            self._db_path = path
            self._init_db()
            self._load_from_db()

    @property
    def db_path(self) -> Path | None:
        return self._db_path

    def upsert(self, case: HistoricalCase) -> None:
        self._validate_case(case)
        self._cases[case.case_id] = case
        if self._db_path is not None:
            self._persist(case)

    def get(self, case_id: str) -> HistoricalCase | None:
        return self._cases.get(case_id)

    def list_all(self) -> List[HistoricalCase]:
        return list(self._cases.values())

    def list_as_of(
        self,
        *,
        as_of: str,
        feature_version: str | None = None,
        include_mock: bool = True,
    ) -> List[HistoricalCase]:
        """返回 event_time≤as_of 的案例；可选过滤 feature_version。"""
        out: List[HistoricalCase] = []
        for case in self._cases.values():
            if case.event_time > as_of:
                continue
            if not include_mock and case.is_mock:
                continue
            if (
                feature_version is not None
                and case.features.feature_version != feature_version
            ):
                continue
            out.append(case)
        return out

    def count(self) -> int:
        return len(self._cases)

    def _validate_case(self, case: HistoricalCase) -> None:
        if case.is_mock:
            return
        if not (case.source_ref and str(case.source_ref).strip()):
            raise StoreRejectError(
                REJECT_MISSING_SOURCE,
                "real case requires non-empty source_ref",
            )
        # 显式拒绝「真实」却无来源痕迹的编造（同上）
        if case.source_ref.strip().lower() in {"fabricated", "n/a", "none"}:
            raise StoreRejectError(
                REJECT_FABRICATED_REAL,
                "source_ref marks fabricated content",
            )

    def _assert_not_legacy(self, path: Path) -> None:
        resolved = str(path.resolve())
        for suffix in self.FORBIDDEN_LEGACY_SUFFIXES:
            if resolved.endswith(suffix) or suffix in resolved.replace("\\", "/"):
                # 仅当路径末段确为 legacy 回测库时拒绝
                if path.name == "backtest.db" and "backtest" in path.parts:
                    raise ValueError(
                        "refusing to open Legacy backtest.db for V2 history store (NO-002)"
                    )

    def _init_db(self) -> None:
        assert self._db_path is not None
        with sqlite3.connect(self._db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS historical_cases (
                    case_id TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    event_time TEXT NOT NULL,
                    source_ref TEXT NOT NULL,
                    is_mock INTEGER NOT NULL,
                    payload_json TEXT NOT NULL
                )
                """
            )

    def _persist(self, case: HistoricalCase) -> None:
        assert self._db_path is not None
        payload = json.dumps(case.to_dict(), ensure_ascii=False)
        with sqlite3.connect(self._db_path) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO historical_cases
                (case_id, symbol, event_time, source_ref, is_mock, payload_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    case.case_id,
                    case.symbol,
                    case.event_time,
                    case.source_ref,
                    1 if case.is_mock else 0,
                    payload,
                ),
            )

    def _load_from_db(self) -> None:
        assert self._db_path is not None
        with sqlite3.connect(self._db_path) as conn:
            rows = conn.execute(
                "SELECT payload_json FROM historical_cases"
            ).fetchall()
        for (payload_json,) in rows:
            case = HistoricalCase.from_dict(json.loads(payload_json))
            self._cases[case.case_id] = case
