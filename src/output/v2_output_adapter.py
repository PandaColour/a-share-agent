# -*- coding: utf-8 -*-
"""
V2 可追溯输出适配（R-014 / CAP-13）。

写入独立会话 JSON；不覆盖 hold_stock / unified_config / Legacy 历史库。
旧 CSV/JSON 能力仍由 AnalysisOutputManager 提供（Legacy 分支）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence


FORBIDDEN_WRITE_NAMES = frozenset(
    {
        "hold_stock.json",
        "unified_config.json",
        "backtest.db",
    }
)


@dataclass
class V2OutputArtifact:
    path: Path
    payload: Mapping[str, Any]


@dataclass
class V2OutputSink:
    """V2 主产物写入器。"""

    output_dir: str | Path
    protected_paths: Sequence[str | Path] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        self.root = Path(self.output_dir)
        self.root.mkdir(parents=True, exist_ok=True)

    def _assert_safe_target(self, path: Path) -> None:
        name = path.name
        if name in FORBIDDEN_WRITE_NAMES:
            raise PermissionError(f"refusing to overwrite protected file: {name}")
        for protected in self.protected_paths:
            p = Path(protected).resolve()
            if path.resolve() == p:
                raise PermissionError(f"refusing to overwrite protected path: {p}")

    def write_session(
        self,
        *,
        task_id: str,
        mode: str,
        as_of: str,
        data_identity: str,
        research_sources: Sequence[Mapping[str, Any]],
        opinions: Sequence[Mapping[str, Any]],
        forecasts: Sequence[Mapping[str, Any]],
        decisions: Sequence[Mapping[str, Any]],
        limitations: Sequence[str],
        versions: Mapping[str, Any],
        extra: Mapping[str, Any] | None = None,
    ) -> V2OutputArtifact:
        if data_identity not in {"mock", "real"}:
            raise ValueError(f"invalid data_identity: {data_identity}")
        payload: dict[str, Any] = {
            "schema": "v2_research_session",
            "task_id": task_id,
            "mode": mode,
            "as_of": as_of,
            "engine": "v2",
            "data_identity": data_identity,
            "written_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
            "research_sources": list(research_sources),
            "versions": dict(versions),
            "opinions": list(opinions),
            "forecasts": list(forecasts),
            "decisions": list(decisions),
            "limitations": list(limitations),
            "signal_type": "research_suggestion_or_simulated",
            "trade_execution": False,
        }
        if extra:
            payload["extra"] = dict(extra)
        out = self.root / "v2_session_result.json"
        self._assert_safe_target(out)
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return V2OutputArtifact(path=out, payload=payload)
