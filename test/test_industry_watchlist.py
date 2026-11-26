# -*- coding: utf-8 -*-
"""
R-007 公司研究、反证与长期跟踪池定向测试（SC-01～17；Mock）。

不联网、不付费、不写真实 hold_stock、不调用买入。
"""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, Mapping
from unittest import mock

from src.research.contracts import IndustryRole, StockCandidate
from src.research.industry import (
    COMPANY_DIMENSIONS,
    SKEPTIC_CLUE_KEYS,
    AssociationStrength,
    CompanyResearch,
    IndustryWatchlistWorkflow,
    SkepticReview,
    ThesisBuilder,
    ThesisStatus,
    WatchlistCapacityError,
    WatchlistRepository,
    WatchlistValidationError,
    as_r007_consumer_payload,
    make_idempotency_key,
    reject_trade_fields,
)
from src.research.industry.models import SupplyChainEdge, SupplyChainGraph, SupplyChainNode
from src.research.contracts.validation import SchemaValidationError


def _chain(industry: str = "lithium-battery") -> SupplyChainGraph:
    return SupplyChainGraph(
        task_id="t-chain",
        as_of="2026-11-16T15:00:00+08:00",
        snapshot_id="snap-r007-1",
        hotspot_ref="hotspot.json",
        industry=industry,
        nodes=(
            SupplyChainNode("up", "Cathode", "upstream"),
            SupplyChainNode("mid", "Cell", "producer"),
        ),
        edges=(
            SupplyChainEdge(
                from_node="up",
                to_node="mid",
                relation_type="supplies",
                dimension="upstream_supplier",
                evidence=[{"evidence_id": "e-edge", "source": "mock", "as_of_or_available_at": "2026-11-10"}],
                verification_status=__import__(
                    "src.research.industry.constants", fromlist=["VerificationStatus"]
                ).VerificationStatus.VERIFIED,
            ),
        ),
        dimensions_coverage={"upstream_supplier": "covered"},
        uncertainty="fixture",
        data_identity="mock",
    )


def _entity_dims(**extra: Any) -> Dict[str, Any]:
    base = {
        "main_business_link": {
            "value": "cathode materials",
            "entity_fact": True,
            "evidence_refs": ["ev-main"],
        },
        "revenue_share": {
            "value": 0.42,
            "entity_fact": True,
            "evidence_refs": ["ev-rev"],
        },
        "orders_customers": {
            "value": "OEM-A/B",
            "entity_fact": True,
            "evidence_refs": ["ev-ord"],
        },
        "market_share": {"value": 0.12, "entity_fact": True, "evidence_refs": ["ev-share"]},
        "financial_quality": {"value": "stable", "entity_fact": True, "evidence_refs": ["ev-fin"]},
        "capacity_utilization": {"value": 0.8, "entity_fact": True, "evidence_refs": ["ev-cap"]},
        "growth_elasticity": {"value": "high", "entity_fact": True, "evidence_refs": ["ev-gr"]},
        "valuation": {"value": "mid", "evidence_refs": ["ev-val"]},
        "market_attention": {"value": "high", "evidence_refs": ["ev-attn"]},
    }
    base.update(extra)
    return base


class MapEvidencePort:
    def __init__(self, mapping: Mapping[str, Mapping[str, Any]] | None = None) -> None:
        self.mapping = dict(mapping or {})

    def get_company_evidence(self, symbol: str, *, snapshot_id: str) -> Mapping[str, Any]:
        return dict(self.mapping.get(symbol) or {})


class FixedSkepticPort:
    def __init__(self, draft: Mapping[str, Any] | None = None) -> None:
        self.draft = dict(draft or {})

    def draft_skeptic(self, candidate: Any, *, snapshot_id: str) -> Mapping[str, Any]:
        if self.draft:
            return dict(self.draft)
        # 默认：覆盖七类线索，部分有内容形成分歧
        clues = {k: {"status": "not_found"} for k in SKEPTIC_CLUE_KEYS}
        clues["market_priced_in"] = {
            "status": "observed",
            "summary": "valuation already reflects optimistic demand",
        }
        clues["weak_association"] = {
            "status": "observed",
            "summary": "partial revenue exposure only",
        }
        return {
            "clues": clues,
            "counter_evidence": [
                {
                    "evidence_id": "ce-1",
                    "source": "mock-skeptic",
                    "as_of_or_available_at": "2026-11-16",
                    "summary": "peer capacity ramp",
                }
            ],
            "disagreements": ["company bullish vs priced-in risk"],
            "search_scope": "orders,capacity,peers,pricing,association",
        }


class EmptyAdverseSkepticPort(FixedSkepticPort):
    def draft_skeptic(self, candidate: Any, *, snapshot_id: str) -> Mapping[str, Any]:
        return {
            "clues": {k: {"status": "not_found"} for k in SKEPTIC_CLUE_KEYS},
            "counter_evidence": [],
            "disagreements": [],
            "search_scope": "full-fixture-scope",
        }


def _strong_symbol(code: str = "300750.SZ", industry: str = "lithium-battery") -> dict:
    return {
        "stock_code": code,
        "industry": industry,
        "roles": [
            {"role": "PRODUCER", "evidence_refs": ["ev-main"]},
            {"role": "DOWNSTREAM_CUSTOMER", "evidence_refs": ["ev-ord"]},
        ],
        "dimensions": _entity_dims(),
        "evidence_refs": ["ev-main", "ev-ord"],
        "logic": "cell producer with OEM orders",
        "association_strength": "STRONG",
    }


class TestCompanyResearch(unittest.TestCase):
    """SC-01～04"""

    def test_sc01_dimension_coverage(self) -> None:
        research = CompanyResearch(MapEvidencePort())
        out = research.run(
            _chain(),
            symbols=[_strong_symbol()],
            snapshot_id="snap-r007-1",
            as_of="2026-11-16T15:00:00+08:00",
        )
        self.assertEqual(len(out), 1)
        cand = out[0]
        for key in COMPANY_DIMENSIONS:
            self.assertIn(key, cand.dimensions)
        self.assertEqual(cand.association_strength, AssociationStrength.STRONG)
        self.assertFalse(cand.name_match_only)

    def test_sc02_name_only_not_strong(self) -> None:
        research = CompanyResearch(MapEvidencePort())
        out = research.run(
            _chain(),
            symbols=[
                {
                    "stock_code": "600000.SH",
                    "industry": "lithium-battery",
                    "name_match_only": True,
                    "roles": [{"role": "MIXED", "evidence_refs": ["name-tag"]}],
                    "dimensions": {
                        "main_business_link": {
                            "value": "name contains lithium",
                            "evidence_refs": ["name-tag"],
                        }
                    },
                    "evidence_refs": ["name-tag"],
                    "logic": "name keyword only",
                }
            ],
            snapshot_id="snap-r007-1",
            as_of="2026-11-16",
        )
        self.assertEqual(out[0].association_strength, AssociationStrength.INSUFFICIENT)
        self.assertNotEqual(out[0].association_strength, AssociationStrength.STRONG)

    def test_sc03_overlapping_roles(self) -> None:
        research = CompanyResearch(MapEvidencePort())
        cand = research.run(
            _chain(),
            symbols=[_strong_symbol()],
            snapshot_id="snap-r007-1",
            as_of="2026-11-16",
        )[0]
        roles = cand.role_enums()
        self.assertGreaterEqual(len(roles), 2)
        self.assertIn(IndustryRole.PRODUCER, roles)
        self.assertIn(IndustryRole.DOWNSTREAM_CUSTOMER, roles)
        for re in cand.roles:
            self.assertTrue(re.evidence_refs)

    def test_sc04_illegal_role_rejected(self) -> None:
        research = CompanyResearch(MapEvidencePort())
        with self.assertRaises(ValueError):
            research.run(
                _chain(),
                symbols=[
                    {
                        "stock_code": "000001.SZ",
                        "roles": [{"role": "UNKNOWN", "evidence_refs": ["x"]}],
                        "dimensions": _entity_dims(),
                        "evidence_refs": ["x"],
                    }
                ],
                snapshot_id="snap-r007-1",
                as_of="2026-11-16",
            )


class TestSkepticAndThesis(unittest.TestCase):
    """SC-05～08"""

    def _cand(self):
        return CompanyResearch(MapEvidencePort()).run(
            _chain(),
            symbols=[_strong_symbol()],
            snapshot_id="snap-r007-1",
            as_of="2026-11-16T15:00:00+08:00",
        )[0]

    def test_sc05_skeptic_covers_seven_clues(self) -> None:
        cand = self._cand()
        reports = SkepticReview(FixedSkepticPort()).run([cand], snapshot_id="snap-r007-1")
        self.assertEqual(len(reports), 1)
        rep = reports[0]
        for key in SKEPTIC_CLUE_KEYS:
            self.assertIn(key, rep.clues)
        self.assertTrue(rep.independent)
        self.assertTrue(rep.search_scope)
        # 与 company 对象分离
        self.assertNotEqual(id(rep), id(cand))

    def test_sc06_disagreement_preserved(self) -> None:
        cand = self._cand()
        sk = SkepticReview(FixedSkepticPort()).run([cand], snapshot_id="snap-r007-1")[0]
        bundle = ThesisBuilder().merge(cand, sk, horizon_trading_days=90)
        self.assertTrue(bundle.candidate.logic)
        self.assertTrue(bundle.candidate.counter_evidence)
        self.assertTrue(bundle.disagreements)
        # 投资逻辑与反面证据并存
        self.assertTrue(bundle.thesis.evidence)
        self.assertTrue(bundle.thesis.counter_evidence)

    def test_sc07_long_horizon_fields(self) -> None:
        cand = self._cand()
        sk = SkepticReview(EmptyAdverseSkepticPort()).run(
            [cand], snapshot_id="snap-r007-1"
        )[0]
        bundle = ThesisBuilder().merge(cand, sk, horizon_trading_days=60)
        c = bundle.candidate.to_dict()
        required = [
            "stock_code",
            "industry",
            "roles",
            "logic",
            "evidence",
            "counter_evidence",
            "catalysts",
            "realization_window",
            "invalidation_conditions",
            "researched_at",
            "status",
        ]
        for key in required:
            self.assertIn(key, c)
            self.assertTrue(c[key] is not None)
        self.assertGreaterEqual(bundle.horizon_trading_days, 30)
        self.assertLessEqual(bundle.horizon_trading_days, 120)
        # CAP-01 roundtrip
        again = StockCandidate.from_json(bundle.candidate.to_json())
        self.assertEqual(again.stock_code, cand.stock_code)

    def test_sc07_horizon_out_of_range(self) -> None:
        cand = self._cand()
        sk = SkepticReview(EmptyAdverseSkepticPort()).run(
            [cand], snapshot_id="snap-r007-1"
        )[0]
        with self.assertRaises(WatchlistValidationError):
            ThesisBuilder().merge(cand, sk, horizon_trading_days=10)

    def test_sc08_invalidation_readable(self) -> None:
        cand = self._cand()
        sk = SkepticReview(EmptyAdverseSkepticPort()).run(
            [cand], snapshot_id="snap-r007-1"
        )[0]
        bundle = ThesisBuilder().merge(cand, sk, horizon_trading_days=45)
        invalidated = ThesisBuilder().mark_invalidated(
            bundle, reason="orders_unfulfilled sustained"
        )
        self.assertEqual(invalidated.thesis.status, ThesisStatus.INVALIDATED.value)
        self.assertIn("orders_unfulfilled sustained", invalidated.thesis.invalidation_conditions)


class TestWatchlistRepository(unittest.TestCase):
    """SC-09～12"""

    def _bundle(self, code: str = "300750.SZ"):
        cand = CompanyResearch(MapEvidencePort()).run(
            _chain(),
            symbols=[_strong_symbol(code)],
            snapshot_id="snap-r007-1",
            as_of="2026-11-16",
        )[0]
        sk = SkepticReview(EmptyAdverseSkepticPort()).run(
            [cand], snapshot_id="snap-r007-1"
        )[0]
        return ThesisBuilder().merge(cand, sk, horizon_trading_days=60)

    def test_sc09_first_upsert(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = WatchlistRepository(tmp, max_size=10)
            m = repo.upsert(self._bundle())
            self.assertEqual(repo.count(), 1)
            self.assertTrue(repo.path().exists())
            self.assertIn("v2_watchlist", str(repo.path()))
            self.assertEqual(m.stock_code, "300750.SZ")

    def test_sc10_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = WatchlistRepository(tmp, max_size=10)
            b = self._bundle()
            repo.upsert(b)
            repo.upsert(b)
            self.assertEqual(repo.count(), 1)
            key = make_idempotency_key(b.candidate.stock_code, b.thesis.thesis_id)
            self.assertIsNotNone(repo.get(key))

    def test_sc11_capacity_reject(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = WatchlistRepository(tmp, max_size=1)
            repo.upsert(self._bundle("300750.SZ"))
            with self.assertRaises(WatchlistCapacityError):
                repo.upsert(self._bundle("002594.SZ"))
            self.assertEqual(repo.count(), 1)

    def test_sc12_hold_stock_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            hold = Path(tmp) / "hold_stock.json"
            hold.write_text(json.dumps({"stocks": ["600519.SH"]}), encoding="utf-8")
            before = hashlib.sha256(hold.read_bytes()).hexdigest()
            repo = WatchlistRepository(Path(tmp) / "v2_root", max_size=5)
            with mock.patch(
                "src.stock.stock_selection_manager.StockSelectionManager.migrate_to_hold_stock",
                create=True,
            ) as migrate_spy:
                # 即使符号存在也不应被本模块调用
                repo.upsert(self._bundle())
                migrate_spy.assert_not_called()
            after = hashlib.sha256(hold.read_bytes()).hexdigest()
            self.assertEqual(before, after)
            with self.assertRaises(SchemaValidationError):
                reject_trade_fields({"buy_order": {"qty": 100}})


class TestWorkflowAutomation(unittest.TestCase):
    """SC-13～17 + mandatory"""

    def _workflow(self, tmp: str, *, max_size: int = 20) -> IndustryWatchlistWorkflow:
        return IndustryWatchlistWorkflow(
            company_research=CompanyResearch(MapEvidencePort()),
            skeptic_review=SkepticReview(FixedSkepticPort()),
            thesis_builder=ThesisBuilder(),
            repository=WatchlistRepository(tmp, max_size=max_size),
        )

    def test_sc13_weak_association_automation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wf = self._workflow(tmp)
            result = wf.run(
                _chain(),
                symbols=[
                    {
                        "stock_code": "600000.SH",
                        "name_match_only": True,
                        "roles": [{"role": "MIXED", "evidence_refs": ["n"]}],
                        "dimensions": {
                            "main_business_link": {
                                "value": "keyword",
                                "evidence_refs": ["n"],
                            }
                        },
                        "evidence_refs": ["n"],
                    }
                ],
                snapshot_id="snap-r007-1",
                as_of="2026-11-16",
                data_identity="mock",
            )
            self.assertEqual(len(result.members), 0)
            self.assertTrue(result.skipped)
            self.assertEqual(
                result.candidates[0].association_strength,
                AssociationStrength.INSUFFICIENT,
            )

    def test_sc14_counter_evidence_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wf = self._workflow(tmp)
            result = wf.run(
                _chain(),
                symbols=[_strong_symbol()],
                snapshot_id="snap-r007-1",
                as_of="2026-11-16",
            )
            self.assertTrue(result.bundles)
            self.assertTrue(result.bundles[0].candidate.counter_evidence)
            self.assertTrue(result.bundles[0].disagreements)

    def test_sc15_missing_edge_evidence_uncertainty(self) -> None:
        chain = SupplyChainGraph(
            task_id="t",
            as_of="2026-11-16",
            snapshot_id="snap-miss",
            hotspot_ref="h",
            industry="optical",
            nodes=(SupplyChainNode("a", "A"), SupplyChainNode("b", "B")),
            edges=(
                SupplyChainEdge(
                    from_node="a",
                    to_node="b",
                    relation_type="maybe",
                    evidence=[],
                    verification_status=__import__(
                        "src.research.industry.constants", fromlist=["VerificationStatus"]
                    ).VerificationStatus.INSUFFICIENT,
                ),
            ),
            uncertainty="edge evidence missing",
            missing_information=["dimension:upstream_supplier"],
            data_identity="mock",
        )
        payload = as_r007_consumer_payload(chain)
        self.assertEqual(payload["data_identity"], "mock")
        self.assertTrue(payload.get("uncertainty") or payload.get("missing_information"))
        # 弱证据公司不应伪造强关联
        with tempfile.TemporaryDirectory() as tmp:
            wf = self._workflow(tmp)
            result = wf.run(
                chain,
                symbols=[
                    {
                        "stock_code": "000002.SZ",
                        "name_match_only": True,
                        "roles": [{"role": "MIXED", "evidence_refs": ["x"]}],
                        "evidence_refs": ["x"],
                    }
                ],
                snapshot_id="snap-miss",
                as_of="2026-11-16",
            )
            self.assertEqual(len(result.members), 0)

    def test_sc16_repeat_pool_automation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wf = self._workflow(tmp)
            args = dict(
                chain=_chain(),
                symbols=[_strong_symbol()],
                snapshot_id="snap-r007-1",
                as_of="2026-11-16",
            )
            wf.run(**args)
            wf.run(**args)
            self.assertEqual(wf.repository.count(), 1)

    def test_sc17_e2e_mock_flow(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wf = self._workflow(tmp)
            result = wf.run(
                _chain(),
                symbols=[_strong_symbol()],
                snapshot_id="snap-r007-1",
                as_of="2026-11-16T15:00:00+08:00",
                data_identity="mock",
            )
            self.assertEqual(result.data_identity, "mock")
            self.assertEqual(len(result.members), 1)
            member = result.members[0]
            self.assertEqual(member.snapshot_id, "snap-r007-1")
            self.assertTrue(member.candidate.get("roles"))
            self.assertTrue(member.thesis.get("invalidation_conditions"))
            # 可供 R-008 消费的引用
            self.assertTrue(member.thesis_id)
            # 无买入字段
            reject_trade_fields(result.to_dict())

    def test_legacy_import_isolation(self) -> None:
        import src.research.industry.company_research as cr
        import src.research.industry.watchlist_repository as wr

        for mod in (cr, wr):
            src = Path(mod.__file__).read_text(encoding="utf-8")
            self.assertNotIn("dynamic_stock_selector", src)
            self.assertNotIn("migrate_to_hold_stock", src)

    def test_v2_stock_candidate_not_legacy(self) -> None:
        from src.research.contracts import StockCandidate as V2

        cand = CompanyResearch(MapEvidencePort()).run(
            _chain(),
            symbols=[_strong_symbol()],
            snapshot_id="snap-r007-1",
            as_of="2026-11-16",
        )[0]
        sk = SkepticReview(EmptyAdverseSkepticPort()).run(
            [cand], snapshot_id="snap-r007-1"
        )[0]
        bundle = ThesisBuilder().merge(cand, sk)
        self.assertEqual(bundle.candidate.schema, "research.stock_candidate.v1")
        self.assertIsInstance(bundle.candidate, V2)


if __name__ == "__main__":
    unittest.main()
