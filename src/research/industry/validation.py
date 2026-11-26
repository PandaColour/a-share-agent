# -*- coding: utf-8 -*-
"""产业热点 / 产业链 Schema 与业务规则校验。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, List, Mapping, MutableMapping, Sequence, Tuple

from jsonschema import Draft202012Validator

from src.research.contracts.validation import SchemaValidationError
from src.research.industry.constants import (
    FORBIDDEN_TRADE_FIELDS,
    SUPPLY_CHAIN_DIMENSIONS,
    DemandClass,
    HotspotStatus,
    VerificationStatus,
)

_SCHEMA_DIR = Path(__file__).resolve().parent / "schemas"
_SCHEMA_CACHE: dict[str, dict[str, Any]] = {}


def load_industry_schema(name: str) -> dict[str, Any]:
    key = name if name.endswith(".schema.json") else f"{name}.schema.json"
    if key not in _SCHEMA_CACHE:
        path = _SCHEMA_DIR / key
        with path.open("r", encoding="utf-8") as fh:
            _SCHEMA_CACHE[key] = json.load(fh)
    return _SCHEMA_CACHE[key]


def _validate(schema_name: str, payload: Mapping[str, Any]) -> None:
    schema = load_industry_schema(schema_name)
    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(dict(payload)), key=lambda e: list(e.path))
    if errors:
        messages = "; ".join(
            f"{'/'.join(str(p) for p in err.path) or '<root>'}: {err.message}"
            for err in errors
        )
        raise SchemaValidationError(messages)


def validate_hotspot_payload(payload: Mapping[str, Any]) -> None:
    _validate("hotspot_result", payload)


def validate_supply_chain_payload(payload: Mapping[str, Any]) -> None:
    _validate("supply_chain_graph", payload)


def reject_trade_fields(payload: Mapping[str, Any], *, path: str = "") -> None:
    """递归拒绝买入/交易副作用字段。"""
    if not isinstance(payload, Mapping):
        return
    for key, value in payload.items():
        key_l = str(key).lower()
        if key in FORBIDDEN_TRADE_FIELDS or key_l in FORBIDDEN_TRADE_FIELDS:
            loc = f"{path}.{key}" if path else str(key)
            raise SchemaValidationError(f"forbidden trade field present: {loc}")
        if isinstance(value, Mapping):
            reject_trade_fields(value, path=f"{path}.{key}" if path else str(key))
        elif isinstance(value, list):
            for i, item in enumerate(value):
                if isinstance(item, Mapping):
                    reject_trade_fields(
                        item, path=f"{path}.{key}[{i}]" if path else f"{key}[{i}]"
                    )


def normalize_hotspot_draft(
    draft: Mapping[str, Any],
    *,
    task_id: str,
    as_of: str,
    snapshot_id: str,
    missing_slots: Sequence[str],
    has_entity_evidence: bool,
    only_trading_heat: bool,
    data_identity: str = "mock",
) -> Tuple[dict[str, Any], List[str]]:
    """
    将 Agent 草案规范为可序列化 HotspotResult，并强制 AC-02 规则。

    返回 (payload, validation_notes)。
    """
    notes: List[str] = []
    demand_raw = str(draft.get("demand_class") or DemandClass.CONCEPT_SPECULATION.value)
    try:
        demand = DemandClass(demand_raw)
    except ValueError:
        notes.append(f"invalid demand_class={demand_raw}; forced CONCEPT_SPECULATION")
        demand = DemandClass.CONCEPT_SPECULATION

    entity_support = bool(draft.get("entity_support", False))
    evidence = list(draft.get("evidence") or [])

    # AC-02 / NO-005 / CHECK-02：仅股价/热度不得标已验证真实需求增长
    if demand == DemandClass.REAL_DEMAND_GROWTH:
        if only_trading_heat or not has_entity_evidence or not evidence:
            notes.append(
                "REAL_DEMAND_GROWTH rejected: requires entity evidence; "
                "downgraded to CONCEPT_SPECULATION"
            )
            demand = DemandClass.CONCEPT_SPECULATION
            entity_support = False
        elif not entity_support:
            notes.append("REAL_DEMAND_GROWTH requires entity_support=true; set false→CONCEPT")
            demand = DemandClass.CONCEPT_SPECULATION

    if only_trading_heat:
        entity_support = False
        if demand == DemandClass.REAL_DEMAND_GROWTH:
            demand = DemandClass.CONCEPT_SPECULATION
            notes.append("only trading_heat → CONCEPT_SPECULATION")

    if demand == DemandClass.PRODUCTION_INVESTMENT_GROWTH and not has_entity_evidence:
        notes.append(
            "PRODUCTION_INVESTMENT_GROWTH without entity evidence → CONCEPT_SPECULATION"
        )
        demand = DemandClass.CONCEPT_SPECULATION
        entity_support = False

    status_raw = str(draft.get("status") or HotspotStatus.SUCCESS.value)
    try:
        status = HotspotStatus(status_raw)
    except ValueError:
        status = HotspotStatus.UNCERTAIN
        notes.append(f"invalid status={status_raw}; forced UNCERTAIN")

    if missing_slots and status == HotspotStatus.SUCCESS:
        status = HotspotStatus.UNCERTAIN
        notes.append("missing input slots → UNCERTAIN")

    payload: dict[str, Any] = {
        "schema": "research.hotspot_result.v1",
        "task_id": task_id,
        "as_of": as_of,
        "snapshot_id": snapshot_id,
        "industry": str(draft.get("industry") or "UNKNOWN"),
        "change_reason": str(draft.get("change_reason") or ""),
        "entity_support": entity_support,
        "demand_class": demand.value,
        "expected_duration": str(draft.get("expected_duration") or ""),
        "evidence": evidence,
        "uncertainty": str(draft.get("uncertainty") or ""),
        "missing_information": list(missing_slots) or list(draft.get("missing_information") or []),
        "status": status.value,
        "data_identity": data_identity,
        "validation_notes": notes + list(draft.get("validation_notes") or []),
    }
    reject_trade_fields(payload)
    validate_hotspot_payload(payload)
    return payload, notes


def sanitize_supply_chain_edges(
    edges: Sequence[Mapping[str, Any]],
) -> Tuple[List[dict[str, Any]], List[str]]:
    """
    边级校验：verified 必须有证据；无证据则降为 unverified/insufficient。
    """
    notes: List[str] = []
    cleaned: List[dict[str, Any]] = []
    for raw in edges:
        edge = dict(raw)
        reject_trade_fields(edge)
        status_raw = str(edge.get("verification_status") or VerificationStatus.UNVERIFIED.value)
        try:
            status = VerificationStatus(status_raw)
        except ValueError:
            status = VerificationStatus.UNVERIFIED
            notes.append(f"invalid verification_status={status_raw}")
        evidence = list(edge.get("evidence") or [])
        if status == VerificationStatus.VERIFIED and not evidence:
            notes.append(
                f"edge {edge.get('from_node')}->{edge.get('to_node')} "
                "verified without evidence → insufficient"
            )
            status = VerificationStatus.INSUFFICIENT
        edge["verification_status"] = status.value
        edge["evidence"] = evidence
        edge["from_node"] = str(edge.get("from_node") or "")
        edge["to_node"] = str(edge.get("to_node") or "")
        edge["relation_type"] = str(edge.get("relation_type") or "related")
        cleaned.append(edge)
    return cleaned, notes


def build_dimensions_coverage(
    edges: Sequence[Mapping[str, Any]],
    explicit: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """八维覆盖：有边/显式标记则 covered，否则 missing。"""
    coverage: dict[str, str] = {d: "missing" for d in SUPPLY_CHAIN_DIMENSIONS}
    if explicit:
        for key, value in explicit.items():
            if key in coverage and value in ("covered", "missing", "partial"):
                coverage[key] = value
    for edge in edges:
        dim = str(edge.get("dimension") or edge.get("relation_type") or "")
        if dim in coverage:
            if coverage[dim] == "missing":
                coverage[dim] = "covered"
    return coverage


def normalize_supply_chain_draft(
    draft: Mapping[str, Any],
    *,
    task_id: str,
    as_of: str,
    snapshot_id: str,
    hotspot_ref: str,
    industry: str = "",
    data_identity: str = "mock",
) -> Tuple[dict[str, Any], List[str]]:
    """规范 SupplyChainGraph 草案。"""
    edges, edge_notes = sanitize_supply_chain_edges(list(draft.get("edges") or []))
    nodes = []
    for n in draft.get("nodes") or []:
        nodes.append(
            {
                "node_id": str(n.get("node_id") or n.get("id") or ""),
                "name": str(n.get("name") or n.get("node_id") or ""),
                "role": str(n.get("role") or ""),
            }
        )
    coverage = build_dimensions_coverage(
        edges, explicit=dict(draft.get("dimensions_coverage") or {})
    )
    missing_dims = [k for k, v in coverage.items() if v == "missing"]
    missing_info = list(draft.get("missing_information") or [])
    for dim in missing_dims:
        tag = f"dimension:{dim}"
        if tag not in missing_info:
            missing_info.append(tag)

    payload: dict[str, Any] = {
        "schema": "research.supply_chain_graph.v1",
        "task_id": task_id,
        "as_of": as_of,
        "snapshot_id": snapshot_id,
        "hotspot_ref": hotspot_ref,
        "industry": industry or str(draft.get("industry") or ""),
        "nodes": nodes,
        "edges": edges,
        "dimensions_coverage": coverage,
        "uncertainty": str(draft.get("uncertainty") or ""),
        "missing_information": missing_info,
        "data_identity": data_identity,
        "validation_notes": edge_notes + list(draft.get("validation_notes") or []),
    }
    reject_trade_fields(payload)
    validate_supply_chain_payload(payload)
    return payload, edge_notes
