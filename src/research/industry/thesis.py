# -*- coding: utf-8 -*-
"""
长期假设合并：Company + Skeptic → IndustryThesis / V2 StockCandidate（R-007-AC-04）。

字段对齐 CAP-01；horizon ∈ [30,120]；分歧写入 counter_evidence（NO-008）。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping, Optional, Sequence

from src.research.contracts import IndustryThesis, StockCandidate
from src.research.contracts.constants import IndustryRole
from src.research.industry.company_research import CompanyCandidate
from src.research.industry.skeptic import SkepticReport
from src.research.industry.watchlist_constants import (
    ThesisStatus,
    WatchlistValidationError,
    clamp_horizon,
)


@dataclass(frozen=True)
class MergedThesisBundle:
    """合并产物：thesis + candidate + 元数据。"""

    thesis: IndustryThesis
    candidate: StockCandidate
    horizon_trading_days: int
    snapshot_id: str
    association_strength: str
    disagreements: Sequence[str]
    data_identity: str = "mock"
    rejected_evidence: Sequence[Mapping[str, Any]] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "thesis": self.thesis.to_dict(),
            "candidate": self.candidate.to_dict(),
            "horizon_trading_days": self.horizon_trading_days,
            "snapshot_id": self.snapshot_id,
            "association_strength": self.association_strength,
            "disagreements": list(self.disagreements),
            "data_identity": self.data_identity,
            "rejected_evidence": list(self.rejected_evidence),
        }


def _date_prefix(value: Any) -> Optional[datetime]:
    """解析证据时间（YYYY-MM-DD[THH:MM:SS]）；不可解析返回 None。"""
    if value in (None, ""):
        return None
    text = str(value).strip()[:10]
    try:
        return datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        return None


def _split_future_evidence(
    items: Sequence[Mapping[str, Any]], researched_at: str
) -> tuple[list[Mapping[str, Any]], list[Mapping[str, Any]]]:
    """未来可得证据不得进入 thesis（NO-009）；保留可审计的拒绝清单。"""
    cutoff = _date_prefix(researched_at)
    if cutoff is None:
        return list(items), []
    valid: list[Mapping[str, Any]] = []
    rejected: list[Mapping[str, Any]] = []
    for item in items:
        entry = dict(item)
        when = (
            entry.get("as_of_or_available_at")
            or entry.get("available_at")
            or entry.get("event_time")
        )
        when_dt = _date_prefix(when)
        if when_dt is not None and when_dt > cutoff:
            entry["is_valid"] = False
            entry["invalid_reason"] = "future_information"
            rejected.append(entry)
        else:
            valid.append(entry)
    return valid, rejected


@dataclass
class ThesisBuilder:
    """合并公司研究与独立反证。"""

    def merge(
        self,
        company: CompanyCandidate,
        skeptic: SkepticReport,
        *,
        horizon_trading_days: int = 60,
        catalysts: Optional[Sequence[str]] = None,
        invalidation_conditions: Optional[Sequence[str]] = None,
        status: ThesisStatus | str = ThesisStatus.ACTIVE,
        thesis_id: Optional[str] = None,
        researched_at: Optional[str] = None,
    ) -> MergedThesisBundle:
        if company.stock_code != skeptic.stock_code:
            raise WatchlistValidationError(
                f"symbol mismatch company={company.stock_code} skeptic={skeptic.stock_code}"
            )
        if company.snapshot_id and skeptic.snapshot_id != company.snapshot_id:
            raise WatchlistValidationError("snapshot_id mismatch between company and skeptic")

        horizon = clamp_horizon(horizon_trading_days)
        st = ThesisStatus(status) if not isinstance(status, ThesisStatus) else status
        tid = thesis_id or f"thesis-{company.stock_code}-{company.industry}"
        researched = researched_at or company.as_of or ""

        evidence = list(company.evidence_refs)
        # 维度中的 evidence_refs
        for val in company.dimensions.values():
            if isinstance(val, Mapping):
                evidence.extend(list(val.get("evidence_refs") or []))
        evidence_objs = [
            {"evidence_id": e, "source": "company_research", "as_of_or_available_at": researched}
            if isinstance(e, str)
            else dict(e)
            for e in evidence
        ]

        counter_raw = list(skeptic.counter_evidence)
        for d in skeptic.disagreements:
            counter_raw.append(
                {
                    "evidence_id": f"disagreement-{abs(hash(d)) % 10_000_000}",
                    "source": "skeptic",
                    "as_of_or_available_at": researched,
                    "summary": d,
                    "is_valid": True,
                }
            )
        # 保留线索摘要作为反面证据可读性
        for key, clue in skeptic.clues.items():
            if isinstance(clue, Mapping) and clue.get("status") not in ("not_found", "missing"):
                counter_raw.append(
                    {
                        "evidence_id": f"clue-{key}",
                        "source": "skeptic",
                        "as_of_or_available_at": researched,
                        "summary": str(clue.get("summary") or clue),
                        "clue_key": key,
                        "is_valid": True,
                    }
                )

        counter, rejected_evidence = _split_future_evidence(counter_raw, researched)
        inv = list(
            invalidation_conditions
            or [
                "demand_below_expectation confirmed",
                "orders_unfulfilled sustained",
                "association evidence withdrawn",
            ]
        )
        cats = list(catalysts or ["order_intake", "capacity_release"])
        logic = company.logic or f"industry link via evidence for {company.industry}"
        roles = company.role_enums()
        if not roles:
            raise WatchlistValidationError("roles required", error_code="ROLES_REQUIRED")

        # 校验角色枚举（非法会在 IndustryRole 构造时已失败）
        for r in roles:
            if not isinstance(r, IndustryRole):
                IndustryRole(str(r))

        realization = f"{horizon} trading days"
        thesis = IndustryThesis(
            thesis_id=tid,
            industry=company.industry,
            logic=logic,
            evidence=evidence_objs,
            counter_evidence=counter,
            catalysts=cats,
            realization_window=realization,
            invalidation_conditions=inv,
            researched_at=researched,
            status=st.value,
        )
        candidate = StockCandidate(
            stock_code=company.stock_code,
            industry=company.industry,
            roles=roles,
            logic=logic,
            evidence=evidence_objs,
            counter_evidence=counter,
            catalysts=cats,
            realization_window=realization,
            invalidation_conditions=inv,
            researched_at=researched,
            status="WATCH" if st == ThesisStatus.ACTIVE else st.value,
            thesis_id=tid,
        )
        return MergedThesisBundle(
            thesis=thesis,
            candidate=candidate,
            horizon_trading_days=horizon,
            snapshot_id=company.snapshot_id or skeptic.snapshot_id,
            association_strength=company.association_strength.value,
            disagreements=tuple(skeptic.disagreements),
            data_identity=company.data_identity,
            rejected_evidence=tuple(rejected_evidence),
        )

    def mark_invalidated(
        self, bundle: MergedThesisBundle, *, reason: str
    ) -> MergedThesisBundle:
        """触发失效条件 → INVALIDATED，保留历史可读（D-03）。"""
        inv = list(bundle.thesis.invalidation_conditions) + [reason]
        thesis = IndustryThesis(
            thesis_id=bundle.thesis.thesis_id,
            industry=bundle.thesis.industry,
            logic=bundle.thesis.logic,
            evidence=list(bundle.thesis.evidence),
            counter_evidence=list(bundle.thesis.counter_evidence),
            catalysts=list(bundle.thesis.catalysts),
            realization_window=bundle.thesis.realization_window,
            invalidation_conditions=inv,
            researched_at=bundle.thesis.researched_at,
            status=ThesisStatus.INVALIDATED.value,
        )
        candidate = StockCandidate(
            stock_code=bundle.candidate.stock_code,
            industry=bundle.candidate.industry,
            roles=list(bundle.candidate.roles),
            logic=bundle.candidate.logic,
            evidence=list(bundle.candidate.evidence),
            counter_evidence=list(bundle.candidate.counter_evidence),
            catalysts=list(bundle.candidate.catalysts),
            realization_window=bundle.candidate.realization_window,
            invalidation_conditions=inv,
            researched_at=bundle.candidate.researched_at,
            status=ThesisStatus.INVALIDATED.value,
            thesis_id=bundle.candidate.thesis_id,
        )
        return MergedThesisBundle(
            thesis=thesis,
            candidate=candidate,
            horizon_trading_days=bundle.horizon_trading_days,
            snapshot_id=bundle.snapshot_id,
            association_strength=bundle.association_strength,
            disagreements=bundle.disagreements,
            data_identity=bundle.data_identity,
        )
