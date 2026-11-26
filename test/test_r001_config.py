# -*- coding: utf-8 -*-
"""R-001 AC-05～07 配置兼容、脱敏与迁移边界测试。"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from config.config_manager import ConfigManager
from src.research.config import (
    V2_RESEARCH_DEFAULTS,
    MigrationAuthorizationError,
    MissingBackendError,
    file_sha256,
    load_v2_research_config,
    migrate_config_copy,
)
from src.research.contracts import redact_secrets


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_CONFIG = ROOT / "config" / "unified_config.json.example"


class TestV2Config(unittest.TestCase):
    """SC-05 / SC-06 / SC-07"""

    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmpdir.name)
        self.addCleanup(self._tmpdir.cleanup)

    def _copy_example(self, name: str = "cfg.json", *, strip_v2: bool = False) -> Path:
        dest = self.tmp / name
        shutil.copy2(EXAMPLE_CONFIG, dest)
        if strip_v2:
            with dest.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
            data.get("system_settings", {}).pop("v2_research", None)
            with dest.open("w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2)
        return dest

    def test_sc05a_legacy_config_loads_without_v2_key(self):
        path = self._copy_example(strip_v2=True)
        before = file_sha256(path)
        manager = ConfigManager(str(path))
        self.assertTrue(manager.is_valid())
        # 旧键仍在
        self.assertIsNotNone(manager.get("system_settings.data_sources.primary_source"))
        v2 = load_v2_research_config(manager)
        self.assertEqual(v2.engine, V2_RESEARCH_DEFAULTS["engine"])
        self.assertEqual(v2.concurrency, V2_RESEARCH_DEFAULTS["concurrency"])
        # 默认不写回
        self.assertEqual(file_sha256(path), before)
        with path.open("r", encoding="utf-8") as fh:
            on_disk = json.load(fh)
        self.assertNotIn("v2_research", on_disk.get("system_settings", {}))

    def test_sc05b_v2_keys_including_task_assignments(self):
        path = self._copy_example()
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        data["system_settings"]["v2_research"] = {
            "backend": "codex",
            "task_assignments": {"price": "codex", "risk": "claude"},
            "concurrency": 4,
            "timeout_seconds": 120,
            "work_dir": "/tmp/v2-work",
            "watchlist_pool_size": 20,
            "industry_cycle_days": 60,
            "tracking_cycle_days": 1,
            "data_source_ref": "system_settings.data_sources",
            "risk_parameters": {"max_position_pct": 0.05},
            "engine": "v2",
            "api_key": "",
        }
        with path.open("w", encoding="utf-8") as fh:
            json.dump(data, fh)

        cfg = load_v2_research_config(ConfigManager(str(path)))
        self.assertEqual(cfg.backend, "codex")
        self.assertEqual(cfg.task_assignments["price"], "codex")
        self.assertEqual(cfg.concurrency, 4)
        self.assertIsNone(cfg.timeout_seconds)  # 旧执行时限已停用
        self.assertEqual(cfg.work_dir, "/tmp/v2-work")
        self.assertEqual(cfg.watchlist_pool_size, 20)
        self.assertEqual(cfg.industry_cycle_days, 60)
        self.assertEqual(cfg.engine, "v2")
        self.assertEqual(cfg.risk_parameters["max_position_pct"], 0.05)

    def test_sc05c_env_overrides_do_not_write_file(self):
        path = self._copy_example(strip_v2=True)
        before = file_sha256(path)
        fake_tushare = "sk-test-fake-tushare-token"
        fake_v2 = "sk-test-fake-deepseek-key"
        with mock.patch.dict(
            os.environ,
            {
                "TUSHARE_TOKEN": fake_tushare,
                "DEEPSEEK_API_KEY": fake_v2,
                "V2_RESEARCH_BACKEND": "cursor",
                "PRIMARY_DATA_SOURCE": "akshare",
            },
            clear=False,
        ):
            manager = ConfigManager(str(path))
            self.assertEqual(
                manager.get("system_settings.data_sources.tushare.token"),
                fake_tushare,
            )
            self.assertEqual(
                manager.get("system_settings.data_sources.primary_source"),
                "akshare",
            )
            self.assertEqual(
                manager.get("system_settings.v2_research.api_key"),
                fake_v2,
            )
            self.assertEqual(
                manager.get("system_settings.v2_research.backend"),
                "cursor",
            )
        self.assertEqual(file_sha256(path), before)

    def test_sc05d_missing_backend_diagnostic(self):
        path = self._copy_example()
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        data["system_settings"]["v2_research"] = {
            **V2_RESEARCH_DEFAULTS,
            "engine": "v2",
            "backend": "",
        }
        with path.open("w", encoding="utf-8") as fh:
            json.dump(data, fh)
        cfg = load_v2_research_config(ConfigManager(str(path)))
        with self.assertRaises(MissingBackendError) as ctx:
            cfg.require_backend()
        self.assertEqual(ctx.exception.error_code, "V2_BACKEND_MISSING")
        self.assertIn("v2_research.backend", str(ctx.exception))

    def test_sc06a_fake_credentials(self):
        path = self._copy_example(strip_v2=True)
        fake = "sk-test-fake-v2-api-key"
        with mock.patch.dict(os.environ, {"V2_API_KEY": fake}, clear=False):
            cfg = load_v2_research_config(ConfigManager(str(path)))
        self.assertEqual(cfg.api_key, fake)

    def test_sc06b_redaction(self):
        fake = "sk-test-fake-should-not-leak"
        payload = {
            "api_key": fake,
            "nested": {"token": fake, "ok": 1},
            "backend": "codex",
        }
        redacted = redact_secrets(payload)
        blob = json.dumps(redacted)
        self.assertNotIn(fake, blob)
        self.assertIn("***REDACTED***", blob)
        self.assertEqual(redacted["backend"], "codex")

        cfg_dict = load_v2_research_config(
            ConfigManager(str(self._copy_example()))
        ).to_dict(redact=True)
        # even if empty, redacted path works
        self.assertIn("api_key", cfg_dict)

    def test_sc07b_migrate_temp_copy_preserves_source(self):
        source = self._copy_example("source.json", strip_v2=True)
        source_hash = file_sha256(source)
        source_mtime = source.stat().st_mtime_ns
        dest = self.tmp / "migrated.json"
        migrate_config_copy(source, dest, destructive=False, confirm=False)
        self.assertEqual(file_sha256(source), source_hash)
        self.assertEqual(source.stat().st_mtime_ns, source_mtime)
        with dest.open("r", encoding="utf-8") as fh:
            migrated = json.load(fh)
        self.assertIn("v2_research", migrated["system_settings"])
        self.assertEqual(
            migrated["system_settings"]["v2_research"]["engine"],
            V2_RESEARCH_DEFAULTS["engine"],
        )

    def test_sc07c_destructive_requires_confirm(self):
        source = self._copy_example("source2.json")
        dest = self.tmp / "dest2.json"
        with self.assertRaises(MigrationAuthorizationError):
            migrate_config_copy(source, dest, destructive=True, confirm=False)
        self.assertFalse(dest.exists())

        migrate_config_copy(source, dest, destructive=True, confirm=True)
        self.assertTrue(dest.exists())

    def test_sc07d_holdings_and_history_sentinels_untouched(self):
        source = self._copy_example("source3.json", strip_v2=True)
        holdings = self.tmp / "hold_stock.json"
        history = self.tmp / "history.db"
        holdings.write_text('{"stocks":[]}', encoding="utf-8")
        history.write_bytes(b"sqlite-sentinel")
        h_hash, h_mtime = file_sha256(holdings), holdings.stat().st_mtime_ns
        hist_hash, hist_mtime = file_sha256(history), history.stat().st_mtime_ns
        src_hash = file_sha256(source)

        dest = self.tmp / "cfg_copy.json"
        migrate_config_copy(source, dest)

        self.assertEqual(file_sha256(source), src_hash)
        self.assertEqual(file_sha256(holdings), h_hash)
        self.assertEqual(holdings.stat().st_mtime_ns, h_mtime)
        self.assertEqual(file_sha256(history), hist_hash)
        self.assertEqual(history.stat().st_mtime_ns, hist_mtime)


if __name__ == "__main__":
    unittest.main()
