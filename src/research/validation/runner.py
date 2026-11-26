# -*- coding: utf-8 -*-
"""
R-016 CLI 编排入口：环境矩阵 / 集成链路 / 前向结算。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

from src.research.assembly import (
    MockMarketRepository,
    archive_record_summary,
    build_price_port,
)
from src.research.evaluation.price_port import DictPriceSeriesPort, OhlcBar
from src.research.evaluation.settlement import SettlementService
from src.research.evaluation.store import ForecastArchiveStore
from src.research.validation.env_matrix import build_env_matrix, write_env_matrix
from src.research.validation.forward import (
    ForwardValidationService,
    build_recovery_command,
    write_forward_report,
)
from src.research.validation.live_path import IntegrationRunResult, run_integration_path


@dataclass
class R016RunResult:
    ok: bool
    action: str
    output_dir: str
    artifacts: list[str] = field(default_factory=list)
    integration: IntegrationRunResult | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "action": self.action,
            "output_dir": self.output_dir,
            "artifacts": list(self.artifacts),
            "integration": self.integration.to_dict() if self.integration else None,
            "payload": dict(self.payload),
            "error": self.error,
        }


def _seed_prices_for_symbol(
    port: DictPriceSeriesPort,
    symbol: str,
    dates: Sequence[str],
    *,
    start_close: float = 10.0,
) -> None:
    price = start_close
    for i, d in enumerate(dates):
        # 轻微上行，便于复算
        close = start_close * (1.0 + 0.01 * i)
        high = close * 1.01
        low = close * 0.99
        port.put(
            symbol,
            OhlcBar(date=d, open=price, high=high, low=low, close=close, volume=1e6),
        )
        price = close


def run_from_cli_args(args: Any, *, output_dir: str | Path) -> R016RunResult:
    """
    供 main / 测试调用。

    触发条件：
    - --validate-env → 仅矩阵
    - --forward-settle → 结算（可带 --record-id）
    - 否则若 --r016-validate → 完整集成路径
    """
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    validate_env = bool(getattr(args, "validate_env", False))
    forward_settle = bool(getattr(args, "forward_settle", False))
    r016_validate = bool(getattr(args, "r016_validate", False))
    record_id = getattr(args, "record_id", None)
    archive_db = getattr(args, "archive_db", None)
    as_of = str(getattr(args, "as_of", None) or datetime.now().strftime("%Y-%m-%d"))
    data_identity = str(getattr(args, "data_identity", "mock") or "mock")
    # --evidence-tier 可选对齐 data_identity
    evidence_tier = getattr(args, "evidence_tier", None)
    if evidence_tier:
        data_identity = str(evidence_tier)

    if validate_env and not forward_settle and not r016_validate:
        report = build_env_matrix(
            skip_live_data=data_identity == "mock",
        )
        path = write_env_matrix(report, out)
        return R016RunResult(
            ok=True,
            action="validate_env",
            output_dir=str(out),
            artifacts=[str(path)],
            payload=report.to_dict(),
        )

    if forward_settle:
        db_path = Path(archive_db) if archive_db else out / "forecast_archive.db"
        store = ForecastArchiveStore(db_path)
        # GR-002：真实 SettlementService + 真实档案；价格端口按来源注入
        price_source = str(getattr(args, "price_source", "auto") or "auto")
        price_port = build_price_port(
            price_source=price_source,
            data_identity=data_identity,
            archive_db=db_path,
            market=MockMarketRepository(data_identity=data_identity),
            as_of=as_of,
        )
        settlement = SettlementService(store, price_port)
        fwd = ForwardValidationService(store, settlement)
        if record_id:
            result = fwd.settle_record(str(record_id), as_of=as_of, output_dir=out)
        else:
            result = fwd.settle_due(as_of)
        records = [
            archive_record_summary(rec)
            for rec in store.list_all()
            if rec.prediction_id
            in set((result.settled_fields or {}).get("changed_ids") or [])
            or (record_id and rec.prediction_id == record_id)
        ]
        report_path = write_forward_report(
            {
                "settle": result.to_dict(),
                "pending": fwd.list_pending(),
                "records": records,
                "price_source": price_source,
                "archive_db": str(db_path),
                "recovery_hint": build_recovery_command(
                    str(record_id or "<prediction_id>"),
                    output_dir=out,
                    archive_db=db_path,
                ),
            },
            out,
        )
        return R016RunResult(
            ok=result.ok,
            action="forward_settle",
            output_dir=str(out),
            artifacts=[str(report_path)],
            payload=result.to_dict(),
            error=result.error,
        )

    if r016_validate or getattr(args, "mode", None) in {"industry", "tracking", "both"}:
        # 完整 WP-ENV + WP-LIVE + 前向建档
        integration = run_integration_path(
            output_dir=out,
            mode=str(getattr(args, "mode", "both") or "both"),
            as_of=as_of,
            data_identity=data_identity,
            task_id=getattr(args, "task_id", None),
            archive_db=archive_db,
            skip_live_data_probe=(data_identity == "mock"),
            force_mock=(data_identity == "mock"),
        )
        return R016RunResult(
            ok=integration.ok,
            action="r016_validate",
            output_dir=str(out),
            artifacts=list(integration.artifact_paths),
            integration=integration,
            payload=integration.to_dict(),
            error=integration.error,
        )

    return R016RunResult(
        ok=False,
        action="noop",
        output_dir=str(out),
        error="no R-016 action selected",
    )
