# -*- coding: utf-8 -*-
"""Supply Chain 研究流程（R-006-AC-03～04）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Optional, Protocol, runtime_checkable

from src.research.industry.constants import ROLE_SUPPLY_CHAIN
from src.research.industry.models import HotspotResult, IndustryInputView, SupplyChainGraph
from src.research.industry.validation import normalize_supply_chain_draft


@runtime_checkable
class SupplyChainDraftPort(Protocol):
    """Agent 草案端口：返回产业链图草案。"""

    def draft_supply_chain(
        self,
        view: IndustryInputView,
        hotspot: HotspotResult,
    ) -> Mapping[str, Any]:
        ...


class SupplyChainValidationError(ValueError):
    """产业链校验失败。"""


def run_supply_chain(
    view: IndustryInputView,
    hotspot: HotspotResult,
    draft_port: SupplyChainDraftPort,
    *,
    output_dir: Optional[str | Path] = None,
    hotspot_ref: str = "hotspot_result.json",
) -> SupplyChainGraph:
    """
    执行 SupplyChain：Hotspot 成功（或结构有效 UNCERTAIN）后生成证据产业链。

    冲突边保留；verified 无证据则降级；无交易写路径。
    """
    if hotspot.snapshot_id != view.snapshot_id:
        raise SupplyChainValidationError(
            f"snapshot_id mismatch: hotspot={hotspot.snapshot_id} view={view.snapshot_id}"
        )
    draft = dict(draft_port.draft_supply_chain(view, hotspot) or {})
    payload, _notes = normalize_supply_chain_draft(
        draft,
        task_id=view.task_id,
        as_of=view.as_of,
        snapshot_id=view.snapshot_id,
        hotspot_ref=hotspot_ref,
        industry=hotspot.industry,
        data_identity=view.data_identity,
    )
    graph = SupplyChainGraph.from_dict(payload)
    if output_dir is not None:
        path = Path(output_dir)
        path.mkdir(parents=True, exist_ok=True)
        out = path / "supply_chain_graph.json"
        out.write_text(graph.to_json(), encoding="utf-8")
    return graph


def load_supply_chain_graph(path: str | Path) -> SupplyChainGraph:
    return SupplyChainGraph.from_json(Path(path).read_text(encoding="utf-8"))


def supply_chain_role_name() -> str:
    return ROLE_SUPPLY_CHAIN
