# -*- coding: utf-8 -*-
"""R-004 DeepSeek Adapter 定向单测（Mock 传输；无付费 API）。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any, Mapping, Optional

from src.agents.deepseek import (
    DEEPSEEK_CAPABILITY_MATRIX,
    DeepSeekAdapter,
    DeepSeekConfig,
    RecordingTransport,
    TransportResponse,
    describe_deepseek_capabilities,
    load_deepseek_config,
)
from src.agents.runtime import AgentRuntime
from src.research.contracts.constants import AgentResultStatus
from src.research.contracts.task import AgentTask

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "deepseek"


def _load_fixture(name: str) -> Any:
    return json.loads((FIXTURE_DIR / name).read_text(encoding="utf-8"))


class FakeTransport:
    def __init__(self, response: TransportResponse) -> None:
        self.response = response
        self.calls = 0

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        json_body: Optional[Mapping[str, Any]] = None,
        timeout: float = 60.0,
    ) -> TransportResponse:
        self.calls += 1
        return self.response


class TimeoutTransport:
    def request(self, *args, **kwargs):
        import requests

        raise requests.Timeout("simulated")


def _task(**kwargs) -> AgentTask:
    defaults = dict(
        task_id="T1",
        role="price",
        as_of="2026-11-16T00:00:00+08:00",
        snapshot_id="snap-1",
        output_dir="",
        stock_code="000001.SZ",
        agent_type="deepseek",
        metadata={},
    )
    defaults.update(kwargs)
    if not defaults["output_dir"]:
        defaults["output_dir"] = tempfile.mkdtemp(prefix="r004-")
    return AgentTask(**defaults)


class TestDeepSeekCapabilities(unittest.TestCase):
    def test_sc01_capability_matrix(self):
        caps = describe_deepseek_capabilities()
        self.assertEqual(caps["chat"], "supported")
        self.assertEqual(caps["structured_json_output"], "supported")
        self.assertEqual(caps["cli_session_resume"], "unsupported")
        self.assertEqual(caps["workspace_file_harness"], "unsupported")
        self.assertEqual(caps["trading_tools"], ())
        self.assertIn("deepseek", DEEPSEEK_CAPABILITY_MATRIX["backend"])


class TestDeepSeekConfig(unittest.TestCase):
    def test_sc04_closed_without_key(self):
        cfg_store = {
            "system_settings.v2_research.backends.deepseek": {
                "enabled": True,
                "base_url": "https://api.deepseek.com",
                "model": "deepseek-flash",
            },
            "system_settings.v2_research.api_key": "",
        }

        def getter(path, default=None):
            return cfg_store.get(path, default)

        cfg = load_deepseek_config(config_get=getter, env={})
        self.assertTrue(cfg.enabled)
        self.assertFalse(cfg.can_send_real)

        adapter = DeepSeekAdapter(
            config=cfg,
            transport=FakeTransport(
                TransportResponse(200, _load_fixture("chat_text_200.json"))
            ),
        )
        # 使用 Requests 门禁：无 key 时即便有 Fake 也应在 can_send_real 检查前...
        # Fake 非 Requests → 允许 Stub；门禁测真实发送入口用 RequestsTransport 包装逻辑：
        from src.agents.deepseek import RequestsTransport, RecordingTransport

        closed = DeepSeekAdapter(
            config=cfg,
            transport=RecordingTransport(RequestsTransport()),
        )
        # monkey: don't actually call network — gate returns before request
        result = closed.execute(_task(), message="hi")
        self.assertEqual(result.status, AgentResultStatus.FAILURE)
        self.assertIn("no business request sent", result.error_message or "")
        self.assertEqual(closed.transport.call_count, 0)
        self.assertNotIn("system_settings.v2.backends", result.error_message or "")

    def test_dec04_path_not_v2_root(self):
        cfg = load_deepseek_config(
            config_get=lambda p, d=None: (
                {
                    "enabled": True,
                    "base_url": "https://compat.example/v1",
                    "model": "deepseek-flash",
                }
                if p.endswith("backends.deepseek")
                else d
            ),
            env={"DEEPSEEK_API_KEY": "sk-test-not-real"},
        )
        self.assertEqual(cfg.base_url, "https://compat.example/v1")
        self.assertTrue(cfg.can_send_real)


class TestDeepSeekExecute(unittest.TestCase):
    def test_sc05_plain_text_success(self):
        fake = FakeTransport(
            TransportResponse(200, _load_fixture("chat_text_200.json"))
        )
        adapter = DeepSeekAdapter(
            config=DeepSeekConfig(
                enabled=True, api_key="sk-test-not-real", model="deepseek-flash"
            ),
            transport=fake,
        )
        result = adapter.execute(_task(), message="summarize")
        self.assertEqual(result.status, AgentResultStatus.SUCCESS)
        self.assertIn("hello research", result.raw_text or "")
        self.assertIsNotNone(result.payload)
        cap = adapter.transport.last_request
        self.assertIsNotNone(cap)
        assert cap is not None
        self.assertEqual(cap.method, "POST")
        self.assertIn("/chat/completions", cap.url)
        self.assertTrue(cap.headers.get("Authorization", "").startswith("Bearer "))
        self.assertEqual(cap.json_body["model"], "deepseek-flash")
        self.assertTrue(cap.json_body["messages"])
        # 纯文本可不含 json_object
        rf = (cap.json_body or {}).get("response_format")
        self.assertTrue(rf is None or rf.get("type") == "text")

    def test_sc05b_structured_research_report(self):
        fake = FakeTransport(
            TransportResponse(200, _load_fixture("chat_json_200.json"))
        )
        adapter = DeepSeekAdapter(
            config=DeepSeekConfig(enabled=True, api_key="sk-test-not-real"),
            transport=fake,
        )
        task = _task(
            task_id="T-STRUCT",
            metadata={"structured_output": True, "output_schema": "ResearchReport"},
        )
        result = adapter.execute(task, message="produce report")
        self.assertEqual(result.status, AgentResultStatus.SUCCESS)
        self.assertIsNotNone(result.payload)
        self.assertEqual(result.payload["direction"], "BULLISH")
        self.assertTrue(result.payload_ref)
        cap = adapter.transport.last_request
        assert cap and cap.json_body
        self.assertEqual(cap.json_body["response_format"]["type"], "json_object")
        joined = " ".join(m["content"] for m in cap.json_body["messages"]).lower()
        self.assertIn("json", joined)

    def test_sc05c_blank_and_nonjson_fail(self):
        for name in ("chat_blank_200.json", "chat_nonjson_200.json"):
            adapter = DeepSeekAdapter(
                config=DeepSeekConfig(enabled=True, api_key="sk-test-not-real"),
                transport=FakeTransport(TransportResponse(200, _load_fixture(name))),
            )
            task = _task(metadata={"structured_output": True, "output_schema": "ResearchReport"})
            result = adapter.execute(task, message="json please")
            self.assertEqual(result.status, AgentResultStatus.FAILURE, msg=name)
            self.assertNotEqual(result.status, AgentResultStatus.SUCCESS)

    def test_sc06_unsupported_capability(self):
        adapter = DeepSeekAdapter(
            config=DeepSeekConfig(enabled=True, api_key="sk-test-not-real"),
            transport=FakeTransport(TransportResponse(200, _load_fixture("chat_text_200.json"))),
        )
        result = adapter.execute(
            _task(), message="x", requested_capability="cli_session_resume"
        )
        self.assertEqual(result.status, AgentResultStatus.FAILURE)
        self.assertIn("unsupported", (result.error_message or "").lower())
        self.assertEqual(adapter.transport.call_count, 0)

    def test_sc07_http_error_and_timeout(self):
        adapter = DeepSeekAdapter(
            config=DeepSeekConfig(enabled=True, api_key="sk-test-not-real"),
            transport=FakeTransport(TransportResponse(401, _load_fixture("chat_401.json"))),
        )
        result = adapter.execute(_task(), message="x")
        self.assertEqual(result.status, AgentResultStatus.FAILURE)
        self.assertNotIn("sk-", result.error_message or "")

        adapter2 = DeepSeekAdapter(
            config=DeepSeekConfig(enabled=True, api_key="sk-test-not-real"),
            transport=TimeoutTransport(),
        )
        # wrap for recording
        from src.agents.deepseek import RecordingTransport

        adapter2.transport = RecordingTransport(TimeoutTransport())
        result2 = adapter2.execute(_task(), message="x")
        self.assertEqual(result2.status, AgentResultStatus.TIMEOUT)

    def test_sc08_no_token_in_result(self):
        secret = "sk-live-super-secret-should-not-leak"
        adapter = DeepSeekAdapter(
            config=DeepSeekConfig(enabled=True, api_key=secret),
            transport=FakeTransport(
                TransportResponse(
                    401,
                    {"error": {"message": f"bad key {secret}", "type": "authentication_error"}},
                )
            ),
        )
        result = adapter.execute(_task(), message="x")
        blob = json.dumps(result.__dict__, default=str)
        self.assertEqual(result.status, AgentResultStatus.FAILURE)
        self.assertNotIn(secret, result.error_message or "")
        self.assertNotIn(secret, blob)
        self.assertNotIn(f"Bearer {secret}", blob)

    def test_sc02_compat_base_url(self):
        adapter = DeepSeekAdapter(
            config=DeepSeekConfig(
                enabled=True,
                api_key="sk-test-not-real",
                base_url="https://compat.example/v1",
            ),
            transport=FakeTransport(TransportResponse(200, _load_fixture("chat_text_200.json"))),
        )
        adapter.execute(_task(), message="hi")
        self.assertIn("https://compat.example/v1/chat/completions", adapter.transport.last_request.url)


class TestRuntimeDeepSeekIntegration(unittest.TestCase):
    def test_runtime_execute_routes_deepseek(self):
        fake = FakeTransport(TransportResponse(200, _load_fixture("chat_text_200.json")))
        adapter = DeepSeekAdapter(
            config=DeepSeekConfig(enabled=True, api_key="sk-test-not-real"),
            transport=fake,
        )
        rt = AgentRuntime(deepseek_adapter=adapter)
        caps = rt.describe_capabilities()
        self.assertIn("deepseek", caps["backends"])
        self.assertEqual(caps["deepseek"]["cli_session_resume"], "unsupported")
        result = rt.execute(_task(), message="hello")
        self.assertEqual(result.status, AgentResultStatus.SUCCESS)
        self.assertEqual(fake.calls, 1)

    def test_sc11_elevated_denied(self):
        adapter = DeepSeekAdapter(
            config=DeepSeekConfig(enabled=True, api_key="sk-test-not-real"),
            transport=FakeTransport(TransportResponse(200, _load_fixture("chat_text_200.json"))),
        )
        rt = AgentRuntime(deepseek_adapter=adapter)
        result = rt.execute(_task(), message="x", request_elevated=True)
        self.assertEqual(result.status, AgentResultStatus.FAILURE)
        self.assertIn("elevated", (result.error_message or "").lower())


if __name__ == "__main__":
    unittest.main()
