# -*- coding: utf-8 -*-
"""
产业研究 → 跟踪池完整流程（R-007-AC-06）。

Company → Skeptic → Thesis → Watchlist；可被 CAP-05 DAG 本地直调。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Sequence

from src.research.industry.company_research import CompanyCandidate, CompanyResearch
from src.research.industry.skeptic import SkepticReport, SkepticReview
from src.research.industry.thesis import MergedThesisBundle, ThesisBuilder
from src.research.industry.watchlist_constants import (
    POOL_ELIGIBLE_STRENGTHS,
    ThesisStatus,
    WatchlistValidationError,
)
from src.research.industry.watchlist_repository import WatchlistMember, WatchlistRepository
from src.research.industry.validation import reject_trade_fields


@dataclass
class IndustryWatchlistResult:
    """端到端流程结果。"""

    candidates: Sequence[CompanyCandidate] = field(default_factory=tuple)
    skeptic_reports: Sequence[SkepticReport] = field(default_factory=tuple)
    bundles: Sequence[MergedThesisBundle] = field(default_factory=tuple)
    members: Sequence[WatchlistMember] = field(default_factory=tuple)
    skipped: Sequence[Mapping[str, Any]] = field(default_factory=tuple)
    errors: Sequence[str] = field(default_factory=tuple)
    data_identity: str = "mock"

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidates": [c.to_dict() for c in self.candidates],
            "skeptic_reports": [s.to_dict() for s in self.skeptic_reports],
            "bundles": [b.to_dict() for b in self.bundles],
            "members": [m.to_dict() for m in self.members],
            "skipped": list(self.skipped),
            "errors": list(self.errors),
            "data_identity": self.data_identity,
        }


@dataclass
class IndustryWatchlistWorkflow:
    """完整产业→池工作流。"""

    company_research: CompanyResearch
    skeptic_review: SkepticReview
    thesis_builder: ThesisBuilder
    repository: WatchlistRepository
    default_horizon: int = 60

    def run(
        self,
        chain: Mapping[str, Any] | Any,
        *,
        symbols: Sequence[Mapping[str, Any]],
        snapshot_id: str,
        as_of: str,
        data_identity: str = "mock",
        horizon_trading_days: Optional[int] = None,
    ) -> IndustryWatchlistResult:
        reject_trade_fields({"symbols": list(symbols)})
        horizon = int(horizon_trading_days or self.default_horizon)
        candidates = self.company_research.run(
            chain,
            symbols=symbols,
            snapshot_id=snapshot_id,
            as_of=as_of,
            data_identity=data_identity,
        )
        reports = self.skeptic_review.run(
            candidates, snapshot_id=snapshot_id, data_identity=data_identity
        )
        by_code = {r.stock_code: r for r in reports}
        bundles: list[MergedThesisBundle] = []
        members: list[WatchlistMember] = []
        skipped: list[dict[str, Any]] = []
        errors: list[str] = []

        for cand in candidates:
            sk = by_code.get(cand.stock_code)
            if sk is None:
                errors.append(f"missing_skeptic:{cand.stock_code}")
                continue
            try:
                bundle = self.thesis_builder.merge(
                    cand,
                    sk,
                    horizon_trading_days=horizon,
                    status=ThesisStatus.ACTIVE,
                )
            except Exception as exc:  # noqa: BLE001
                errors.append(f"merge_failed:{cand.stock_code}:{exc}")
                continue
            bundles.append(bundle)
            if cand.association_strength.value not in POOL_ELIGIBLE_STRENGTHS:
                skipped.append(
                    {
                        "stock_code": cand.stock_code,
                        "reason": "weak_or_insufficient_association",
                        "association_strength": cand.association_strength.value,
                    }
                )
                continue
            try:
                member = self.repository.upsert(bundle)
                members.append(member)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"upsert_failed:{cand.stock_code}:{exc}")

        result = IndustryWatchlistResult(
            candidates=tuple(candidates),
            skeptic_reports=tuple(reports),
            bundles=tuple(bundles),
            members=tuple(members),
            skipped=tuple(skipped),
            errors=tuple(errors),
            data_identity=data_identity,
        )
        reject_trade_fields(result.to_dict())
        return result
