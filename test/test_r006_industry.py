# -*- coding: utf-8 -*-
"""
R-006 产业热点与证据产业链定向测试（SC-01～11；Mock 身份）。

不联网、不付费、不调用真实交易 API。
"""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, Mapping, Optional
from unittest import mock

from src.research.contracts import Evidence, SchemaValidationError
from src.research.industry import (
    HOTSPOT_INPUT_SLOTS,
    SUPPLY_CHAIN_DIMENSIONS,
    DemandClass,
    HotspotResult,
    HotspotStatus,
    IndustryInputView,
    IndustryOrchestratorRuntime,
    SupplyChainGraph,
    VerificationStatus,
    as_r007_consumer_payload,
    build_industry_dag,
    reject_trade_fields,
    run_hotspot,
    run_industry_pipeline,
    run_supply_chain,
)
from src.research.orchestration import DurableOrchestrator, NodeStatus


def _ev(eid: str, source: str, summary: str, *, as_of: str = "2026-11-16") -> dict:
    return Evidence(
        evidence_id=eid,
        source=source,
        as_of_or_available_at=as_of,
        summary=summary,
        is_valid=True,
    ).to_dict()


def _full_slots(**overrides: Any) -> Dict[str, list]:
    base = {
        "macro": [_ev("e-macro", "mock-macro", "GDP growth")],
        "policy": [_ev("e-policy", "mock-policy", "industry subsidy")],
        "industry_news": [_ev("e-news", "mock-news", "order backlog up")],
        "capex": [_ev("e-capex", "mock-capex", "fab expansion")],
        "capacity_inventory": [_ev("e-cap", "mock-cap", "utilization 85%")],
        "industry_price": [_ev("e-price", "mock-price", "ASP rising")],
        "trading_heat": [_ev("e-heat", "mock-heat", "turnover spike")],
    }
    base.update(overrides)
    return base


def _view(
    *,
    slots: Optional[Mapping[str, list]] = None,
    missing: Optional[list] = None,
    snapshot_id: str = "snap-r006-1",
    task_id: str = "task-r006-1",
) -> IndustryInputView:
    return IndustryInputView(
        snapshot_id=snapshot_id,
        task_id=task_id,
        as_of="2026-11-16T15:00:00+08:00",
        slots=dict(slots if slots is not None else _full_slots()),
        missing_slots=list(missing or []),
        data_identity="mock",
    )


class FixedHotspotPort:
    def __init__(self, draft: Mapping[str, Any]) -> None:
        self.draft = dict(draft)

    def draft_hotspot(self, view: IndustryInputView) -> Mapping[str, Any]:
        return dict(self.draft)


class FixedSupplyChainPort:
    def __init__(self, draft: Mapping[str, Any]) -> None:
        self.draft = dict(draft)

    def draft_supply_chain(
        self, view: IndustryInputView, hotspot: HotspotResult
    ) -> Mapping[str, Any]:
        return dict(self.draft)


class SnapshotPort:
    def __init__(self, view: IndustryInputView) -> None:
        self.view = view

    def load_industry_view(self, snapshot_id: str) -> IndustryInputView:
        if snapshot_id != self.view.snapshot_id:
            raise KeyError(snapshot_id)
        return self.view


def _demand_edge_draft(
    *,
    verified: bool = True,
    with_evidence: bool = True,
    conflict: bool = False,
    industry_nodes: bool = True,
) -> dict:
    evidence = [_ev("e-edge-1", "mock-chain", "shipment data", as_of="2026-11-10")] if with_evidence else []
    edges = [
        {
            "from_node": "upstream-wafer",
            "to_node": "mid-chip",
            "relation_type": "supplies",
            "dimension": "upstream_supplier",
            "evidence": evidence,
            "verification_status": "verified" if verified else "unverified",
            "transmission_time": "1-2Q",
        },
        {
            "from_node": "mid-chip",
            "to_node": "down-server",
            "relation_type": "feeds",
            "dimension": "downstream_customer",
            "evidence": [_ev("e-edge-2", "mock-chain", "OEM BOM")],
            "verification_status": "verified",
            "transmission_time": "1Q",
        },
        {
            "from_node": "power",
            "to_node": "mid-chip",
            "relation_type": "input",
            "dimension": "production_input",
            "evidence": [_ev("e-edge-3", "mock-chain", "power draw")],
            "verification_status": "verified",
        },
        {
            "from_node": "mid-chip",
            "to_node": "cloud-buyer",
            "relation_type": "output",
            "dimension": "consumption_output",
            "evidence": [_ev("e-edge-4", "mock-chain", "cloud capex")],
            "verification_status": "verified",
        },
        {
            "from_node": "alt-gpu",
            "to_node": "mid-chip",
            "relation_type": "substitute",
            "dimension": "substitute",
            "evidence": [_ev("e-edge-5", "mock-chain", "alt vendor")],
            "verification_status": "unverified",
        },
        {
            "from_node": "fab",
            "to_node": "mid-chip",
            "relation_type": "capacity",
            "dimension": "capacity_constraint",
            "evidence": [_ev("e-edge-6", "mock-chain", "capacity note")],
            "verification_status": "verified",
        },
        {
            "from_node": "mid-chip",
            "to_node": "down-server",
            "relation_type": "lead_time",
            "dimension": "transmission_time",
            "evidence": [_ev("e-edge-7", "mock-chain", "lead time 8w")],
            "verification_status": "verified",
            "transmission_time": "8w",
        },
        {
            "from_node": "beneficiary",
            "to_node": "mid-chip",
            "relation_type": "benefits",
            "dimension": "beneficiary_link",
            "evidence": [_ev("e-edge-8", "mock-chain", "margin expand")],
            "verification_status": "verified",
        },
    ]
    if conflict:
        edges.append(
            {
                "from_node": "upstream-wafer",
                "to_node": "mid-chip",
                "relation_type": "supplies",
                "dimension": "upstream_supplier",
                "evidence": [_ev("e-conflict", "mock-chain", "contradicts shipment")],
                "verification_status": "conflict",
                "notes": "conflicts with e-edge-1",
            }
        )
    nodes = [
        {"node_id": "upstream-wafer", "name": "Wafer", "role": "upstream"},
        {"node_id": "mid-chip", "name": "Chip", "role": "producer"},
        {"node_id": "down-server", "name": "Server", "role": "downstream"},
    ] if industry_nodes else []
    return {"nodes": nodes, "edges": edges, "uncertainty": "fixture"}


class TestR006Hotspot(unittest.TestCase):
    """SC-01/02/03/04/05/09"""

    def test_sc01_full_input_hotspot_fields(self) -> None:
        view = _view()
        port = FixedHotspotPort(
            {
                "industry": "lithium-battery",
                "change_reason": "EV order growth",
                "entity_support": True,
                "demand_class": DemandClass.REAL_DEMAND_GROWTH.value,
                "expected_duration": "2-4Q",
                "evidence": view.evidence_for("industry_news"),
                "uncertainty": "policy risk",
            }
        )
        result = run_hotspot(view, port)
        self.assertEqual(result.industry, "lithium-battery")
        self.assertTrue(result.change_reason)
        self.assertTrue(result.entity_support)
        self.assertEqual(result.demand_class, DemandClass.REAL_DEMAND_GROWTH)
        self.assertTrue(result.expected_duration)
        self.assertTrue(result.evidence)
        self.assertEqual(result.snapshot_id, view.snapshot_id)
        self.assertEqual(result.as_of, view.as_of)
        self.assertEqual(result.task_id, view.task_id)
        self.assertEqual(result.data_identity, "mock")
        # roundtrip
        again = HotspotResult.from_json(result.to_json())
        self.assertEqual(again.to_dict(), result.to_dict())

    def test_sc02_missing_slots_disclosed(self) -> None:
        slots = _full_slots(capex=[], capacity_inventory=[])
        view = _view(slots=slots, missing=["capex", "capacity_inventory"])
        port = FixedHotspotPort(
            {
                "industry": "solar",
                "change_reason": "partial inputs",
                "entity_support": True,
                "demand_class": DemandClass.PRODUCTION_INVESTMENT_GROWTH.value,
                "expected_duration": "unknown",
                "evidence": view.evidence_for("industry_news"),
            }
        )
        result = run_hotspot(view, port)
        self.assertIn("capex", result.missing_information)
        self.assertIn("capacity_inventory", result.missing_information)
        self.assertEqual(result.status, HotspotStatus.UNCERTAIN)
        evidence_ids = {e.get("evidence_id") for e in result.evidence}
        self.assertNotIn("fake-capex", evidence_ids)

    def test_sc03_real_demand_with_entity(self) -> None:
        view = _view()
        port = FixedHotspotPort(
            {
                "industry": "AI-servers",
                "change_reason": "orders",
                "entity_support": True,
                "demand_class": "REAL_DEMAND_GROWTH",
                "expected_duration": "3Q",
                "evidence": [_ev("e-orders", "mock", "PO growth 40%")],
            }
        )
        result = run_hotspot(view, port)
        self.assertEqual(result.demand_class, DemandClass.REAL_DEMAND_GROWTH)
        self.assertTrue(result.entity_support)
        self.assertTrue(result.evidence)

    def test_sc04_production_investment(self) -> None:
        slots = _full_slots(
            industry_news=[],
            trading_heat=[],
            macro=[],
            policy=[],
            industry_price=[],
            capacity_inventory=[],
        )
        view = _view(slots=slots, missing=["industry_news", "trading_heat"])
        port = FixedHotspotPort(
            {
                "industry": "semiconductor-equipment",
                "change_reason": "capex cycle",
                "entity_support": True,
                "demand_class": "PRODUCTION_INVESTMENT_GROWTH",
                "expected_duration": "4Q+",
                "evidence": view.evidence_for("capex"),
            }
        )
        result = run_hotspot(view, port)
        self.assertEqual(result.demand_class, DemandClass.PRODUCTION_INVESTMENT_GROWTH)
        self.assertNotEqual(result.demand_class, DemandClass.CONCEPT_SPECULATION)

    def test_sc05_price_only_not_real_demand(self) -> None:
        slots = {s: [] for s in HOTSPOT_INPUT_SLOTS}
        slots["trading_heat"] = [_ev("e-heat-only", "mock-heat", "price up 9%")]
        view = _view(slots=slots, missing=[s for s in HOTSPOT_INPUT_SLOTS if s != "trading_heat"])
        self.assertTrue(view.only_trading_heat())
        port = FixedHotspotPort(
            {
                "industry": "meme-theme",
                "change_reason": "price rally",
                "entity_support": True,
                "demand_class": "REAL_DEMAND_GROWTH",
                "expected_duration": "days",
                "evidence": slots["trading_heat"],
            }
        )
        result = run_hotspot(view, port)
        self.assertNotEqual(result.demand_class, DemandClass.REAL_DEMAND_GROWTH)
        self.assertFalse(result.entity_support)
        self.assertEqual(result.demand_class, DemandClass.CONCEPT_SPECULATION)

    def test_sc09_same_snapshot_consistency(self) -> None:
        view = _view(snapshot_id="snap-same")
        port = FixedHotspotPort(
            {
                "industry": "copper",
                "change_reason": "grid",
                "entity_support": True,
                "demand_class": "REAL_DEMAND_GROWTH",
                "expected_duration": "1Y",
                "evidence": view.evidence_for("industry_news"),
            }
        )
        r1 = run_hotspot(view, port)
        r2 = run_hotspot(view, port)
        self.assertEqual(r1.snapshot_id, r2.snapshot_id)
        self.assertEqual(r1.snapshot_id, "snap-same")


class TestR006SupplyChain(unittest.TestCase):
    """SC-06/07"""

    def _hotspot(self, view: IndustryInputView) -> HotspotResult:
        return run_hotspot(
            view,
            FixedHotspotPort(
                {
                    "industry": "power-equipment",
                    "change_reason": "grid investment",
                    "entity_support": True,
                    "demand_class": "PRODUCTION_INVESTMENT_GROWTH",
                    "expected_duration": "2Y",
                    "evidence": view.evidence_for("capex") or view.evidence_for("industry_news"),
                }
            ),
        )

    def test_sc06_eight_dimensions_and_verified_evidence(self) -> None:
        view = _view()
        hotspot = self._hotspot(view)
        graph = run_supply_chain(
            view, hotspot, FixedSupplyChainPort(_demand_edge_draft())
        )
        for dim in SUPPLY_CHAIN_DIMENSIONS:
            self.assertIn(dim, graph.dimensions_coverage)
            self.assertIn(graph.dimensions_coverage[dim], ("covered", "partial", "missing"))
            # fixture covers all eight
            self.assertEqual(graph.dimensions_coverage[dim], "covered", dim)
        for edge in graph.edges:
            if edge.verification_status == VerificationStatus.VERIFIED:
                self.assertTrue(edge.evidence, msg=edge.to_dict())
                for ev in edge.evidence:
                    self.assertTrue(ev.get("as_of_or_available_at") or ev.get("source"))
        # DEC-02: not hard-coded to AI compute only
        self.assertNotEqual(hotspot.industry.lower(), "ai-compute-only-fixed")

    def test_sc07_common_sense_edge_rejected_verified(self) -> None:
        view = _view()
        hotspot = self._hotspot(view)
        draft = {
            "nodes": [{"node_id": "a", "name": "A"}, {"node_id": "b", "name": "B"}],
            "edges": [
                {
                    "from_node": "a",
                    "to_node": "b",
                    "relation_type": "supplies",
                    "dimension": "upstream_supplier",
                    "evidence": [],
                    "verification_status": "verified",
                }
            ],
        }
        graph = run_supply_chain(view, hotspot, FixedSupplyChainPort(draft))
        self.assertEqual(len(graph.edges), 1)
        self.assertNotEqual(graph.edges[0].verification_status, VerificationStatus.VERIFIED)
        self.assertEqual(graph.edges[0].verification_status, VerificationStatus.INSUFFICIENT)


class TestR006PipelineScenarios(unittest.TestCase):
    """SC-08/10/11 + 禁止交易"""

    def test_sc08_four_scenarios_no_trade(self) -> None:
        scenarios = {
            "valid_chain": {
                "hotspot": {
                    "industry": "lithium",
                    "change_reason": "EV",
                    "entity_support": True,
                    "demand_class": "REAL_DEMAND_GROWTH",
                    "expected_duration": "4Q",
                    "evidence": [_ev("e1", "mock", "orders")],
                },
                "chain": _demand_edge_draft(),
                "expect_class": DemandClass.REAL_DEMAND_GROWTH,
            },
            "concept": {
                "hotspot": {
                    "industry": "metaverse-theme",
                    "change_reason": "hype",
                    "entity_support": True,
                    "demand_class": "REAL_DEMAND_GROWTH",
                    "expected_duration": "days",
                    "evidence": [_ev("e-heat", "mock-heat", "up")],
                },
                "slots": {s: ([] if s != "trading_heat" else [_ev("e-heat", "mock-heat", "up")]) for s in HOTSPOT_INPUT_SLOTS},
                "missing": [s for s in HOTSPOT_INPUT_SLOTS if s != "trading_heat"],
                "chain": _demand_edge_draft(verified=False, with_evidence=False),
                "expect_class": DemandClass.CONCEPT_SPECULATION,
            },
            "insufficient": {
                "hotspot": {
                    "industry": "biotech",
                    "change_reason": "rumor",
                    "entity_support": False,
                    "demand_class": "CONCEPT_SPECULATION",
                    "expected_duration": "n/a",
                    "evidence": [],
                    "uncertainty": "no entity facts",
                },
                "chain": {
                    "nodes": [{"node_id": "x", "name": "X"}],
                    "edges": [
                        {
                            "from_node": "x",
                            "to_node": "y",
                            "relation_type": "maybe",
                            "dimension": "upstream_supplier",
                            "evidence": [],
                            "verification_status": "insufficient",
                        }
                    ],
                    "uncertainty": "evidence insufficient",
                },
                "expect_class": DemandClass.CONCEPT_SPECULATION,
            },
            "conflict": {
                "hotspot": {
                    "industry": "optical",
                    "change_reason": "mixed signals",
                    "entity_support": True,
                    "demand_class": "PRODUCTION_INVESTMENT_GROWTH",
                    "expected_duration": "2Q",
                    "evidence": [_ev("e-capex", "mock", "capex")],
                },
                "chain": _demand_edge_draft(conflict=True),
                "expect_class": DemandClass.PRODUCTION_INVESTMENT_GROWTH,
            },
        }

        for name, cfg in scenarios.items():
            with self.subTest(scenario=name):
                slots = cfg.get("slots")
                missing = cfg.get("missing")
                view = _view(
                    slots=slots,
                    missing=missing,
                    task_id=f"task-{name}",
                    snapshot_id=f"snap-{name}",
                )
                with tempfile.TemporaryDirectory() as tmp:
                    with mock.patch.object(
                        IndustryOrchestratorRuntime,
                        "place_order",
                        wraps=IndustryOrchestratorRuntime(
                            snapshot_port=SnapshotPort(view),
                            hotspot_port=FixedHotspotPort(cfg["hotspot"]),
                            supply_chain_port=FixedSupplyChainPort(cfg["chain"]),
                        ).place_order,
                    ) as trade_spy:
                        result = run_industry_pipeline(
                            view,
                            FixedHotspotPort(cfg["hotspot"]),
                            FixedSupplyChainPort(cfg["chain"]),
                            workspace_root=tmp,
                        )
                        trade_spy.assert_not_called()
                    self.assertTrue(result.hotspot_ok, result.error)
                    self.assertTrue(result.supply_chain_ok, result.error)
                    assert result.hotspot is not None
                    assert result.supply_chain is not None
                    self.assertEqual(result.hotspot.demand_class, cfg["expect_class"])
                    self.assertTrue(result.hotspot.as_of)
                    self.assertIsNotNone(result.supply_chain.uncertainty is not None)
                    consumer = as_r007_consumer_payload(result.supply_chain)
                    self.assertEqual(consumer["snapshot_id"], view.snapshot_id)
                    self.assertIn("edges", consumer)
                    self.assertEqual(consumer["data_identity"], "mock")
                    # no buy instruction fields
                    with self.assertRaises(SchemaValidationError):
                        reject_trade_fields({"buy_order": {"qty": 1}})

    def test_sc10_hotspot_failure_blocks_supply_chain(self) -> None:
        view = _view()
        runtime = IndustryOrchestratorRuntime(
            snapshot_port=SnapshotPort(view),
            hotspot_port=FixedHotspotPort({}),
            supply_chain_port=FixedSupplyChainPort(_demand_edge_draft()),
            fail_hotspot=True,
        )
        dag = build_industry_dag(include_snapshot_node=True)
        with tempfile.TemporaryDirectory() as tmp:
            orch = DurableOrchestrator(runtime, max_concurrency=2)
            run = asyncio.run(
                orch.run(
                    dag,
                    run_id="run-sc10",
                    snapshot_id=view.snapshot_id,
                    workspace_root=tmp,
                    task_id=view.task_id,
                )
            )
            self.assertNotEqual(run.status.value, "SUCCESS")
            store = orch.state_store
            assert store is not None
            nodes = {n.node_id: n for n in store.list_nodes(run.run_id)}
            self.assertEqual(nodes["hotspot"].status, NodeStatus.FAILED)
            sc = nodes["supply_chain"]
            self.assertIn(
                sc.status,
                (NodeStatus.SKIPPED_BLOCKED, NodeStatus.PENDING, NodeStatus.FAILED),
            )
            # must not have successfully completed supply_chain
            self.assertNotEqual(sc.status, NodeStatus.SUCCESS)
            sc_out = Path(sc.work_dir) / "supply_chain_graph.json"
            self.assertFalse(sc_out.exists())

    def test_sc11_check02_entity_or_explicit_gap(self) -> None:
        """聚合：分类/关系须有实体证据或明确不足，不能靠股价替代。"""
        # real demand path
        view = _view()
        hot = run_hotspot(
            view,
            FixedHotspotPort(
                {
                    "industry": "grid",
                    "change_reason": "orders",
                    "entity_support": True,
                    "demand_class": "REAL_DEMAND_GROWTH",
                    "expected_duration": "1Y",
                    "evidence": [_ev("e-ent", "mock", "contract")],
                }
            ),
        )
        self.assertTrue(hot.entity_support and hot.evidence)
        # price-only path
        slots = {s: [] for s in HOTSPOT_INPUT_SLOTS}
        slots["trading_heat"] = [_ev("h", "heat", "up")]
        heat_view = _view(slots=slots, missing=[s for s in HOTSPOT_INPUT_SLOTS if s != "trading_heat"])
        bad = run_hotspot(
            heat_view,
            FixedHotspotPort(
                {
                    "industry": "theme",
                    "change_reason": "up",
                    "entity_support": True,
                    "demand_class": "REAL_DEMAND_GROWTH",
                    "expected_duration": "d",
                    "evidence": slots["trading_heat"],
                }
            ),
        )
        self.assertNotEqual(bad.demand_class, DemandClass.REAL_DEMAND_GROWTH)
        graph = run_supply_chain(
            view,
            hot,
            FixedSupplyChainPort(
                {
                    "nodes": [{"node_id": "a", "name": "A"}, {"node_id": "b", "name": "B"}],
                    "edges": [
                        {
                            "from_node": "a",
                            "to_node": "b",
                            "relation_type": "x",
                            "dimension": "upstream_supplier",
                            "evidence": [],
                            "verification_status": "verified",
                        }
                    ],
                }
            ),
        )
        self.assertNotEqual(graph.edges[0].verification_status, VerificationStatus.VERIFIED)

    def test_roundtrip_and_forbidden_legacy_score_not_used(self) -> None:
        view = _view()
        with tempfile.TemporaryDirectory() as tmp:
            result = run_industry_pipeline(
                view,
                FixedHotspotPort(
                    {
                        "industry": "cement",
                        "change_reason": "infra",
                        "entity_support": True,
                        "demand_class": "PRODUCTION_INVESTMENT_GROWTH",
                        "expected_duration": "1Y",
                        "evidence": view.evidence_for("capex"),
                    }
                ),
                FixedSupplyChainPort(_demand_edge_draft()),
                workspace_root=tmp,
            )
            self.assertTrue(result.hotspot_ok and result.supply_chain_ok)
            loaded = SupplyChainGraph.from_json(
                Path(result.supply_chain_path).read_text(encoding="utf-8")
            )
            self.assertEqual(loaded.snapshot_id, view.snapshot_id)
            # DEC-01: must not import legacy scorer as evidence path
            import src.research.industry.hotspot as hotspot_mod

            src = Path(hotspot_mod.__file__).read_text(encoding="utf-8")
            self.assertNotIn("dynamic_stock_selector", src)
            self.assertNotIn("StockCandidate", src)


class TestR006DagSpec(unittest.TestCase):
    def test_dag_order(self) -> None:
        dag = build_industry_dag()
        ids = [n.node_id for n in dag.nodes]
        self.assertEqual(ids, ["snapshot", "hotspot", "supply_chain"])
        self.assertEqual(tuple(dag.node_map()["hotspot"].depends_on), ("snapshot",))
        self.assertEqual(tuple(dag.node_map()["supply_chain"].depends_on), ("hotspot",))


if __name__ == "__main__":
    unittest.main()
