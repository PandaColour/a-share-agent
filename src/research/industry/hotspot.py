# -*- coding: utf-8 -*-
"""Hotspot 研究流程（R-006-AC-01～02）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Optional, Protocol, runtime_checkable

from src.research.industry.constants import ROLE_HOTSPOT
from src.research.industry.models import HotspotResult, IndustryInputView
from src.research.industry.validation import normalize_hotspot_draft


@runtime_checkable
class HotspotDraftPort(Protocol):
    """Agent 草案端口：返回结构化热点草案（非纯 stdout）。"""

    def draft_hotspot(self, view: IndustryInputView) -> Mapping[str, Any]:
        ...


class HotspotValidationError(ValueError):
    """热点校验失败。"""


def run_hotspot(
    view: IndustryInputView,
    draft_port: HotspotDraftPort,
    *,
    output_dir: Optional[str | Path] = None,
) -> HotspotResult:
    """
    执行 Hotspot：消费输入视图 → Agent 草案 → Python 强制校验 → 可选落盘。

    写路径仅任务角色目录；不调用交易 API。
    """
    draft = dict(draft_port.draft_hotspot(view) or {})
    payload, _notes = normalize_hotspot_draft(
        draft,
        task_id=view.task_id,
        as_of=view.as_of,
        snapshot_id=view.snapshot_id,
        missing_slots=list(view.missing_slots),
        has_entity_evidence=view.has_entity_evidence(),
        only_trading_heat=view.only_trading_heat(),
        data_identity=view.data_identity,
    )
    result = HotspotResult.from_dict(payload)
    if output_dir is not None:
        path = Path(output_dir)
        path.mkdir(parents=True, exist_ok=True)
        out = path / "hotspot_result.json"
        out.write_text(result.to_json(), encoding="utf-8")
    return result


def load_hotspot_result(path: str | Path) -> HotspotResult:
    text = Path(path).read_text(encoding="utf-8")
    return HotspotResult.from_json(text)


def hotspot_role_name() -> str:
    return ROLE_HOTSPOT
