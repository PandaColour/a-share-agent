# -*- coding: utf-8 -*-
"""
DeepSeek Chat Completions 适配器（CAP-04 / R-004）。

主路径：OpenAI 兼容 POST /chat/completions（SRC-DS-01/02）。
配置只读：system_settings.v2_research.backends.deepseek.* + DEEPSEEK_API_KEY。
HTTP 使用 requests，可注入 Transport（契约测试）。
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, MutableMapping, Optional, Protocol, Sequence
import requests

from src.research.contracts.constants import AgentResultStatus
from src.research.contracts.reports import ResearchReport
from src.research.contracts.task import AgentResult, AgentTask
from src.research.contracts.validation import redact_secrets

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-flash"
CHAT_COMPLETIONS_PATH = "/chat/completions"
HTTP_CLIENT_ERROR_MIN = 400
HTTP_REQUEST_TIMEOUT = 408
_SECRET_PLACEHOLDER = "***REDACTED***"
# 常见 DeepSeek/OpenAI 风格密钥；值级 scrub（redact_secrets 仅按字段名）
_SK_TOKEN_RE = re.compile(r"sk-[A-Za-z0-9_\-]{8,}")
_BEARER_RE = re.compile(r"(?i)Bearer\s+[A-Za-z0-9_\-\.]+")

# AC-01 能力矩阵：API ≠ CLI Harness
DEEPSEEK_CAPABILITY_MATRIX: dict[str, Any] = {
    "backend": "deepseek",
    "chat": "supported",
    "multi_turn_messages": "supported",
    "cli_session_resume": "unsupported",
    "workspace_file_harness": "unsupported",
    "structured_json_output": "supported",
    "function_web_tools": "default_off",
    "timeout": "supported",
    "cancel": "supported_via_client_abort",
    "streaming_sse": "optional",
    "trading_tools": (),
    "funds_tools": (),
}

UNSUPPORTED_CAPABILITIES = frozenset(
    {
        "cli_session_resume",
        "workspace_write",
        "workspace_file_harness",
        "file_write",
        "shell",
        "danger-full-access",
    }
)


class DeepSeekTransport(Protocol):
    """可替换 HTTP 传输；契约测试注入 Fake。"""

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        json_body: Optional[Mapping[str, Any]] = None,
        timeout: float = 60.0,
    ) -> "TransportResponse":
        ...


@dataclass
class TransportResponse:
    status_code: int
    body: Any
    headers: Mapping[str, str] = field(default_factory=dict)
    elapsed_seconds: float = 0.0


@dataclass
class CapturedRequest:
    method: str
    url: str
    headers: dict[str, str]
    json_body: Optional[dict[str, Any]]


class RequestsTransport:
    """默认 requests 传输（DEC-07）。"""

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        json_body: Optional[Mapping[str, Any]] = None,
        timeout: float = 60.0,
    ) -> TransportResponse:
        started = time.time()
        resp = requests.request(
            method,
            url,
            headers=dict(headers),
            json=dict(json_body) if json_body is not None else None,
            timeout=timeout,
        )
        try:
            body: Any = resp.json()
        except ValueError:
            body = resp.text
        return TransportResponse(
            status_code=resp.status_code,
            body=body,
            headers=dict(resp.headers),
            elapsed_seconds=time.time() - started,
        )


class RecordingTransport:
    """包装 Transport，捕获最后一次出站请求供契约断言。"""

    def __init__(self, inner: DeepSeekTransport) -> None:
        self.inner = inner
        self.last_request: Optional[CapturedRequest] = None
        self.call_count = 0

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        json_body: Optional[Mapping[str, Any]] = None,
        timeout: float = 60.0,
    ) -> TransportResponse:
        self.call_count += 1
        self.last_request = CapturedRequest(
            method=method.upper(),
            url=url,
            headers=dict(headers),
            json_body=dict(json_body) if json_body is not None else None,
        )
        return self.inner.request(
            method, url, headers=headers, json_body=json_body, timeout=timeout
        )


@dataclass
class DeepSeekConfig:
    enabled: bool = False
    base_url: str = DEFAULT_BASE_URL
    model: str = DEFAULT_MODEL
    timeout_seconds: int = 60
    api_key: str = ""

    @property
    def can_send_real(self) -> bool:
        return bool(self.enabled and (self.api_key or "").strip() and self.base_url)


class DeepSeekConfigError(RuntimeError):
    def __init__(self, message: str, *, error_code: str = "DEEPSEEK_CONFIG") -> None:
        self.error_code = error_code
        super().__init__(f"[{error_code}] {message}")


class DeepSeekUnsupportedError(RuntimeError):
    def __init__(self, capability: str) -> None:
        self.capability = capability
        self.error_code = "DEEPSEEK_UNSUPPORTED"
        super().__init__(f"[{self.error_code}] capability unsupported: {capability}")


def load_deepseek_config(
    *,
    config_get: Optional[Callable[[str, Any], Any]] = None,
    env: Optional[Mapping[str, str]] = None,
) -> DeepSeekConfig:
    """
    只读消费 system_settings.v2_research.backends.deepseek.*（DEC-04）。
    密钥：DEEPSEEK_API_KEY 或 v2_research.api_key（R-001 已映射）。
    """
    from src.research.config import V2_NAMESPACE_PATH, load_v2_research_config

    env_map = dict(env or os.environ)
    backends: Mapping[str, Any] = {}
    api_key_fallback = ""

    if config_get is not None:
        raw = config_get(f"{V2_NAMESPACE_PATH}.backends.deepseek", None)
        if isinstance(raw, Mapping):
            backends = raw
        api_key_fallback = str(config_get(f"{V2_NAMESPACE_PATH}.api_key", "") or "")
    else:
        try:
            from config.config_manager import get_config

            mgr = get_config()
            if mgr is not None:
                view = load_v2_research_config(mgr)
                # load_v2 may not surface nested backends on dataclass — read raw
                raw = mgr.get(f"{V2_NAMESPACE_PATH}.backends.deepseek", None)
                if isinstance(raw, Mapping):
                    backends = raw
                api_key_fallback = str(view.api_key or "")
        except Exception:
            backends = {}

    api_key = (
        str(env_map.get("DEEPSEEK_API_KEY") or "").strip()
        or str(backends.get("api_key") or "").strip()
        or str(api_key_fallback or "").strip()
    )
    return DeepSeekConfig(
        enabled=bool(backends.get("enabled", False)),
        base_url=str(backends.get("base_url") or DEFAULT_BASE_URL).rstrip("/"),
        model=str(backends.get("model") or DEFAULT_MODEL),
        timeout_seconds=int(backends.get("timeout_seconds") or 60),
        api_key=api_key,
    )


def describe_deepseek_capabilities() -> dict[str, Any]:
    return dict(DEEPSEEK_CAPABILITY_MATRIX)


def _wants_structured(task: AgentTask) -> bool:
    meta = task.metadata or {}
    if bool(meta.get("structured_output")):
        return True
    schema = str(meta.get("output_schema") or "").strip().lower()
    return schema in {"researchreport", "research_report", "research-report"}


def _json_instruction() -> str:
    return (
        "Respond with a single JSON object only (json). "
        "Include all ResearchReport required keys."
    )


def _scrub_secret_text(text: str, *known_secrets: str) -> str:
    """值级脱敏：注入密钥、Bearer、常见 sk- 形态不出现在结果字符串中。"""
    out = str(text or "")
    for secret in known_secrets:
        s = str(secret or "").strip()
        if not s:
            continue
        if s in out:
            out = out.replace(s, _SECRET_PLACEHOLDER)
        bearer = f"Bearer {s}"
        if bearer in out:
            out = out.replace(bearer, f"Bearer {_SECRET_PLACEHOLDER}")
    out = _BEARER_RE.sub(f"Bearer {_SECRET_PLACEHOLDER}", out)
    out = _SK_TOKEN_RE.sub(_SECRET_PLACEHOLDER, out)
    return out


def _failure(
    task: AgentTask,
    message: str,
    *,
    status: AgentResultStatus = AgentResultStatus.FAILURE,
    raw_text: Optional[str] = None,
    secrets: Sequence[str] = (),
) -> AgentResult:
    scrubbed = _scrub_secret_text(message, *secrets)
    safe = redact_secrets({"msg": scrubbed}).get("msg", scrubbed)
    safe_raw = (
        None
        if raw_text is None
        else _scrub_secret_text(str(raw_text), *secrets)
    )
    return AgentResult(
        task_id=task.task_id,
        status=status,
        as_of=task.as_of,
        error_message=str(safe),
        role=task.role,
        agent_type="deepseek",
        stock_code=task.stock_code,
        snapshot_id=task.snapshot_id,
        output_dir=task.output_dir,
        raw_text=safe_raw,
    )


class DeepSeekAdapter:
    """DeepSeek Backend：组装/解析 chat/completions → AgentResult。"""

    def __init__(
        self,
        *,
        transport: Optional[DeepSeekTransport] = None,
        config: Optional[DeepSeekConfig] = None,
        config_get: Optional[Callable[[str, Any], Any]] = None,
        allow_real_http: bool = False,
    ) -> None:
        self._config_get = config_get
        self.config = config or load_deepseek_config(config_get=config_get)
        base = transport or RequestsTransport()
        self.transport = (
            base if isinstance(base, RecordingTransport) else RecordingTransport(base)
        )
        self.allow_real_http = allow_real_http

    def capabilities(self) -> dict[str, Any]:
        return describe_deepseek_capabilities()

    def _known_secrets(self) -> tuple[str, ...]:
        key = str(self.config.api_key or "").strip()
        return (key,) if key else ()

    def assert_capability(self, name: str) -> None:
        key = name.strip().lower()
        if key in UNSUPPORTED_CAPABILITIES or DEEPSEEK_CAPABILITY_MATRIX.get(
            key
        ) in ("unsupported",):
            raise DeepSeekUnsupportedError(key)

    def execute(
        self,
        task: AgentTask,
        *,
        message: str,
        system_prompt: Optional[str] = None,
        requested_capability: Optional[str] = None,
    ) -> AgentResult:
        if requested_capability:
            try:
                self.assert_capability(requested_capability)
            except DeepSeekUnsupportedError as exc:
                return _failure(
                    task,
                    str(exc),
                    status=AgentResultStatus.FAILURE,
                    secrets=self._known_secrets(),
                )

        # 门禁：真实 Requests 传输必须 enabled+密钥；注入 Transport 仅用于 Stub/契约
        inner = (
            self.transport.inner
            if isinstance(self.transport, RecordingTransport)
            else self.transport
        )
        using_injected = not isinstance(inner, RequestsTransport)
        if not using_injected and not self.config.can_send_real:
            return _failure(
                task,
                "DeepSeek closed: require "
                "system_settings.v2_research.backends.deepseek.enabled "
                "and DEEPSEEK_API_KEY (or mapped api_key); no business request sent",
                status=AgentResultStatus.FAILURE,
                secrets=self._known_secrets(),
            )

        structured = _wants_structured(task)
        messages: list[dict[str, str]] = []
        sys_parts = [system_prompt or "You are a research assistant."]
        if structured:
            sys_parts.append(_json_instruction())
        messages.append({"role": "system", "content": " ".join(p for p in sys_parts if p)})
        user_content = message
        if structured and "json" not in message.lower():
            user_content = f"{message}\n\nReturn json only."
        messages.append({"role": "user", "content": user_content})

        body: dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
            "stream": False,
            "thinking": {"type": "disabled"},
        }
        if structured:
            body["response_format"] = {"type": "json_object"}

        url = self.config.base_url.rstrip("/") + CHAT_COMPLETIONS_PATH
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.config.api_key or 'sk-test-not-real'}",
        }

        timeout = float(
            task.timeout_seconds or self.config.timeout_seconds or 60
        )
        try:
            resp = self.transport.request(
                "POST",
                url,
                headers=headers,
                json_body=body,
                timeout=timeout,
            )
        except requests.Timeout:
            return _failure(
                task,
                "DeepSeek request timed out",
                status=AgentResultStatus.TIMEOUT,
                secrets=self._known_secrets(),
            )
        except Exception as exc:
            return _failure(
                task,
                f"DeepSeek transport error: {exc}",
                secrets=self._known_secrets(),
            )

        return self._map_response(task, resp, structured=structured)

    def _map_response(
        self,
        task: AgentTask,
        resp: TransportResponse,
        *,
        structured: bool,
    ) -> AgentResult:
        if resp.status_code >= HTTP_CLIENT_ERROR_MIN:
            err = resp.body
            if isinstance(err, Mapping):
                err = err.get("error") or err
            msg = str(err)
            status = AgentResultStatus.FAILURE
            if resp.status_code == HTTP_REQUEST_TIMEOUT:
                status = AgentResultStatus.TIMEOUT
            return _failure(
                task,
                f"HTTP {resp.status_code}: {msg}",
                status=status,
                secrets=self._known_secrets(),
            )

        content = ""
        finish_reason = None
        model = self.config.model
        req_id = None
        if isinstance(resp.body, Mapping):
            req_id = resp.body.get("id")
            model = str(resp.body.get("model") or model)
            choices = resp.body.get("choices") or []
            if choices and isinstance(choices[0], Mapping):
                msg = choices[0].get("message") or {}
                if isinstance(msg, Mapping):
                    content = str(msg.get("content") or "")
                finish_reason = choices[0].get("finish_reason")

        if structured:
            return self._parse_structured(task, content, finish_reason=finish_reason)

        if not content.strip():
            return _failure(
                task, "empty content from DeepSeek", secrets=self._known_secrets()
            )

        meta_payload = {
            "text": content,
            "model": model,
            "request_id": req_id,
            "finish_reason": finish_reason,
        }
        payload_ref = None
        try:
            out = __import__("pathlib").Path(task.output_dir)
            out.mkdir(parents=True, exist_ok=True)
            path = out / "agent_result.json"
            path.write_text(
                json.dumps(meta_payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            payload_ref = str(path)
        except OSError:
            payload_ref = None

        return AgentResult(
            task_id=task.task_id,
            status=AgentResultStatus.SUCCESS,
            as_of=task.as_of,
            payload_ref=payload_ref,
            payload=meta_payload,
            role=task.role,
            agent_type="deepseek",
            stock_code=task.stock_code,
            snapshot_id=task.snapshot_id,
            output_dir=task.output_dir,
            raw_text=content,
        )

    def _parse_structured(
        self,
        task: AgentTask,
        content: str,
        *,
        finish_reason: Any,
    ) -> AgentResult:
        secrets = self._known_secrets()
        text = (content or "").strip()
        if not text or finish_reason == "length" and not text.startswith("{"):
            return _failure(
                task,
                "structured output empty or truncated non-JSON "
                f"(finish_reason={finish_reason})",
                raw_text=content,
                secrets=secrets,
            )
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            return _failure(
                task,
                f"structured output is not JSON: {exc}",
                raw_text=content,
                secrets=secrets,
            )
        if not isinstance(data, MutableMapping):
            return _failure(
                task,
                "structured JSON root must be object",
                raw_text=content,
                secrets=secrets,
            )

        # 补齐关联字段便于 Schema
        data.setdefault("schema", "research.research_report.v1")
        data.setdefault("task_id", task.task_id)
        data.setdefault("agent_type", data.get("agent_type") or "deepseek")
        data.setdefault("stock_code", task.stock_code or data.get("stock_code") or "UNKNOWN")
        data.setdefault("as_of", task.as_of)
        try:
            report = ResearchReport.from_dict(data)
            payload = report.to_dict()
        except Exception as exc:
            return _failure(
                task,
                f"ResearchReport validation failed: {exc}",
                raw_text=content,
                secrets=secrets,
            )

        payload_ref = None
        try:
            from pathlib import Path

            out = Path(task.output_dir)
            out.mkdir(parents=True, exist_ok=True)
            path = out / "agent_result.json"
            path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            payload_ref = str(path)
        except OSError:
            payload_ref = None

        return AgentResult(
            task_id=task.task_id,
            status=AgentResultStatus.SUCCESS,
            as_of=task.as_of,
            payload_ref=payload_ref,
            payload=payload,
            role=task.role,
            agent_type="deepseek",
            stock_code=task.stock_code,
            snapshot_id=task.snapshot_id,
            output_dir=task.output_dir,
            raw_text=content,
        )
