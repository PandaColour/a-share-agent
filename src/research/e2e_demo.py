# -*- coding: utf-8 -*-
"""
V2 Mock 端到端演示编排（R-015 / GR-001/002）。

消费 R-014 V2CompositionRoot；默认真实 Workflow（外部边界 Mock）；
预测落真实 V2 档案并经 SettlementService 复算；支持断点/恢复（SC-REG-05）；
不新建第二 composition root；不调用真实付费 API。
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

from src.output.v2_output_adapter import V2OutputSink
from src.research.assembly import (
    MockMarketRepository,
    archive_record_summary,
    thesis_ref_for,
)
from src.research.bootstrap import V2CompositionRoot
from src.research.contracts.archive import AgentReportRef, MarketStateSnapshot
from src.research.decision.engine import DecisionEngine
from src.research.decision.ports import (
    DecisionInput,
    EvidenceBundle,
    PositionView,
    RiskSnapshot,
    ThesisView,
)
from src.research.evaluation.price_port import DictPriceSeriesPort
from src.research.evaluation.forecast_mid import (
    derive_predicted_downside,
    derive_predicted_mid,
)
from src.research.evaluation.settlement import SettlementService
from src.research.evaluation.store import ForecastArchiveStore
from src.research.tracking.constants import PROMPT_VERSION
from src.research.validation.constants import RESULT_LABEL_MOCK
from src.research.validation.forward import ForwardValidationService

STEPS = ("industry", "tracking", "decide", "archive", "settle")


@dataclass
class MockE2EResult:
    ok: bool
    task_id: str
    data_identity: str
    completed_steps: list[str]
    call_counts: dict[str, int]
    artifact_paths: list[str]
    decisions: list[dict[str, Any]]
    limitations: list[str]
    interrupted: bool = False
    error: str | None = None
    payload: Mapping[str, Any] = field(default_factory=dict)


@dataclass
class MockE2EDemo:
    """
    完整 Mock E2E：产业入池 → 跟踪/预测 → 校验决策 → 真实档案 → 结算复算。

    interrupt_after: 完成该步后写入 checkpoint 并返回 interrupted=True。
    resume: 从 state_dir 读取同 task_id checkpoint，跳过已完成步骤。
    """

    root: V2CompositionRoot = field(default_factory=V2CompositionRoot)
    state_dir: Path | None = None

    def _state_path(self, task_id: str) -> Path:
        assert self.state_dir is not None
        self.state_dir.mkdir(parents=True, exist_ok=True)
        return self.state_dir / f"e2e_checkpoint_{task_id}.json"

    def _load(self, task_id: str) -> dict[str, Any]:
        path = self._state_path(task_id)
        if not path.exists():
            return {"task_id": task_id, "completed_steps": [], "meta": {}}
        return json.loads(path.read_text(encoding="utf-8"))

    def _save(self, task_id: str, state: Mapping[str, Any]) -> None:
        path = self._state_path(task_id)
        path.write_text(json.dumps(dict(state), ensure_ascii=False, indent=2), encoding="utf-8")

    def run(
        self,
        *,
        output_dir: str | Path,
        as_of: str = "2024-01-02",
        task_id: str | None = None,
        data_identity: str = "mock",
        resume: bool = False,
        interrupt_after: str | None = None,
        settle_as_of: str | None = None,
        symbols: Sequence[str] = (),
        protected_paths: Sequence[str | Path] = (),
    ) -> MockE2EResult:
        if data_identity != "mock":
            # R-015 演示强制 Mock；real 标签留给 R-016
            return MockE2EResult(
                ok=False,
                task_id=task_id or "",
                data_identity=data_identity,
                completed_steps=[],
                call_counts={},
                artifact_paths=[],
                decisions=[],
                limitations=[],
                error="R-015 mock e2e requires data_identity=mock",
            )

        tid = task_id or f"e2e-{uuid.uuid4().hex[:10]}"
        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)
        if self.state_dir is None:
            self.state_dir = out / "_e2e_state"

        state = self._load(tid) if resume else {"task_id": tid, "completed_steps": [], "meta": {}}
        done = list(state.get("completed_steps") or [])
        limitations = [
            "simulated_research_signal_only",
            "no_live_trading",
            "data_identity_mock",
            "external_boundary_mock",
            "deepseek_disabled_or_unknown_transport",
        ]
        artifacts: list[str] = list(state.get("artifacts") or [])
        decisions: list[dict[str, Any]] = list(state.get("decisions") or [])
        archive_db = Path(state.get("meta", {}).get("archive_db") or out / "v2_forecast_archive.db")
        state.setdefault("meta", {})["archive_db"] = str(archive_db)

        def count(name: str) -> int:
            obj = getattr(self.root, name, None)
            calls = getattr(obj, "calls", None)
            return len(calls) if calls is not None else 0

        try:
            # --- industry ---
            if "industry" not in done:
                assembly = self.root._ensure_assembly(
                    self._context(out, as_of, tid, symbols)
                )
                industry = self.root.industry or assembly.industry
                ind = industry.run_industry(
                    as_of=as_of, snapshot_id="snap-e2e", task_id=tid
                )
                if ind.get("buy") is True:
                    raise RuntimeError("industry must not emit buy=true")
                members = list(ind.get("members") or [])
                state["meta"]["members"] = members
                state["meta"]["symbols"] = [
                    m.get("stock_code") for m in members if isinstance(m, Mapping)
                ] or list(symbols)
                state["meta"]["industry_source"] = {
                    "module": ind.get("module"),
                    "orchestrator_run_id": ind.get("orchestrator_run_id"),
                    "supply_chain_ref": ind.get("supply_chain_ref"),
                    "rejected_evidence": [
                        dict(ev)
                        for bundle in ind.get("bundles") or []
                        for ev in bundle.get("rejected_evidence") or []
                    ],
                }
                done.append("industry")
                self._checkpoint(tid, state, done, artifacts, decisions)
                if interrupt_after == "industry":
                    return self._interrupted(tid, done, artifacts, decisions, limitations)

            # --- tracking ---
            if "tracking" not in done:
                assembly = self.root._ensure_assembly(
                    self._context(out, as_of, tid, symbols)
                )
                tracking = self.root.tracking or assembly.tracking
                syms = list(state.get("meta", {}).get("symbols") or symbols)
                tr = tracking.run_tracking(
                    as_of=as_of,
                    snapshot_id="snap-e2e",
                    symbols=syms,
                    task_id=tid,
                )
                state["meta"]["opinions"] = list(tr.get("opinions") or [])
                state["meta"]["forecasts"] = list(tr.get("forecasts") or [])
                state["meta"]["tracking_source"] = {
                    "module": tr.get("module"),
                    "snapshot_id": tr.get("snapshot_id"),
                    "result_ref": tr.get("result_ref"),
                }
                done.append("tracking")
                self._checkpoint(tid, state, done, artifacts, decisions)
                if interrupt_after == "tracking":
                    return self._interrupted(tid, done, artifacts, decisions, limitations)

            # --- evidence + decide (real DecisionEngine + R-009) ---
            if "decide" not in done:
                assembly = self.root._ensure_assembly(
                    self._context(out, as_of, tid, symbols)
                )
                review = self.root.evidence_review or assembly.evidence_review
                reviewed = review.review(
                    as_of=as_of,
                    snapshot_id="snap-e2e",
                    opinions=list(state.get("meta", {}).get("opinions") or []),
                )
                state["meta"]["evidence_review"] = {
                    "module": reviewed.get("module"),
                    "rejection_reasons": list(reviewed.get("rejection_reasons") or []),
                    "critical_gaps": list(reviewed.get("critical_gaps") or []),
                    "conflicts": list(reviewed.get("conflicts") or []),
                }
                engine = self.root.decision_engine or DecisionEngine(
                    historical_edge_port=self.root.historical_edge
                )
                decisions = []
                members = list(state.get("meta", {}).get("members") or [])
                per_symbol = dict(reviewed.get("per_symbol") or {})
                for code in list(state.get("meta", {}).get("symbols") or symbols):
                    code_str = str(code)
                    edge = self.root.historical_edge.evaluate(
                        stock_code=code_str, as_of=as_of
                    )
                    thesis_id = thesis_ref_for(code_str, members)
                    symbol_review = dict(per_symbol.get(code_str) or {})
                    outcome = engine.decide(
                        DecisionInput(
                            stock_code=code_str,
                            as_of=as_of,
                            thesis=ThesisView(
                                thesis_valid=bool(thesis_id),
                                thesis_id=thesis_id,
                            ),
                            evidence=EvidenceBundle(
                                has_verified_short_edge=False,
                                critical_gaps=list(
                                    symbol_review.get("critical_gaps")
                                    or reviewed.get("critical_gaps")
                                    or []
                                ),
                                contradictions=list(
                                    symbol_review.get("conflicts")
                                    or reviewed.get("conflicts")
                                    or []
                                ),
                                conflicts=list(
                                    symbol_review.get("conflicts")
                                    or reviewed.get("conflicts")
                                    or []
                                ),
                                review_recommended=bool(
                                    symbol_review.get("review_recommended")
                                    or reviewed.get("review_recommended")
                                ),
                                verified_facts=list(
                                    symbol_review.get("verified_facts") or []
                                ),
                                agent_opinions=dict(
                                    symbol_review.get("agent_opinions") or {}
                                ),
                                evidence_refs=[f"e2e:{code_str}"]
                                + ([f"thesis:{thesis_id}"] if thesis_id else []),
                            ),
                            position=PositionView(has_position=False),
                            risk=RiskSnapshot(source="e2e"),
                            tradable=True,
                            legacy_scores={"weighted_signal": 0.99},
                        )
                    )
                    d = outcome.to_dict()
                    d["historical_edge"] = edge.to_dict()
                    d["ignored_legacy_scores"] = True
                    d["thesis_ref"] = thesis_id
                    if d.get("status") == "BUY" and not edge.advantage_proven:
                        raise RuntimeError("BUY without historical edge")
                    decisions.append(d)
                # 会话产物（不重跑 industry/tracking，保证恢复幂等）
                sink = V2OutputSink(out, protected_paths=list(protected_paths))
                art = sink.write_session(
                    task_id=tid,
                    mode="both",
                    as_of=as_of,
                    data_identity=data_identity,
                    research_sources=[
                        {
                            "kind": "industry_watchlist",
                            "module": (
                                state.get("meta", {}).get("industry_source", {}).get("module")
                                or "src.research.industry.workflow.IndustryWatchlistWorkflow"
                            ),
                            "members": state.get("meta", {}).get("members") or [],
                        },
                        {
                            "kind": "stock_tracking",
                            "module": (
                                state.get("meta", {}).get("tracking_source", {}).get("module")
                                or "src.research.tracking.workflow.TrackingWorkflow"
                            ),
                            "snapshot_id": state.get("meta", {})
                            .get("tracking_source", {})
                            .get("snapshot_id"),
                            "prompt_version": PROMPT_VERSION,
                        },
                    ],
                    opinions=list(state.get("meta", {}).get("opinions") or []),
                    forecasts=list(state.get("meta", {}).get("forecasts") or []),
                    decisions=decisions,
                    limitations=limitations,
                    versions={
                        "contracts": "v2-contracts",
                        "model": "mock-model",
                        "prompt": PROMPT_VERSION,
                        "task_id": tid,
                    },
                    extra={
                        "evidence_review": state.get("meta", {}).get("evidence_review"),
                    },
                )
                artifacts.append(str(art.path))
                done.append("decide")
                self._checkpoint(tid, state, done, artifacts, decisions)
                if interrupt_after == "decide":
                    return self._interrupted(tid, done, artifacts, decisions, limitations)

            # --- archive forecast records (real V2 SQLite archive) ---
            if "archive" not in done:
                store = ForecastArchiveStore(archive_db)
                fwd = ForwardValidationService(store)
                members = list(state.get("meta", {}).get("members") or [])
                decisions_by_symbol = {
                    str(d.get("stock_code") or ""): d for d in decisions
                }
                registered: list[dict[str, Any]] = []
                for forecast_row in state.get("meta", {}).get("forecasts") or []:
                    code = str(forecast_row.get("stock_code") or "")
                    forecast_payload = forecast_row.get("forecast") or {
                        "scenarios": forecast_row.get("scenarios") or {}
                    }
                    agents = [
                        AgentReportRef(
                            agent_type=str(o.get("agent_type") or o.get("agent") or ""),
                            direction=str(o.get("direction") or "UNCERTAIN"),
                            summary=str(o.get("conclusion") or ""),
                            report_ref=str(
                                state.get("meta", {})
                                .get("tracking_source", {})
                                .get("result_ref")
                                or ""
                            ),
                        )
                        for o in state.get("meta", {}).get("opinions") or []
                        if str(o.get("stock_code") or "") == code
                    ]
                    if not agents:
                        limitations.append(f"archive_skipped_no_agents:{code}")
                        continue
                    decision_status = str(
                        (decisions_by_symbol.get(code) or {}).get("status")
                        or "OBSERVE"
                    )
                    predicted_mid = derive_predicted_mid(forecast_payload)
                    reg = fwd.register_prediction(
                        task_id=tid,
                        symbol=code,
                        as_of=str(forecast_row.get("_as_of") or as_of),
                        generated_at=f"{as_of}T15:00:00",
                        snapshot_id=str(
                            state.get("meta", {})
                            .get("tracking_source", {})
                            .get("snapshot_id")
                            or "snap-e2e"
                        ),
                        decision_status=decision_status,
                        forecast=dict(forecast_payload),
                        agent_reports=agents,
                        industry_thesis_ref=(
                            thesis_ref_for(code, members) or f"e2e::{tid}::{code}"
                        ),
                        predicted_mid=predicted_mid,
                        predicted_downside=derive_predicted_downside(
                            forecast_payload
                        ),
                        result_label=RESULT_LABEL_MOCK,
                        market_state=MarketStateSnapshot.missing(as_of),
                        meta={"e2e_task_id": tid},
                        output_dir=out,
                    )
                    if not reg.ok:
                        raise RuntimeError(f"archive register failed: {reg.error}")
                    registered.append(
                        {
                            "prediction_id": reg.prediction_id,
                            "stock_code": code,
                            "status": reg.status,
                            "recovery": reg.recovery.recovery_command if reg.recovery else "",
                        }
                    )
                state["meta"]["archived"] = registered
                archive_snapshot = self._write_archive_snapshot(
                    out, tid, archive_db, registered
                )
                artifacts.append(str(archive_snapshot))
                done.append("archive")
                self._checkpoint(tid, state, done, artifacts, decisions)
                if interrupt_after == "archive":
                    return self._interrupted(tid, done, artifacts, decisions, limitations)

            # --- settle (real SettlementService + deterministic mock OHLC) ---
            if "settle" not in done:
                settle_day = settle_as_of or as_of
                store = ForecastArchiveStore(archive_db)
                market = MockMarketRepository()
                price_port = DictPriceSeriesPort()
                from src.research.assembly import seed_mock_settlement_prices

                price_port = seed_mock_settlement_prices(
                    store, market, as_of=settle_day
                )
                settlement = SettlementService(store, price_port)
                changed = settlement.settle_due(settle_day)
                settle_meta = out / "mock_settlement.json"
                settle_meta.write_text(
                    json.dumps(
                        {
                            "task_id": tid,
                            "settle_due_as_of": settle_day,
                            "changed": list(changed),
                            "data_identity": "mock",
                            "module": "src.research.evaluation.settlement.SettlementService",
                            "price_source": "mock_deterministic",
                            "records": [
                                archive_record_summary(store.get(pid))
                                for pid in changed
                                if store.get(pid) is not None
                            ],
                        },
                        ensure_ascii=False,
                        indent=2,
                    ),
                    encoding="utf-8",
                )
                state["meta"]["settlement"] = {
                    "as_of": settle_day,
                    "changed": list(changed),
                    "paths": [str(settle_meta)],
                }
                self._write_archive_snapshot(
                    out,
                    tid,
                    archive_db,
                    list(state.get("meta", {}).get("archived") or []),
                )
                artifacts.append(str(settle_meta))
                done.append("settle")
                self._checkpoint(tid, state, done, artifacts, decisions)

            opinions = list(state.get("meta", {}).get("opinions") or [])
            forecasts = list(state.get("meta", {}).get("forecasts") or [])
            archived = list(state.get("meta", {}).get("archived") or [])
            store = ForecastArchiveStore(archive_db)
            summary = {
                "schema": "v2_mock_e2e",
                "task_id": tid,
                "as_of": as_of,
                "data_identity": "mock",
                "completed_steps": done,
                "decisions": decisions,
                "opinions": opinions,
                "forecasts": forecasts,
                "tracking_agents": sorted(
                    {
                        str(o.get("agent") or o.get("agent_type") or "").upper()
                        for o in opinions
                        if o.get("agent") or o.get("agent_type")
                    }
                ),
                "industry_source": state.get("meta", {}).get("industry_source"),
                "tracking_source": state.get("meta", {}).get("tracking_source"),
                "evidence_review": state.get("meta", {}).get("evidence_review"),
                "archive_db": str(archive_db),
                "archive_records": [
                    archive_record_summary(store.get(row["prediction_id"]))
                    for row in archived
                    if store.get(row["prediction_id"]) is not None
                ],
                "settlement": state.get("meta", {}).get("settlement"),
                "artifacts": artifacts,
                "limitations": limitations,
                "trade_execution": False,
                "written_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
            }
            summary_path = out / "v2_mock_e2e_summary.json"
            summary_path.write_text(
                json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            artifacts.append(str(summary_path))

            return MockE2EResult(
                ok=True,
                task_id=tid,
                data_identity="mock",
                completed_steps=done,
                call_counts={
                    "industry": count("industry"),
                    "tracking": count("tracking"),
                    "settlement": count("settlement"),
                },
                artifact_paths=artifacts,
                decisions=decisions,
                limitations=limitations,
                payload=summary,
            )
        except Exception as exc:
            return MockE2EResult(
                ok=False,
                task_id=tid,
                data_identity="mock",
                completed_steps=done,
                call_counts={
                    "industry": count("industry"),
                    "tracking": count("tracking"),
                    "settlement": count("settlement"),
                },
                artifact_paths=artifacts,
                decisions=decisions,
                limitations=limitations,
                error=str(exc),
            )

    @staticmethod
    def _write_archive_snapshot(
        out: Path,
        task_id: str,
        archive_db: Path,
        registered: Sequence[Mapping[str, Any]],
    ) -> Path:
        store = ForecastArchiveStore(archive_db)
        path = Path(out) / "v2_forecast_archive.json"
        path.write_text(
            json.dumps(
                {
                    "schema": "v2.forecast_archive_snapshot.v1",
                    "task_id": task_id,
                    "archive_db": str(archive_db),
                    "records": [
                        archive_record_summary(store.get(str(row["prediction_id"])))
                        for row in registered
                        if store.get(str(row["prediction_id"])) is not None
                    ],
                    "registered": list(registered),
                    "data_identity": "mock",
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        return path

    def _context(
        self,
        out: Path,
        as_of: str,
        task_id: str,
        symbols: Sequence[str],
    ) -> Any:
        from src.research.bootstrap import V2RunContext

        return V2RunContext(
            mode="both",
            as_of=as_of,
            output_dir=out,
            task_id=task_id,
            data_identity="mock",
            symbols=list(symbols),
        )

    def _checkpoint(
        self,
        task_id: str,
        state: dict[str, Any],
        done: list[str],
        artifacts: list[str],
        decisions: list[dict[str, Any]],
    ) -> None:
        state["completed_steps"] = list(done)
        state["artifacts"] = list(artifacts)
        state["decisions"] = list(decisions)
        state["updated_at"] = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        self._save(task_id, state)

    def _interrupted(
        self,
        task_id: str,
        done: list[str],
        artifacts: list[str],
        decisions: list[dict[str, Any]],
        limitations: list[str],
    ) -> MockE2EResult:
        return MockE2EResult(
            ok=True,
            task_id=task_id,
            data_identity="mock",
            completed_steps=list(done),
            call_counts={},
            artifact_paths=list(artifacts),
            decisions=list(decisions),
            limitations=list(limitations) + ["interrupted_checkpoint"],
            interrupted=True,
        )


def build_default_demo() -> MockE2EDemo:
    """默认演示：真实 Workflow（外部边界 Mock），非 Fake 业务报告。"""
    return MockE2EDemo(root=V2CompositionRoot())
