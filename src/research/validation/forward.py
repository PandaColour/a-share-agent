# -*- coding: utf-8 -*-
"""
前向预测建档与结算恢复（R-016-AC-04/05 / WP-FORWARD）。

预测 generated_at 先于结算行情；未到期/缺行情 → pending/awaiting_data + 同 record 恢复命令。
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

from src.research.contracts.archive import (
    AgentReportRef,
    ForecastArchiveInput,
    ForecastArchiveRecord,
    MarketStateSnapshot,
)
from src.research.contracts.constants import DecisionStatus
from src.research.evaluation.archive import ForecastArchiveWriter
from src.research.evaluation.constants import STATUS_AWAITING, STATUS_PENDING, STATUS_SETTLED
from src.research.evaluation.settlement import SettlementService
from src.research.evaluation.store import ForecastArchiveStore
from src.research.validation.constants import (
    FORWARD_REPORT_FILENAME,
    FORWARD_SETTLE_OWNER,
    FORWARD_SETTLE_REVIEWER,
    RESULT_LABEL_REAL_FORWARD,
)
from src.research.validation.labels import (
    LabelConflictError,
    assert_writable_as_real_forward_success,
    extract_result_label,
    merge_label_meta,
    to_archive_fields,
)


@dataclass
class ForwardRecoveryInfo:
    record_id: str
    status: str
    due_trading_day: str
    recovery_command: str
    owner: str = FORWARD_SETTLE_OWNER
    reviewer: str = FORWARD_SETTLE_REVIEWER

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ForwardActionResult:
    ok: bool
    action: str
    prediction_id: str | None
    result_label: str
    status: str | None
    recovery: ForwardRecoveryInfo | None = None
    settled_fields: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    artifacts: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "action": self.action,
            "prediction_id": self.prediction_id,
            "result_label": self.result_label,
            "status": self.status,
            "recovery": self.recovery.to_dict() if self.recovery else None,
            "settled_fields": dict(self.settled_fields),
            "error": self.error,
            "artifacts": list(self.artifacts),
        }


def build_recovery_command(
    record_id: str,
    *,
    output_dir: str | Path | None = None,
    archive_db: str | Path | None = None,
) -> str:
    """同一 prediction_id 的可复现恢复结算命令（AC-04）。"""
    parts = [
        ".venv/bin/python main.py",
        "--engine v2",
        "--mode evaluate",
        "--forward-settle",
        f"--record-id {record_id}",
    ]
    if output_dir:
        parts.append(f"--output-dir {output_dir}")
    if archive_db:
        parts.append(f"--archive-db {archive_db}")
    return " ".join(parts)


class ForwardValidationService:
    """前向建档 / 列表待结算 / 定点或到期结算。"""

    def __init__(
        self,
        store: ForecastArchiveStore,
        settlement: SettlementService | None = None,
        *,
        writer: ForecastArchiveWriter | None = None,
    ) -> None:
        self.store = store
        self.writer = writer or ForecastArchiveWriter(store)
        self.settlement = settlement

    def register_prediction(
        self,
        *,
        task_id: str,
        symbol: str,
        as_of: str,
        generated_at: str,
        snapshot_id: str,
        decision_status: str | DecisionStatus,
        forecast: Mapping[str, Any],
        agent_reports: Sequence[AgentReportRef | Mapping[str, Any]] | None = None,
        result_label: str = RESULT_LABEL_REAL_FORWARD,
        industry_thesis_ref: str = "thesis-unspecified",
        model_versions: Mapping[str, str] | None = None,
        prompt_versions: Mapping[str, str] | None = None,
        market_state: MarketStateSnapshot | Mapping[str, Any] | None = None,
        predicted_mid: float | None = None,
        predicted_downside: float | None = None,
        meta: Mapping[str, Any] | None = None,
        claim_real_success: bool = False,
        output_dir: str | Path | None = None,
    ) -> ForwardActionResult:
        try:
            assert_writable_as_real_forward_success(
                result_label=result_label, claim_success=claim_real_success
            )
            fields = to_archive_fields(result_label)
            merged_meta = merge_label_meta(meta, result_label)
            if output_dir is not None:
                merged_meta["output_dir"] = str(output_dir)
            if self.store.db_path is not None:
                merged_meta["archive_db"] = str(self.store.db_path)

            agents = list(agent_reports or [])
            inp = ForecastArchiveInput(
                task_id=task_id,
                symbol=symbol,
                as_of=as_of,
                generated_at=generated_at,
                snapshot_id=snapshot_id,
                industry_thesis_ref=str(industry_thesis_ref or "thesis-unspecified"),
                agent_reports=agents,
                forecast=dict(forecast),
                decision_status=decision_status,
                model_versions=dict(model_versions or {"model": "r016"}),
                prompt_versions=dict(prompt_versions or {"prompt": "r016"}),
                market_state=market_state or MarketStateSnapshot.missing(as_of),
                horizon_trading_days=5,
                record_kind=str(fields["record_kind"]),
                is_mock=bool(fields["is_mock"]),
                predicted_mid=predicted_mid,
                predicted_downside=predicted_downside,
                meta=merged_meta,
            )
            prediction_id = self.writer.save(inp)
            rec = self.store.get(prediction_id)
            assert rec is not None
            # 预测必须早于结算时点：generated_at 日期 <= as_of（建档日）
            gen_day = str(generated_at)[:10]
            if gen_day > as_of:
                raise LabelConflictError(
                    f"generated_at date {gen_day} is after as_of {as_of}"
                )
            recovery = ForwardRecoveryInfo(
                record_id=prediction_id,
                status=rec.status,
                due_trading_day=rec.due_trading_day,
                recovery_command=build_recovery_command(
                    prediction_id,
                    output_dir=output_dir,
                    archive_db=self.store.db_path,
                ),
            )
            return ForwardActionResult(
                ok=True,
                action="register",
                prediction_id=prediction_id,
                result_label=result_label,
                status=rec.status,
                recovery=recovery,
            )
        except Exception as exc:  # noqa: BLE001
            return ForwardActionResult(
                ok=False,
                action="register",
                prediction_id=None,
                result_label=result_label,
                status=None,
                error=str(exc),
            )

    def list_pending(self) -> list[dict[str, Any]]:
        svc = self.settlement
        records: list[ForecastArchiveRecord]
        if svc is not None:
            records = svc.list_forward_pending()
        else:
            records = [
                r
                for r in self.store.list_all()
                if r.record_kind == "forward"
                and r.status in {STATUS_PENDING, STATUS_AWAITING}
            ]
        out = []
        for r in records:
            label = extract_result_label(
                record_kind=r.record_kind, is_mock=r.is_mock, meta=r.meta
            )
            out.append(
                {
                    "prediction_id": r.prediction_id,
                    "symbol": r.symbol,
                    "as_of": r.as_of,
                    "due_trading_day": r.due_trading_day,
                    "status": r.status,
                    "result_label": label,
                    "is_mock": r.is_mock,
                    "recovery_command": build_recovery_command(
                        r.prediction_id,
                        archive_db=self.store.db_path,
                    ),
                    "owner": FORWARD_SETTLE_OWNER,
                }
            )
        return out

    def settle_record(
        self,
        record_id: str,
        *,
        as_of: str,
        output_dir: str | Path | None = None,
    ) -> ForwardActionResult:
        if self.settlement is None:
            return ForwardActionResult(
                ok=False,
                action="settle_record",
                prediction_id=record_id,
                result_label=RESULT_LABEL_REAL_FORWARD,
                status=None,
                error="SettlementService not configured",
            )
        rec = self.store.get(record_id)
        if rec is None:
            return ForwardActionResult(
                ok=False,
                action="settle_record",
                prediction_id=record_id,
                result_label=RESULT_LABEL_REAL_FORWARD,
                status=None,
                error=f"record not found: {record_id}",
            )
        label = extract_result_label(
            record_kind=rec.record_kind, is_mock=rec.is_mock, meta=rec.meta
        )
        # 仅结算目标记录：临时过滤
        changed = self.settlement.settle_due(as_of)
        # settle_due 扫全部到期；若目标未到期则保持 pending + recovery
        updated = self.store.get(record_id)
        assert updated is not None

        def _recovery_for(rec: ForecastArchiveRecord) -> ForwardRecoveryInfo:
            return ForwardRecoveryInfo(
                record_id=record_id,
                status=rec.status,
                due_trading_day=rec.due_trading_day,
                recovery_command=build_recovery_command(
                    record_id,
                    output_dir=output_dir,
                    archive_db=self.store.db_path,
                ),
            )

        if updated.prediction_id not in changed and updated.status in {
            STATUS_PENDING,
            STATUS_AWAITING,
        }:
            return ForwardActionResult(
                ok=True,
                action="settle_record",
                prediction_id=record_id,
                result_label=label,
                status=updated.status,
                recovery=_recovery_for(updated),
                settled_fields={"changed_ids": list(changed), "pending": True},
            )
        fields = {
            "actual_return": updated.actual_return,
            "mfe": updated.mfe,
            "mae": updated.mae,
            "forecast_error": updated.forecast_error,
            "status": updated.status,
            "settled_at": updated.settled_at,
            "changed_ids": list(changed),
        }
        recovery = (
            _recovery_for(updated) if updated.status != STATUS_SETTLED else None
        )
        return ForwardActionResult(
            ok=True,
            action="settle_record",
            prediction_id=record_id,
            result_label=label,
            status=updated.status,
            recovery=recovery,
            settled_fields=fields,
        )

    def settle_due(self, as_of: str) -> ForwardActionResult:
        if self.settlement is None:
            return ForwardActionResult(
                ok=False,
                action="settle_due",
                prediction_id=None,
                result_label=RESULT_LABEL_REAL_FORWARD,
                status=None,
                error="SettlementService not configured",
            )
        changed = self.settlement.settle_due(as_of)
        return ForwardActionResult(
            ok=True,
            action="settle_due",
            prediction_id=None,
            result_label=RESULT_LABEL_REAL_FORWARD,
            status=STATUS_SETTLED if changed else STATUS_PENDING,
            settled_fields={"changed_ids": list(changed), "as_of": as_of},
        )


def write_forward_report(
    payload: Mapping[str, Any],
    output_dir: str | Path,
    *,
    filename: str = FORWARD_REPORT_FILENAME,
) -> Path:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / filename
    body = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "schema": "r016.forward_report.v1",
        **dict(payload),
    }
    path.write_text(json.dumps(body, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def ensure_no_profit_claim(text: str) -> bool:
    """粗检：无可复现样本外证据时禁止盈利声明措辞（SC-SEP-02）。"""
    banned = (
        "已验证盈利",
        "verified profit",
        "guaranteed profit",
        "实测盈利已证实",
    )
    lower = text.lower()
    for b in banned:
        if b.lower() in lower or b in text:
            return False
    return True
