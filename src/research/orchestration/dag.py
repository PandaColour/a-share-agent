# -*- coding: utf-8 -*-
"""声明式 DAG：环检测与依赖查询。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Mapping, Sequence, Set

from src.research.orchestration.types import (
    DEFAULT_MAX_RETRIES,
    DEFAULT_TIMEOUT_SEC,
    DagNodeSpec,
)


class DagValidationError(ValueError):
    """DAG 声明非法（环、未知依赖等）。"""

    def __init__(self, message: str, *, error_code: str = "DAG_INVALID") -> None:
        self.error_code = error_code
        super().__init__(f"[{error_code}] {message}")


@dataclass(frozen=True)
class DagDefinition:
    """不可变 DAG 定义。"""

    dag_id: str
    nodes: Sequence[DagNodeSpec] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        object.__setattr__(self, "nodes", tuple(self.nodes or ()))
        self.validate()

    def node_map(self) -> Dict[str, DagNodeSpec]:
        return {n.node_id: n for n in self.nodes}

    def validate(self) -> None:
        ids = [n.node_id for n in self.nodes]
        if len(ids) != len(set(ids)):
            raise DagValidationError("duplicate node_id in DAG", error_code="DAG_DUP_NODE")
        known = set(ids)
        for node in self.nodes:
            for dep in node.depends_on:
                if dep not in known:
                    raise DagValidationError(
                        f"node {node.node_id} depends on unknown node {dep}",
                        error_code="DAG_UNKNOWN_DEP",
                    )
                if dep == node.node_id:
                    raise DagValidationError(
                        f"node {node.node_id} depends on itself",
                        error_code="DAG_SELF_DEP",
                    )
        cycle = self._find_cycle()
        if cycle:
            raise DagValidationError(
                f"cycle detected: {' -> '.join(cycle)}",
                error_code="DAG_CYCLE",
            )

    def _find_cycle(self) -> List[str]:
        graph: Dict[str, List[str]] = {n.node_id: list(n.depends_on) for n in self.nodes}
        visiting: Set[str] = set()
        visited: Set[str] = set()
        path: List[str] = []

        def dfs(node_id: str) -> List[str]:
            if node_id in visiting:
                if node_id in path:
                    idx = path.index(node_id)
                    return path[idx:] + [node_id]
                return [node_id, node_id]
            if node_id in visited:
                return []
            visiting.add(node_id)
            path.append(node_id)
            for dep in graph.get(node_id, ()):
                found = dfs(dep)
                if found:
                    return found
            path.pop()
            visiting.remove(node_id)
            visited.add(node_id)
            return []

        for nid in graph:
            found = dfs(nid)
            if found:
                return found
        return []

    def predecessors(self, node_id: str) -> Sequence[str]:
        return self.node_map()[node_id].depends_on

    def successors(self, node_id: str) -> List[str]:
        return [n.node_id for n in self.nodes if node_id in n.depends_on]


def build_dag(dag_id: str, node_specs: Iterable[Mapping[str, object] | DagNodeSpec]) -> DagDefinition:
    """从 dict / DagNodeSpec 构建并校验 DAG。"""
    nodes: List[DagNodeSpec] = []
    for spec in node_specs:
        if isinstance(spec, DagNodeSpec):
            nodes.append(spec)
            continue
        timeout_raw = spec.get("timeout_sec", DEFAULT_TIMEOUT_SEC)
        nodes.append(
            DagNodeSpec(
                node_id=str(spec["node_id"]),
                role=str(spec.get("role") or "default"),
                depends_on=tuple(spec.get("depends_on") or ()),
                max_retries=int(spec.get("max_retries", DEFAULT_MAX_RETRIES)),
                timeout_sec=None if timeout_raw is None else float(timeout_raw),
                idempotency_product_kind=str(
                    spec.get("idempotency_product_kind") or "default"
                ),
                metadata=dict(spec.get("metadata") or {}),  # type: ignore[arg-type]
            )
        )
    return DagDefinition(dag_id=dag_id, nodes=nodes)
