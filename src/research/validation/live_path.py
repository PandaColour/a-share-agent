# -*- coding: utf-8 -*-
"""
真实/Mock 集成链路（R-016-AC-02/03 / WP-LIVE）。

关联快照、真实研究原件、R-009 证据校验、Python 决策、预测档案；无实盘。
真实不可用时走明确 Mock，并写入未验证表；不伪造产业假设/Agent 报告/预测。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from src.research.bootstrap import V2CompositionRoot, V2RunContext
from src.research.evaluation.forecast_mid import (
    derive_predicted_downside,
    derive_predicted_mid,
)
from src.research.evaluation.store import ForecastArchiveStore
from src.research.prediction_inputs import (
    agent_report_refs,
    forecast_payload_for_symbol,
    market_state_from_research_sources,
)
from src.research.validation.constants import (
    INTEGRATION_REPORT_FILENAME,
    REASON_EXTERNAL_BLOCKED,
    RESULT_LABEL_MOCK,
    RESULT_LABEL_REAL_FORWARD,
    UNVERIFIED_FILENAME,
)
from src.research.validation.env_matrix import (
    build_env_matrix,
    write_env_matrix,
)
from src.research.validation.forward import (
    ForwardValidationService,
    write_forward_report,
)
from src.research.validation.labels import assert_writable_as_real_forward_success


@dataclass
class IntegrationRunResult:
    ok: bool
    data_identity: str
    result_label: str
    task_id: str
    artifact_paths: list[str] = field(default_factory=list)
    snapshot_ref: str | None = None
    research_refs: list[str] = field(default_factory=list)
    decision_refs: list[dict[str, Any]] = field(default_factory=list)
    prediction_id: str | None = None
    limitations: list[str] = field(default_factory=list)
    unverified: list[dict[str, Any]] = field(default_factory=list)
    trading_tools_invoked: list[str] = field(default_factory=list)
    error: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "data_identity": self.data_identity,
            "result_label": self.result_label,
            "task_id": self.task_id,
            "artifact_paths": list(self.artifact_paths),
            "snapshot_ref": self.snapshot_ref,
            "research_refs": list(self.research_refs),
            "decision_refs": list(self.decision_refs),
            "prediction_id": self.prediction_id,
            "limitations": list(self.limitations),
            "unverified": list(self.unverified),
            "trading_tools_invoked": list(self.trading_tools_invoked),
            "error": self.error,
            "payload": dict(self.payload),
            "schema": "r016.integration_report.v1",
            "generated_at": datetime.now().isoformat(timespec="seconds"),
        }


def _write_json(path: Path, payload: Mapping[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dict(payload), ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _thesis_lookup(research_sources: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    out: dict[str, str] = {}
    for source in research_sources:
        for member in source.get("members") or []:
            code = str(member.get("stock_code") or "")
            thesis_id = str(member.get("thesis_id") or "")
            if code and thesis_id:
                out[code] = thesis_id
    return out


def _real_forecast(boot_payload: Mapping[str, Any], symbol: str) -> Optional[dict[str, Any]]:
    for forecast in boot_payload.get("forecasts") or []:
        if str(forecast.get("stock_code") or "").upper() != symbol.upper():
            continue
        payload = forecast.get("forecast")
        if isinstance(payload, Mapping) and payload.get("scenarios"):
            return dict(payload)
    return None


def _decision_status(
    boot_payload: Mapping[str, Any], symbol: str
) -> str:
    for decision in boot_payload.get("decisions") or []:
        if str(decision.get("stock_code") or "").upper() == symbol.upper():
            return str(decision.get("status") or "OBSERVE")
    return "OBSERVE"


def run_integration_path(
    *,
    output_dir: str | Path,
    mode: str = "both",
    as_of: str = "2024-11-04",
    data_identity: str = "mock",
    task_id: str | None = None,
    symbols: Sequence[str] | None = None,
    archive_db: str | Path | None = None,
    skip_live_data_probe: bool = False,
    force_mock: bool = False,
    root: V2CompositionRoot | None = None,
    register_forward: bool = True,
) -> IntegrationRunResult:
    """
    跑产业/跟踪/决策链路并落集成报告（真实 Workflow；外部边界 Mock）。

    data_identity=real 且外部不足时：不伪造成功；降级 Mock 路径并写 unverified。
    """
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    tid = task_id or f"r016-{datetime.now().strftime('%Y%m%d%H%M%S')}"
    artifacts: list[str] = []
    unverified: list[dict[str, Any]] = []
    limitations = [
        "simulated_research_signal_only",
        "no_live_trading",
        "no_funds_operations",
    ]

    # 1) 环境矩阵
    matrix = build_env_matrix(skip_live_data=skip_live_data_probe or force_mock)
    matrix_path = write_env_matrix(matrix, out)
    artifacts.append(str(matrix_path))
    unverified.extend(matrix.unverified)

    want_real = data_identity == "real" and not force_mock
    real_data_ok = any(
        d.source == "tushare" and d.probe_status == "ok" for d in matrix.data_sources
    )
    # Agent 会话：仅 binary 不算真实业务可用
    agent_session_ok = False  # 非交互登录未验证 → 保守 false

    effective_identity = "real" if (want_real and real_data_ok and agent_session_ok) else "mock"
    if want_real and effective_identity == "mock":
        limitations.append("real_requested_but_degraded_to_mock")
        unverified.append(
            {
                "item": "SC-LIVE-01",
                "reason_code": REASON_EXTERNAL_BLOCKED,
                "impact": "AC-03 real integration assertions unverified",
                "remediation": "authenticated Agent session + stable real data; re-run with --data-identity real",
                "details": {
                    "real_data_ok": real_data_ok,
                    "agent_session_ok": agent_session_ok,
                },
            }
        )

    result_label = (
        RESULT_LABEL_REAL_FORWARD
        if effective_identity == "real"
        else RESULT_LABEL_MOCK
    )
    try:
        assert_writable_as_real_forward_success(
            result_label=result_label,
            claim_success=(effective_identity == "real"),
        )
    except Exception as exc:
        return IntegrationRunResult(
            ok=False,
            data_identity=effective_identity,
            result_label=result_label,
            task_id=tid,
            artifact_paths=artifacts,
            unverified=unverified,
            error=str(exc),
        )

    if effective_identity == "mock":
        limitations.append("data_identity_mock")

    # 2) V2 组合根（真实 Workflow；外部边界 Mock，标记数据身份）
    session_dir = out / "v2_session"
    composition = root or V2CompositionRoot()
    requested = [str(s) for s in (symbols or [])]
    ctx = V2RunContext(
        mode=mode,
        as_of=as_of,
        output_dir=session_dir,
        task_id=tid,
        snapshot_id=f"snap-r016-{tid}",
        data_identity=effective_identity,
        symbols=requested,
        work_dir=out / "v2_work",
    )
    boot = composition.run(ctx)
    if boot.artifact_path:
        artifacts.append(boot.artifact_path)
    research_sources = list(boot.payload.get("research_sources") or [])
    research_refs = [
        str(s.get("result_ref") or s.get("kind")) for s in research_sources
    ]
    if not research_refs and boot.call_log:
        research_refs = list(boot.call_log)
    workflow_errors = [
        f"{source.get('kind')}:{err}"
        for source in research_sources
        for err in (source.get("errors") or [])
    ]
    if workflow_errors:
        limitations.append("workflow_errors:" + ";".join(workflow_errors))

    # 禁止交易工具：记录空列表作为边界证据（SC-LIVE-03）
    trading_tools_invoked: list[str] = []

    decisions = list(boot.decisions or [])
    # 信息不足不得伪造成功买入
    for d in decisions:
        status = str(d.get("status") or "")
        if status in {"BUY", "BUY_MORE", "BUY_CANDIDATE"} and effective_identity == "mock":
            limitations.append(f"unexpected_buy_status:{status}")

    prediction_id = None
    forward_report_path = None
    thesis_map = _thesis_lookup(research_sources)
    if register_forward and mode != "evaluate":
        db_path = Path(archive_db) if archive_db else out / "forecast_archive.db"
        store = ForecastArchiveStore(db_path)
        fwd = ForwardValidationService(store)
        forecast_rows = list(boot.payload.get("forecasts") or [])
        if forecast_rows:
            symbol = str(forecast_rows[0].get("stock_code") or "")
        elif decisions:
            symbol = str(decisions[0].get("stock_code") or "")
        elif requested:
            symbol = requested[0]
        else:
            symbol = ""
        forecast = (
            forecast_payload_for_symbol(
                boot.payload.get("forecasts") or [], symbol
            )
            if symbol
            else None
        )
        report_ref = next(
            (
                str(source.get("result_ref") or "")
                for source in research_sources
                if source.get("kind") == "stock_tracking"
            ),
            "",
        )
        agents = agent_report_refs(
            boot.payload.get("opinions") or [],
            symbol,
            report_ref=report_ref,
            fallback_task_id=True,
        )
        decision_status = _decision_status(boot.payload, symbol)
        thesis_ref = thesis_map.get(symbol, "")
        if not thesis_ref:
            thesis_ref = f"tracking::{ctx.snapshot_id}::{symbol}"
            limitations.append(f"industry_thesis_missing_for_forward:{symbol}")
        if forecast is None or not agents:
            limitations.append("forward_register_skipped_no_real_forecast_or_agents")
            unverified.append(
                {
                    "item": "AC-04 forward register",
                    "reason_code": "missing_business_input",
                    "impact": "prediction archive not created from real workflow outputs",
                    "remediation": "run --mode both so industry/tracking produce thesis/agents/forecast",
                }
            )
        else:
            reg = fwd.register_prediction(
                task_id=tid,
                symbol=symbol,
                as_of=as_of,
                generated_at=f"{as_of}T15:00:00",
                snapshot_id=ctx.snapshot_id,
                decision_status=decision_status,
                forecast=forecast,
                agent_reports=agents,
                industry_thesis_ref=thesis_ref,
                predicted_mid=derive_predicted_mid(forecast),
                predicted_downside=derive_predicted_downside(forecast),
                result_label=result_label,
                market_state=market_state_from_research_sources(
                    boot.payload.get("research_sources") or [],
                    as_of=as_of,
                    snapshot_id=ctx.snapshot_id,
                ),
                output_dir=out,
                claim_real_success=(result_label == RESULT_LABEL_REAL_FORWARD),
            )
            if reg.ok:
                prediction_id = reg.prediction_id
                forward_report_path = write_forward_report(
                    {
                        "register": reg.to_dict(),
                        "pending": fwd.list_pending(),
                    },
                    out,
                )
                artifacts.append(str(forward_report_path))
                if reg.recovery:
                    artifacts.append("recovery:" + reg.recovery.recovery_command)
            else:
                limitations.append(f"forward_register_failed:{reg.error}")
                unverified.append(
                    {
                        "item": "AC-04 forward register",
                        "reason_code": "implementation_defect",
                        "impact": "prediction archive missing",
                        "remediation": str(reg.error),
                    }
                )

    report = IntegrationRunResult(
        ok=bool(boot.ok) and not workflow_errors,
        data_identity=effective_identity,
        result_label=result_label,
        task_id=tid,
        artifact_paths=artifacts,
        snapshot_ref=ctx.snapshot_id,
        research_refs=research_refs,
        decision_refs=decisions,
        prediction_id=prediction_id,
        limitations=limitations + list(boot.limitations or []),
        unverified=unverified,
        trading_tools_invoked=trading_tools_invoked,
        error=boot.error,
        payload={
            "call_log": boot.call_log,
            "mode": mode,
            "as_of": as_of,
            "env_matrix": str(matrix_path),
            "forward_report": str(forward_report_path) if forward_report_path else None,
            "wanted_data_identity": data_identity,
            "research_sources": research_sources,
            "pool_members": [
                dict(m)
                for source in research_sources
                for m in (source.get("members") or [])
            ],
            "tracking_result_ref": next(
                (
                    str(source.get("result_ref") or "")
                    for source in research_sources
                    if source.get("kind") == "stock_tracking"
                ),
                "",
            ),
            "tracking_opinion_count": len(boot.payload.get("opinions") or []),
            "forecast_count": len(boot.payload.get("forecasts") or []),
            "evidence_review": dict(
                (boot.payload.get("extra") or {}).get("evidence_review") or {}
            ),
            "industry_thesis_ref": thesis_map.get(
                str((boot.payload.get("forecasts") or [{}])[0].get("stock_code") or ""),
                "",
            ),
            "archive_db": str(
                Path(archive_db) if archive_db else out / "forecast_archive.db"
            ),
            "workflow_errors": workflow_errors,
        },
    )
    report_path = _write_json(out / INTEGRATION_REPORT_FILENAME, report.to_dict())
    artifacts.append(str(report_path))
    report.artifact_paths = artifacts

    unverified_path = _write_json(
        out / UNVERIFIED_FILENAME,
        {
            "schema": "r016.unverified.v1",
            "items": unverified,
            "note": "Mock path success does not imply real integration passed",
        },
    )
    report.artifact_paths.append(str(unverified_path))
    return report
