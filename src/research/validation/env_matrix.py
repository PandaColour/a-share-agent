# -*- coding: utf-8 -*-
"""
环境能力矩阵探针（R-016-AC-01 / WP-ENV）。

分列：版本 / 契约入口 / 认证 / 结果；原因码区分缺配置、服务故障、实现缺陷。
不打印真实 Token；不以 --version 冒充业务可用。
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence

from src.research.validation.constants import (
    ENV_MATRIX_FILENAME,
    REASON_BINARY_ONLY,
    REASON_CONTRACT_GAP,
    REASON_IMPL_DEFECT,
    REASON_MISSING_CONFIG,
    REASON_MISSING_CREDENTIAL,
    REASON_NETWORK_PROXY,
    REASON_NOT_ATTEMPTED,
    REASON_SERVICE_FAULT,
)

logger = logging.getLogger(__name__)

ProbeFn = Callable[[], Mapping[str, Any]]


@dataclass
class BackendProbeRow:
    backend: str
    binary_or_module: str
    version: str | None
    contract_entry: str
    auth_status: str  # ok | missing_config | missing_credential | unverified | failed
    result_status: str  # structured_ok | binary_only | closed | failed | not_attempted
    reason_code: str
    notes: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DataSourceProbeRow:
    source: str
    configured: bool
    auth_status: str
    probe_status: str  # ok | failed | skipped | not_attempted
    reason_code: str
    rows: int | None = None
    notes: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class EnvMatrixReport:
    generated_at: str
    host: dict[str, Any]
    backends: list[BackendProbeRow]
    data_sources: list[DataSourceProbeRow]
    unverified: list[dict[str, Any]] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "generated_at": self.generated_at,
            "host": dict(self.host),
            "backends": [b.to_dict() for b in self.backends],
            "data_sources": [d.to_dict() for d in self.data_sources],
            "unverified": list(self.unverified),
            "limitations": list(self.limitations),
            "schema": "r016.env_matrix.v1",
        }


def _safe_cli_version(cmd: str, timeout: float = 8.0) -> tuple[str | None, str]:
    path = shutil.which(cmd)
    if not path:
        return None, REASON_MISSING_CONFIG
    try:
        proc = subprocess.run(
            [path, "--version"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        text = (proc.stdout or proc.stderr or "").strip().splitlines()
        version = text[0].strip() if text else f"exit={proc.returncode}"
        return version, REASON_BINARY_ONLY
    except Exception as exc:  # noqa: BLE001
        return None, REASON_SERVICE_FAULT if "timeout" not in str(exc).lower() else REASON_SERVICE_FAULT


def _mask_present(value: str | None) -> bool:
    return bool(value and str(value).strip())


def probe_cli_backends(
    *,
    env: Mapping[str, str] | None = None,
) -> list[BackendProbeRow]:
    env_map = dict(env or os.environ)
    rows: list[BackendProbeRow] = []

    for name, contract in (
        ("codex", "src.agents.runtime.AgentRuntime.execute → codex"),
        ("claude", "src.agents.runtime.AgentRuntime.execute → claude"),
        ("dsh", "src.agents.runtime.AgentRuntime.execute → dsh headless"),
    ):
        # cursor agent 可执行名常为 agent
        cmd = name
        version, reason = _safe_cli_version(cmd)
        auth = "unverified"
        result = "binary_only" if version else "failed"
        notes = [
            "CLI --version does NOT prove login/quota/session",
            "business execute remains unverified without authenticated session",
        ]
        if version is None and reason == REASON_MISSING_CONFIG:
            auth = "missing_config"
            result = "not_attempted"
            notes = ["executable not found on PATH"]
        rows.append(
            BackendProbeRow(
                backend=name,
                binary_or_module=cmd,
                version=version,
                contract_entry=contract,
                auth_status=auth,
                result_status=result,
                reason_code=reason if version else reason,
                notes=notes,
                details={"path": shutil.which(cmd)},
            )
        )

    return rows


def probe_data_sources(
    *,
    symbol: str = "000001.SZ",
    start: str = "2024-11-01",
    end: str = "2024-11-05",
    skip_akshare_retry: bool = True,
    provider_factory: Callable[[], Any] | None = None,
) -> list[DataSourceProbeRow]:
    rows: list[DataSourceProbeRow] = []

    # 配置探测（不打印 token）
    primary = None
    tushare_token_present = False
    try:
        from config.config_manager import get_config

        cfg = get_config()
        ds = (cfg or {}).get("system_settings", {}).get("data_sources", {}) if cfg else {}
        primary = ds.get("primary_source") or ds.get("primary")
        tushare_cfg = ds.get("tushare") or {}
        tushare_token_present = _mask_present(
            os.environ.get("TUSHARE_TOKEN")
        ) or _mask_present(str(tushare_cfg.get("token") or ""))
    except Exception as exc:  # noqa: BLE001
        rows.append(
            DataSourceProbeRow(
                source="config",
                configured=False,
                auth_status="failed",
                probe_status="failed",
                reason_code=REASON_IMPL_DEFECT,
                notes=[f"config read error: {type(exc).__name__}"],
            )
        )

    # tushare 短窗
    tushare_row = DataSourceProbeRow(
        source="tushare",
        configured=bool(tushare_token_present),
        auth_status="ok" if tushare_token_present else "missing_credential",
        probe_status="not_attempted",
        reason_code=REASON_MISSING_CREDENTIAL
        if not tushare_token_present
        else REASON_NOT_ATTEMPTED,
        notes=[f"primary_source={primary!r}"],
    )
    if tushare_token_present:
        try:
            if provider_factory is not None:
                provider = provider_factory()
            else:
                from src.data.multi_source_data_provider import MultiSourceDataProvider

                provider = MultiSourceDataProvider()
            data = provider.get_stock_data(symbol, start_date=start, end_date=end)
            n = 0 if data is None else len(data)
            source_attr = None
            if data is not None and hasattr(data, "attrs"):
                source_attr = data.attrs.get("source")
            if n > 0:
                tushare_row.probe_status = "ok"
                tushare_row.reason_code = "ok"
                tushare_row.rows = n
                tushare_row.details = {
                    "symbol": symbol,
                    "start": start,
                    "end": end,
                    "source_attr": source_attr,
                }
                tushare_row.notes.append("short-window read ok; not full-field/prod proof")
            else:
                tushare_row.probe_status = "failed"
                tushare_row.reason_code = REASON_SERVICE_FAULT
                tushare_row.notes.append("empty frame from provider")
        except Exception as exc:  # noqa: BLE001
            msg = str(exc)
            tushare_row.probe_status = "failed"
            if "Proxy" in msg or "proxy" in msg.lower():
                tushare_row.reason_code = REASON_NETWORK_PROXY
            else:
                tushare_row.reason_code = REASON_SERVICE_FAULT
            tushare_row.notes.append(f"{type(exc).__name__}: classified without secret")
            tushare_row.details = {"error_type": type(exc).__name__}
    rows.append(tushare_row)

    # akshare：已知 ProxyError 不盲重试（ISS-R016-03）
    ak_row = DataSourceProbeRow(
        source="akshare",
        configured=True,
        auth_status="n/a",
        probe_status="skipped" if skip_akshare_retry else "not_attempted",
        reason_code=REASON_NETWORK_PROXY if skip_akshare_retry else REASON_NOT_ATTEMPTED,
        notes=[
            "analysis/review recorded ProxyError on push2his.eastmoney.com",
            "skip blind retry; restore network then re-probe",
        ],
    )
    rows.append(ak_row)
    return rows


def build_env_matrix(
    *,
    skip_akshare_retry: bool = True,
    skip_live_data: bool = False,
    provider_factory: Callable[[], Any] | None = None,
    env: Mapping[str, str] | None = None,
) -> EnvMatrixReport:
    import platform
    import sys

    backends = probe_cli_backends(env=env)
    if skip_live_data:
        data_sources = [
            DataSourceProbeRow(
                source="tushare",
                configured=False,
                auth_status="not_attempted",
                probe_status="not_attempted",
                reason_code=REASON_NOT_ATTEMPTED,
                notes=["live data probe skipped by caller"],
            ),
            DataSourceProbeRow(
                source="akshare",
                configured=True,
                auth_status="n/a",
                probe_status="skipped",
                reason_code=REASON_NETWORK_PROXY,
                notes=["skipped with live data"],
            ),
        ]
    else:
        data_sources = probe_data_sources(
            skip_akshare_retry=skip_akshare_retry,
            provider_factory=provider_factory,
        )

    unverified: list[dict[str, Any]] = []
    for b in backends:
        if b.result_status in {"binary_only", "closed", "not_attempted", "failed"}:
            unverified.append(
                {
                    "item": f"backend:{b.backend}",
                    "reason_code": b.reason_code,
                    "impact": "AC-01 real auth/result; SC-LIVE may degrade",
                    "remediation": "authenticated session or R-004 contract+key then re-run matrix",
                }
            )
    for d in data_sources:
        if d.probe_status != "ok":
            unverified.append(
                {
                    "item": f"data_source:{d.source}",
                    "reason_code": d.reason_code,
                    "impact": "AC-01/03 real snapshot path",
                    "remediation": "fix credential/network then short-window probe",
                }
            )

    return EnvMatrixReport(
        generated_at=datetime.now().isoformat(timespec="seconds"),
        host={
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "cwd_policy": "project_root",
        },
        backends=backends,
        data_sources=data_sources,
        unverified=unverified,
        limitations=[
            "version≠session",
            "no_token_in_report",
            "only_codex_claude_dsh_backends",
            "akshare_no_blind_retry",
        ],
    )


def write_env_matrix(
    report: EnvMatrixReport,
    output_dir: str | Path,
    *,
    filename: str = ENV_MATRIX_FILENAME,
) -> Path:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / filename
    path.write_text(
        json.dumps(report.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path
