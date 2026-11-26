# -*- coding: utf-8 -*-
"""Trigger 状态持久化（V2 隔离目录；JSON）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping


class TriggerStateStore:
    """落盘 last_*_at、去重键、指纹、审计记录。"""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._state_path = self.root / "trigger_state.json"
        self._audit_path = self.root / "triggers_audit.jsonl"
        self._state: dict[str, Any] = {
            "last_industry_scan_at": None,
            "last_tracking_at": None,
            "last_settlement_at": None,
            "dedupe": {},
            "fingerprints": {},
            "tasks": {},
        }
        self._load()

    def _load(self) -> None:
        if self._state_path.exists():
            self._state = json.loads(self._state_path.read_text(encoding="utf-8"))

    def save(self) -> None:
        self._state_path.write_text(
            json.dumps(self._state, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def get(self, key: str, default: Any = None) -> Any:
        return self._state.get(key, default)

    def set(self, key: str, value: Any) -> None:
        self._state[key] = value
        self.save()

    def has_dedupe(self, key: str) -> bool:
        return key in (self._state.get("dedupe") or {})

    def mark_dedupe(self, key: str, task_id: str) -> None:
        dedupe = dict(self._state.get("dedupe") or {})
        dedupe[key] = task_id
        self._state["dedupe"] = dedupe
        self.save()

    def get_fingerprint(self, name: str) -> str | None:
        return (self._state.get("fingerprints") or {}).get(name)

    def set_fingerprint(self, name: str, value: str) -> None:
        fps = dict(self._state.get("fingerprints") or {})
        fps[name] = value
        self._state["fingerprints"] = fps
        self.save()

    def put_task(self, task_id: str, meta: Mapping[str, Any]) -> None:
        tasks = dict(self._state.get("tasks") or {})
        tasks[task_id] = dict(meta)
        self._state["tasks"] = tasks
        self.save()

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        return (self._state.get("tasks") or {}).get(task_id)

    def append_audit(self, record: Mapping[str, Any]) -> None:
        with self._audit_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(dict(record), ensure_ascii=False) + "\n")

    def read_audit(self) -> list[dict[str, Any]]:
        if not self._audit_path.exists():
            return []
        rows = []
        for line in self._audit_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
        return rows
