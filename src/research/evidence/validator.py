# -*- coding: utf-8 -*-
"""EvidenceValidator：逐项证据/报告校验（R-009 AC-01～03）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Mapping, Optional, Protocol, Sequence

from src.research.contracts import Direction, ResearchReport
from src.research.contracts.constants import FORBIDDEN_COMPOSITE_SCORE_FIELDS
from src.research.contracts.validation import SchemaValidationError, validate_payload
from src.research.evidence.models import (
    CHECK_FAIL,
    CHECK_MISSING,
    CHECK_PASS,
    CheckResult,
    ReportValidationOutcome,
    ReviewSignal,
    ValidationResult,
)
from src.research.evidence.rules import (
    CHK_CONTRADICTION,
    CHK_CRITICAL_GAP,
    CHK_DATA_TIME,
    CHK_EVIDENCE_EXISTS,
    CHK_FUTURE_INFO,
    CHK_SCHEMA,
    CHK_SOURCE,
    CHK_TASK_STATUS,
    DEFAULT_MIN_TRADING_DAYS,
    DEFAULT_REQUIRED_AGENTS,
    REASON_AGENT_CONFLICT,
    REASON_CRITICAL_DATA_MISSING,
    REASON_TASK_FAILED,
    SUCCESS_STATUS,
    VALID_TASK_STATUSES,
    collect_critical_missing,
    is_blocking_risk_flag,
)


class SnapshotEvidencePort(Protocol):
    """解析证据存在性（可注入；测试用 Fake）。"""

    def evidence_exists(self, evidence_id: str) -> bool: ...

    def trading_day_count(self, stock_code: str) -> Optional[int]: ...


@dataclass
class DictSnapshotContext:
    """本地 fixture 快照上下文。"""

    evidence_ids: set[str] = field(default_factory=set)
    trading_days_by_symbol: dict[str, int] = field(default_factory=dict)
    min_trading_days: int = DEFAULT_MIN_TRADING_DAYS
    snapshot_id: Optional[str] = None

    def evidence_exists(self, evidence_id: str) -> bool:
        return evidence_id in self.evidence_ids

    def trading_day_count(self, stock_code: str) -> Optional[int]:
        if stock_code in self.trading_days_by_symbol:
            return self.trading_days_by_symbol[stock_code]
        return None


def _as_report_dict(report: ResearchReport | Mapping[str, Any]) -> dict[str, Any]:
    if isinstance(report, ResearchReport):
        return report.to_dict()
    return dict(report)


def _parse_time(value: Any) -> Optional[datetime]:
    if value is None or value == "":
        return None
    text = str(value).strip()
    for fmt in (
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d",
        "%Y%m%d",
    ):
        try:
            return datetime.strptime(text[:19] if "T" in text or " " in text else text[:10], fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00").replace("+00:00", ""))
    except ValueError:
        return None


def _evidence_id(ev: Mapping[str, Any]) -> str:
    return str(ev.get("evidence_id") or ev.get("id") or "").strip()


def _available_at(ev: Mapping[str, Any]) -> Optional[str]:
    if "as_of_or_available_at" in ev and ev.get("as_of_or_available_at") not in (None, ""):
        return str(ev["as_of_or_available_at"])
    if "available_at" in ev and ev.get("available_at") not in (None, ""):
        return str(ev["available_at"])
    return None


def _event_time(ev: Mapping[str, Any]) -> Optional[str]:
    if ev.get("event_time"):
        return str(ev["event_time"])
    payload = ev.get("payload")
    if isinstance(payload, Mapping):
        for key in ("event_time", "published_at", "timestamp"):
            if payload.get(key):
                return str(payload[key])
    return None


def _is_tool_stat_evidence(ev: Mapping[str, Any]) -> bool:
    origin = str(ev.get("origin") or "").lower()
    source = str(ev.get("source") or "").lower()
    return origin == "python_tool" or source.startswith("python_tool") or "tool_stat" in source


class EvidenceValidator:
    """对每条 ResearchReport 执行 Schema/状态/时间/来源/存在/未来/矛盾/缺失检查。"""

    def __init__(
        self,
        *,
        required_agents: Sequence[str] = DEFAULT_REQUIRED_AGENTS,
        min_trading_days: int = DEFAULT_MIN_TRADING_DAYS,
    ) -> None:
        self.required_agents = tuple(required_agents)
        self.min_trading_days = int(min_trading_days)

    def validate(
        self,
        reports: Sequence[ResearchReport | Mapping[str, Any]],
        snapshot_ctx: SnapshotEvidencePort | DictSnapshotContext,
        *,
        stock_code: Optional[str] = None,
        forecasts: Sequence[Mapping[str, Any]] | None = None,
    ) -> ValidationResult:
        _ = forecasts  # 校验入口可携带；合并阶段消费
        outcomes: list[ReportValidationOutcome] = []
        for report in reports:
            outcomes.append(self._validate_one(report, snapshot_ctx))

        # 跨报告明显矛盾（D-03.1）与 soft_divergence
        cross_contras, soft = self._cross_agent_contradictions(outcomes)
        for o_idx, outcome in enumerate(outcomes):
            if not outcome.overall_valid:
                continue
            added = [c for c in cross_contras if outcome.task_id in c or outcome.agent_type in c]
            if added or soft:
                checks = list(outcome.checks)
                if added:
                    checks.append(
                        CheckResult(
                            code=CHK_CONTRADICTION,
                            status=CHECK_FAIL,
                            message="; ".join(added),
                            related_refs=[outcome.task_id],
                        )
                    )
                # 矛盾不自动使报告无效（保留独立观点供合并）；记入 contradictions 并触发复核
                outcomes[o_idx] = ReportValidationOutcome(
                    task_id=outcome.task_id,
                    stock_code=outcome.stock_code,
                    snapshot_id=outcome.snapshot_id,
                    agent_type=outcome.agent_type,
                    status=outcome.status,
                    overall_valid=outcome.overall_valid,
                    checks=checks,
                    rejection_reasons=outcome.rejection_reasons,
                    critical_gaps=outcome.critical_gaps,
                    contradictions=list(outcome.contradictions) + added,
                    soft_divergence=list(outcome.soft_divergence) + list(soft),
                    report=outcome.report,
                    gaps_evaluated=True,
                )

        # 必需角色失败 → 关键缺失（D-04.3）
        role_gaps = self._required_agent_gaps(outcomes)
        if role_gaps:
            # 挂到首个 outcome 或合成记录
            if outcomes:
                first = outcomes[0]
                outcomes[0] = ReportValidationOutcome(
                    task_id=first.task_id,
                    stock_code=first.stock_code,
                    snapshot_id=first.snapshot_id,
                    agent_type=first.agent_type,
                    status=first.status,
                    overall_valid=first.overall_valid,
                    checks=list(first.checks)
                    + [
                        CheckResult(
                            code=CHK_CRITICAL_GAP,
                            status=CHECK_FAIL,
                            message="; ".join(role_gaps),
                            related_refs=list(self.required_agents),
                        )
                    ],
                    rejection_reasons=first.rejection_reasons,
                    critical_gaps=list(first.critical_gaps) + role_gaps,
                    contradictions=first.contradictions,
                    soft_divergence=first.soft_divergence,
                    report=first.report,
                    gaps_evaluated=True,
                )

        # 快照窗口不足（D-04.2）
        symbol = stock_code or (outcomes[0].stock_code if outcomes else "")
        window_gaps = self._window_gaps(symbol, snapshot_ctx)
        if window_gaps and outcomes:
            first = outcomes[0]
            outcomes[0] = ReportValidationOutcome(
                task_id=first.task_id,
                stock_code=first.stock_code,
                snapshot_id=first.snapshot_id,
                agent_type=first.agent_type,
                status=first.status,
                overall_valid=first.overall_valid,
                checks=list(first.checks)
                + [
                    CheckResult(
                        code=CHK_CRITICAL_GAP,
                        status=CHECK_MISSING if "声明缺失" in window_gaps[0] else CHECK_FAIL,
                        message=window_gaps[0],
                        related_refs=[symbol],
                    )
                ],
                rejection_reasons=first.rejection_reasons,
                critical_gaps=list(first.critical_gaps) + window_gaps,
                contradictions=first.contradictions,
                soft_divergence=first.soft_divergence,
                report=first.report,
                gaps_evaluated=True,
            )

        effective: list[Mapping[str, Any]] = []
        rejections: list[str] = []
        gaps: list[str] = []
        contras: list[str] = list(cross_contras)
        soft_all: list[str] = list(soft)
        for o in outcomes:
            rejections.extend(o.rejection_reasons)
            gaps.extend(o.critical_gaps)
            contras.extend([c for c in o.contradictions if c not in contras])
            soft_all.extend([s for s in o.soft_divergence if s not in soft_all])
            if o.overall_valid and o.report is not None:
                effective.append(o.report)

        # 去重 gaps
        gaps = list(dict.fromkeys(gaps))
        rejections = list(dict.fromkeys(rejections))

        signals = self._build_review_signals(
            stock_code=symbol,
            outcomes=outcomes,
            contradictions=contras,
            critical_gaps=gaps,
        )

        return ValidationResult(
            outcomes=outcomes,
            effective_decision_input=effective,
            rejection_reasons=rejections,
            critical_gaps=gaps,
            contradictions=contras,
            soft_divergence=soft_all,
            review_signals=signals,
            gaps_evaluated=True,
        )

    def _validate_one(
        self,
        report: ResearchReport | Mapping[str, Any],
        snapshot_ctx: SnapshotEvidencePort | DictSnapshotContext,
    ) -> ReportValidationOutcome:
        raw = _as_report_dict(report)
        snapshot_id = None
        meta = raw.get("_meta") if isinstance(raw.get("_meta"), Mapping) else {}
        if meta:
            snapshot_id = meta.get("snapshot_id")
        if snapshot_id is None and isinstance(snapshot_ctx, DictSnapshotContext):
            snapshot_id = snapshot_ctx.snapshot_id

        checks: list[CheckResult] = []
        rejection: list[str] = []
        gaps: list[str] = []
        contras: list[str] = []

        task_id = str(raw.get("task_id") or "")
        stock_code = str(raw.get("stock_code") or "")
        agent_type = str(raw.get("agent_type") or "")
        status = str(raw.get("status") or "")

        # --- CHK_SCHEMA ---
        schema_ok = True
        schema_msg = "schema ok"
        # 剥离 _meta 再校验 Schema（_meta 非协议字段）
        schema_payload = {k: v for k, v in raw.items() if k != "_meta"}
        try:
            if any(k in schema_payload for k in FORBIDDEN_COMPOSITE_SCORE_FIELDS):
                raise SchemaValidationError("forbidden composite score field")
            validate_payload("research_report", schema_payload)
            # UNCERTAIN 需 missing_information（from_dict 约束）
            direction = schema_payload.get("direction")
            missing = schema_payload.get("missing_information") or []
            if direction == Direction.UNCERTAIN.value and not missing:
                raise SchemaValidationError(
                    "direction=UNCERTAIN requires non-empty missing_information"
                )
        except (SchemaValidationError, ValueError, TypeError, KeyError) as exc:
            schema_ok = False
            schema_msg = str(exc)
        checks.append(
            CheckResult(
                code=CHK_SCHEMA,
                status=CHECK_PASS if schema_ok else CHECK_FAIL,
                message=schema_msg,
                related_refs=[task_id] if task_id else [],
            )
        )
        if not schema_ok:
            rejection.append(f"CHK_SCHEMA:{schema_msg}")

        # --- CHK_TASK_STATUS ---
        if status not in VALID_TASK_STATUSES:
            checks.append(
                CheckResult(
                    code=CHK_TASK_STATUS,
                    status=CHECK_FAIL,
                    message=f"illegal status literal: {status!r} (expected {sorted(VALID_TASK_STATUSES)})",
                    related_refs=[task_id],
                )
            )
            # 非法字面量同时视为 Schema/枚举拒绝
            if schema_ok:
                checks.append(
                    CheckResult(
                        code=CHK_SCHEMA,
                        status=CHECK_FAIL,
                        message=f"status not in R-001 enum: {status!r}",
                        related_refs=[task_id],
                    )
                )
            rejection.append(f"CHK_TASK_STATUS:illegal:{status}")
            status_ok = False
        elif status != SUCCESS_STATUS:
            checks.append(
                CheckResult(
                    code=CHK_TASK_STATUS,
                    status=CHECK_FAIL,
                    message=f"status={status} is not successful research",
                    related_refs=[task_id, stock_code, str(snapshot_id or "")],
                )
            )
            rejection.append(f"CHK_TASK_STATUS:{status}")
            status_ok = False
        else:
            checks.append(
                CheckResult(
                    code=CHK_TASK_STATUS,
                    status=CHECK_PASS,
                    message="status=SUCCESS",
                    related_refs=[task_id],
                )
            )
            status_ok = True

        evidence_list = list(raw.get("evidence") or []) if isinstance(raw.get("evidence"), list) else []
        direction = str(raw.get("direction") or "")
        as_of = str(raw.get("as_of") or "")
        as_of_dt = _parse_time(as_of)

        # --- 证据级检查 ---
        source_fail = False
        exists_fail = False
        time_fail = False
        time_missing = False
        future_fail = False
        event_waived = False

        if not evidence_list:
            # 空 evidence + BULLISH/BEARISH → 关键缺失（D-04.4），走 gap 而非仅 SOURCE
            if direction in (Direction.BULLISH.value, Direction.BEARISH.value) and status_ok and schema_ok:
                gap = "empty evidence with directional conclusion"
                gaps.append(gap)
                checks.append(
                    CheckResult(
                        code=CHK_CRITICAL_GAP,
                        status=CHECK_FAIL,
                        message=gap,
                        related_refs=[task_id],
                    )
                )
                rejection.append(f"CHK_CRITICAL_GAP:{gap}")
            else:
                checks.append(
                    CheckResult(
                        code=CHK_SOURCE,
                        status=CHECK_PASS,
                        message="no evidence items (non-directional or already invalid)",
                        related_refs=[task_id],
                    )
                )
        else:
            for ev in evidence_list:
                if not isinstance(ev, Mapping):
                    exists_fail = True
                    checks.append(
                        CheckResult(
                            code=CHK_EVIDENCE_EXISTS,
                            status=CHECK_FAIL,
                            message="evidence item not an object",
                            related_refs=[task_id],
                        )
                    )
                    continue
                eid = _evidence_id(ev)
                source = str(ev.get("source") or "").strip()
                if not source:
                    source_fail = True
                    checks.append(
                        CheckResult(
                            code=CHK_SOURCE,
                            status=CHECK_FAIL,
                            message="Evidence.source empty",
                            related_refs=[eid or task_id],
                        )
                    )
                else:
                    checks.append(
                        CheckResult(
                            code=CHK_SOURCE,
                            status=CHECK_PASS,
                            message=f"source={source}",
                            related_refs=[eid],
                        )
                    )

                if not eid or not snapshot_ctx.evidence_exists(eid):
                    exists_fail = True
                    checks.append(
                        CheckResult(
                            code=CHK_EVIDENCE_EXISTS,
                            status=CHECK_FAIL,
                            message=f"evidence_ref missing or unresolved: {eid!r}",
                            related_refs=[eid or task_id],
                        )
                    )
                else:
                    checks.append(
                        CheckResult(
                            code=CHK_EVIDENCE_EXISTS,
                            status=CHECK_PASS,
                            message=f"evidence exists: {eid}",
                            related_refs=[eid],
                        )
                    )

                # 时间：可得时间 + 事件时间（D-02）
                avail = _available_at(ev)
                event_t = _event_time(ev)
                tool_stat = _is_tool_stat_evidence(ev)

                if avail is None:
                    time_missing = True
                    checks.append(
                        CheckResult(
                            code=CHK_DATA_TIME,
                            status=CHECK_MISSING,
                            message="missing as_of_or_available_at/available_at",
                            related_refs=[eid],
                        )
                    )
                else:
                    avail_dt = _parse_time(avail)
                    if as_of_dt and avail_dt and avail_dt > as_of_dt:
                        future_fail = True
                        time_fail = True
                        checks.append(
                            CheckResult(
                                code=CHK_FUTURE_INFO,
                                status=CHECK_FAIL,
                                message=f"available_at {avail} > as_of {as_of}",
                                related_refs=[eid],
                            )
                        )
                        checks.append(
                            CheckResult(
                                code=CHK_DATA_TIME,
                                status=CHECK_FAIL,
                                message=f"available_at exceeds as_of",
                                related_refs=[eid],
                            )
                        )
                    else:
                        checks.append(
                            CheckResult(
                                code=CHK_DATA_TIME,
                                status=CHECK_PASS,
                                message=f"available_at ok: {avail}",
                                related_refs=[eid],
                            )
                        )

                if event_t is None:
                    if tool_stat:
                        event_waived = True
                        checks.append(
                            CheckResult(
                                code=CHK_DATA_TIME,
                                status=CHECK_PASS,
                                message="event_time_waived=tool_stat",
                                related_refs=[eid],
                                extras={"event_time_waived": "tool_stat"},
                            )
                        )
                    else:
                        # 事件/公告类缺事件时间 → MISSING
                        time_missing = True
                        checks.append(
                            CheckResult(
                                code=CHK_DATA_TIME,
                                status=CHECK_MISSING,
                                message="missing event_time/published_at/timestamp",
                                related_refs=[eid],
                            )
                        )
                else:
                    event_dt = _parse_time(event_t)
                    if as_of_dt and event_dt and event_dt > as_of_dt:
                        future_fail = True
                        time_fail = True
                        checks.append(
                            CheckResult(
                                code=CHK_FUTURE_INFO,
                                status=CHECK_FAIL,
                                message=f"event_time {event_t} > as_of {as_of}",
                                related_refs=[eid],
                            )
                        )
                        checks.append(
                            CheckResult(
                                code=CHK_DATA_TIME,
                                status=CHECK_FAIL,
                                message="event_time exceeds as_of",
                                related_refs=[eid],
                            )
                        )

        if source_fail:
            rejection.append("CHK_SOURCE:empty")
        if exists_fail:
            rejection.append("CHK_EVIDENCE_EXISTS:missing")
        if time_fail or future_fail:
            rejection.append("CHK_FUTURE_INFO:or_DATA_TIME")
        if time_missing:
            rejection.append("CHK_DATA_TIME:MISSING")

        tool_stat_only_directional = False
        # 工具数值 waived 不得单独支撑 BULLISH/BEARISH 买入证据
        if (
            event_waived
            and direction in (Direction.BULLISH.value, Direction.BEARISH.value)
            and evidence_list
            and all(_is_tool_stat_evidence(e) for e in evidence_list if isinstance(e, Mapping))
        ):
            tool_stat_only_directional = True
            gap = "tool_stat evidence alone cannot support directional buy evidence"
            gaps.append(gap)
            checks.append(
                CheckResult(
                    code=CHK_CRITICAL_GAP,
                    status=CHECK_FAIL,
                    message=gap,
                    related_refs=[task_id],
                )
            )
            rejection.append(f"CHK_CRITICAL_GAP:{gap}")

        # --- 报告内矛盾 D-03.2 ---
        risk_flags = [str(x) for x in (raw.get("risk_flags") or [])]
        if direction == Direction.BULLISH.value and any(is_blocking_risk_flag(f) for f in risk_flags):
            msg = "BULLISH with blocking risk_flags"
            contras.append(msg)
            checks.append(
                CheckResult(
                    code=CHK_CONTRADICTION,
                    status=CHECK_FAIL,
                    message=msg,
                    related_refs=[task_id],
                )
            )

        # --- 关键缺失 D-04.1 ---
        missing_info = [str(x) for x in (raw.get("missing_information") or [])]
        crit_missing = collect_critical_missing(missing_info)
        if crit_missing and status_ok:
            for item in crit_missing:
                gaps.append(f"missing_information:{item}")
            checks.append(
                CheckResult(
                    code=CHK_CRITICAL_GAP,
                    status=CHECK_FAIL,
                    message=f"critical missing: {crit_missing}",
                    related_refs=[task_id],
                )
            )

        # 有效性：Schema + SUCCESS + 证据路径无 FAIL/MISSING 拒绝项
        invalid_checks = {
            CHK_SCHEMA,
            CHK_TASK_STATUS,
            CHK_SOURCE,
            CHK_EVIDENCE_EXISTS,
            CHK_DATA_TIME,
            CHK_FUTURE_INFO,
        }
        hard_fail = any(
            c.code in invalid_checks and c.status in (CHECK_FAIL, CHECK_MISSING) for c in checks
        )
        # 空证据方向性结论 / 仅 tool_stat 支撑方向 → 拒绝入有效输入
        empty_dir_reject = any(
            c.code == CHK_CRITICAL_GAP and "empty evidence" in c.message for c in checks
        )
        overall_valid = (
            schema_ok
            and status_ok
            and not hard_fail
            and not empty_dir_reject
            and not tool_stat_only_directional
        )

        # 始终保留规范化报告副本供矛盾检测（含无效项的方向）；仅 overall_valid 进入 effective
        report_out = dict(schema_payload) if schema_ok else dict(raw)
        report_out["_meta"] = {
            **(dict(meta) if meta else {}),
            "snapshot_id": snapshot_id,
            "mock": (meta.get("data_identity") == "mock"
                     or bool(meta.get("mock", meta.get("data_identity") != "real"))),
            "overall_valid": overall_valid,
        }

        return ReportValidationOutcome(
            task_id=task_id or "<missing_task_id>",
            stock_code=stock_code,
            snapshot_id=str(snapshot_id) if snapshot_id is not None else None,
            agent_type=agent_type,
            status=status or "<missing>",
            overall_valid=overall_valid,
            checks=checks,
            rejection_reasons=rejection,
            critical_gaps=list(dict.fromkeys(gaps)),
            contradictions=contras,
            soft_divergence=[],
            report=report_out,
            gaps_evaluated=True,
        )

    def _cross_agent_contradictions(
        self, outcomes: Sequence[ReportValidationOutcome]
    ) -> tuple[list[str], list[str]]:
        """D-03.1：≥2 SUCCESS Agent 且 BULLISH vs BEARISH → 明显矛盾；NEUTRAL/UNCERTAIN → soft。"""
        dirs: dict[str, tuple[str, str]] = {}
        for o in outcomes:
            if o.status != SUCCESS_STATUS:
                continue
            direction = (o.report or {}).get("direction") if o.report else None
            if not direction or not o.agent_type:
                continue
            dirs[o.agent_type] = (o.task_id, str(direction))
        return self._contradiction_from_dirs(dirs)

    def _contradiction_from_dirs(
        self, dirs: Mapping[str, tuple[str, str]]
    ) -> tuple[list[str], list[str]]:
        bullish = [(a, t, d) for a, (t, d) in dirs.items() if d == Direction.BULLISH.value]
        bearish = [(a, t, d) for a, (t, d) in dirs.items() if d == Direction.BEARISH.value]
        soft_agents = [
            (a, t, d)
            for a, (t, d) in dirs.items()
            if d in (Direction.NEUTRAL.value, Direction.UNCERTAIN.value)
        ]
        contras: list[str] = []
        soft: list[str] = []
        if bullish and bearish:
            contras.append(
                f"AGENT_CONFLICT: { [x[0] for x in bullish] } BULLISH vs { [x[0] for x in bearish] } BEARISH"
            )
        if (bullish or bearish) and soft_agents:
            soft.append(
                f"soft_divergence: directional={ [x[0] for x in bullish+bearish] } "
                f"with {[x[0]+':'+x[2] for x in soft_agents]}"
            )
        return contras, soft

    def _required_agent_gaps(self, outcomes: Sequence[ReportValidationOutcome]) -> list[str]:
        present_ok = {
            o.agent_type for o in outcomes if o.status == SUCCESS_STATUS and o.overall_valid
        }
        present_any = {o.agent_type for o in outcomes}
        gaps: list[str] = []
        for agent in self.required_agents:
            if agent not in present_any:
                gaps.append(f"required agent missing entirely: {agent}")
            elif agent not in present_ok:
                # 有报告但失败/无效
                failed = [o for o in outcomes if o.agent_type == agent]
                if failed and any(o.status != SUCCESS_STATUS for o in failed):
                    gaps.append(f"required agent task failed: {agent}")
                elif agent not in present_ok:
                    gaps.append(f"required agent invalid: {agent}")
        return gaps

    def _window_gaps(
        self, stock_code: str, snapshot_ctx: SnapshotEvidencePort | DictSnapshotContext
    ) -> list[str]:
        count = snapshot_ctx.trading_day_count(stock_code)
        if count is None:
            return [f"trading window 声明缺失 for {stock_code}"]
        min_days = self.min_trading_days
        if isinstance(snapshot_ctx, DictSnapshotContext):
            min_days = snapshot_ctx.min_trading_days
        if count < min_days:
            return [f"trading window insufficient: {count} < {min_days}"]
        return []

    def _build_review_signals(
        self,
        *,
        stock_code: str,
        outcomes: Sequence[ReportValidationOutcome],
        contradictions: Sequence[str],
        critical_gaps: Sequence[str],
    ) -> list[ReviewSignal]:
        signals: list[ReviewSignal] = []
        task_ids = [o.task_id for o in outcomes]
        if contradictions:
            signals.append(
                ReviewSignal(
                    reason_codes=[REASON_AGENT_CONFLICT],
                    stock_code=stock_code,
                    task_ids=task_ids,
                    details={"contradictions": list(contradictions)},
                )
            )
        if critical_gaps:
            signals.append(
                ReviewSignal(
                    reason_codes=[REASON_CRITICAL_DATA_MISSING],
                    stock_code=stock_code,
                    task_ids=task_ids,
                    details={"critical_gaps": list(critical_gaps)},
                )
            )
        failed_tasks = [
            o.task_id for o in outcomes if o.status in VALID_TASK_STATUSES and o.status != SUCCESS_STATUS
        ]
        if failed_tasks or any("task failed" in g for g in critical_gaps):
            signals.append(
                ReviewSignal(
                    reason_codes=[REASON_TASK_FAILED],
                    stock_code=stock_code,
                    task_ids=failed_tasks or task_ids,
                    details={"failed_statuses": [o.status for o in outcomes if o.task_id in (failed_tasks or [])]},
                )
            )
        return signals
