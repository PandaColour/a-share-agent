# -*- coding: utf-8 -*-
"""
HotspotResult / SupplyChainGraph（CAP-06 / R-006）。

语义锁定 SRC-001 §6.1–6.2；类型落在 industry（R-001 未提供 Hotspot/链 Schema）。
复用 CAP-01 Evidence 字段语义；禁止交易字段（NO-003）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Sequence

from src.research.contracts.validation import dumps_json, loads_json, to_plain_dict
from src.research.industry.constants import (
    SCHEMA_HOTSPOT_RESULT,
    SCHEMA_SUPPLY_CHAIN_GRAPH,
    DemandClass,
    HotspotStatus,
    VerificationStatus,
)
from src.research.industry.validation import (
    reject_trade_fields,
    validate_hotspot_payload,
    validate_supply_chain_payload,
)


@dataclass(frozen=True)
class HotspotResult:
    """§6.1 热点研究结构化结果。"""

    task_id: str
    as_of: str
    snapshot_id: str
    industry: str
    change_reason: str
    entity_support: bool
    demand_class: DemandClass
    expected_duration: str
    evidence: Sequence[Mapping[str, Any]] = field(default_factory=list)
    uncertainty: str = ""
    missing_information: Sequence[str] = field(default_factory=list)
    status: HotspotStatus = HotspotStatus.SUCCESS
    data_identity: str = "mock"
    validation_notes: Sequence[str] = field(default_factory=list)
    schema: str = SCHEMA_HOTSPOT_RESULT

    def to_dict(self) -> dict[str, Any]:
        data = to_plain_dict(self)
        reject_trade_fields(data)
        validate_hotspot_payload(data)
        return data

    def to_json(self) -> str:
        return dumps_json(self.to_dict())

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "HotspotResult":
        payload = dict(data)
        reject_trade_fields(payload)
        validate_hotspot_payload(payload)
        return cls(
            task_id=payload["task_id"],
            as_of=payload["as_of"],
            snapshot_id=payload["snapshot_id"],
            industry=payload["industry"],
            change_reason=payload.get("change_reason") or "",
            entity_support=bool(payload["entity_support"]),
            demand_class=DemandClass(payload["demand_class"]),
            expected_duration=payload.get("expected_duration") or "",
            evidence=list(payload.get("evidence") or []),
            uncertainty=payload.get("uncertainty") or "",
            missing_information=list(payload.get("missing_information") or []),
            status=HotspotStatus(payload.get("status") or HotspotStatus.SUCCESS.value),
            data_identity=payload.get("data_identity") or "mock",
            validation_notes=list(payload.get("validation_notes") or []),
            schema=payload.get("schema", SCHEMA_HOTSPOT_RESULT),
        )

    @classmethod
    def from_json(cls, text: str) -> "HotspotResult":
        return cls.from_dict(loads_json(text))


@dataclass(frozen=True)
class SupplyChainEdge:
    """产业链关键关系边。"""

    from_node: str
    to_node: str
    relation_type: str
    evidence: Sequence[Mapping[str, Any]] = field(default_factory=list)
    verification_status: VerificationStatus = VerificationStatus.UNVERIFIED
    dimension: str = ""
    transmission_time: str = ""
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return to_plain_dict(self)


@dataclass(frozen=True)
class SupplyChainNode:
    """产业链节点。"""

    node_id: str
    name: str
    role: str = ""

    def to_dict(self) -> dict[str, Any]:
        return to_plain_dict(self)


@dataclass(frozen=True)
class SupplyChainGraph:
    """§6.2 证据产业链图。"""

    task_id: str
    as_of: str
    snapshot_id: str
    hotspot_ref: str
    nodes: Sequence[SupplyChainNode] = field(default_factory=list)
    edges: Sequence[SupplyChainEdge] = field(default_factory=list)
    dimensions_coverage: Mapping[str, str] = field(default_factory=dict)
    uncertainty: str = ""
    missing_information: Sequence[str] = field(default_factory=list)
    industry: str = ""
    data_identity: str = "mock"
    validation_notes: Sequence[str] = field(default_factory=list)
    schema: str = SCHEMA_SUPPLY_CHAIN_GRAPH

    def to_dict(self) -> dict[str, Any]:
        data = {
            "schema": self.schema,
            "task_id": self.task_id,
            "as_of": self.as_of,
            "snapshot_id": self.snapshot_id,
            "hotspot_ref": self.hotspot_ref,
            "industry": self.industry,
            "nodes": [n.to_dict() if isinstance(n, SupplyChainNode) else dict(n) for n in self.nodes],
            "edges": [e.to_dict() if isinstance(e, SupplyChainEdge) else dict(e) for e in self.edges],
            "dimensions_coverage": dict(self.dimensions_coverage),
            "uncertainty": self.uncertainty,
            "missing_information": list(self.missing_information),
            "data_identity": self.data_identity,
            "validation_notes": list(self.validation_notes),
        }
        reject_trade_fields(data)
        validate_supply_chain_payload(data)
        return data

    def to_json(self) -> str:
        return dumps_json(self.to_dict())

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "SupplyChainGraph":
        payload = dict(data)
        reject_trade_fields(payload)
        validate_supply_chain_payload(payload)
        nodes = [
            SupplyChainNode(
                node_id=n["node_id"],
                name=n["name"],
                role=n.get("role") or "",
            )
            for n in (payload.get("nodes") or [])
        ]
        edges = [
            SupplyChainEdge(
                from_node=e["from_node"],
                to_node=e["to_node"],
                relation_type=e["relation_type"],
                evidence=list(e.get("evidence") or []),
                verification_status=VerificationStatus(
                    e.get("verification_status") or VerificationStatus.UNVERIFIED.value
                ),
                dimension=e.get("dimension") or "",
                transmission_time=e.get("transmission_time") or "",
                notes=e.get("notes") or "",
            )
            for e in (payload.get("edges") or [])
        ]
        return cls(
            task_id=payload["task_id"],
            as_of=payload["as_of"],
            snapshot_id=payload["snapshot_id"],
            hotspot_ref=payload["hotspot_ref"],
            nodes=nodes,
            edges=edges,
            dimensions_coverage=dict(payload.get("dimensions_coverage") or {}),
            uncertainty=payload.get("uncertainty") or "",
            missing_information=list(payload.get("missing_information") or []),
            industry=payload.get("industry") or "",
            data_identity=payload.get("data_identity") or "mock",
            validation_notes=list(payload.get("validation_notes") or []),
            schema=payload.get("schema", SCHEMA_SUPPLY_CHAIN_GRAPH),
        )

    @classmethod
    def from_json(cls, text: str) -> "SupplyChainGraph":
        return cls.from_dict(loads_json(text))


@dataclass(frozen=True)
class IndustryInputView:
    """
    Hotspot/SupplyChain 只读输入视图（由快照或 fixture 装配）。

    slots: 槽位名 → Evidence dict 列表；空列表且在 missing_slots 中表示明确缺失。
    """

    snapshot_id: str
    task_id: str
    as_of: str
    slots: Mapping[str, Sequence[Mapping[str, Any]]]
    missing_slots: Sequence[str] = field(default_factory=list)
    data_identity: str = "mock"
    extra_evidence: Sequence[Mapping[str, Any]] = field(default_factory=list)

    def evidence_for(self, slot: str) -> Sequence[Mapping[str, Any]]:
        return list(self.slots.get(slot) or ())

    def has_entity_evidence(self) -> bool:
        from src.research.industry.constants import ENTITY_SUPPORT_SLOTS

        for slot in ENTITY_SUPPORT_SLOTS:
            if self.evidence_for(slot):
                return True
        for item in self.extra_evidence:
            kind = str(item.get("kind") or item.get("slot") or "")
            if kind in ENTITY_SUPPORT_SLOTS or item.get("entity_fact"):
                return True
        return False

    def only_trading_heat(self) -> bool:
        """仅有交易热度、无实体槽位证据。"""
        has_heat = bool(self.evidence_for("trading_heat"))
        has_entity = self.has_entity_evidence()
        return has_heat and not has_entity
