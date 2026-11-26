# -*- coding: utf-8 -*-
"""
Hotspot → SupplyChain 编排入口与 DAG 节点规格（消费 CAP-05）。

失败不伪造成功推进；任务目录按 role 隔离。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional, Protocol, runtime_checkable

from src.research.industry.constants import (
    NODE_HOTSPOT,
    NODE_SNAPSHOT,
    NODE_SUPPLY_CHAIN,
    ROLE_HOTSPOT,
    ROLE_SUPPLY_CHAIN,
    HotspotStatus,
)
from src.research.industry.hotspot import HotspotDraftPort, run_hotspot
from src.research.industry.models import (
    HotspotResult,
    IndustryInputView,
    SupplyChainGraph,
)
from src.research.industry.supply_chain import SupplyChainDraftPort, run_supply_chain
from src.research.orchestration import (
    DagDefinition,
    NodeExecutionContext,
    NodeExecutionResult,
    NodeStatus,
    build_dag,
)
from src.research.orchestration.workspace import allocate_node_workdir


@runtime_checkable
class IndustrySnapshotPort(Protocol):
    """按 snapshot_id 加载 IndustryInputView（只读）。"""

    def load_industry_view(self, snapshot_id: str) -> IndustryInputView:
        ...


@dataclass
class IndustryPipelineResult:
    """闭合流水线结果。"""

    hotspot: Optional[HotspotResult]
    supply_chain: Optional[SupplyChainGraph]
    hotspot_path: Optional[str] = None
    supply_chain_path: Optional[str] = None
    hotspot_ok: bool = False
    supply_chain_ok: bool = False
    error: Optional[str] = None


def build_industry_dag(
    *,
    include_snapshot_node: bool = True,
    timeout_seconds: float | None = None,
) -> DagDefinition:
    """
    声明式 DAG：可选 snapshot → hotspot → supply_chain。

    业务绑定节点由调用方注入 Runtime；本函数只提供依赖顺序；
    timeout_seconds 来自 V2 配置（None 使用编排默认）。
    """
    nodes = []
    timeout_spec = {} if timeout_seconds is None else {"timeout_sec": float(timeout_seconds)}
    if include_snapshot_node:
        nodes.append(
            {
                "node_id": NODE_SNAPSHOT,
                "role": "snapshot",
                "depends_on": (),
                "idempotency_product_kind": "research_snapshot",
                **timeout_spec,
            }
        )
        hotspot_deps = (NODE_SNAPSHOT,)
    else:
        hotspot_deps = ()
    nodes.append(
        {
            "node_id": NODE_HOTSPOT,
            "role": ROLE_HOTSPOT,
            "depends_on": hotspot_deps,
            "idempotency_product_kind": "hotspot_result",
            **timeout_spec,
        }
    )
    nodes.append(
        {
            "node_id": NODE_SUPPLY_CHAIN,
            "role": ROLE_SUPPLY_CHAIN,
            "depends_on": (NODE_HOTSPOT,),
            "idempotency_product_kind": "supply_chain_graph",
            **timeout_spec,
        }
    )
    return build_dag("industry_demand_chain", nodes)


def run_industry_pipeline(
    view: IndustryInputView,
    hotspot_port: HotspotDraftPort,
    supply_chain_port: SupplyChainDraftPort,
    *,
    workspace_root: str | Path,
    task_id: Optional[str] = None,
) -> IndustryPipelineResult:
    """
    本地定向入口：分配角色目录，串行 Hotspot→SupplyChain。

    Hotspot FAILURE 时不执行 SupplyChain。
    """
    tid = task_id or view.task_id
    hotspot_dir = allocate_node_workdir(workspace_root, task_id=tid, role=ROLE_HOTSPOT)
    try:
        hotspot = run_hotspot(view, hotspot_port, output_dir=hotspot_dir)
    except Exception as exc:
        return IndustryPipelineResult(
            hotspot=None,
            supply_chain=None,
            hotspot_ok=False,
            supply_chain_ok=False,
            error=f"hotspot_failed:{exc}",
        )

    hotspot_path = str(Path(hotspot_dir) / "hotspot_result.json")
    if hotspot.status == HotspotStatus.FAILURE:
        return IndustryPipelineResult(
            hotspot=hotspot,
            supply_chain=None,
            hotspot_path=hotspot_path,
            hotspot_ok=False,
            supply_chain_ok=False,
            error="hotspot_status_FAILURE",
        )

    sc_dir = allocate_node_workdir(workspace_root, task_id=tid, role=ROLE_SUPPLY_CHAIN)
    try:
        graph = run_supply_chain(
            view,
            hotspot,
            supply_chain_port,
            output_dir=sc_dir,
            hotspot_ref=hotspot_path,
        )
    except Exception as exc:
        return IndustryPipelineResult(
            hotspot=hotspot,
            supply_chain=None,
            hotspot_path=hotspot_path,
            hotspot_ok=True,
            supply_chain_ok=False,
            error=f"supply_chain_failed:{exc}",
        )

    return IndustryPipelineResult(
        hotspot=hotspot,
        supply_chain=graph,
        hotspot_path=hotspot_path,
        supply_chain_path=str(Path(sc_dir) / "supply_chain_graph.json"),
        hotspot_ok=True,
        supply_chain_ok=True,
    )


class IndustryOrchestratorRuntime:
    """
    CAP-05 OrchestratorRuntime：按 node_id 执行 hotspot / supply_chain。

    snapshot 节点由外部 Runtime 或 Fake 处理；本类可组合委托。
    """

    def __init__(
        self,
        *,
        snapshot_port: IndustrySnapshotPort,
        hotspot_port: HotspotDraftPort,
        supply_chain_port: SupplyChainDraftPort,
        snapshot_runtime: Optional[Any] = None,
        fail_hotspot: bool = False,
    ) -> None:
        self.snapshot_port = snapshot_port
        self.hotspot_port = hotspot_port
        self.supply_chain_port = supply_chain_port
        self.snapshot_runtime = snapshot_runtime
        self.fail_hotspot = fail_hotspot
        self._hotspot_by_task: dict[str, HotspotResult] = {}
        self._view_by_snapshot: dict[str, IndustryInputView] = {}
        self.trade_api_calls: list[str] = []

    def place_order(self, *_args: Any, **_kwargs: Any) -> None:
        """监视用：生产路径不得调用。"""
        self.trade_api_calls.append("place_order")
        raise RuntimeError("trade API must not be called from industry pipeline")

    async def execute(self, ctx: NodeExecutionContext) -> NodeExecutionResult:
        if ctx.node_id == NODE_SNAPSHOT:
            if self.snapshot_runtime is not None:
                return await self.snapshot_runtime.execute(ctx)
            view = self.snapshot_port.load_industry_view(ctx.snapshot_id)
            self._view_by_snapshot[ctx.snapshot_id] = view
            ref = str(Path(ctx.work_dir) / "snapshot_ready.json")
            Path(ctx.work_dir).mkdir(parents=True, exist_ok=True)
            Path(ref).write_text(
                f'{{"snapshot_id":"{ctx.snapshot_id}","task_id":"{ctx.task_id}"}}',
                encoding="utf-8",
            )
            return NodeExecutionResult(status=NodeStatus.SUCCESS, result_ref=ref)

        if ctx.node_id == NODE_HOTSPOT:
            if self.fail_hotspot:
                return NodeExecutionResult(
                    status=NodeStatus.FAILED,
                    error="injected_hotspot_failure",
                )
            view = self._resolve_view(ctx)
            try:
                result = run_hotspot(view, self.hotspot_port, output_dir=ctx.work_dir)
            except Exception as exc:
                return NodeExecutionResult(
                    status=NodeStatus.FAILED,
                    error=str(exc),
                )
            self._hotspot_by_task[ctx.task_id] = result
            ref = str(Path(ctx.work_dir) / "hotspot_result.json")
            if result.status == HotspotStatus.FAILURE:
                return NodeExecutionResult(
                    status=NodeStatus.FAILED,
                    result_ref=ref,
                    error="hotspot_status_FAILURE",
                )
            return NodeExecutionResult(status=NodeStatus.SUCCESS, result_ref=ref)

        if ctx.node_id == NODE_SUPPLY_CHAIN:
            view = self._resolve_view(ctx)
            hotspot = self._hotspot_by_task.get(ctx.task_id)
            if hotspot is None:
                # 依赖失败时编排层应 SKIPPED_BLOCKED；若仍进入则失败
                return NodeExecutionResult(
                    status=NodeStatus.FAILED,
                    error="missing_hotspot_result",
                )
            # work_dir = .../tasks/{task_id}/supply_chain → parent is task dir
            task_dir = Path(ctx.work_dir).parent
            hotspot_ref = str(task_dir / ROLE_HOTSPOT / "hotspot_result.json")
            try:
                graph = run_supply_chain(
                    view,
                    hotspot,
                    self.supply_chain_port,
                    output_dir=ctx.work_dir,
                    hotspot_ref=hotspot_ref,
                )
            except Exception as exc:
                return NodeExecutionResult(
                    status=NodeStatus.FAILED,
                    error=str(exc),
                )
            ref = str(Path(ctx.work_dir) / "supply_chain_graph.json")
            _ = graph  # 已落盘
            return NodeExecutionResult(status=NodeStatus.SUCCESS, result_ref=ref)

        return NodeExecutionResult(
            status=NodeStatus.FAILED,
            error=f"unknown_node:{ctx.node_id}",
        )

    async def cancel(self, node_id: str) -> bool:
        return True

    def _resolve_view(self, ctx: NodeExecutionContext) -> IndustryInputView:
        if ctx.snapshot_id in self._view_by_snapshot:
            return self._view_by_snapshot[ctx.snapshot_id]
        view = self.snapshot_port.load_industry_view(ctx.snapshot_id)
        self._view_by_snapshot[ctx.snapshot_id] = view
        return view


def as_r007_consumer_payload(graph: SupplyChainGraph) -> Mapping[str, Any]:
    """模拟 R-007 消费者：读取来源/时间/不确定性/边证据。"""
    data = graph.to_dict()
    return {
        "snapshot_id": data["snapshot_id"],
        "as_of": data["as_of"],
        "industry": data.get("industry"),
        "uncertainty": data.get("uncertainty"),
        "missing_information": data.get("missing_information"),
        "edges": [
            {
                "from_node": e["from_node"],
                "to_node": e["to_node"],
                "relation_type": e["relation_type"],
                "verification_status": e["verification_status"],
                "evidence": e.get("evidence") or [],
            }
            for e in data.get("edges") or []
        ],
        "data_identity": data.get("data_identity"),
    }
