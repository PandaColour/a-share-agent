# -*- coding: utf-8 -*-
"""V2 预测档案存储（独立路径；禁止写 Legacy backtest.db）。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import List, Optional

from src.research.contracts.archive import ForecastArchiveRecord


class ForecastArchiveStore:
    """内存 + 可选独立 SQLite。"""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self._records: dict[str, ForecastArchiveRecord] = {}
        self._idempotency: dict[str, str] = {}
        self._db_path: Path | None = None
        if db_path is not None:
            path = Path(db_path)
            if path.name == "backtest.db" and "backtest" in path.parts:
                raise ValueError(
                    "refusing Legacy backtest.db for V2 forecast archive (NO-002)"
                )
            path.parent.mkdir(parents=True, exist_ok=True)
            self._db_path = path
            self._init_db()
            self._load()

    @property
    def db_path(self) -> Path | None:
        return self._db_path

    def put(
        self,
        record: ForecastArchiveRecord,
        *,
        idempotency_key: str | None = None,
    ) -> None:
        self._records[record.prediction_id] = record
        if idempotency_key:
            self._idempotency[idempotency_key] = record.prediction_id
        if self._db_path is not None:
            self._persist(record, idempotency_key)

    def get(self, prediction_id: str) -> ForecastArchiveRecord | None:
        return self._records.get(prediction_id)

    def get_by_idempotency(self, key: str) -> ForecastArchiveRecord | None:
        pid = self._idempotency.get(key)
        return self._records.get(pid) if pid else None

    def list_all(self) -> List[ForecastArchiveRecord]:
        return list(self._records.values())

    def list_by_status(self, *statuses: str) -> List[ForecastArchiveRecord]:
        wanted = set(statuses)
        return [r for r in self._records.values() if r.status in wanted]

    def replace(self, record: ForecastArchiveRecord) -> None:
        self.put(record)

    def _init_db(self) -> None:
        assert self._db_path is not None
        with sqlite3.connect(self._db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS forecast_archives (
                    prediction_id TEXT PRIMARY KEY,
                    idempotency_key TEXT,
                    payload_json TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_forecast_idem
                ON forecast_archives(idempotency_key)
                WHERE idempotency_key IS NOT NULL
                """
            )

    def _persist(
        self, record: ForecastArchiveRecord, idempotency_key: str | None
    ) -> None:
        assert self._db_path is not None
        payload = json.dumps(record.to_dict(), ensure_ascii=False)
        with sqlite3.connect(self._db_path) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO forecast_archives
                (prediction_id, idempotency_key, payload_json)
                VALUES (?, ?, ?)
                """,
                (record.prediction_id, idempotency_key, payload),
            )

    def _load(self) -> None:
        assert self._db_path is not None
        with sqlite3.connect(self._db_path) as conn:
            rows = conn.execute(
                "SELECT prediction_id, idempotency_key, payload_json FROM forecast_archives"
            ).fetchall()
        for pid, idem, payload in rows:
            rec = ForecastArchiveRecord.from_dict(json.loads(payload))
            self._records[pid] = rec
            if idem:
                self._idempotency[idem] = pid
