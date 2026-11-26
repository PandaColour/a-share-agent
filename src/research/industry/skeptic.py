# -*- coding: utf-8 -*-
"""
独立 Skeptic 反证（R-007-AC-03）。

与 Company 输出对象分离；不强行与看多结论一致（NO-008）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Protocol, Sequence, runtime_checkable

from src.research.industry.company_research import CompanyCandidate
from src.research.industry.watchlist_constants import SKEPTIC_CLUE_KEYS


@runtime_checkable
class SkepticDraftPort(Protocol):
    """Agent/规则草案端口：返回七类线索结构化结果。"""

    def draft_skeptic(
        self, candidate: CompanyCandidate, *, snapshot_id: str
    ) -> Mapping[str, Any]:
        ...


@dataclass(frozen=True)
class SkepticReport:
    """独立反证报告。"""

    stock_code: str
    snapshot_id: str
    clues: Mapping[str, Any]
    counter_evidence: Sequence[Mapping[str, Any]] = field(default_factory=tuple)
    disagreements: Sequence[str] = field(default_factory=tuple)
    missing_clues: Sequence[str] = field(default_factory=tuple)
    search_scope: str = ""
    data_identity: str = "mock"
    independent: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "stock_code": self.stock_code,
            "snapshot_id": self.snapshot_id,
            "clues": dict(self.clues),
            "counter_evidence": list(self.counter_evidence),
            "disagreements": list(self.disagreements),
            "missing_clues": list(self.missing_clues),
            "search_scope": self.search_scope,
            "data_identity": self.data_identity,
            "independent": self.independent,
        }


def _normalize_clues(raw: Mapping[str, Any] | None) -> tuple[dict[str, Any], list[str]]:
    clues: dict[str, Any] = {}
    missing: list[str] = []
    source = dict(raw or {})
    for key in SKEPTIC_CLUE_KEYS:
        if key in source and source[key] not in (None, ""):
            clues[key] = source[key]
        else:
            clues[key] = {
                "status": "not_found",
                "note": "no adverse signal in searched scope",
            }
            missing.append(key)
    return clues, missing


@dataclass
class SkepticReview:
    """独立反证服务。"""

    draft_port: SkepticDraftPort

    def run(
        self,
        candidates: Sequence[CompanyCandidate],
        *,
        snapshot_id: str,
        data_identity: str = "mock",
    ) -> list[SkepticReport]:
        reports: list[SkepticReport] = []
        for cand in candidates:
            draft = dict(self.draft_port.draft_skeptic(cand, snapshot_id=snapshot_id) or {})
            clues, missing = _normalize_clues(draft.get("clues"))
            counter = list(draft.get("counter_evidence") or [])
            disagreements = list(draft.get("disagreements") or [])
            if cand.association_strength.value in ("STRONG", "MODERATE"):
                # 若草案含弱关联/提前定价，记入分歧
                for key in ("weak_association", "market_priced_in"):
                    clue = clues.get(key)
                    if isinstance(clue, Mapping) and clue.get("status") not in (
                        "not_found",
                        "missing",
                    ):
                        tag = f"{key}:{clue.get('summary') or clue.get('status')}"
                        if tag not in disagreements:
                            disagreements.append(tag)
            reports.append(
                SkepticReport(
                    stock_code=cand.stock_code,
                    snapshot_id=snapshot_id,
                    clues=clues,
                    counter_evidence=counter,
                    disagreements=disagreements,
                    missing_clues=tuple(missing),
                    search_scope=str(
                        draft.get("search_scope")
                        or "fixture:orders,capacity,peers,pricing,association"
                    ),
                    data_identity=data_identity,
                    independent=True,
                )
            )
        return reports
