# -*- coding: utf-8 -*-
"""
生产装配：真实 R-006/007/008/009/012/013 工作流（GR-001/002/003）。

外部边界（Agent 草案、行情/事件/资金流快照、结算价格）使用显式 Mock 端口，
内部 Workflow / 校验 / 合并 / 决策 / 结算仍为真实模块；``data_identity`` 标记不改。
不联网、不写真实持仓/配置、无实盘。
"""

from __future__ import annotations

import asyncio
import json
import math
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from src.research.contracts.archive import ForecastArchiveRecord
from src.research.evaluation.price_port import (
    DictPriceSeriesPort,
    OhlcBar,
    PriceSeriesPort,
)
from src.research.evaluation.settlement import SettlementService
from src.research.evaluation.store import ForecastArchiveStore
from src.research.evidence.merger import OpinionMerger
from src.research.evidence.validator import DictSnapshotContext, EvidenceValidator
from src.research.industry.company_research import CompanyResearch
from src.research.industry.constants import DemandClass
from src.research.industry.models import IndustryInputView
from src.research.industry.pipeline import (
    IndustryOrchestratorRuntime,
    build_industry_dag,
)
from src.research.industry.skeptic import SkepticReview
from src.research.industry.thesis import ThesisBuilder
from src.research.industry.watchlist_constants import (
    WATCHLIST_DIR_NAME,
    WATCHLIST_FILE_NAME,
)
from src.research.industry.watchlist_repository import WatchlistRepository
from src.research.industry.workflow import IndustryWatchlistWorkflow
from src.research.orchestration import RunStatus
from src.research.orchestration.orchestrator import DurableOrchestrator
from src.research.orchestration.state_store import SqliteTaskStateStore
from src.research.orchestration.trigger_ports import (
    FixedClock,
    MemoryEventSource,
    MemoryVolumePricePort,
    StaticSymbolPort,
    TriggerEvent,
    VolumePriceBar,
)
from src.research.orchestration.trigger_state import TriggerStateStore
from src.research.orchestration.triggers import TriggerBinder, TriggerConfig
from src.research.tracking.snapshot_view import SymbolBarsView, TrackingSnapshotView
from src.research.tracking.workflow import TrackingWorkflow
from src.utils.trading_calendar import TradingCalendar

DEFAULT_SYMBOLS: tuple[str, ...] = ("300750.SZ", "002594.SZ")
WEAK_SYMBOL = "000001.SZ"
DEFAULT_INDUSTRY = "lithium-battery"
TRACKING_WINDOW_DAYS = 60

_HOTSPOT_SLOTS: dict[str, tuple[str, ...]] = {
    "macro": ("ev-macro-1",),
    "policy": ("ev-policy-1",),
    "industry_news": ("ev-news-1", "ev-news-2"),
    "capex": ("ev-capex-1",),
    "capacity_inventory": ("ev-capacity-1",),
    "industry_price": ("ev-price-1",),
    "trading_heat": ("ev-heat-1",),
}


def _run_coro(coro: Any) -> Any:
    """同步生产入口运行 CAP-05 异步编排（事件循环内调用时隔离到线程）。"""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    box: dict[str, Any] = {}

    def _target() -> None:
        try:
            box["value"] = asyncio.run(coro)
        except Exception as exc:
            box["error"] = exc

    thread = threading.Thread(target=_target)
    thread.start()
    thread.join()
    if "error" in box:
        raise box["error"]
    return box.get("value")


def _symbol_seed(symbol: str) -> int:
    return sum((idx + 1) * ord(char) for idx, char in enumerate(symbol))


def mock_close(symbol: str, date: str) -> float:
    """确定性 Mock 收盘价（同一 symbol/date 跨进程一致，可复算）。"""
    seed = _symbol_seed(symbol)
    ordinal = datetime.strptime(date[:10], "%Y-%m-%d").toordinal()
    wave = math.sin((ordinal + seed) / 9.0) * 0.18
    drift = ((ordinal + seed) % 61) / 61.0
    return round(20.0 + (seed % 17) + wave + drift, 2)


def trading_days_ending(as_of: str, count: int) -> list[str]:
    """截至 as_of（含，若为交易日）向前 count 个交易日。"""
    calendar = TradingCalendar()
    cursor = datetime.strptime(as_of[:10], "%Y-%m-%d")
    if not calendar.is_trading_day(cursor):
        cursor = calendar.get_previous_trading_day(cursor)
    days: list[str] = []
    while len(days) < count:
        days.append(cursor.strftime("%Y-%m-%d"))
        cursor = calendar.get_previous_trading_day(cursor)
    return list(reversed(days))


@dataclass
class MockMarketRepository:
    """确定性 Mock 外部数据边界（行情/事件/资金流/研究草案）。"""

    industry: str = DEFAULT_INDUSTRY
    data_identity: str = "mock"
    symbols: Sequence[str] = DEFAULT_SYMBOLS

    # ---- 行情 ----

    def bars_view(self, symbol: str, as_of: str, days: int = TRACKING_WINDOW_DAYS) -> SymbolBarsView:
        dates = trading_days_ending(as_of, days)
        closes = [mock_close(symbol, d) for d in dates]
        opens = [closes[0]] + closes[:-1]
        highs = [round(max(o, c) * 1.006, 2) for o, c in zip(opens, closes)]
        lows = [round(min(o, c) * 0.994, 2) for o, c in zip(opens, closes)]
        volumes = [float(1_000_000 + (idx % 7) * 100_000) for idx in range(len(dates))]
        return SymbolBarsView(
            symbol=symbol,
            dates=dates,
            open=opens,
            high=highs,
            low=lows,
            close=closes,
            volume=volumes,
            amount=[round(c * v, 2) for c, v in zip(closes, volumes)],
        )

    def tracking_snapshot(
        self, *, snapshot_id: str, as_of: str, symbols: Sequence[str]
    ) -> TrackingSnapshotView:
        bars = {s: self.bars_view(s, as_of) for s in symbols}
        events: list[dict[str, Any]] = []
        for idx, symbol in enumerate(symbols):
            tone = "negative" if symbol == "002594.SZ" else "positive"
            for cat_idx, category in enumerate(
                (
                    "announcement",
                    "financial",
                    "industry_news",
                    "policy",
                    "upstream_downstream",
                    "earnings_expectation",
                )
            ):
                events.append(
                    {
                        "symbol": symbol,
                        "category": category,
                        "as_of": as_of,
                        "summary": f"mock {category} for {symbol}",
                        "message_quality": tone if cat_idx % 2 == 0 else "neutral",
                        "vs_expectation": "above" if tone == "positive" else "below",
                        "already_priced": False,
                        "validity_period": "5 trading days",
                    }
                )
        flow = {
            s: {
                "vendor": "mock_vendor_daily",
                "vendor_definition": "vendor-defined daily net inflow; not exogenous cash",
                "net_inflow": 12_000_000.0 if s != "002594.SZ" else -6_000_000.0,
                "active_buy_sell_imbalance": 0.08,
                "large_order": "observed",
            }
            for s in symbols
        }
        return TrackingSnapshotView(
            snapshot_id=snapshot_id,
            as_of=as_of,
            bars=bars,
            events=tuple(events),
            flow=flow,
            market={
                "status": "available",
                "summary": "mock index trend present (not MarketMonitor default)",
                "trend": "up",
            },
            missing_information=(),
            data_identity=self.data_identity,
            has_tick_data=False,
            flow_vendor="mock_vendor_daily",
        )

    def evidence_context(self, snapshot_id: str, symbols: Sequence[str]) -> DictSnapshotContext:
        ids: set[str] = set()
        for symbol in symbols:
            ids.update(
                {
                    f"px-tool-{symbol}",
                    f"flow-{symbol}",
                    f"risk-{symbol}",
                }
            )
            ids.update({f"evt-{idx}" for idx in range(6)})
        return DictSnapshotContext(
            evidence_ids=ids,
            trading_days_by_symbol={s: TRACKING_WINDOW_DAYS for s in symbols},
            snapshot_id=snapshot_id,
        )

    # ---- 产业输入 ----

    def industry_view(
        self, *, snapshot_id: str, task_id: str, as_of: str
    ) -> IndustryInputView:
        slots: dict[str, list[dict[str, Any]]] = {}
        for slot, ids in _HOTSPOT_SLOTS.items():
            slots[slot] = [
                {
                    "evidence_id": eid,
                    "source": f"mock_{slot}",
                    "as_of_or_available_at": as_of,
                    "summary": f"{slot} evidence supporting demand expansion",
                    "entity_fact": slot != "trading_heat",
                }
                for eid in ids
            ]
        return IndustryInputView(
            snapshot_id=snapshot_id,
            task_id=task_id,
            as_of=as_of,
            slots=slots,
            missing_slots=(),
            data_identity=self.data_identity,
            extra_evidence=(),
        )

    def hotspot_draft(self, view: IndustryInputView) -> Mapping[str, Any]:
        evidence = [ev for slot in _HOTSPOT_SLOTS for ev in view.evidence_for(slot)]
        return {
            "industry": self.industry,
            "change_reason": "policy and capacity evidence indicate demand expansion",
            "entity_support": True,
            "demand_class": DemandClass.REAL_DEMAND_GROWTH.value,
            "expected_duration": "2-4 quarters",
            "evidence": evidence,
            "uncertainty": "mock external boundary; deterministic fixture evidence",
            "status": "SUCCESS",
        }

    def supply_chain_draft(
        self, view: IndustryInputView, hotspot: Any
    ) -> Mapping[str, Any]:
        evidence = [
            {
                "evidence_id": "ev-chain-1",
                "source": "mock_supply_chain",
                "as_of_or_available_at": view.as_of,
                "summary": "customer order evidence for cathode/cell link",
            }
        ]
        edges = [
            ("up-cathode", "mid-cell", "supplies", "upstream_supplier", "verified"),
            ("up-lithium", "up-cathode", "supplies", "production_input", "verified"),
            ("mid-cell", "down-oem", "sells_to", "downstream_customer", "verified"),
            ("mid-cell", "down-storage", "sells_to", "consumption_output", "unverified"),
            ("policy-demand", "mid-cell", "demand_pull", "beneficiary_link", "verified"),
            ("capacity-cathode", "mid-cell", "capacity_limit", "capacity_constraint", "verified"),
            ("up-cathode", "mid-cell", "lead_time", "transmission_time", "verified"),
            ("alt-na-ion", "mid-cell", "substitutes", "substitute", "insufficient"),
        ]
        payload_edges = [
            {
                "from_node": frm,
                "to_node": to,
                "relation_type": rel,
                "dimension": dim,
                "verification_status": status,
                "evidence": evidence if status == "verified" else [],
            }
            for frm, to, rel, dim, status in edges
        ]
        return {
            "nodes": [
                {"node_id": "up-lithium", "name": "Lithium", "role": "upstream"},
                {"node_id": "up-cathode", "name": "Cathode", "role": "upstream"},
                {"node_id": "mid-cell", "name": "Cell", "role": "producer"},
                {"node_id": "down-oem", "name": "OEM", "role": "downstream"},
                {"node_id": "down-storage", "name": "Storage", "role": "downstream"},
                {"node_id": "policy-demand", "name": "Demand policy", "role": "driver"},
                {"node_id": "capacity-cathode", "name": "Cathode capacity", "role": "constraint"},
                {"node_id": "alt-na-ion", "name": "Na-ion", "role": "substitute"},
            ],
            "edges": payload_edges,
            "dimensions_coverage": {
                "production_input": "covered",
                "consumption_output": "covered",
                "upstream_supplier": "covered",
                "downstream_customer": "covered",
                "substitute": "partial",
                "capacity_constraint": "covered",
                "transmission_time": "covered",
                "beneficiary_link": "covered",
            },
            "uncertainty": "substitute dimension partial in mock boundary",
            "missing_information": ["dimension:substitute:partial"],
        }

    # ---- 公司证据 / 反证草案 ----

    def company_specs(self, *, snapshot_id: str, as_of: str) -> list[dict[str, Any]]:
        specs: list[dict[str, Any]] = []
        for symbol in self.symbols:
            specs.append(
                {
                    "stock_code": symbol,
                    "industry": self.industry,
                    "roles": [
                        {"role": "PRODUCER", "evidence_refs": ["ev-main"]},
                        {"role": "DOWNSTREAM_CUSTOMER", "evidence_refs": ["ev-ord"]},
                    ],
                    "dimensions": self._entity_dimensions(),
                    "evidence_refs": ["ev-main", "ev-ord"],
                    "logic": f"{symbol} cell producer with OEM orders",
                    "association_strength": "STRONG",
                    "snapshot_id": snapshot_id,
                    "as_of": as_of,
                }
            )
        specs.append(
            {
                "stock_code": WEAK_SYMBOL,
                "industry": self.industry,
                "roles": [{"role": "PRODUCER", "evidence_refs": ["ev-name"]}],
                "dimensions": {"valuation": {"value": "mid"}},
                "evidence_refs": ["ev-name"],
                "name_match_only": True,
                "logic": "name similarity only; no entity evidence",
                "snapshot_id": snapshot_id,
                "as_of": as_of,
            }
        )
        return specs

    def company_evidence(self, symbol: str, *, snapshot_id: str) -> Mapping[str, Any]:
        if symbol in self.symbols:
            return {
                "dimensions": self._entity_dimensions(),
                "evidence_refs": ["ev-main", "ev-ord"],
            }
        return {}

    @staticmethod
    def _entity_dimensions() -> dict[str, Any]:
        return {
            "main_business_link": {
                "value": "cathode/cell materials",
                "entity_fact": True,
                "evidence_refs": ["ev-main"],
            },
            "revenue_share": {
                "value": 0.42,
                "entity_fact": True,
                "evidence_refs": ["ev-rev"],
            },
            "orders_customers": {
                "value": "OEM-A/OEM-B",
                "entity_fact": True,
                "evidence_refs": ["ev-ord"],
            },
            "market_share": {
                "value": 0.12,
                "entity_fact": True,
                "evidence_refs": ["ev-share"],
            },
            "financial_quality": {
                "value": "stable",
                "entity_fact": True,
                "evidence_refs": ["ev-fin"],
            },
            "capacity_utilization": {
                "value": 0.8,
                "entity_fact": True,
                "evidence_refs": ["ev-cap"],
            },
            "growth_elasticity": {
                "value": "high",
                "entity_fact": True,
                "evidence_refs": ["ev-gr"],
            },
            "valuation": {"value": "mid", "evidence_refs": ["ev-val"]},
            "market_attention": {"value": "high", "evidence_refs": ["ev-attn"]},
        }

    def skeptic_draft(self, candidate: Any, *, snapshot_id: str) -> Mapping[str, Any]:
        # 反证时间必须来自当前 as_of（GR-005/NO-009），不得写未来固定日期
        as_of_value = str(getattr(candidate, "as_of", "") or "unavailable")
        clues = {
            "demand_below_expectation": {"status": "not_found"},
            "overcapacity": {"status": "not_found"},
            "competition_intensify": {"status": "not_found"},
            "margin_decline": {"status": "not_found"},
            "weak_association": {
                "status": "observed",
                "summary": "partial revenue exposure only",
            },
            "orders_unfulfilled": {"status": "not_found"},
            "market_priced_in": {
                "status": "observed",
                "summary": "valuation reflects optimistic demand",
            },
        }
        return {
            "clues": clues,
            "counter_evidence": [
                {
                    "evidence_id": "ce-1",
                    "source": "mock_skeptic",
                    "as_of_or_available_at": as_of_value,
                    "summary": "peer capacity ramp risk",
                }
            ],
            "disagreements": ["company bullish vs priced-in risk"],
            "search_scope": "orders,capacity,peers,pricing,association",
        }

    # ---- 结算价格 ----

    def seed_price_port(
        self, port: DictPriceSeriesPort, symbol: str, start: str, end: str
    ) -> None:
        calendar = TradingCalendar()
        from datetime import timedelta

        cursor = datetime.strptime(start[:10], "%Y-%m-%d")
        end_dt = datetime.strptime(end[:10], "%Y-%m-%d")
        while cursor <= end_dt:
            if calendar.is_trading_day(cursor):
                day = cursor.strftime("%Y-%m-%d")
                close = mock_close(symbol, day)
                port.put(
                    symbol,
                    OhlcBar(
                        date=day,
                        open=round(close * 0.996, 2),
                        high=round(close * 1.012, 2),
                        low=round(close * 0.988, 2),
                        close=close,
                        volume=1_000_000.0,
                    ),
                )
            cursor = cursor + timedelta(days=1)


class MockHotspotDraftPort:
    def __init__(self, market: MockMarketRepository) -> None:
        self.market = market

    def draft_hotspot(self, view: IndustryInputView) -> Mapping[str, Any]:
        return self.market.hotspot_draft(view)


class MockSupplyChainDraftPort:
    def __init__(self, market: MockMarketRepository) -> None:
        self.market = market

    def draft_supply_chain(
        self, view: IndustryInputView, hotspot: Any
    ) -> Mapping[str, Any]:
        return self.market.supply_chain_draft(view, hotspot)


class MockCompanyEvidencePort:
    def __init__(self, market: MockMarketRepository) -> None:
        self.market = market

    def get_company_evidence(
        self, symbol: str, *, snapshot_id: str
    ) -> Mapping[str, Any]:
        return self.market.company_evidence(symbol, snapshot_id=snapshot_id)


class MockSkepticDraftPort:
    def __init__(self, market: MockMarketRepository) -> None:
        self.market = market

    def draft_skeptic(self, candidate: Any, *, snapshot_id: str) -> Mapping[str, Any]:
        return self.market.skeptic_draft(candidate, snapshot_id=snapshot_id)


class StaticIndustrySnapshotPort:
    """单快照只读端口（供 IndustryOrchestratorRuntime）。"""

    def __init__(self, view: IndustryInputView) -> None:
        self._view = view

    def load_industry_view(self, snapshot_id: str) -> IndustryInputView:
        if snapshot_id != self._view.snapshot_id:
            raise KeyError(f"unknown snapshot: {snapshot_id}")
        return self._view


@dataclass
class WatchlistReadAdapter:
    """CAP-07 只读端口：读 V2 watchlist JSON，不写池。"""

    storage_root: Path

    def _rows(self) -> list[dict[str, Any]]:
        path = Path(self.storage_root) / WATCHLIST_DIR_NAME / WATCHLIST_FILE_NAME
        if not path.exists():
            return []
        data = json.loads(path.read_text(encoding="utf-8"))
        return [dict(row) for row in data.get("members") or []]

    def list_active_symbols(self) -> Sequence[Mapping[str, Any]]:
        rows: list[dict[str, Any]] = []
        for row in self._rows():
            if str(row.get("status") or "").upper() != "ACTIVE":
                continue
            thesis = dict(row.get("thesis") or {})
            rows.append(
                {
                    "symbol": row.get("stock_code"),
                    "thesis_ref": row.get("thesis_id"),
                    "status": row.get("status"),
                    "invalidation_conditions": list(
                        thesis.get("invalidation_conditions") or []
                    ),
                }
            )
        return rows

    def list_symbols(self) -> Sequence[str]:
        return [str(r["symbol"]) for r in self.list_active_symbols() if r.get("symbol")]

    def thesis_map(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for row in self._rows():
            symbol = str(row.get("stock_code") or "")
            if symbol:
                out[symbol] = {
                    "thesis_id": str(row.get("thesis_id") or ""),
                    "status": str(row.get("status") or ""),
                    "horizon_trading_days": int(row.get("horizon_trading_days") or 0),
                    "industry": str(row.get("industry") or ""),
                }
        return out


class MockTrackingSnapshotPort:
    def __init__(self, market: MockMarketRepository) -> None:
        self.market = market

    def get_tracking_snapshot(
        self, as_of: str, symbols: Sequence[str]
    ) -> TrackingSnapshotView:
        return self.market.tracking_snapshot(
            snapshot_id="snap-tracking",
            as_of=as_of,
            symbols=list(symbols),
        )


class StaticWatchlistReadPort:
    """显式研究标的（CLI --symbols / 事件标的）；不写池。"""

    def __init__(self, symbols: Sequence[str]) -> None:
        self._symbols = [str(s).upper() for s in symbols]

    def list_active_symbols(self) -> Sequence[Mapping[str, Any]]:
        return [
            {"symbol": s, "thesis_ref": "", "status": "EXPLICIT_REQUEST"}
            for s in self._symbols
        ]


@dataclass
class RealIndustryRunner:
    """R-006 DAG（DurableOrchestrator）+ R-007 IndustryWatchlistWorkflow。"""

    work_root: Path
    market: MockMarketRepository = field(default_factory=MockMarketRepository)
    pool_size: int = 50
    max_concurrency: int = 2
    timeout_seconds: float | None = None
    horizon_trading_days: int = 60
    calls: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.work_root = Path(self.work_root)

    def run_industry(
        self, *, as_of: str, snapshot_id: str, task_id: str
    ) -> Mapping[str, Any]:
        self.calls.append(
            {"as_of": as_of, "snapshot_id": snapshot_id, "task_id": task_id}
        )
        view = self.market.industry_view(
            snapshot_id=snapshot_id, task_id=task_id, as_of=as_of
        )
        runtime = IndustryOrchestratorRuntime(
            snapshot_port=StaticIndustrySnapshotPort(view),
            hotspot_port=MockHotspotDraftPort(self.market),
            supply_chain_port=MockSupplyChainDraftPort(self.market),
        )
        workspace = self.work_root / "orchestration"
        run_id = f"industry-{task_id}"
        store = SqliteTaskStateStore(workspace / "_orchestrator" / f"{run_id}.sqlite")
        orchestrator = DurableOrchestrator(
            runtime, max_concurrency=self.max_concurrency, state_store=store
        )
        dag = build_industry_dag(
            include_snapshot_node=True, timeout_seconds=self.timeout_seconds
        )
        if store.get_run(run_id) is not None:
            run = _run_coro(orchestrator.resume(run_id, dag=dag))
        else:
            run = _run_coro(
                orchestrator.run(
                    dag,
                    run_id=run_id,
                    snapshot_id=snapshot_id,
                    workspace_root=str(workspace),
                    task_id=task_id,
                )
            )
        nodes = {node.node_id: node for node in orchestrator.get_nodes(run_id)}
        supply_node = nodes.get("supply_chain")
        if run.status != RunStatus.SUCCESS or supply_node is None:
            return {
                "ok": False,
                "result_ref": f"orchestration://{run_id}",
                "members": [],
                "buy": False,
                "data_identity": self.market.data_identity,
                "module": "src.research.industry.pipeline.IndustryOrchestratorRuntime",
                "orchestrator_run_id": run_id,
                "orchestrator_status": str(run.status),
                "node_status": {
                    node_id: str(node.status) for node_id, node in nodes.items()
                },
                "errors": ["industry_dag_not_success"],
            }
        graph_path = supply_node.result_ref or ""
        from src.research.industry.supply_chain import load_supply_chain_graph

        graph = load_supply_chain_graph(graph_path)
        workflow = IndustryWatchlistWorkflow(
            company_research=CompanyResearch(MockCompanyEvidencePort(self.market)),
            skeptic_review=SkepticReview(MockSkepticDraftPort(self.market)),
            thesis_builder=ThesisBuilder(),
            repository=WatchlistRepository(self.work_root, max_size=self.pool_size),
            default_horizon=self.horizon_trading_days,
        )
        specs = self.market.company_specs(snapshot_id=snapshot_id, as_of=as_of)
        result = workflow.run(
            graph,
            symbols=specs,
            snapshot_id=snapshot_id,
            as_of=as_of,
            data_identity=self.market.data_identity,
        )
        members = [member.to_dict() for member in result.members]
        return {
            "ok": not result.errors,
            "result_ref": f"watchlist://{task_id}",
            "members": members,
            "buy": False,
            "data_identity": self.market.data_identity,
            "module": "src.research.industry.workflow.IndustryWatchlistWorkflow",
            "orchestrator_run_id": run_id,
            "orchestrator_status": str(run.status),
            "hotspot_ref": nodes["hotspot"].result_ref,
            "supply_chain_ref": graph_path,
            "candidates": [c.to_dict() for c in result.candidates],
            "skeptic_reports": [s.to_dict() for s in result.skeptic_reports],
            "bundles": [b.to_dict() for b in result.bundles],
            "skipped": list(result.skipped),
            "errors": list(result.errors),
            "snapshot_id": snapshot_id,
            "as_of": as_of,
            "pool_path": str(workflow.repository.path()),
        }


@dataclass
class RealTrackingRunner:
    """R-008 TrackingWorkflow（真实四角色 + Python 指标 + 三情景）。"""

    work_root: Path
    market: MockMarketRepository = field(default_factory=MockMarketRepository)
    output_dir: Optional[Path] = None
    hold_stock_path: Optional[str] = None
    calls: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.work_root = Path(self.work_root)
        if self.output_dir is not None:
            self.output_dir = Path(self.output_dir)
        if self.hold_stock_path is None and self.market.data_identity == "mock":
            # Mock 身份不读取用户真实持仓文件（NO-002/NO-012 隔离）
            self.hold_stock_path = str(self.work_root / "_no_hold_stock.json")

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
        requested = [str(s).upper() for s in symbols if s]
        watchlist = WatchlistReadAdapter(self.work_root)
        workflow = TrackingWorkflow(
            watchlist_port=watchlist,
            snapshot_port=MockTrackingSnapshotPort(self.market),
            hold_stock_path=self.hold_stock_path,
            output_dir=self.output_dir,
        )
        # 常规路径按 R-008 语义跟踪 池 ∪ 持仓；符号仅在 universe 为空时作为显式范围
        result = workflow.run(as_of=as_of, data_identity=self.market.data_identity)
        explicit = False
        if len(result.symbols) == 0 and requested:
            # 显式研究标的：仍由真实 Workflow/四角色计算，仅 universe 来源不同
            workflow = TrackingWorkflow(
                watchlist_port=StaticWatchlistReadPort(requested),
                snapshot_port=MockTrackingSnapshotPort(self.market),
                hold_stock_path=self.hold_stock_path,
                output_dir=self.output_dir,
            )
            result = workflow.run(
                as_of=as_of,
                data_identity=self.market.data_identity,
                symbols_filter=requested or None,
            )
            explicit = True
        opinions: list[dict[str, Any]] = []
        forecasts: list[dict[str, Any]] = []
        report_payloads: dict[str, dict[str, Any]] = {}
        for symbol_result in result.symbols:
            report_payloads[symbol_result.stock_code] = {
                agent: report.to_dict()
                for agent, report in symbol_result.reports.items()
            }
            for report in symbol_result.reports.values():
                opinions.append(report.to_dict())
            if symbol_result.forecast.forecast is not None:
                forecast_dict = symbol_result.forecast.forecast.to_dict()
                forecasts.append(
                    {
                        "stock_code": symbol_result.stock_code,
                        "horizon_trading_days": forecast_dict.get(
                            "horizon_trading_days", 5
                        ),
                        "scenarios": _scenarios_map(forecast_dict),
                        "forecast": forecast_dict,
                        "assembly": symbol_result.forecast.to_dict(),
                    }
                )
        tracking_path = self._tracking_path(as_of, task_id)
        return {
            "ok": not result.errors,
            "result_ref": str(tracking_path) if tracking_path else f"tracking://{task_id}",
            "symbols": list(result.universe.symbols),
            "opinions": opinions,
            "forecasts": forecasts,
            "report_payloads": report_payloads,
            "universe": result.universe.to_dict(),
            "snapshot_id": result.snapshot_id or snapshot_id,
            "as_of": result.as_of,
            "errors": list(result.errors),
            "data_identity": self.market.data_identity,
            "prompt_version": "tracking-prompt-v1",
            "tracking_agents": ["PRICE", "EVENT", "FLOW", "RISK"],
            "module": "src.research.tracking.workflow.TrackingWorkflow",
            "task_id": task_id,
            "explicit_symbols_used": explicit,
            "market_state": self._market_state_label(
                snapshot_id=snapshot_id,
                as_of=as_of,
                symbols=requested or list(self.market.symbols),
            ),
        }

    def _market_state_label(
        self, *, snapshot_id: str, as_of: str, symbols: Sequence[str]
    ) -> dict[str, Any]:
        market = dict(
            self.market.tracking_snapshot(
                snapshot_id=snapshot_id, as_of=as_of, symbols=symbols
            ).market
            or {}
        )
        trend = str(market.get("trend") or "")
        return {
            "label": "bull" if trend == "up" else "neutral",
            "trend": trend,
            "summary": str(market.get("summary") or ""),
        }

    def _tracking_path(self, as_of: str, task_id: str) -> Optional[Path]:
        if self.output_dir is None:
            return None
        names = sorted(Path(self.output_dir).glob("tracking_*.json"))
        return names[-1] if names else None


def _scenarios_map(forecast_dict: Mapping[str, Any]) -> dict[str, Any]:
    mapping = {"UPSIDE": "bull", "RANGE": "base", "DOWNSIDE": "bear"}
    out: dict[str, Any] = {}
    for scenario in forecast_dict.get("scenarios") or []:
        key = mapping.get(str(scenario.get("kind")), str(scenario.get("kind")))
        out[key] = dict(scenario)
    return out


@dataclass
class RealEvidenceReviewRunner:
    """R-009 EvidenceValidator + OpinionMerger（按标的分组，真实拒绝路径）。"""

    market: MockMarketRepository = field(default_factory=MockMarketRepository)
    calls: list[dict[str, Any]] = field(default_factory=list)

    def review(
        self, *, as_of: str, snapshot_id: str, opinions: Sequence[Mapping[str, Any]]
    ) -> Mapping[str, Any]:
        self.calls.append(
            {"as_of": as_of, "snapshot_id": snapshot_id, "n": len(opinions)}
        )
        grouped: dict[str, list[Mapping[str, Any]]] = {}
        for opinion in opinions:
            code = str(opinion.get("stock_code") or "")
            grouped.setdefault(code, []).append(opinion)
        validator = EvidenceValidator()
        merger = OpinionMerger()
        per_symbol: dict[str, dict[str, Any]] = {}
        effective: list[dict[str, Any]] = []
        rejection_reasons: list[str] = []
        critical_gaps: list[str] = []
        conflicts: list[str] = []
        review_signals: list[dict[str, Any]] = []
        review_recommended = False
        for code, reports in grouped.items():
            ctx = self.market.evidence_context(snapshot_id, [code])
            validation = validator.validate(reports, ctx, stock_code=code)
            merged = merger.merge(
                validation.effective_decision_input,
                validation,
                stock_code=code,
                as_of=as_of,
            )
            per_symbol[code] = {
                "effective": [dict(r) for r in validation.effective_decision_input],
                "rejection_reasons": list(validation.rejection_reasons),
                "critical_gaps": list(validation.critical_gaps),
                "conflicts": list(merged.conflicts),
                "review_recommended": bool(merged.review_recommended),
                "review_signals": [s.to_dict() for s in validation.review_signals],
                "agent_opinions": dict(merged.agent_opinions),
                "verified_facts": list(merged.verified_facts),
                "validation": validation.to_dict(),
                "merged": merged.to_dict(),
            }
            effective.extend(dict(r) for r in validation.effective_decision_input)
            rejection_reasons.extend(validation.rejection_reasons)
            critical_gaps.extend(validation.critical_gaps)
            conflicts.extend(merged.conflicts)
            review_signals.extend(s.to_dict() for s in validation.review_signals)
            review_recommended = review_recommended or bool(
                merged.review_recommended
            )
        return {
            "ok": True,
            "effective": effective,
            "rejection_reasons": _dedupe(rejection_reasons),
            "critical_gaps": _dedupe(critical_gaps),
            "conflicts": _dedupe(conflicts),
            "review_recommended": review_recommended,
            "review_signals": review_signals,
            "per_symbol": per_symbol,
            "module": (
                "src.research.evidence.validator.EvidenceValidator+"
                "src.research.evidence.merger.OpinionMerger"
            ),
        }


def _dedupe(values: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            out.append(value)
    return out


@dataclass
class RealSettlementRunner:
    """R-012 SettlementService + 真实 SQLite 档案（价格端口可注入）。"""

    archive_db: Path
    price_port: PriceSeriesPort
    calls: list[str] = field(default_factory=list)

    def settle_due(self, as_of: str) -> list[str]:
        self.calls.append(as_of)
        store = ForecastArchiveStore(self.archive_db)
        service = SettlementService(store, self.price_port)
        return service.settle_due(as_of)


class ProviderPriceSeriesPort:
    """真实行情价格端口（只读；经 R-002 适配器，不触发 Qlib 写）。"""

    def __init__(self) -> None:
        self._provider: Any = None
        self._cache: dict[tuple[str, str], OhlcBar] = {}

    def _fetch(self, symbol: str, start: str, end: str) -> list[OhlcBar]:
        if self._provider is None:
            from src.research.data.adapters import MultiSourceMarketDataProvider

            self._provider = MultiSourceMarketDataProvider()
        start_dt = datetime.strptime(start[:10], "%Y-%m-%d")
        end_dt = datetime.strptime(end[:10], "%Y-%m-%d")
        payload = self._provider.fetch_bars(symbol, start_dt, end_dt)
        bars: list[OhlcBar] = []
        dates = list(payload.get("dates") or [])
        closes = list(payload.get("close") or [])
        opens = list(payload.get("open") or [])
        highs = list(payload.get("high") or [])
        lows = list(payload.get("low") or [])
        volumes = list(payload.get("volume") or [])
        for idx, day in enumerate(dates):
            if idx >= len(closes):
                break
            close = float(closes[idx])
            bar = OhlcBar(
                date=str(day)[:10],
                open=float(opens[idx]) if idx < len(opens) else close,
                high=float(highs[idx]) if idx < len(highs) else close,
                low=float(lows[idx]) if idx < len(lows) else close,
                close=close,
                volume=float(volumes[idx]) if idx < len(volumes) else 0.0,
            )
            self._cache[(symbol, bar.date)] = bar
            bars.append(bar)
        return bars

    def get_bar(self, symbol: str, date: str) -> Optional[OhlcBar]:
        day = str(date)[:10]
        if (symbol, day) in self._cache:
            return self._cache[(symbol, day)]
        try:
            bars = self._fetch(symbol, day, day)
        except Exception:
            return None
        for bar in bars:
            if bar.date == day:
                return bar
        return None

    def get_bars(self, symbol: str, start: str, end: str) -> list[OhlcBar]:
        try:
            bars = self._fetch(symbol, start, end)
        except Exception:
            return [
                bar
                for (sym, day), bar in self._cache.items()
                if sym == symbol and start <= day <= end
            ]
        return bars


def seed_mock_settlement_prices(
    store: ForecastArchiveStore,
    market: MockMarketRepository,
    *,
    as_of: str,
) -> DictPriceSeriesPort:
    """按待结算记录窗口填充确定性 Mock OHLC；不覆盖真实价源。"""
    port = DictPriceSeriesPort()
    calendar = TradingCalendar()
    for record in store.list_by_status("pending", "awaiting_data"):
        if not record.is_mock:
            # 真实档案不得用 Mock 价格结算（NO-012）：保持 awaiting_data
            continue
        entry = datetime.strptime(record.as_of[:10], "%Y-%m-%d")
        if not calendar.is_trading_day(entry):
            entry = calendar.get_previous_trading_day(entry)
        market.seed_price_port(
            port,
            record.symbol,
            entry.strftime("%Y-%m-%d"),
            record.due_trading_day,
        )
    return port


def build_price_port(
    *,
    price_source: str,
    data_identity: str,
    archive_db: Path,
    market: MockMarketRepository,
    as_of: str,
) -> PriceSeriesPort:
    """价格源选择：mock 显式造数；real 走只读真实行情；auto 按 data_identity。"""
    source = price_source
    if source == "auto":
        source = "real" if data_identity == "real" else "mock"
    if source == "mock":
        store = ForecastArchiveStore(archive_db)
        return seed_mock_settlement_prices(store, market, as_of=as_of)
    from src.research.tushare_data import TusharePriceSeriesPort
    return TusharePriceSeriesPort()


@dataclass
class RecordingTrackingRunner:
    """包装真实 Tracking：记录本 tick 的最近一次结果供冲突复核消费。"""

    inner: RealTrackingRunner
    last_result: Mapping[str, Any] | None = None

    def run_tracking(
        self,
        *,
        as_of: str,
        snapshot_id: str,
        symbols: Sequence[str],
        task_id: str,
    ) -> Mapping[str, Any]:
        result = self.inner.run_tracking(
            as_of=as_of,
            snapshot_id=snapshot_id,
            symbols=symbols,
            task_id=task_id,
        )
        self.last_result = result
        return result


class LiveConflictEvidencePort:
    """从最近一次真实 Tracking 产物读取分歧，供 R-013 冲突复核触发。"""

    def __init__(
        self,
        *,
        tracking_dir: Optional[Path],
        review: RealEvidenceReviewRunner,
        recorder: Optional[RecordingTrackingRunner] = None,
    ) -> None:
        self.tracking_dir = Path(tracking_dir) if tracking_dir is not None else None
        self.review = review
        self.recorder = recorder

    def list_conflict_opinions(self, *, as_of: str) -> Sequence[Any]:
        opinions: list[dict[str, Any]] = []
        blob: Mapping[str, Any] = {}
        latest = self.recorder.last_result if self.recorder is not None else None
        if latest:
            blob = dict(latest)
            opinions = [
                dict(report)
                for report in (blob.get("report_payloads") or {}).values()
                for report in report.values()
            ]
        if not opinions:
            if self.tracking_dir is None or not self.tracking_dir.exists():
                return []
            files = sorted(self.tracking_dir.glob("tracking_*.json"))
            if not files:
                return []
            blob = json.loads(files[-1].read_text(encoding="utf-8"))
            opinions = []
            for symbol_row in blob.get("symbols") or []:
                for report in (symbol_row.get("reports") or {}).values():
                    opinions.append(dict(report))
        if not opinions:
            return []
        reviewed = self.review.review(
            as_of=as_of,
            snapshot_id=str(blob.get("snapshot_id") or ""),
            opinions=opinions,
        )
        views = []
        for code, payload in (reviewed.get("per_symbol") or {}).items():
            views.append(
                ConflictOpinionView(
                    stock_code=code,
                    as_of=str(blob.get("as_of") or as_of),
                    snapshot_id=str(blob.get("snapshot_id") or ""),
                    conflict=bool(payload.get("conflicts")),
                    conflicts=list(payload.get("conflicts") or []),
                    review_recommended=bool(payload.get("review_recommended")),
                    review_signals=list(payload.get("review_signals") or []),
                )
            )
        return views


@dataclass
class ConflictOpinionView:
    stock_code: str
    as_of: str
    snapshot_id: str = ""
    conflict: bool = False
    conflicts: Sequence[str] = field(default_factory=tuple)
    review_recommended: bool = False
    review_signals: Sequence[Any] = field(default_factory=tuple)


@dataclass
class TrackingEventResearchAdapter:
    """事件/异常分析：触发真实 TrackingWorkflow（单标的显式范围）。"""

    tracking: RealTrackingRunner

    def run_event_research(
        self,
        *,
        as_of: str,
        snapshot_id: str,
        symbol: str,
        event_id: str,
        task_id: str,
        trigger_reason: str,
    ) -> Mapping[str, Any]:
        result = self.tracking.run_tracking(
            as_of=as_of,
            snapshot_id=snapshot_id,
            symbols=[symbol],
            task_id=task_id,
        )
        return {
            "ok": bool(result.get("ok")),
            "result_ref": result.get("result_ref") or "",
            "module": result.get("module"),
            "trigger_reason": trigger_reason,
            "event_id": event_id,
            "snapshot_id": result.get("snapshot_id") or snapshot_id,
        }

    def run_extra_analysis(
        self,
        *,
        as_of: str,
        snapshot_id: str,
        symbol: str,
        task_id: str,
        threshold_snapshot: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        result = self.tracking.run_tracking(
            as_of=as_of,
            snapshot_id=snapshot_id,
            symbols=[symbol],
            task_id=task_id,
        )
        return {
            "ok": bool(result.get("ok")),
            "result_ref": result.get("result_ref") or "",
            "module": result.get("module"),
            "threshold_snapshot": dict(threshold_snapshot),
            "snapshot_id": result.get("snapshot_id") or snapshot_id,
        }


@dataclass
class ReviewWorkflowAdapter:
    """冲突复核：真实 Tracking + R-009 校验合并，落复核产物。"""

    tracking: RealTrackingRunner
    review: RealEvidenceReviewRunner
    output_dir: Path

    def run_review(
        self,
        *,
        as_of: str,
        snapshot_id: str,
        stock_code: str,
        task_id: str,
        reason_codes: Sequence[str],
        details: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        tracked = self.tracking.run_tracking(
            as_of=as_of,
            snapshot_id=snapshot_id,
            symbols=[stock_code],
            task_id=task_id,
        )
        reviewed = self.review.review(
            as_of=as_of,
            snapshot_id=snapshot_id,
            opinions=list(tracked.get("opinions") or []),
        )
        path = Path(self.output_dir) / f"review_{task_id.replace(':', '_')}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {
                    "task_id": task_id,
                    "stock_code": stock_code,
                    "reason_codes": list(reason_codes),
                    "details": dict(details),
                    "review": reviewed,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        return {
            "ok": True,
            "result_ref": str(path),
            "module": reviewed.get("module"),
        }


@dataclass
class SystemClock:
    """生产时钟（tick 未显式给出 --as-of 时使用）。"""

    def now(self) -> str:
        return datetime.now().strftime("%Y-%m-%d")


@dataclass
class ProductionAssembly:
    """共享装配：真实 Runners + 同一 work root。"""

    work_root: Path
    output_dir: Path
    market: MockMarketRepository
    industry: RealIndustryRunner
    tracking: RealTrackingRunner
    evidence_review: RealEvidenceReviewRunner

    def settlement(self, archive_db: Path, price_port: PriceSeriesPort) -> RealSettlementRunner:
        return RealSettlementRunner(archive_db=archive_db, price_port=price_port)


def build_production_assembly(
    *,
    work_root: str | Path,
    output_dir: str | Path,
    data_identity: str = "mock",
    pool_size: int = 50,
    max_concurrency: int = 2,
    industry_cycle_days: int = 30,
    tracking_cycle_days: int = 1,
    timeout_seconds: float | None = None,
    hold_stock_path: str | None = None,
) -> ProductionAssembly:
    root = Path(work_root)
    out = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    market = MockMarketRepository(data_identity=data_identity)
    industry = RealIndustryRunner(
        work_root=root,
        market=market,
        pool_size=pool_size,
        max_concurrency=max_concurrency,
        timeout_seconds=timeout_seconds,
    )
    effective_hold_path = hold_stock_path
    if effective_hold_path is None and data_identity == "mock":
        # Mock 身份不读取用户真实持仓文件（NO-002/NO-012 隔离）
        effective_hold_path = str(root / "_no_hold_stock.json")
    tracking = RealTrackingRunner(
        work_root=root,
        market=market,
        output_dir=out,
        hold_stock_path=effective_hold_path,
    )
    evidence = RealEvidenceReviewRunner(market=market)
    return ProductionAssembly(
        work_root=root,
        output_dir=out,
        market=market,
        industry=industry,
        tracking=tracking,
        evidence_review=evidence,
    )


@dataclass
class TickRunResult:
    ok: bool
    as_of: str
    output_dir: str
    state_dir: str
    summary: Mapping[str, Any]
    artifact_path: str | None = None
    error: str | None = None
    call_log: list[str] = field(default_factory=list)
    production_decisions: list[dict[str, Any]] = field(default_factory=list)
    prediction_archive: Mapping[str, Any] | None = None
    settlement_records: list[dict[str, Any]] = field(default_factory=list)


def _archive_tick_predictions(
    *,
    assembly: "ProductionAssembly",
    recording: "RecordingTrackingRunner",
    archive_db: str,
    as_of: str,
    summary: dict[str, Any],
) -> tuple[list[dict[str, Any]], Mapping[str, Any] | None]:
    """tick 日跟踪 → R-009/R-010 → 真实预测档案（GR-009）。"""
    latest = recording.last_result
    if not latest or not latest.get("symbols"):
        return [], None
    from src.research.archive_flow import (
        ArchiveRequest,
        DecisionRequest,
        archive_predictions,
        decide_tracking_symbols,
    )
    from src.research.bootstrap import NoAdvantageEdge
    from src.research.decision.engine import DecisionEngine

    reviewed = assembly.evidence_review.review(
        as_of=as_of,
        snapshot_id=str(latest.get("snapshot_id") or ""),
        opinions=list(latest.get("opinions") or []),
    )
    thesis_map = {
        code: {"thesis_id": info.get("thesis_id"), "status": info.get("status")}
        for code, info in WatchlistReadAdapter(assembly.work_root).thesis_map().items()
    }
    edge_port = NoAdvantageEdge()
    engine = DecisionEngine(historical_edge_port=edge_port)
    decisions, limitations = decide_tracking_symbols(
        DecisionRequest(
            symbols=list(latest.get("symbols") or []),
            per_symbol_review=dict(reviewed.get("per_symbol") or {}),
            thesis_map=thesis_map,
            as_of=as_of,
            historical_edge=edge_port,
            decision_engine=engine,
            aggregate_review=reviewed,
        )
    )
    if limitations:
        summary.setdefault("limitations", []).extend(limitations)
    archived = archive_predictions(
        ArchiveRequest(
            archive_db=archive_db,
            task_id=f"daily-tracking:{as_of}",
            as_of=as_of,
            tracking_result=latest,
            decisions=decisions,
            thesis_map=thesis_map,
            result_label="mock",
            source="trigger_tick",
        )
    )
    return decisions, archived.to_dict()


def run_production_tick(
    *,
    output_dir: str | Path,
    work_root: str | Path | None = None,
    state_dir: str | Path | None = None,
    as_of: str | None = None,
    data_identity: str = "mock",
    archive_db: str | Path | None = None,
    price_source: str = "auto",
    events_file: str | Path | None = None,
    volume_price_file: str | Path | None = None,
    research_as_of: str | None = None,
    pool_size: int = 50,
    max_concurrency: int = 2,
    industry_cycle_days: int = 30,
    tracking_cycle_days: int = 1,
    timeout_seconds: float | None = None,
    hold_stock_path: str | None = None,
) -> TickRunResult:
    """生产 tick 入口：TriggerBinder 驱动真实 Workflow/结算（唯一调度器）。"""
    out = Path(output_dir)
    root = Path(work_root) if work_root else out / "v2_work"
    state_root = Path(state_dir) if state_dir else root / "trigger_state"
    as_of_value = as_of or datetime.now().strftime("%Y-%m-%d")
    assembly = build_production_assembly(
        work_root=root,
        output_dir=out,
        data_identity=data_identity,
        pool_size=pool_size,
        max_concurrency=max_concurrency,
        industry_cycle_days=industry_cycle_days,
        tracking_cycle_days=tracking_cycle_days,
        timeout_seconds=timeout_seconds,
        hold_stock_path=hold_stock_path,
    )
    db = Path(archive_db) if archive_db else root / "forecast_archive.db"
    price_port = build_price_port(
        price_source=price_source,
        data_identity=data_identity,
        archive_db=db,
        market=assembly.market,
        as_of=as_of_value,
    )
    watchlist = WatchlistReadAdapter(root)
    holdings = StaticSymbolPort([])
    if hold_stock_path:
        from src.utils.hold_stock_io import load_hold_stocks

        holdings = StaticSymbolPort(
            [str(row.get("symbol")) for row in load_hold_stocks(hold_stock_path)]
        )
    events = MemoryEventSource()
    if events_file:
        payload = json.loads(Path(events_file).read_text(encoding="utf-8"))
        for row in payload.get("events") or []:
            events.push(
                TriggerEvent(
                    event_type=str(row.get("event_type") or "announcement"),
                    symbol=str(row.get("symbol") or ""),
                    as_of=str(row.get("as_of") or as_of_value),
                    event_id=str(row.get("event_id") or ""),
                    snapshot_id=str(row.get("snapshot_id") or ""),
                    payload=dict(row.get("payload") or {}),
                )
            )
    volume_price = MemoryVolumePricePort()
    if volume_price_file:
        payload = json.loads(Path(volume_price_file).read_text(encoding="utf-8"))
        volume_price.bars = [
            VolumePriceBar(
                symbol=str(row.get("symbol") or ""),
                as_of=str(row.get("as_of") or as_of_value),
                close_return_pct=float(row.get("close_return_pct") or 0.0),
                volume_ratio=float(row.get("volume_ratio") or 0.0),
            )
            for row in payload.get("bars") or []
        ]
    settlement = assembly.settlement(db, price_port)
    event_adapter = TrackingEventResearchAdapter(assembly.tracking)
    review_adapter = ReviewWorkflowAdapter(
        tracking=assembly.tracking,
        review=assembly.evidence_review,
        output_dir=out,
    )
    recording_tracking = RecordingTrackingRunner(inner=assembly.tracking)
    conflict_port = LiveConflictEvidencePort(
        tracking_dir=assembly.tracking.output_dir,
        review=assembly.evidence_review,
        recorder=recording_tracking,
    )
    binder = TriggerBinder(
        clock=FixedClock(as_of_value),
        state=TriggerStateStore(state_root),
        config=TriggerConfig(
            industry_scan_period_days=int(industry_cycle_days),
            stock_tracking_period_days=int(tracking_cycle_days),
            max_concurrency=int(max_concurrency),
            snapshot_id=f"snap-tick-{as_of_value}",
            research_as_of=research_as_of,
        ),
        watchlist=watchlist,
        holdings=holdings,
        industry=assembly.industry,
        tracking=recording_tracking,
        settlement=settlement,
        events=events,
        volume_price=volume_price,
        evidence_review=conflict_port,
        event_research=event_adapter,
        extra_analysis=event_adapter,
        review=review_adapter,
    )
    try:
        summary = binder.tick(as_of_value)
        production_decisions: list[dict[str, Any]] = []
        prediction_archive: Mapping[str, Any] | None = None
        production_decisions, prediction_archive = _archive_tick_predictions(
            assembly=assembly,
            recording=recording_tracking,
            archive_db=str(db),
            as_of=as_of_value,
            summary=summary,
        )
        settled_ids = [
            pid
            for row in binder.state.read_audit()
            if row.get("trigger_reason") == "daily_forecast_settlement"
            and row.get("as_of") == as_of_value
            for pid in (row.get("changed") or [])
        ]
        store = ForecastArchiveStore(db)
        settlement_records = [
            archive_record_summary(store.get(pid))
            for pid in settled_ids
            if store.get(pid) is not None
        ]
        artifact = out / "v2_tick_result.json"
        artifact.write_text(
            json.dumps(
                {
                    "schema": "v2.tick_result.v1",
                    "as_of": as_of_value,
                    "data_identity": data_identity,
                    "state_dir": str(state_root),
                    "archive_db": str(db),
                    "summary": summary,
                    "settlement_records": settlement_records,
                    "production_decisions": production_decisions,
                    "prediction_archive": prediction_archive,
                    "owned_by": "TriggerBinder",
                    "orchestrator": "DurableOrchestrator",
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        return TickRunResult(
            ok=True,
            as_of=as_of_value,
            output_dir=str(out),
            state_dir=str(state_root),
            summary=summary,
            artifact_path=str(artifact),
            call_log=[
                "trigger.tick",
                "industry.run_industry",
                "tracking.run_tracking",
                "settlement.settle_due",
                "forecast.archive",
            ],
            production_decisions=production_decisions,
            prediction_archive=prediction_archive,
            settlement_records=settlement_records,
        )
    except Exception as exc:
        import logging

        logging.getLogger(__name__).exception("production tick failed")
        return TickRunResult(
            ok=False,
            as_of=as_of_value,
            output_dir=str(out),
            state_dir=str(state_root),
            summary={},
            error=str(exc),
        )


def thesis_ref_for(symbol: str, members: Sequence[Mapping[str, Any]]) -> str:
    for member in members:
        code = str(member.get("stock_code") or member.get("symbol") or "")
        if code == symbol and member.get("thesis_id"):
            return str(member["thesis_id"])
    return ""


def archive_record_summary(record: ForecastArchiveRecord) -> dict[str, Any]:
    return {
        "prediction_id": record.prediction_id,
        "symbol": record.symbol,
        "as_of": record.as_of,
        "due_trading_day": record.due_trading_day,
        "status": record.status,
        "is_mock": record.is_mock,
        "industry_thesis_ref": record.industry_thesis_ref,
        "actual_return": record.actual_return,
        "mfe": record.mfe,
        "mae": record.mae,
        "forecast_error": record.forecast_error,
        "settled_at": record.settled_at,
        "decision_status": record.decision_status,
        "forecast": dict(record.forecast),
        "market_state": dict(record.market_state),
        "agent_reports": list(record.agent_reports),
        "meta": dict(record.meta),
    }
