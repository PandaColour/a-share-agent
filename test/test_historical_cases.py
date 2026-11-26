# -*- coding: utf-8 -*-
"""R-011 真实历史相似案例检索 — SC-01～13 定向 unittest（Mock/fixture）。"""

from __future__ import annotations

import hashlib
import math
import shutil
import statistics
import tempfile
import unittest
from pathlib import Path

from src.research.contracts import (
    DEFAULT_FEATURE_VERSION,
    DEFAULT_STATS_VERSION,
    FEATURE_MISSING,
    FeatureDimension,
    FeatureVector,
    HistoricalCase,
    HistoryStatsPort,
)
from src.research.contracts.constants import FORBIDDEN_COMPOSITE_SCORE_FIELDS
from src.research.history import (
    DefaultHistoryStatsPort,
    HistoricalCaseStore,
    HistoryEdgeAdapter,
    HistoryFeatureBuilder,
    PriceBarSeries,
    SimilaritySearch,
    StoreRejectError,
)
from src.research.history.constants import (
    ADVANTAGE_REASON_DEFERRED,
    ADVANTAGE_REASON_INSUFFICIENT,
    ADVANTAGE_REASON_MOCK_ONLY,
    DIM_DRAWDOWN,
    DIM_INDUSTRY_STATE,
    DIM_MARKET_STATE,
    DIM_RELATIVE_VOLUME,
    DIM_RETURN_20D,
    DIM_VOLATILITY_20D,
    SEARCH_STATUS_ERROR,
    SEARCH_STATUS_INSUFFICIENT,
    SEARCH_STATUS_OK,
)


def _gs01_bars() -> PriceBarSeries:
    """金样 GS-01：D0…D20；close 100×20 + 110；volume 1000×20 + 2000。"""
    dates = tuple(f"2024-01-{i:02d}" for i in range(1, 22))
    close = tuple([100.0] * 20 + [110.0])
    volume = tuple([1000.0] * 20 + [2000.0])
    return PriceBarSeries(dates=dates, close=close, volume=volume)


def _make_features(
    symbol: str,
    as_of: str,
    *,
    ret: float = 0.1,
    vol: float = 0.35,
    rel_vol: float = 1.5,
    drawdown: float = 0.0,
    feature_version: str = DEFAULT_FEATURE_VERSION,
) -> FeatureVector:
    def dim(name: str, value: float) -> FeatureDimension:
        return FeatureDimension(
            name=name,
            value=value,
            source_ref=f"fixture:{symbol}",
            available_at=as_of,
        )

    return FeatureVector(
        symbol=symbol,
        as_of=as_of,
        feature_version=feature_version,
        dimensions={
            DIM_RETURN_20D: dim(DIM_RETURN_20D, ret),
            DIM_VOLATILITY_20D: dim(DIM_VOLATILITY_20D, vol),
            DIM_RELATIVE_VOLUME: dim(DIM_RELATIVE_VOLUME, rel_vol),
            DIM_DRAWDOWN: dim(DIM_DRAWDOWN, drawdown),
            DIM_INDUSTRY_STATE: FeatureDimension(
                name=DIM_INDUSTRY_STATE,
                value=FEATURE_MISSING,
                source_ref=f"fixture:{symbol}",
                available_at=as_of,
            ),
            DIM_MARKET_STATE: FeatureDimension(
                name=DIM_MARKET_STATE,
                value=FEATURE_MISSING,
                source_ref=f"fixture:{symbol}",
                available_at=as_of,
            ),
        },
    )


def _case(
    case_id: str,
    *,
    event_time: str,
    is_mock: bool = False,
    source_ref: str = "fixture:real",
    features: FeatureVector | None = None,
    symbol: str = "000001.SZ",
) -> HistoricalCase:
    feats = features or _make_features(symbol, event_time)
    return HistoricalCase(
        case_id=case_id,
        symbol=symbol,
        event_time=event_time,
        source_ref=source_ref if not is_mock else (source_ref or "mock:fixture"),
        is_mock=is_mock,
        features=feats,
    )


class TestHistoricalCasesSC01Features(unittest.TestCase):
    """SC-01 金样特征。"""

    def test_sc01_gs01_gold_features(self) -> None:
        bars = _gs01_bars()
        as_of = bars.dates[-1]
        builder = HistoryFeatureBuilder()
        fv = builder.build(
            symbol="000001.SZ",
            as_of=as_of,
            bars=bars,
            snapshot_id="snap-gs01",
            source_ref="fixture:gs01",
        )
        self.assertEqual(fv.feature_version, "histfeat-0.1.0")
        ret = fv.get(DIM_RETURN_20D)
        assert ret is not None
        self.assertAlmostEqual(float(ret.value), 0.1, places=10)
        self.assertLessEqual(ret.available_at, as_of)
        self.assertTrue(ret.source_ref)

        rel = fv.get(DIM_RELATIVE_VOLUME)
        assert rel is not None
        self.assertAlmostEqual(float(rel.value), 40.0 / 21.0, places=10)

        # 独立复算对照 DEC-11-04
        closes = list(bars.close)
        rets = [closes[i] / closes[i - 1] - 1.0 for i in range(1, 21)]
        expected_vol = statistics.stdev(rets) * math.sqrt(252.0)
        self.assertAlmostEqual(expected_vol, 0.354964786985977, places=10)

        vol = fv.get(DIM_VOLATILITY_20D)
        assert vol is not None
        self.assertAlmostEqual(float(vol.value), 0.354964786985977, places=10)
        self.assertLessEqual(abs(float(vol.value) - expected_vol), 1e-12)

        dd = fv.get(DIM_DRAWDOWN)
        assert dd is not None
        self.assertAlmostEqual(float(dd.value), 0.0, places=10)

        self.assertEqual(fv.get(DIM_INDUSTRY_STATE).value, FEATURE_MISSING)
        self.assertEqual(fv.get(DIM_MARKET_STATE).value, FEATURE_MISSING)


class TestHistoricalCasesSC02AsOf(unittest.TestCase):
    """SC-02 as_of 过滤。"""

    def test_sc02_as_of_filter(self) -> None:
        store = HistoricalCaseStore()
        store.upsert(
            _case("A", event_time="2024-01-10", source_ref="real:A")
        )
        store.upsert(
            _case("B", event_time="2024-02-01", source_ref="real:B")
        )
        as_of = "2024-01-15"
        target = _make_features("000001.SZ", as_of)
        search = SimilaritySearch(store, min_samples_required=1)
        result = search.query(target_features=target, symbol="000001.SZ", as_of=as_of)
        ids = {h.case_id for h in result.cases}
        self.assertIn("A", ids)
        self.assertNotIn("B", ids)
        hit_a = next(h for h in result.cases if h.case_id == "A")
        self.assertTrue(hit_a.source_ref)


class TestHistoricalCasesSC03Mock(unittest.TestCase):
    """SC-03 Mock 不可作真实优势。"""

    def test_sc03_mock_not_real_advantage(self) -> None:
        store = HistoricalCaseStore()
        as_of = "2024-06-01"
        for i in range(5):
            store.upsert(
                _case(
                    f"M{i}",
                    event_time=f"2024-05-{i+1:02d}",
                    is_mock=True,
                    source_ref=f"mock:{i}",
                )
            )
        target = _make_features("000001.SZ", as_of)
        search = SimilaritySearch(store, min_samples_required=5)
        result = search.query(target_features=target, as_of=as_of, symbol="000001.SZ")
        self.assertEqual(result.status, SEARCH_STATUS_INSUFFICIENT)
        self.assertTrue(all(h.is_mock for h in result.cases))

        port: HistoryStatsPort = DefaultHistoryStatsPort(store, search)
        evidence = port.get_evidence(
            symbol="000001.SZ",
            as_of=as_of,
            context={"target_features": target},
        )
        self.assertIs(evidence.advantage_proven, False)
        self.assertIn(
            evidence.advantage_reason,
            {ADVANTAGE_REASON_MOCK_ONLY, ADVANTAGE_REASON_INSUFFICIENT},
        )


class TestHistoricalCasesSC04Reject(unittest.TestCase):
    """SC-04 拒绝编造入库。"""

    def test_sc04_reject_fabricated(self) -> None:
        store = HistoricalCaseStore()
        bad = _case("X", event_time="2024-01-01", source_ref="")
        with self.assertRaises(StoreRejectError) as ctx:
            store.upsert(bad)
        self.assertEqual(store.count(), 0)
        self.assertIn("missing_source_ref", str(ctx.exception))


class TestHistoricalCasesSC05Insufficient(unittest.TestCase):
    """SC-05 样本不足。"""

    def test_sc05_insufficient_samples(self) -> None:
        store = HistoricalCaseStore()
        as_of = "2024-06-01"
        for i in range(3):
            store.upsert(
                _case(f"R{i}", event_time=f"2024-05-{i+1:02d}", source_ref=f"real:{i}")
            )
        target = _make_features("000001.SZ", as_of)
        search = SimilaritySearch(store, min_samples_required=5)
        result = search.query(target_features=target, as_of=as_of, symbol="000001.SZ")
        self.assertEqual(result.status, SEARCH_STATUS_INSUFFICIENT)
        self.assertEqual(result.sample_size, 3)
        port = DefaultHistoryStatsPort(store, search)
        ev = port.get_evidence(
            symbol="000001.SZ", as_of=as_of, context={"target_features": target}
        )
        self.assertIs(ev.advantage_proven, False)
        self.assertEqual(ev.advantage_reason, ADVANTAGE_REASON_INSUFFICIENT)


class TestHistoricalCasesSC06Sufficient(unittest.TestCase):
    """SC-06 充足样本可解释命中。"""

    def test_sc06_ok_with_explanation(self) -> None:
        store = HistoricalCaseStore()
        as_of = "2024-06-30"
        for i in range(5):
            store.upsert(
                _case(
                    f"R{i}",
                    event_time=f"2024-06-{i+1:02d}",
                    source_ref=f"real:{i}",
                    features=_make_features(
                        "000001.SZ",
                        f"2024-06-{i+1:02d}",
                        ret=0.1 + i * 0.01,
                        vol=0.3 + i * 0.01,
                    ),
                )
            )
        target = _make_features("000001.SZ", as_of, ret=0.11, vol=0.31)
        search = SimilaritySearch(store, min_samples_required=5)
        result = search.query(target_features=target, as_of=as_of, symbol="000001.SZ")
        self.assertEqual(result.status, SEARCH_STATUS_OK)
        self.assertGreaterEqual(len(result.cases), 1)
        hit = result.cases[0]
        self.assertIn("dimension_contributions", hit.explanation)
        self.assertIn("source_ref", hit.explanation)
        self.assertGreater(hit.similarity, 0.0)


class TestHistoricalCasesSC07Automation(unittest.TestCase):
    """SC-07 四类自动化可判定（本文件收集即证明）。"""

    def test_sc07_four_categories_present(self) -> None:
        # 匹配 / 边界 / 不足 / Mock 分离 — 由本套件其他用例覆盖；此处作收集锚点
        self.assertTrue(hasattr(TestHistoricalCasesSC01Features, "test_sc01_gs01_gold_features"))
        self.assertTrue(hasattr(TestHistoricalCasesSC02AsOf, "test_sc02_as_of_filter"))
        self.assertTrue(hasattr(TestHistoricalCasesSC05Insufficient, "test_sc05_insufficient_samples"))
        self.assertTrue(hasattr(TestHistoricalCasesSC03Mock, "test_sc03_mock_not_real_advantage"))


class TestHistoricalCasesSC08Versions(unittest.TestCase):
    """SC-08 版本传递。"""

    def test_sc08_version_passthrough(self) -> None:
        store = HistoricalCaseStore()
        as_of = "2024-06-30"
        for i in range(5):
            store.upsert(
                _case(f"R{i}", event_time=f"2024-06-{i+1:02d}", source_ref=f"real:{i}")
            )
        target = _make_features("000001.SZ", as_of)
        port = DefaultHistoryStatsPort(store)
        ev = port.get_evidence(
            symbol="000001.SZ", as_of=as_of, context={"target_features": target}
        )
        self.assertEqual(ev.feature_version, DEFAULT_FEATURE_VERSION)
        self.assertEqual(ev.stats_version, DEFAULT_STATS_VERSION)


class TestHistoricalCasesSC09NoProfitProb(unittest.TestCase):
    """SC-09 相似度不作盈利概率。"""

    def test_sc09_no_profit_probability_field(self) -> None:
        store = HistoricalCaseStore()
        as_of = "2024-06-30"
        for i in range(5):
            store.upsert(
                _case(f"R{i}", event_time=f"2024-06-{i+1:02d}", source_ref=f"real:{i}")
            )
        target = _make_features("000001.SZ", as_of)
        result = SimilaritySearch(store).query(
            target_features=target, as_of=as_of, symbol="000001.SZ"
        )
        plain = result.to_dict()
        self.assertNotIn("profit_probability", plain)
        for hit in result.cases:
            self.assertNotIn("profit_probability", hit.to_dict())
            self.assertNotIn("profit_probability", hit.explanation)
            note = hit.explanation.get("note", "")
            self.assertIn("not_profit", note)
        for forbidden in FORBIDDEN_COMPOSITE_SCORE_FIELDS:
            self.assertNotIn(forbidden, plain)


class TestHistoricalCasesSC10NoAdvantageInsufficient(unittest.TestCase):
    """SC-10 不足样本无优势。"""

    def test_sc10_insufficient_edge_adapter(self) -> None:
        store = HistoricalCaseStore()
        as_of = "2024-06-01"
        store.upsert(_case("R0", event_time="2024-05-01", source_ref="real:0"))
        port = DefaultHistoryStatsPort(store)
        adapter = HistoryEdgeAdapter(port)
        edge = adapter.evaluate(stock_code="000001.SZ", as_of=as_of)
        self.assertIs(edge.advantage_proven, False)
        self.assertEqual(edge.reason, ADVANTAGE_REASON_INSUFFICIENT)


class TestHistoricalCasesSC11NoLegacyOverwrite(unittest.TestCase):
    """SC-11 不破坏旧回测库。"""

    def test_sc11_independent_store_path(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="r011_hist_"))
        try:
            legacy = tmp / "backtest"
            legacy.mkdir()
            legacy_db = legacy / "backtest.db"
            legacy_db.write_text("LEGACY_MARKER", encoding="utf-8")
            before = hashlib.sha256(legacy_db.read_bytes()).hexdigest()

            v2_db = tmp / "research_history" / "cases.db"
            store = HistoricalCaseStore(v2_db)
            store.upsert(
                _case("R0", event_time="2024-05-01", source_ref="real:0")
            )
            self.assertTrue(v2_db.exists())
            after = hashlib.sha256(legacy_db.read_bytes()).hexdigest()
            self.assertEqual(before, after)
            self.assertEqual(legacy_db.read_text(encoding="utf-8"), "LEGACY_MARKER")

            with self.assertRaises(ValueError):
                HistoricalCaseStore(legacy_db)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestHistoricalCasesSC12Contract(unittest.TestCase):
    """SC-12 缺必填入参。"""

    def test_sc12_missing_as_of(self) -> None:
        store = HistoricalCaseStore()
        target = _make_features("000001.SZ", "2024-01-01")
        result = SimilaritySearch(store).query(
            target_features=target, symbol="000001.SZ", as_of=None
        )
        self.assertEqual(result.status, SEARCH_STATUS_ERROR)
        self.assertIn("as_of", result.error)

    def test_sc12_missing_symbol_and_features(self) -> None:
        store = HistoricalCaseStore()
        result = SimilaritySearch(store).query(as_of="2024-01-01")
        self.assertEqual(result.status, SEARCH_STATUS_ERROR)
        self.assertIn("missing_required_field", result.error)


class TestHistoricalCasesSC13NoAdvantageWhenSufficient(unittest.TestCase):
    """SC-13 充足真实命中仍无优势证明。"""

    def test_sc13_deferred_to_r012(self) -> None:
        store = HistoricalCaseStore()
        as_of = "2024-06-30"
        for i in range(5):
            store.upsert(
                _case(f"R{i}", event_time=f"2024-06-{i+1:02d}", source_ref=f"real:{i}")
            )
        target = _make_features("000001.SZ", as_of)
        port = DefaultHistoryStatsPort(store)
        ev = port.get_evidence(
            symbol="000001.SZ", as_of=as_of, context={"target_features": target}
        )
        self.assertEqual(ev.status, SEARCH_STATUS_OK)
        self.assertGreaterEqual(ev.sample_size, 5)
        self.assertTrue(ev.case_ids)
        self.assertIs(ev.advantage_proven, False)
        self.assertEqual(ev.advantage_reason, ADVANTAGE_REASON_DEFERRED)

        edge = HistoryEdgeAdapter(port).evaluate(
            stock_code="000001.SZ",
            as_of=as_of,
            context={"target_features": target},
        )
        self.assertIs(edge.advantage_proven, False)


class TestHistoricalCasesSerialization(unittest.TestCase):
    """类型往返（契约层）。"""

    def test_feature_vector_roundtrip(self) -> None:
        fv = _make_features("000001.SZ", "2024-01-21")
        restored = FeatureVector.from_json(fv.to_json())
        self.assertEqual(restored.symbol, fv.symbol)
        self.assertEqual(restored.feature_version, fv.feature_version)
        self.assertAlmostEqual(
            float(restored.get(DIM_RETURN_20D).value),
            float(fv.get(DIM_RETURN_20D).value),
            places=12,
        )


if __name__ == "__main__":
    unittest.main()
