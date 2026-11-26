# -*- coding: utf-8 -*-
"""OpinionMerger：保留独立观点、四类分组、复核信号（R-009 AC-04）。"""

from __future__ import annotations

from typing import Any, Mapping, Optional, Sequence

from src.research.contracts.constants import FORBIDDEN_COMPOSITE_SCORE_FIELDS
from src.research.evidence.models import MergedOpinion, ReviewSignal, ValidationResult
from src.research.evidence.rules import FORBIDDEN_MERGE_FIELDS


def _reject_forbidden_fields(payload: Mapping[str, Any], *, path: str = "") -> None:
    for key, value in payload.items():
        key_l = str(key).lower()
        if key in FORBIDDEN_MERGE_FIELDS or key_l in FORBIDDEN_MERGE_FIELDS:
            loc = f"{path}.{key}" if path else str(key)
            raise ValueError(f"forbidden merge field present: {loc}")
        if key in FORBIDDEN_COMPOSITE_SCORE_FIELDS:
            loc = f"{path}.{key}" if path else str(key)
            raise ValueError(f"forbidden composite score field present: {loc}")
        if isinstance(value, Mapping):
            _reject_forbidden_fields(value, path=f"{path}.{key}" if path else str(key))
        elif isinstance(value, list):
            for i, item in enumerate(value):
                if isinstance(item, Mapping):
                    _reject_forbidden_fields(
                        item, path=f"{path}.{key}[{i}]" if path else f"{key}[{i}]"
                    )


class OpinionMerger:
    """合并有效报告：按 agent_type 保留观点；分类事实/推理/假设/风险。"""

    def merge(
        self,
        valid_reports: Sequence[Mapping[str, Any]],
        validation: ValidationResult,
        *,
        forecasts: Sequence[Mapping[str, Any]] | None = None,
        stock_code: Optional[str] = None,
        as_of: Optional[str] = None,
    ) -> MergedOpinion:
        reports = list(valid_reports or validation.effective_decision_input)
        if not reports and validation.effective_decision_input:
            reports = list(validation.effective_decision_input)

        symbol = stock_code or ""
        as_of_val = as_of or ""
        agent_opinions: dict[str, dict[str, Any]] = {}
        verified_facts: list[dict[str, Any]] = []
        agent_reasoning: list[dict[str, Any]] = []
        forecast_hypotheses: list[dict[str, Any]] = []
        risk_constraints: list[dict[str, Any]] = []

        for report in reports:
            data = dict(report)
            # 故意带入的 agent_scores / 综合分：忽略，不生成综合分，也不写入输出
            for forbidden in list(FORBIDDEN_MERGE_FIELDS | FORBIDDEN_COMPOSITE_SCORE_FIELDS):
                data.pop(forbidden, None)
                scores = data.get("agent_scores")
                if isinstance(scores, Mapping):
                    data.pop("agent_scores", None)

            agent_type = str(data.get("agent_type") or "UNKNOWN")
            if not symbol:
                symbol = str(data.get("stock_code") or "")
            if not as_of_val:
                as_of_val = str(data.get("as_of") or "")

            opinion = {
                "task_id": data.get("task_id"),
                "agent_type": agent_type,
                "direction": data.get("direction"),
                "conclusion": data.get("conclusion"),
                "status": data.get("status"),
                "positive_drivers": list(data.get("positive_drivers") or []),
                "negative_drivers": list(data.get("negative_drivers") or []),
                "missing_information": list(data.get("missing_information") or []),
                "risk_flags": list(data.get("risk_flags") or []),
            }
            # 不覆盖同 agent 已有观点（保留首次）；多份同角色则加后缀
            key = agent_type
            if key in agent_opinions:
                key = f"{agent_type}#{data.get('task_id')}"
            agent_opinions[key] = opinion

            # verified_facts：带可解析 evidence_ref 或 origin=python_tool
            for ev in data.get("evidence") or []:
                if not isinstance(ev, Mapping):
                    continue
                origin = str(ev.get("origin") or "").lower()
                source = str(ev.get("source") or "").lower()
                eid = ev.get("evidence_id") or ev.get("id")
                is_fact = (
                    origin == "python_tool"
                    or source.startswith("python_tool")
                    or bool(eid)
                )
                claim = str(ev.get("summary") or ev.get("claim") or "").strip()
                if is_fact and (claim or eid):
                    verified_facts.append(
                        {
                            "agent_type": agent_type,
                            "evidence_id": eid,
                            "summary": claim or str(eid),
                            "source": ev.get("source"),
                            "origin": ev.get("origin") or ("python_tool" if "python_tool" in source else "evidence_ref"),
                        }
                    )

            # agent_reasoning：conclusion / drivers（非事实断言）
            if data.get("conclusion"):
                agent_reasoning.append(
                    {
                        "agent_type": agent_type,
                        "kind": "conclusion",
                        "text": data.get("conclusion"),
                    }
                )
            for driver in data.get("positive_drivers") or []:
                agent_reasoning.append(
                    {"agent_type": agent_type, "kind": "positive_driver", "text": driver}
                )
            for driver in data.get("negative_drivers") or []:
                agent_reasoning.append(
                    {"agent_type": agent_type, "kind": "negative_driver", "text": driver}
                )

            # risk_constraints
            for flag in data.get("risk_flags") or []:
                risk_constraints.append(
                    {"agent_type": agent_type, "kind": "risk_flag", "text": flag}
                )
            if agent_type == "RISK" and data.get("conclusion"):
                risk_constraints.append(
                    {
                        "agent_type": agent_type,
                        "kind": "risk_conclusion",
                        "text": data.get("conclusion"),
                    }
                )
            for cond in data.get("invalidation_conditions") or []:
                risk_constraints.append(
                    {"agent_type": agent_type, "kind": "invalidation", "text": cond}
                )

        for fc in forecasts or []:
            if not isinstance(fc, Mapping):
                continue
            scenarios = fc.get("scenarios") or []
            for sc in scenarios:
                if not isinstance(sc, Mapping):
                    continue
                entry = {
                    "kind": sc.get("kind"),
                    "conditions": sc.get("conditions"),
                    "return_range": sc.get("return_range"),
                    "main_risks": list(sc.get("main_risks") or []),
                    "rationale": sc.get("rationale"),
                    "subjective_probability": sc.get("subjective_probability"),
                    "uncalibrated": True
                    if sc.get("subjective_probability") is not None
                    else sc.get("uncalibrated", True),
                    "calibrated": False,
                }
                forecast_hypotheses.append(entry)

        conflicts = list(validation.contradictions)
        signals = list(validation.review_signals)
        review_recommended = bool(conflicts or validation.critical_gaps or signals)

        # 禁止因多数 BULLISH 输出买入：最多 conflict / review_recommended
        result = MergedOpinion(
            stock_code=symbol,
            as_of=as_of_val,
            agent_opinions=agent_opinions,
            verified_facts=verified_facts,
            agent_reasoning=agent_reasoning,
            forecast_hypotheses=forecast_hypotheses,
            risk_constraints=risk_constraints,
            conflicts=conflicts,
            review_recommended=review_recommended,
            review_signals=signals,
        )
        plain = result.to_dict()
        _reject_forbidden_fields(plain)
        # 显式确保无买入/综合分键
        for banned in FORBIDDEN_MERGE_FIELDS | FORBIDDEN_COMPOSITE_SCORE_FIELDS:
            if banned in plain:
                raise ValueError(f"merge output contains forbidden field: {banned}")
        return result
