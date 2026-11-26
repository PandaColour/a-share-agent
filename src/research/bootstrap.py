# -*- coding: utf-8 -*-
"""
V2 composition root（R-014 / CAP-13）。

装配 Config/Workflow/Evidence/History/Decision/Evaluation/Output；
默认使用真实 R-006/007/008/009/012 工作流（外部边界 Mock 可注入，GR-001/002）；
不初始化 Legacy 全因子系统；不写持仓/配置真值；无实盘。
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Protocol, Sequence

from src.output.v2_output_adapter import V2OutputSink
from src.research.decision.engine import DecisionEngine
from src.research.decision.ports import (
    HistoricalEdgePort,
    HistoricalEdgeResult,
)
from src.research.tracking.constants import PROMPT_VERSION, TRACKING_AGENTS

logger = logging.getLogger(__name__)


class IndustryRunner(Protocol):
    def run_industry(self, *, as_of: str, snapshot_id: str, task_id: str) -> Mapping[str, Any]: ...


class TrackingRunner(Protocol):
    def run_tracking(
        self,
        *,
        as_of: str,
        snapshot_id: str,
        symbols: Sequence[str],
        task_id: str,
    ) -> Mapping[str, Any]: ...


class SettlementRunner(Protocol):
    def settle_due(self, as_of: str) -> Any: ...


class EvidenceReviewRunner(Protocol):
    def review(
        self, *, as_of: str, snapshot_id: str, opinions: Sequence[Mapping[str, Any]]
    ) -> Mapping[str, Any]: ...


@dataclass
class FakeIndustryRunner:
    """测试/Mock 产业入口；显式注入才使用，不作为默认组合证据。"""

    calls: list[dict[str, Any]] = field(default_factory=list)

    def run_industry(self, *, as_of: str, snapshot_id: str, task_id: str) -> Mapping[str, Any]:
        self.calls.append(
            {"as_of": as_of, "snapshot_id": snapshot_id, "task_id": task_id}
        )
        return {
            "ok": True,
            "result_ref": f"industry://{task_id}",
            "members": [{"stock_code": "000001.SZ", "status": "ACTIVE"}],
            "data_identity": "mock",
            "buy": False,
            "module": "src.research.bootstrap.FakeIndustryRunner",
        }


@dataclass
class FakeTrackingRunner:
    """测试/Mock 跟踪入口；显式注入才使用（R-015 SC-E2E-01 固定形状）。"""

    calls: list[dict[str, Any]] = field(default_factory=list)

    def run_tracking(
        self,
        *,
        as_of: str,
        snapshot_id: str,
        symbols: Sequence[str],
        task_id: str,
    ) -> Mapping[str, Any]:
        self.calls.append(
            {
                "as_of": as_of,
                "snapshot_id": snapshot_id,
                "symbols": list(symbols),
                "task_id": task_id,
            }
        )
        code = (list(symbols) or ["000001.SZ"])[0]
        # 四角色各一条独立意见（PRICE/EVENT/FLOW/RISK）；不聚合为多数表决
        opinions = [
            {
                "stock_code": code,
                "agent": agent,
                "agent_type": agent,
                "direction": "UNCERTAIN",
                "status": "SUCCESS",
                "missing_information": ["insufficient_edge"],
                "conclusion": f"mock {agent.lower()} role report",
            }
            for agent in TRACKING_AGENTS
        ]
        return {
            "ok": True,
            "result_ref": f"tracking://{task_id}",
            "symbols": list(symbols) or ["000001.SZ"],
            "opinions": opinions,
            "forecasts": [
                {
                    "stock_code": code,
                    "horizon_trading_days": 5,
                    "scenarios": {
                        "bull": {"label": "bull", "note": "mock"},
                        "base": {"label": "base", "note": "mock"},
                        "bear": {"label": "bear", "note": "mock"},
                    },
                }
            ],
            "data_identity": "mock",
            "prompt_version": PROMPT_VERSION,
            "tracking_agents": list(TRACKING_AGENTS),
            "module": "src.research.bootstrap.FakeTrackingRunner",
        }


@dataclass
class FakeSettlementRunner:
    calls: list[str] = field(default_factory=list)

    def settle_due(self, as_of: str) -> list[str]:
        self.calls.append(as_of)
        return []


@dataclass
class FakeEvidenceReviewRunner:
    calls: list[dict[str, Any]] = field(default_factory=list)

    def review(
        self, *, as_of: str, snapshot_id: str, opinions: Sequence[Mapping[str, Any]]
    ) -> Mapping[str, Any]:
        self.calls.append(
            {"as_of": as_of, "snapshot_id": snapshot_id, "n": len(opinions)}
        )
        return {
            "ok": True,
            "effective": list(opinions),
            "rejection_reasons": [],
            "critical_gaps": ["no_statistical_advantage"],
            "conflicts": [],
            "review_recommended": False,
            "per_symbol": {},
            "module": "src.research.bootstrap.FakeEvidenceReviewRunner",
        }


@dataclass
class NoAdvantageEdge:
    """默认无历史优势 → 观察/复核（NO-008）。"""

    def evaluate(
        self,
        *,
        stock_code: str,
        as_of: str,
        context: Mapping[str, Any] | None = None,
    ) -> HistoricalEdgeResult:
        return HistoricalEdgeResult(
            advantage_proven=False,
            sample_size=0,
            reason="no_statistical_advantage",
            is_mock=True,
        )


@dataclass
class V2RunContext:
    mode: str
    as_of: str
    output_dir: str | Path
    task_id: str = ""
    snapshot_id: str = "snap-v2-default"
    data_identity: str = "mock"
    # 默认不注入研究标的：universe 由 watchlist∪holdings 端口提供（GR-004）
    symbols: Sequence[str] = field(default_factory=tuple)
    protected_paths: Sequence[str | Path] = field(default_factory=tuple)
    model_version: str = "mock-model"
    prompt_version: str = PROMPT_VERSION
    contracts_version: str = "v2-contracts"
    work_dir: str | Path | None = None
    archive_db: str | Path | None = None
    price_source: str = "auto"
    state_dir: str | Path | None = None
    pool_size: int = 50
    max_concurrency: int = 2
    industry_cycle_days: int = 30
    tracking_cycle_days: int = 1
    timeout_seconds: float | None = None
    risk_parameters: Mapping[str, Any] = field(default_factory=dict)
    hold_stock_path: str | None = None
    config_used: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.task_id:
            self.task_id = f"v2-{uuid.uuid4().hex[:10]}"
        if not self.as_of:
            self.as_of = datetime.now().strftime("%Y-%m-%d")
        if not self.work_dir:
            self.work_dir = Path(self.output_dir) / "v2_work"

    @property
    def resolved_work_dir(self) -> Path:
        return Path(self.work_dir)  # type: ignore[arg-type]

    @property
    def resolved_archive_db(self) -> Path:
        if self.archive_db:
            return Path(self.archive_db)
        return self.resolved_work_dir / "forecast_archive.db"


@dataclass
class V2BootstrapResult:
    ok: bool
    mode: str
    task_id: str
    data_identity: str
    call_log: list[str]
    decisions: list[dict[str, Any]]
    artifact_path: str | None
    limitations: list[str]
    payload: Mapping[str, Any] = field(default_factory=dict)
    error: str | None = None


@dataclass
class V2CompositionRoot:
    """
    组合根：默认装配真实 Workflow；测试可显式注入 Fake 端口。

    真实路径：IndustryWatchlistWorkflow / TrackingWorkflow /
    EvidenceValidator+OpinionMerger / SettlementService；
    外部数据与 Agent 草案走 assembly 的标记 Mock 边界。
    """

    industry: IndustryRunner | None = None
    tracking: TrackingRunner | None = None
    settlement: SettlementRunner | None = None
    evidence_review: EvidenceReviewRunner | None = None
    historical_edge: HistoricalEdgePort = field(default_factory=NoAdvantageEdge)
    decision_engine: DecisionEngine | None = None
    deepseek_enabled: bool = False  # 未知真实传输保持关闭
    assembly: Any = None

    def __post_init__(self) -> None:
        if self.decision_engine is None:
            self.decision_engine = DecisionEngine(
                historical_edge_port=self.historical_edge
            )

    def _ensure_assembly(self, ctx: V2RunContext) -> Any:
        if self.assembly is not None:
            return self.assembly
        from src.research.assembly import build_production_assembly

        # 外部边界（行情/Agent 草案/价格）当前为标记 Mock；请求 real 时
        # 由 run() 明确降级标签并保留 unverified，不静默把 Mock 标成 real（NO-012）。
        self.assembly = build_production_assembly(
            work_root=ctx.resolved_work_dir,
            output_dir=ctx.output_dir,
            data_identity="mock",
            pool_size=ctx.pool_size,
            max_concurrency=ctx.max_concurrency,
            industry_cycle_days=ctx.industry_cycle_days,
            tracking_cycle_days=ctx.tracking_cycle_days,
            timeout_seconds=ctx.timeout_seconds,
            hold_stock_path=ctx.hold_stock_path,
        )
        return self.assembly

    def _settlement_for(self, ctx: V2RunContext, assembly: Any) -> SettlementRunner:
        if self.settlement is not None:
            return self.settlement
        from src.research.assembly import build_price_port

        db = ctx.resolved_archive_db
        price_port = build_price_port(
            price_source=ctx.price_source,
            data_identity=ctx.data_identity,
            archive_db=db,
            market=assembly.market,
            as_of=ctx.as_of,
        )
        return assembly.settlement(db, price_port)

    def run(self, ctx: V2RunContext) -> V2BootstrapResult:
        if ctx.data_identity not in {"mock", "real"}:
            return V2BootstrapResult(
                ok=False,
                mode=ctx.mode,
                task_id=ctx.task_id,
                data_identity=str(ctx.data_identity),
                call_log=[],
                decisions=[],
                artifact_path=None,
                limitations=[],
                error=f"invalid data_identity={ctx.data_identity}",
            )
        if not self.deepseek_enabled:
            # CAP-04：未知/未启用 DeepSeek 时保持关闭，不编造 HTTP
            logger.info("DeepSeek backend closed/disabled for this V2 run")

        assembly = self._ensure_assembly(ctx)
        industry_runner = self.industry or assembly.industry
        tracking_runner = self.tracking or assembly.tracking
        review_runner = self.evidence_review or assembly.evidence_review

        call_log: list[str] = []
        limitations: list[str] = [
            "simulated_research_signal_only",
            "no_live_trading",
        ]
        effective_identity = ctx.data_identity
        boundary_mock = (
            self.industry is None
            or self.tracking is None
            or self.evidence_review is None
        )
        if ctx.mode in {"industry", "tracking", "both"} and boundary_mock:
            # 研究外部边界为标记 Mock：请求 real 时降级实际身份（GR-006/NO-012）
            limitations.append("external_boundary_mock")
            if ctx.data_identity == "real":
                effective_identity = "mock"
                limitations.append("real_requested_but_external_boundary_mock")
        if ctx.mode == "evaluate" and ctx.data_identity == "real":
            if ctx.price_source == "mock":
                effective_identity = "mock"
                limitations.append("real_requested_but_mock_price_source")
        if effective_identity == "mock":
            limitations.append("data_identity_mock")
        if not self.deepseek_enabled:
            limitations.append("deepseek_disabled_or_unknown_transport")

        research_sources: list[dict[str, Any]] = []
        opinions: list[dict[str, Any]] = []
        forecasts: list[dict[str, Any]] = []
        report_payloads: Mapping[str, Any] = {}
        tracking_result: Mapping[str, Any] = {}
        symbols = list(ctx.symbols)
        members: list[dict[str, Any]] = []
        thesis_map: dict[str, dict[str, Any]] = {}

        try:
            if ctx.mode in {"industry", "both"}:
                ind = industry_runner.run_industry(
                    as_of=ctx.as_of,
                    snapshot_id=ctx.snapshot_id,
                    task_id=ctx.task_id,
                )
                call_log.append("industry.run_industry")
                members = [
                    dict(m)
                    for m in (ind.get("members") or [])
                    if isinstance(m, Mapping)
                ]
                research_sources.append(
                    {
                        "kind": "industry_watchlist",
                        "result_ref": ind.get("result_ref"),
                        "module": ind.get("module")
                        or (
                            type(industry_runner).__module__
                            + "."
                            + type(industry_runner).__name__
                        ),
                        "runner_module": type(industry_runner).__module__
                        + "."
                        + type(industry_runner).__name__,
                        "snapshot_id": ind.get("snapshot_id") or ctx.snapshot_id,
                        "orchestrator_run_id": ind.get("orchestrator_run_id"),
                        "hotspot_ref": ind.get("hotspot_ref"),
                        "supply_chain_ref": ind.get("supply_chain_ref"),
                        "members": [
                            {
                                "stock_code": m.get("stock_code"),
                                "thesis_id": m.get("thesis_id"),
                                "status": m.get("status"),
                                "horizon_trading_days": m.get("horizon_trading_days"),
                            }
                            for m in members
                        ],
                        "skipped": list(ind.get("skipped") or []),
                        "rejected_evidence": [
                            dict(ev)
                            for bundle in ind.get("bundles") or []
                            for ev in bundle.get("rejected_evidence") or []
                        ],
                    }
                )
                for m in members:
                    code = str(m.get("stock_code") or "")
                    if code:
                        thesis_map[code] = m
                        if code not in symbols:
                            symbols.append(code)
                if ctx.mode == "industry":
                    # GR-004：industry 决策集=池∪持仓（持仓只读；Mock 默认隔离）
                    for holding in _read_holding_symbols(ctx.hold_stock_path):
                        if holding not in symbols:
                            symbols.append(holding)
                if ind.get("buy") is True:
                    limitations.append("industry_must_not_buy_flag_observed")
                if ind.get("ok") is False:
                    limitations.append(
                        "industry_workflow_errors:" + ",".join(ind.get("errors") or [])
                    )

            if ctx.mode in {"tracking", "both"}:
                tr = tracking_runner.run_tracking(
                    as_of=ctx.as_of,
                    snapshot_id=ctx.snapshot_id,
                    symbols=symbols,
                    task_id=ctx.task_id,
                )
                tracking_result = dict(tr)
                call_log.append("tracking.run_tracking")
                opinions.extend(list(tr.get("opinions") or []))
                forecasts.extend(list(tr.get("forecasts") or []))
                report_payloads = dict(tr.get("report_payloads") or {})
                for s in tr.get("symbols") or []:
                    if s not in symbols:
                        symbols.append(str(s))
                if not thesis_map:
                    from src.research.assembly import WatchlistReadAdapter

                    thesis_map = {
                        code: {
                            "stock_code": code,
                            "thesis_id": info.get("thesis_id"),
                            "status": info.get("status"),
                            "horizon_trading_days": info.get("horizon_trading_days"),
                        }
                        for code, info in WatchlistReadAdapter(
                            ctx.resolved_work_dir
                        ).thesis_map().items()
                    }
                research_sources.append(
                    {
                        "kind": "stock_tracking",
                        "result_ref": tr.get("result_ref"),
                        "module": tr.get("module")
                        or (
                            type(tracking_runner).__module__
                            + "."
                            + type(tracking_runner).__name__
                        ),
                        "runner_module": type(tracking_runner).__module__
                        + "."
                        + type(tracking_runner).__name__,
                        "prompt_version": tr.get("prompt_version") or ctx.prompt_version,
                        "snapshot_id": tr.get("snapshot_id") or ctx.snapshot_id,
                        "symbols": list(tr.get("symbols") or []),
                        "universe": tr.get("universe"),
                        "market_state": tr.get("market_state"),
                        "explicit_symbols_used": bool(
                            tr.get("explicit_symbols_used")
                        ),
                        "errors": list(tr.get("errors") or []),
                    }
                )

            if ctx.mode == "evaluate":
                settlement = self._settlement_for(ctx, assembly)
                changed = settlement.settle_due(ctx.as_of)
                call_log.append("settlement.settle_due")
                research_sources.append(
                    {
                        "kind": "forecast_settlement",
                        "settle_due_as_of": ctx.as_of,
                        "changed": list(changed) if changed is not None else [],
                        "module": type(settlement).__module__
                        + "."
                        + type(settlement).__name__,
                        "archive_db": str(ctx.resolved_archive_db),
                    }
                )

            # 证据校验入口（真实 R-009；显式注入 Fake 时保留测试形状）
            review_opinions: Sequence[Mapping[str, Any]] = opinions
            reviewed = review_runner.review(
                as_of=ctx.as_of,
                snapshot_id=ctx.snapshot_id,
                opinions=review_opinions,
            )
            call_log.append("evidence.review")

            decisions: list[dict[str, Any]] = []
            # 决策装配：无优势不强买（NO-008 / CHECK-04）；决策集=池∪持仓∪显式标的
            decide_symbols = list(dict.fromkeys(str(s) for s in symbols if s))
            if ctx.mode == "evaluate":
                decide_symbols = []
            per_symbol = dict(reviewed.get("per_symbol") or {})
            from src.research.archive_flow import (
                DecisionRequest,
                decide_tracking_symbols,
            )

            assert self.decision_engine is not None
            decisions, decision_limits = decide_tracking_symbols(
                DecisionRequest(
                    symbols=decide_symbols,
                    per_symbol_review=per_symbol,
                    thesis_map=thesis_map,
                    as_of=ctx.as_of,
                    historical_edge=self.historical_edge,
                    decision_engine=self.decision_engine,
                    risk_parameters=ctx.risk_parameters,
                    aggregate_review=reviewed,
                    data_identity=effective_identity,
                )
            )
            limitations.extend(decision_limits)
            for _decision in decisions:
                call_log.append("history.evaluate_edge")
                call_log.append("decision.decide")

            prediction_archive: dict[str, Any] | None = None
            if ctx.mode in {"both", "tracking"} and decisions and tracking_result:
                from src.research.archive_flow import (
                    ArchiveRequest,
                    archive_predictions,
                )

                result_label = (
                    "real_forward" if effective_identity == "real" else "mock"
                )
                archive = archive_predictions(
                    ArchiveRequest(
                        archive_db=str(ctx.resolved_archive_db),
                        task_id=ctx.task_id,
                        as_of=ctx.as_of,
                        tracking_result=tracking_result,
                        decisions=decisions,
                        thesis_map=thesis_map,
                        result_label=result_label,
                        source="v2_cli",
                    )
                )
                prediction_archive = archive.to_dict()
                call_log.append("forecast.archive")
                if archive.skipped:
                    limitations.append(
                        f"prediction_archive_skipped:{len(archive.skipped)}"
                    )
                if archive.errors:
                    limitations.append(
                        f"prediction_archive_errors:{len(archive.errors)}"
                    )

            sink = V2OutputSink(
                ctx.output_dir, protected_paths=list(ctx.protected_paths)
            )
            art = sink.write_session(
                task_id=ctx.task_id,
                mode=ctx.mode,
                as_of=ctx.as_of,
                data_identity=effective_identity,
                research_sources=research_sources,
                opinions=opinions,
                forecasts=forecasts,
                decisions=decisions,
                limitations=limitations,
                versions={
                    "contracts": ctx.contracts_version,
                    "model": ctx.model_version,
                    "prompt": ctx.prompt_version,
                    "task_id": ctx.task_id,
                },
                extra={
                    "call_log": call_log,
                    "evidence_review": {
                        "module": reviewed.get("module"),
                        "rejection_reasons": list(
                            reviewed.get("rejection_reasons") or []
                        ),
                        "critical_gaps": list(reviewed.get("critical_gaps") or []),
                        "conflicts": list(reviewed.get("conflicts") or []),
                        "review_recommended": bool(
                            reviewed.get("review_recommended")
                        ),
                        "per_symbol": list(per_symbol.keys()),
                    },
                    "config_used": dict(ctx.config_used),
                    "requested_data_identity": ctx.data_identity,
                    "explicit_symbols": list(ctx.symbols),
                    "prediction_archive": prediction_archive,
                    "work_dir": str(ctx.resolved_work_dir),
                    "archive_db": str(ctx.resolved_archive_db),
                    "report_payloads": report_payloads,
                },
            )
            return V2BootstrapResult(
                ok=True,
                mode=ctx.mode,
                task_id=ctx.task_id,
                data_identity=effective_identity,
                call_log=call_log,
                decisions=decisions,
                artifact_path=str(art.path),
                limitations=limitations,
                payload=dict(art.payload),
            )
        except Exception as exc:
            logger.exception("V2 bootstrap failed")
            return V2BootstrapResult(
                ok=False,
                mode=ctx.mode,
                task_id=ctx.task_id,
                data_identity=ctx.data_identity,
                call_log=call_log,
                decisions=[],
                artifact_path=None,
                limitations=limitations,
                error=str(exc),
            )


def _read_holding_symbols(path: str | Path | None) -> list[str]:
    """只读持仓符号（买入/观察）；不写回，不迁移用户数据。"""
    if not path:
        return []
    try:
        from src.utils.hold_stock_io import (
            SELL_STATUS,
            load_hold_stocks,
            normalize_buy_flag,
        )

        rows = load_hold_stocks(path)
    except Exception:  # noqa: BLE001 — 缺失/损坏按无持仓处理
        return []
    symbols: list[str] = []
    for row in rows:
        symbol = str(row.get("symbol") or row.get("code") or "").strip()
        if not symbol:
            continue
        if normalize_buy_flag(row.get("buy_flag", "buy")) == SELL_STATUS:
            continue
        symbols.append(symbol.upper())
    return symbols


def _resolve_work_dir(args: Any, output_dir: str | Path) -> Path:
    explicit = getattr(args, "work_dir", None)
    if explicit:
        return Path(explicit)
    try:
        from config.config_manager import get_config

        raw = get_config().get("system_settings.v2_research", None) or {}
    except Exception:
        raw = {}
    configured = raw.get("work_dir") if isinstance(raw, Mapping) else None
    if configured:
        return Path(str(configured))
    return Path(output_dir) / "v2_work"


def _load_config_snapshot() -> dict[str, Any]:
    try:
        from config.config_manager import get_config
        from src.research.config import load_v2_research_config

        cfg = load_v2_research_config(get_config())
        return cfg.to_dict(redact=True)
    except Exception as exc:
        logger.warning("V2 config load failed, using defaults: %s", exc)
        return {}


def run_v2_from_args(
    args: Any,
    *,
    root: V2CompositionRoot | None = None,
    output_dir: str | Path | None = None,
    protected_paths: Sequence[str | Path] | None = None,
) -> V2BootstrapResult:
    """从 argparse Namespace 执行 V2（供 main 与测试）。"""
    out = output_dir or getattr(args, "output_dir", None)
    if not out:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        out = Path("outputs") / f"v2_{ts}"
    config_snapshot = _load_config_snapshot()
    work_dir = _resolve_work_dir(args, out)
    task_id = str(getattr(args, "task_id", None) or "")
    data_identity = str(getattr(args, "data_identity", "mock") or "mock")
    as_of = str(
        getattr(args, "as_of", None) or datetime.now().strftime("%Y-%m-%d")
    )
    mode = str(args.mode)
    raw_symbols = getattr(args, "symbols", None)
    explicit_symbols = (
        tuple(part.strip().upper() for part in str(raw_symbols).split(",") if part.strip())
        if raw_symbols
        else None
    )
    if mode == "tick":
        from src.research.assembly import run_production_tick

        tick_identity = "mock"
        requested_tick_identity = data_identity
        tick = run_production_tick(
            output_dir=out,
            work_root=work_dir,
            state_dir=getattr(args, "state_dir", None),
            as_of=as_of,
            data_identity=tick_identity,
            archive_db=getattr(args, "archive_db", None),
            price_source=str(getattr(args, "price_source", "auto") or "auto"),
            events_file=getattr(args, "events_file", None),
            volume_price_file=getattr(args, "volume_price_file", None),
            research_as_of=getattr(args, "research_as_of", None),
            pool_size=int(config_snapshot.get("watchlist_pool_size") or 50),
            max_concurrency=int(config_snapshot.get("concurrency") or 2),
            industry_cycle_days=int(
                config_snapshot.get("industry_cycle_days") or 30
            ),
            tracking_cycle_days=int(
                config_snapshot.get("tracking_cycle_days") or 1
            ),
            timeout_seconds=None,
            hold_stock_path=getattr(args, "hold_stock_path", None),
        )
        return V2BootstrapResult(
            ok=tick.ok,
            mode="tick",
            task_id=task_id or f"tick-{tick.as_of}",
            data_identity=tick_identity,
            call_log=list(tick.call_log),
            decisions=[],
            artifact_path=tick.artifact_path,
            limitations=(
                ["simulated_research_signal_only", "no_live_trading"]
                + ["data_identity_mock", "external_boundary_mock"]
                + (
                    ["real_requested_but_external_boundary_mock"]
                    if requested_tick_identity == "real"
                    else []
                )
            ),
            payload={
                "tick": dict(tick.summary),
                "production_decisions": list(tick.production_decisions),
                "prediction_archive": dict(tick.prediction_archive or {}),
                "settlement_records": list(tick.settlement_records),
                "state_dir": tick.state_dir,
                "as_of": tick.as_of,
                "requested_data_identity": requested_tick_identity,
                "config_used": config_snapshot,
            },
            error=tick.error,
        )

    ctx = V2RunContext(
        mode=mode,
        as_of=as_of,
        output_dir=out,
        task_id=task_id,
        data_identity=data_identity,
        protected_paths=list(protected_paths or ()),
        work_dir=work_dir,
        archive_db=getattr(args, "archive_db", None),
        price_source=str(getattr(args, "price_source", "auto") or "auto"),
        state_dir=getattr(args, "state_dir", None),
        symbols=explicit_symbols or (),
        pool_size=int(config_snapshot.get("watchlist_pool_size") or 50),
        max_concurrency=int(config_snapshot.get("concurrency") or 2),
        industry_cycle_days=int(config_snapshot.get("industry_cycle_days") or 30),
        tracking_cycle_days=int(config_snapshot.get("tracking_cycle_days") or 1),
        timeout_seconds=None,
        risk_parameters=dict(config_snapshot.get("risk_parameters") or {}),
        hold_stock_path=getattr(args, "hold_stock_path", None),
        config_used=config_snapshot,
    )
    composition = root or V2CompositionRoot()
    return composition.run(ctx)


def build_production_root(
    *,
    industry: IndustryRunner | None = None,
    tracking: TrackingRunner | None = None,
    settlement: SettlementRunner | None = None,
    evidence_review: EvidenceReviewRunner | None = None,
    work_root: str | Path | None = None,
    output_dir: str | Path | None = None,
    data_identity: str = "mock",
    pool_size: int = 50,
    max_concurrency: int = 2,
) -> V2CompositionRoot:
    """生产装配入口（真实工作流；外部边界 Mock 可注入）。"""
    composition = V2CompositionRoot(
        industry=industry,
        tracking=tracking,
        settlement=settlement,
        evidence_review=evidence_review,
        deepseek_enabled=False,
    )
    if work_root is not None and output_dir is not None:
        from src.research.assembly import build_production_assembly

        composition.assembly = build_production_assembly(
            work_root=work_root,
            output_dir=output_dir,
            data_identity=data_identity,
            pool_size=pool_size,
            max_concurrency=max_concurrency,
        )
    return composition
