# -*- coding: utf-8 -*-
"""R-002 SC-15 真实短窗分列（可选；环境不可用则 skip）。"""

from __future__ import annotations

import os
import unittest
from datetime import datetime, timezone

from src.research.data import MultiSourceMarketDataProvider, SnapshotService


def _real_available() -> bool:
    if os.environ.get("R002_SKIP_REAL") == "1":
        return False
    try:
        from src.data.multi_source_data_provider import MultiSourceDataProvider

        p = MultiSourceDataProvider()
        df = p.get_stock_data(
            "000001.SZ", start_date="2026-11-01", end_date="2026-11-10"
        )
        return df is not None and len(df) > 0
    except Exception:
        return False


@unittest.skipUnless(_real_available(), "real short-window data unavailable")
class TestResearchSnapshotReal(unittest.TestCase):
    def test_sc15_short_window_via_adapter(self):
        as_of = datetime(2026, 11, 10, 15, 0, tzinfo=timezone.utc)
        provider = MultiSourceMarketDataProvider()
        svc = SnapshotService(provider, enable_qlib_sync=False)
        snap = svc.build(
            task_id="REAL-SC15",
            symbols=["000001.SZ"],
            as_of=as_of,
            window_trading_days=7,
            is_mock=False,
        )
        self.assertFalse(snap.is_mock)
        self.assertIn("000001.SZ", snap.bars)
        self.assertGreater(len(snap.bars["000001.SZ"].dates), 0)
        self.assertTrue(snap.sources)
        self.assertNotIn("unknown", [s.lower() for s in snap.sources])


if __name__ == "__main__":
    unittest.main()
