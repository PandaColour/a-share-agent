# -*- coding: utf-8 -*-
"""任务状态持久化（SQLite schema_version=1）。"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Union

from src.research.orchestration.types import SCHEMA_VERSION, NodeStatus, RunStatus

PathLike = Union[str, Path]


@dataclass
class NodeRecord:
    run_id: str
    node_id: str
    role: str
    depends_on: Sequence[str]
    status: NodeStatus
    attempt: int
    max_retries: int
    timeout_sec: Optional[float]
    work_dir: str
    idempotency_key: str
    result_ref: Optional[str] = None
    error: Optional[str] = None
    runtime_meta: Mapping[str, Any] = field(default_factory=dict)
    updated_at: float = 0.0

    def to_row(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "node_id": self.node_id,
            "role": self.role,
            "depends_on_json": json.dumps(list(self.depends_on), ensure_ascii=False),
            "status": self.status.value if isinstance(self.status, NodeStatus) else str(self.status),
            "attempt": int(self.attempt),
            "max_retries": int(self.max_retries),
            "timeout_sec": self.timeout_sec,
            "work_dir": self.work_dir,
            "idempotency_key": self.idempotency_key,
            "result_ref": self.result_ref,
            "error": self.error,
            "runtime_meta_json": json.dumps(dict(self.runtime_meta or {}), ensure_ascii=False),
            "updated_at": float(self.updated_at or time.time()),
        }

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "NodeRecord":
        depends = json.loads(row["depends_on_json"] or "[]")
        meta = json.loads(row["runtime_meta_json"] or "{}")
        return cls(
            run_id=row["run_id"],
            node_id=row["node_id"],
            role=row["role"],
            depends_on=tuple(depends),
            status=NodeStatus(row["status"]),
            attempt=int(row["attempt"]),
            max_retries=int(row["max_retries"]),
            timeout_sec=row["timeout_sec"],
            work_dir=row["work_dir"],
            idempotency_key=row["idempotency_key"],
            result_ref=row["result_ref"],
            error=row["error"],
            runtime_meta=meta,
            updated_at=float(row["updated_at"] or 0),
        )


@dataclass
class EventRecord:
    run_id: str
    node_id: Optional[str]
    ts: float
    from_status: Optional[str]
    to_status: Optional[str]
    detail: Mapping[str, Any] = field(default_factory=dict)


@dataclass
class RunRecord:
    run_id: str
    dag_id: str
    snapshot_id: str
    workspace_root: str
    task_id: str
    status: RunStatus
    created_at: float
    updated_at: float
    schema_version: int = SCHEMA_VERSION
    max_concurrency: int = 2


class TaskStateStore:
    """状态仓库 Protocol 行为（文件或内存实现）。"""

    def create_run(self, run: RunRecord, nodes: Sequence[NodeRecord]) -> None:
        raise NotImplementedError

    def get_run(self, run_id: str) -> Optional[RunRecord]:
        raise NotImplementedError

    def update_run_status(self, run_id: str, status: RunStatus) -> None:
        raise NotImplementedError

    def list_nodes(self, run_id: str) -> List[NodeRecord]:
        raise NotImplementedError

    def get_node(self, run_id: str, node_id: str) -> Optional[NodeRecord]:
        raise NotImplementedError

    def transition_node(
        self,
        run_id: str,
        node_id: str,
        *,
        to_status: NodeStatus,
        attempt: Optional[int] = None,
        result_ref: Optional[str] = None,
        error: Optional[str] = None,
        runtime_meta: Optional[Mapping[str, Any]] = None,
        detail: Optional[Mapping[str, Any]] = None,
    ) -> NodeRecord:
        raise NotImplementedError

    def list_events(self, run_id: str, node_id: Optional[str] = None) -> List[EventRecord]:
        raise NotImplementedError


class SqliteTaskStateStore(TaskStateStore):
    """默认 SQLite 状态库；单写者 + 进程内锁。"""

    def __init__(self, db_path: PathLike) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = self._connect()
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS runs (
                        run_id TEXT PRIMARY KEY,
                        dag_id TEXT NOT NULL,
                        snapshot_id TEXT NOT NULL,
                        workspace_root TEXT NOT NULL,
                        task_id TEXT NOT NULL,
                        status TEXT NOT NULL,
                        created_at REAL NOT NULL,
                        updated_at REAL NOT NULL,
                        schema_version INTEGER NOT NULL,
                        max_concurrency INTEGER NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS nodes (
                        run_id TEXT NOT NULL,
                        node_id TEXT NOT NULL,
                        role TEXT NOT NULL,
                        depends_on_json TEXT NOT NULL,
                        status TEXT NOT NULL,
                        attempt INTEGER NOT NULL,
                        max_retries INTEGER NOT NULL,
                        timeout_sec REAL,
                        work_dir TEXT NOT NULL,
                        idempotency_key TEXT NOT NULL,
                        result_ref TEXT,
                        error TEXT,
                        runtime_meta_json TEXT NOT NULL,
                        updated_at REAL NOT NULL,
                        PRIMARY KEY (run_id, node_id)
                    );
                    CREATE TABLE IF NOT EXISTS events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        run_id TEXT NOT NULL,
                        node_id TEXT,
                        ts REAL NOT NULL,
                        from_status TEXT,
                        to_status TEXT,
                        detail_json TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_events_run ON events(run_id, node_id);
                    """
                )
                conn.commit()
            finally:
                conn.close()

    def create_run(self, run: RunRecord, nodes: Sequence[NodeRecord]) -> None:
        now = time.time()
        with self._tx() as conn:
            existing = conn.execute(
                "SELECT run_id FROM runs WHERE run_id = ?", (run.run_id,)
            ).fetchone()
            if existing:
                raise ValueError(f"run already exists: {run.run_id}")
            conn.execute(
                """
                INSERT INTO runs (
                    run_id, dag_id, snapshot_id, workspace_root, task_id,
                    status, created_at, updated_at, schema_version, max_concurrency
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run.run_id,
                    run.dag_id,
                    run.snapshot_id,
                    run.workspace_root,
                    run.task_id,
                    run.status.value,
                    run.created_at or now,
                    run.updated_at or now,
                    run.schema_version,
                    run.max_concurrency,
                ),
            )
            for node in nodes:
                row = node.to_row()
                conn.execute(
                    """
                    INSERT INTO nodes (
                        run_id, node_id, role, depends_on_json, status, attempt,
                        max_retries, timeout_sec, work_dir, idempotency_key,
                        result_ref, error, runtime_meta_json, updated_at
                    ) VALUES (
                        :run_id, :node_id, :role, :depends_on_json, :status, :attempt,
                        :max_retries, :timeout_sec, :work_dir, :idempotency_key,
                        :result_ref, :error, :runtime_meta_json, :updated_at
                    )
                    """,
                    row,
                )
                conn.execute(
                    """
                    INSERT INTO events (run_id, node_id, ts, from_status, to_status, detail_json)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        node.run_id,
                        node.node_id,
                        now,
                        None,
                        node.status.value,
                        json.dumps({"reason": "created"}, ensure_ascii=False),
                    ),
                )

    def get_run(self, run_id: str) -> Optional[RunRecord]:
        with self._tx() as conn:
            row = conn.execute(
                "SELECT * FROM runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if row is None:
                return None
            return RunRecord(
                run_id=row["run_id"],
                dag_id=row["dag_id"],
                snapshot_id=row["snapshot_id"],
                workspace_root=row["workspace_root"],
                task_id=row["task_id"],
                status=RunStatus(row["status"]),
                created_at=float(row["created_at"]),
                updated_at=float(row["updated_at"]),
                schema_version=int(row["schema_version"]),
                max_concurrency=int(row["max_concurrency"]),
            )

    def update_run_status(self, run_id: str, status: RunStatus) -> None:
        now = time.time()
        with self._tx() as conn:
            conn.execute(
                "UPDATE runs SET status = ?, updated_at = ? WHERE run_id = ?",
                (status.value, now, run_id),
            )

    def list_nodes(self, run_id: str) -> List[NodeRecord]:
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT * FROM nodes WHERE run_id = ? ORDER BY node_id",
                (run_id,),
            ).fetchall()
            return [NodeRecord.from_row(dict(r)) for r in rows]

    def get_node(self, run_id: str, node_id: str) -> Optional[NodeRecord]:
        with self._tx() as conn:
            row = conn.execute(
                "SELECT * FROM nodes WHERE run_id = ? AND node_id = ?",
                (run_id, node_id),
            ).fetchone()
            if row is None:
                return None
            return NodeRecord.from_row(dict(row))

    def transition_node(
        self,
        run_id: str,
        node_id: str,
        *,
        to_status: NodeStatus,
        attempt: Optional[int] = None,
        result_ref: Optional[str] = None,
        error: Optional[str] = None,
        runtime_meta: Optional[Mapping[str, Any]] = None,
        detail: Optional[Mapping[str, Any]] = None,
    ) -> NodeRecord:
        now = time.time()
        with self._tx() as conn:
            row = conn.execute(
                "SELECT * FROM nodes WHERE run_id = ? AND node_id = ?",
                (run_id, node_id),
            ).fetchone()
            if row is None:
                raise KeyError(f"node not found: {run_id}/{node_id}")
            current = NodeRecord.from_row(dict(row))
            from_status = current.status
            new_attempt = current.attempt if attempt is None else int(attempt)
            new_meta = dict(current.runtime_meta)
            if runtime_meta:
                new_meta.update(dict(runtime_meta))
            new_result = current.result_ref if result_ref is None else result_ref
            new_error = current.error if error is None else error
            if to_status == NodeStatus.SUCCESS:
                new_error = None
            conn.execute(
                """
                UPDATE nodes SET
                    status = ?, attempt = ?, result_ref = ?, error = ?,
                    runtime_meta_json = ?, updated_at = ?
                WHERE run_id = ? AND node_id = ?
                """,
                (
                    to_status.value,
                    new_attempt,
                    new_result,
                    new_error,
                    json.dumps(new_meta, ensure_ascii=False),
                    now,
                    run_id,
                    node_id,
                ),
            )
            conn.execute(
                """
                INSERT INTO events (run_id, node_id, ts, from_status, to_status, detail_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    node_id,
                    now,
                    from_status.value,
                    to_status.value,
                    json.dumps(dict(detail or {}), ensure_ascii=False),
                ),
            )
            conn.execute(
                "UPDATE runs SET updated_at = ? WHERE run_id = ?",
                (now, run_id),
            )
            updated = conn.execute(
                "SELECT * FROM nodes WHERE run_id = ? AND node_id = ?",
                (run_id, node_id),
            ).fetchone()
            return NodeRecord.from_row(dict(updated))

    def list_events(self, run_id: str, node_id: Optional[str] = None) -> List[EventRecord]:
        with self._tx() as conn:
            if node_id is None:
                rows = conn.execute(
                    "SELECT * FROM events WHERE run_id = ? ORDER BY id",
                    (run_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM events WHERE run_id = ? AND node_id = ? ORDER BY id",
                    (run_id, node_id),
                ).fetchall()
            events: List[EventRecord] = []
            for row in rows:
                events.append(
                    EventRecord(
                        run_id=row["run_id"],
                        node_id=row["node_id"],
                        ts=float(row["ts"]),
                        from_status=row["from_status"],
                        to_status=row["to_status"],
                        detail=json.loads(row["detail_json"] or "{}"),
                    )
                )
            return events
