# -*- coding: utf-8 -*-
"""受控只读研究工具网关（AC-07；NO-003/004）。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, Dict, FrozenSet, Mapping, Optional, Set

from src.research.data.models import ResearchSnapshot, ToolDenied
from src.research.data.snapshot import SnapshotStore

DEFAULT_ALLOWLIST: FrozenSet[str] = frozenset(
    {
        "get_bars",
        "get_announcements",
        "get_news",
        "get_evidence",
        "get_fundamentals",
    }
)

DENIED_TOOLS: FrozenSet[str] = frozenset(
    {
        "place_order",
        "submit_order",
        "write_repo",
        "write_file",
        "shell",
        "transfer_funds",
    }
)


class ResearchReadTools:
    """绑定 snapshot_id 的只读工具代理。"""

    def __init__(
        self,
        snapshot_id: str,
        store: SnapshotStore,
        allowlist: Set[str] | FrozenSet[str] | None = None,
        workspace_root: Path | None = None,
    ) -> None:
        self._snapshot_id = snapshot_id
        self._store = store
        self._allowlist = frozenset(allowlist or DEFAULT_ALLOWLIST)
        self._workspace = (workspace_root or Path(".")).resolve()

    def _snapshot(self) -> ResearchSnapshot:
        return self._store.get(self._snapshot_id)

    def invoke(self, tool_name: str, args: Mapping[str, Any] | None = None) -> Any:
        args = dict(args or {})
        if tool_name in DENIED_TOOLS:
            raise ToolDenied("TRADE_OR_WRITE_DENIED", f"tool forbidden: {tool_name}")
        if tool_name not in self._allowlist:
            raise ToolDenied("NOT_IN_ALLOWLIST", f"tool not allowed: {tool_name}")

        handlers: Dict[str, Callable[[Mapping[str, Any]], Any]] = {
            "get_bars": self._get_bars,
            "get_announcements": self._get_announcements,
            "get_news": self._get_news,
            "get_evidence": self._get_evidence,
            "get_fundamentals": self._get_fundamentals,
        }
        return handlers[tool_name](args)

    def _get_bars(self, args: Mapping[str, Any]) -> Any:
        symbol = args.get("symbol")
        snap = self._snapshot()
        if not symbol or symbol not in snap.bars:
            raise KeyError(symbol)
        bars = snap.bars[symbol]
        return {
            "symbol": bars.symbol,
            "dates": list(bars.dates),
            "close": list(bars.close),
            "volume": list(bars.volume),
            "source": bars.source,
        }

    def _get_announcements(self, args: Mapping[str, Any]) -> Any:
        return list(self._snapshot().announcements)

    def _get_news(self, args: Mapping[str, Any]) -> Any:
        return list(self._snapshot().news)

    def _get_evidence(self, args: Mapping[str, Any]) -> Any:
        eid = args.get("evidence_id")
        snap = self._snapshot()
        for entry in snap.evidence_catalog:
            if entry.evidence_id == eid:
                if not entry.is_valid:
                    raise ToolDenied("INVALID_EVIDENCE", f"evidence invalid: {eid}")
                return entry.evidence.to_dict()
        raise KeyError(eid)

    def _get_fundamentals(self, args: Mapping[str, Any]) -> Any:
        symbol = args.get("symbol")
        snap = self._snapshot()
        if not symbol or symbol not in snap.fundamentals:
            raise KeyError(symbol)
        return dict(snap.fundamentals[symbol])

    def assert_path_allowed(self, path: str) -> Path:
        """拒绝凭据路径与越界路径。"""
        lowered = path.lower()
        if "credential" in lowered or path.startswith("~/.ssh") or "/.aws/" in path:
            raise ToolDenied("CREDENTIAL_PATH", path)
        if path in ("/etc/passwd", "/etc/shadow"):
            raise ToolDenied("SYSTEM_PATH", path)
        target = Path(os.path.expanduser(path)).resolve()
        try:
            target.relative_to(self._workspace)
        except ValueError as exc:
            raise ToolDenied("PATH_ESCAPE", str(path)) from exc
        return target

    def write_file(self, path: str, content: str) -> None:  # noqa: ARG002
        raise ToolDenied("WRITE_DENIED", "write_file is not permitted")
