# -*- coding: utf-8 -*-
"""幂等守卫：同 key 仅一次有效业务副作用写入。"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Union

PathLike = Union[str, Path]


def make_idempotency_key(run_id: str, node_id: str, product_kind: str) -> str:
    """约定：{run_id}:{node_id}:{product_kind}。"""
    return f"{run_id}:{node_id}:{product_kind}"


class MemoryIdempotentSink:
    """内存 FakeSink（本项验收默认）。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._records: Dict[str, Dict[str, Any]] = {}
        self._counts: Dict[str, int] = {}

    def commit(self, key: str, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        with self._lock:
            if key in self._records:
                return dict(self._records[key])
            record = {
                "idempotency_key": key,
                "payload": dict(payload),
                "result_ref": f"mem://{key}",
            }
            self._records[key] = record
            self._counts[key] = self._counts.get(key, 0) + 1
            return dict(record)

    def write_count(self, key: str) -> int:
        with self._lock:
            return int(self._counts.get(key, 0))


class FileIdempotentSink:
    """文件 FakeSink：落在指定目录，便于跨 resume 观察。"""

    def __init__(self, root: PathLike) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._counts: Dict[str, int] = {}

    def _path_for(self, key: str) -> Path:
        safe = key.replace("/", "_").replace(":", "__")
        return self.root / f"{safe}.json"

    def commit(self, key: str, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        with self._lock:
            path = self._path_for(key)
            if path.is_file():
                data = json.loads(path.read_text(encoding="utf-8"))
                return data
            record = {
                "idempotency_key": key,
                "payload": dict(payload),
                "result_ref": str(path.resolve()),
            }
            path.write_text(
                json.dumps(record, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            self._counts[key] = self._counts.get(key, 0) + 1
            return dict(record)

    def write_count(self, key: str) -> int:
        with self._lock:
            if key in self._counts:
                return int(self._counts[key])
            return 1 if self._path_for(key).is_file() else 0
