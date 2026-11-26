# -*- coding: utf-8 -*-
"""
公司研究：证据产业链 → A 股公司映射与产业角色（R-007-AC-01～02）。

禁止以名称/概念字符串匹配作为主证据（NO-005）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Protocol, Sequence, runtime_checkable

from src.research.contracts import IndustryRole
from src.research.industry.pipeline import as_r007_consumer_payload
from src.research.industry.watchlist_constants import (
    COMPANY_DIMENSIONS,
    ENTITY_ASSOCIATION_DIMENSIONS,
    AssociationStrength,
)


@runtime_checkable
class CompanyEvidencePort(Protocol):
    """按 symbol 取公司维度证据（经 CAP-02 边界；测试注入 Fake）。"""

    def get_company_evidence(
        self, symbol: str, *, snapshot_id: str
    ) -> Mapping[str, Any]:
        ...


@dataclass(frozen=True)
class RoleEvidence:
    role: IndustryRole
    evidence_refs: Sequence[str] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {"role": self.role.value, "evidence_refs": list(self.evidence_refs)}


@dataclass(frozen=True)
class CompanyCandidate:
    """公司研究候选（入池前）。"""

    stock_code: str
    industry: str
    roles: Sequence[RoleEvidence]
    association_strength: AssociationStrength
    dimensions: Mapping[str, Any]
    evidence_refs: Sequence[str] = field(default_factory=tuple)
    missing_fields: Sequence[str] = field(default_factory=tuple)
    name_match_only: bool = False
    logic: str = ""
    snapshot_id: str = ""
    as_of: str = ""
    data_identity: str = "mock"

    def role_enums(self) -> list[IndustryRole]:
        return [r.role for r in self.roles]

    def to_dict(self) -> dict[str, Any]:
        return {
            "stock_code": self.stock_code,
            "industry": self.industry,
            "roles": [r.to_dict() for r in self.roles],
            "association_strength": self.association_strength.value,
            "dimensions": dict(self.dimensions),
            "evidence_refs": list(self.evidence_refs),
            "missing_fields": list(self.missing_fields),
            "name_match_only": self.name_match_only,
            "logic": self.logic,
            "snapshot_id": self.snapshot_id,
            "as_of": self.as_of,
            "data_identity": self.data_identity,
        }


def _normalize_dimensions(raw: Mapping[str, Any] | None) -> tuple[dict[str, Any], list[str]]:
    dims: dict[str, Any] = {}
    missing: list[str] = []
    source = dict(raw or {})
    for key in COMPANY_DIMENSIONS:
        if key in source and source[key] not in (None, "", [], {}):
            dims[key] = source[key]
        else:
            dims[key] = {"status": "missing"}
            missing.append(key)
    return dims, missing


def _has_entity_dimension_evidence(dims: Mapping[str, Any]) -> bool:
    for key in ENTITY_ASSOCIATION_DIMENSIONS:
        val = dims.get(key)
        if isinstance(val, Mapping) and val.get("status") == "missing":
            continue
        if val not in (None, "", [], {}, {"status": "missing"}):
            if isinstance(val, Mapping) and val.get("evidence_refs"):
                return True
            if isinstance(val, Mapping) and val.get("value") not in (None, ""):
                return True
            if not isinstance(val, Mapping):
                return True
    return False


def _infer_strength(
    *,
    dims: Mapping[str, Any],
    name_match_only: bool,
    explicit: Optional[str],
) -> AssociationStrength:
    if explicit:
        try:
            return AssociationStrength(explicit)
        except ValueError:
            pass
    if name_match_only or not _has_entity_dimension_evidence(dims):
        return AssociationStrength.INSUFFICIENT
    entity_hits = 0
    for key in ENTITY_ASSOCIATION_DIMENSIONS:
        val = dims.get(key)
        if isinstance(val, Mapping) and val.get("status") == "missing":
            continue
        if val not in (None, "", [], {}, {"status": "missing"}):
            entity_hits += 1
    # 实体维命中阈值：≥3 强关联，≥1 中等（D-01）
    _STRONG_ENTITY_HIT_MIN = 3
    _MODERATE_ENTITY_HIT_MIN = 1
    if entity_hits >= _STRONG_ENTITY_HIT_MIN:
        return AssociationStrength.STRONG
    if entity_hits >= _MODERATE_ENTITY_HIT_MIN:
        return AssociationStrength.MODERATE
    return AssociationStrength.WEAK


def _parse_roles(
    raw_roles: Sequence[Any],
    *,
    default_evidence: Sequence[str],
) -> list[RoleEvidence]:
    roles: list[RoleEvidence] = []
    for item in raw_roles or ():
        if isinstance(item, IndustryRole):
            roles.append(RoleEvidence(role=item, evidence_refs=tuple(default_evidence)))
            continue
        if isinstance(item, Mapping):
            role = IndustryRole(str(item["role"]))
            refs = tuple(item.get("evidence_refs") or default_evidence)
            if not refs:
                raise ValueError(f"role {role.value} requires evidence_refs")
            roles.append(RoleEvidence(role=role, evidence_refs=refs))
            continue
        role = IndustryRole(str(item))
        if not default_evidence:
            raise ValueError(f"role {role.value} requires evidence_refs")
        roles.append(RoleEvidence(role=role, evidence_refs=tuple(default_evidence)))
    if not roles:
        raise ValueError("at least one industry role required")
    return roles


@dataclass
class CompanyResearch:
    """公司研究服务。"""

    evidence_port: CompanyEvidencePort

    def run(
        self,
        chain: Mapping[str, Any] | Any,
        *,
        symbols: Sequence[Mapping[str, Any]],
        snapshot_id: str,
        as_of: str,
        data_identity: str = "mock",
    ) -> list[CompanyCandidate]:
        """
        消费产业链 + 公司证据，输出候选列表。

        symbols 项字段：stock_code, industry?, roles?, dimensions?, name_match_only?,
        association_strength?, logic?, evidence_refs?
        """
        chain_payload = (
            as_r007_consumer_payload(chain)
            if hasattr(chain, "to_dict")
            else dict(chain)
        )
        industry = str(
            chain_payload.get("industry")
            or (symbols[0].get("industry") if symbols else "")
            or "UNKNOWN"
        )
        results: list[CompanyCandidate] = []
        for spec in symbols:
            code = str(spec["stock_code"])
            port_data = dict(
                self.evidence_port.get_company_evidence(code, snapshot_id=snapshot_id)
                or {}
            )
            merged_dims = dict(port_data.get("dimensions") or {})
            merged_dims.update(dict(spec.get("dimensions") or {}))
            dims, missing = _normalize_dimensions(merged_dims)
            name_only = bool(spec.get("name_match_only") or port_data.get("name_match_only"))
            # 名称匹配不得单独构成实体维度证据
            if name_only:
                for key in ENTITY_ASSOCIATION_DIMENSIONS:
                    if dims.get(key) in (None, "", [], {}) or (
                        isinstance(dims.get(key), Mapping)
                        and dims[key].get("status") == "missing"
                    ):
                        continue
                    # 若仅标记 name_match_only 且无显式 entity_fact，降级该维
                    val = dims[key]
                    if isinstance(val, Mapping) and not val.get("entity_fact"):
                        dims[key] = {"status": "missing", "note": "name_match_ignored"}
                        if key not in missing:
                            missing.append(key)
            evidence_refs = list(
                spec.get("evidence_refs")
                or port_data.get("evidence_refs")
                or []
            )
            strength = _infer_strength(
                dims=dims,
                name_match_only=name_only,
                explicit=spec.get("association_strength") or port_data.get("association_strength"),
            )
            if name_only and strength in (
                AssociationStrength.STRONG,
                AssociationStrength.MODERATE,
            ):
                strength = AssociationStrength.INSUFFICIENT
            try:
                roles = _parse_roles(
                    spec.get("roles") or port_data.get("roles") or [],
                    default_evidence=evidence_refs,
                )
            except ValueError:
                # 非法角色向上抛，由调用方/测试捕获
                raise
            results.append(
                CompanyCandidate(
                    stock_code=code,
                    industry=str(spec.get("industry") or industry),
                    roles=roles,
                    association_strength=strength,
                    dimensions=dims,
                    evidence_refs=tuple(evidence_refs),
                    missing_fields=tuple(missing),
                    name_match_only=name_only,
                    logic=str(spec.get("logic") or port_data.get("logic") or ""),
                    snapshot_id=snapshot_id,
                    as_of=as_of,
                    data_identity=data_identity,
                )
            )
        return results
