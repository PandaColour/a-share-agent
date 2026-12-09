"""Capture original Monday reports and join them to frozen weekend evidence."""
from datetime import timedelta
import hashlib
import json
from mmap import ACCESS_READ, mmap
from pathlib import Path
import re
from uuid import uuid4

from src.research.desktop_report import validate_report, validate_report_identity
from src.research.holding_history import _summary
from src.research.industrial_evidence import cutoff_datetime
from src.research.report_retention import SYMBOL, _safe
from src.utils.hold_stock_io import atomic_write_text


def _encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def _digest(value):
    return hashlib.sha256(value).hexdigest()


def _source(path, sha256, **fields):
    return dict(path=str(path), sha256=sha256, **fields)


def _day(value):
    return cutoff_datetime(value).date().isoformat()


def _monday(value):
    day = cutoff_datetime(value).date()
    return (day - timedelta(days=day.weekday())).isoformat()


def _project(path, fields, *, hash_source=True):
    # Our large JSON archives use indent=2. Top-level member boundaries let us
    # decode just the wanted sections without duplicating full archived histories.
    with path.open("rb") as stream, mmap(stream.fileno(), 0, access=ACCESS_READ) as content:
        digest = _digest(content) if hash_source else None
        keys = list(re.finditer(rb'(?m)^  "([^"\\]+)": ', content))
        if not keys or content[:4] != b'{\n  ':
            return {k: v for k, v in json.loads(content[:]).items() if k in fields}, digest
        result = {}
        for index, key in enumerate(keys):
            name = key[1].decode("utf-8")
            if name in fields:
                stop = keys[index + 1].start() if index + 1 < len(keys) else content.rfind(b"}")
                result[name] = json.loads(content[key.end():stop].strip().removesuffix(b","))
        return result, digest


def _paths(root, monday):
    yield root / "大盘" / f"{monday}.json"
    for folder in root.iterdir():
        if SYMBOL.fullmatch(folder.name):
            yield folder / f"{monday}.json"
    for runs in (root / monday / "runs", root / "runs"):
        yield from runs.glob("*/outcome.json")
    yield from (root / "history").glob("*/full_analysis.json")
    yield root / "full_analysis.json"


def _read_candidates(root, monday, cutoff):
    for path in sorted(set(_paths(root, monday))):
        if not _safe(root, path) or not path.is_file():
            continue
        try:
            identity, _ = _project(path, {"report_kind", "ok", "task_id", "generated_at", "as_of", "status"},
                                   hash_source=False)
            if (identity.get("report_kind") not in {"selection", "prediction"} or identity.get("ok") is not True
                    or identity.get("status") in {"FAILED", "CANCELLED", "PARTIAL"} or not identity.get("task_id")):
                continue
            generated = identity["generated_at"]
            stamp = cutoff_datetime(generated)
            if len(generated) <= 10 or stamp.date().isoformat() != monday or stamp > cutoff:
                continue
            if identity.get("as_of") and _day(identity["as_of"]) > monday:
                continue
            content = path.read_bytes()
            report = json.loads(content)
            kind = report.get("report_kind")
            if any(report.get(key) != value for key, value in identity.items()):
                continue
            if not isinstance(report["task_id"], str):
                continue
            if kind == "prediction" and ("stock_runs" in report or report["task_id"].startswith("holding-")):
                continue
            validate_report(report)
            if kind == "selection":
                validate_report_identity(dict(report, stocks=[*report.get("selected_stocks", []),
                                                              *report.get("pending_candidates", [])]))
            for stock in [*report["stocks"], *report.get("pending_candidates", [])]:
                if not SYMBOL.fullmatch(stock["symbol"]):
                    raise ValueError("基线包含无效股票代码")
            if path.name == f"{monday}.json":
                if (kind == "selection" and path.parent.name != "大盘") or (
                    kind == "prediction" and [r["symbol"] for r in report["stocks"]] != [path.parent.name]
                ):
                    continue
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
        yield stamp, path, report, _source(path, _digest(content), task_id=report["task_id"],
                                         generated_at=generated, kind=kind)


def _select_rows(report, source):
    selected = {}
    for field in ("stocks", "selected_stocks", "pending_candidates"):
        for stock in report.get(field) or []:
            selected.setdefault(stock["symbol"], dict(
                symbol=stock["symbol"], name=stock.get("name") or stock["symbol"],
                hotspot_roles=stock.get("hotspot_roles") or [], hotspot_ids=stock.get("hotspot_ids") or [],
                selection_status=stock.get("selection_status") or ("PENDING" if field == "pending_candidates" else "APPROVED"),
                original_reason=stock.get("selection_reason") or stock.get("monitor_reason"),
                quarter_outlook=stock.get("quarter_outlook"), evidence_ids=stock.get("evidence_ids") or [],
                source=source,
            ))
    return list(selected.values())


def _holding_row(report, row, source):
    summary = _summary(dict(report=report, row=row, path=source["path"]))
    conclusion = summary["final_conclusion"] or row.get("decision")
    if isinstance(conclusion, dict):
        conclusion = {k: conclusion[k] for k in ("label", "reason", "evidence_ids") if k in conclusion}
    return dict(symbol=row["symbol"], name=row.get("name") or row["symbol"], original_conclusion=conclusion,
                anchor=summary["anchor"], week=summary["week"], month=summary["month"], source=source)


def _capture_record(root, as_of):
    from src.research.weekend_review import review_cutoff

    monday, cutoff = _monday(as_of), review_cutoff(as_of)
    selection = None
    holding = {}
    for stamp, path, report, source in _read_candidates(root, monday, cutoff):
        kind = report["report_kind"]
        # Resolve duplicate publications deterministically in favor of the dated
        # archive on equal publication time, just as report retention does.
        rank = (stamp, path.stem == monday, str(path))
        if kind == "selection":
            if selection is None or rank > selection[0]:
                hotspots = [{k: item[k] for k in ("id", "name", "heat_reason", "business_model",
                            "evidence_ids", "selected_symbols") if k in item} for item in report.get("hotspots", [])]
                selection = rank, _select_rows(report, source), hotspots, source
        else:
            for row in report["stocks"]:
                symbol = row["symbol"]
                if symbol not in holding or rank > holding[symbol][0]:
                    holding[symbol] = rank, _holding_row(report, row, source)
    return dict(monday=monday, selection_rows=selection[1] if selection else [],
                selection_source=selection[3] if selection else None, hotspots=selection[2] if selection else [],
                holding_rows=[holding[symbol][1] for symbol in sorted(holding)])


def read_monday_baseline(path):
    envelope = json.loads(Path(path).read_text(encoding="utf-8"))
    record = envelope["record"]
    if _digest(_encoded(record).encode("utf-8")) != envelope.get("sha256"):
        raise ValueError("周一基线哈希校验失败")
    return record


def capture_monday_baseline(root, as_of):
    """Freeze the original same-week Monday reports before retention can move them."""
    root = Path(root).resolve()
    day = _day(as_of)
    path = root / "复盘" / "周一基线" / f"{day}.json"
    if not path.exists():
        record = _capture_record(root, as_of)
        envelope = dict(record=record, sha256=_digest(_encoded(record).encode("utf-8")))
        path.parent.mkdir(parents=True, exist_ok=True)
        candidate = path.with_name(f".{path.stem}-{uuid4().hex}.json")
        atomic_write_text(candidate, _encoded(envelope))
        try:
            path.hardlink_to(candidate)
        except FileExistsError:
            pass
        finally:
            candidate.unlink(missing_ok=True)
    if read_monday_baseline(path)["monday"] != _monday(as_of):
        raise ValueError("周一基线日期与复盘周不一致")
    return path


def _complete_sessions(raw, cutoff):
    sessions = []
    seen = set()
    for row in raw.get("calendar", []):
        value = row["cal_date"]
        day = f"{value[:4]}-{value[4:6]}-{value[6:]}"
        if day in seen or str(row["is_open"]) not in {"0", "1"}:
            raise ValueError("冻结交易日历包含重复或无效日期")
        cutoff_datetime(day)
        seen.add(day)
        if str(row["is_open"]) == "1":
            sessions.append(day)
    sessions.sort()
    latest = max((day for day in sessions if cutoff_datetime(day + "T15:00:00+08:00") <= cutoff), default=None)
    return sessions, latest


def _progress(bars, start, end, sessions):
    from src.research.weekend_review import _finite

    missing = dict(start_date=start, end_date=end, return_pct=None, status="DATA_UNAVAILABLE",
                   reason="缺少同一复权尺度的原基准或最新完整交易日收盘价。")
    if not start or not end or start >= end or start not in sessions:
        return missing
    relevant = [bar for bar in bars if bar.get("date") in (start, end)]
    prices = {bar["date"]: bar.get("close") for bar in relevant}
    if len(relevant) != 2 or len(prices) != 2 or not all(_finite(v) and v > 0 for v in prices.values()):
        return missing
    return dict(start_date=start, end_date=end, return_pct=(prices[end] / prices[start] - 1) * 100,
                status="AVAILABLE", reason="同一复权尺度的两日收盘收益，供观察进展。")


def _article_reason(text, limit=800):
    if isinstance(text, str) and len(text) > limit:
        return text[:limit] + "…（原文见周一基线档案）"
    return text


def _holding_input(row, bars, sessions, latest, cutoff):
    from src.research.weekend_review import FORECAST_HORIZONS, evaluate_forecast

    result = dict(row)
    conclusion = row["original_conclusion"]
    if isinstance(conclusion, dict):
        result["original_conclusion"] = {
            key: _article_reason(conclusion[key]) if key == "reason" else conclusion[key]
            for key in ("label", "reason", "evidence_ids") if key in conclusion
        }
    anchor = row["anchor"]["date"]
    progress = _progress(bars, anchor, latest, sessions)
    for horizon, length in FORECAST_HORIZONS.items():
        original = row[horizon]
        if not original:
            result[horizon] = dict(original=None, evaluation=None, progress=None)
            continue
        forecast = dict(symbol=row["symbol"], horizon=horizon, anchor_date=anchor,
                        horizon_sessions=original.get("horizon_sessions", length),
                        due_date=original.get("due_date"), predicted_return_pct=original.get("predicted_return_pct"),
                        range_pct=original.get("range_pct"), source_report=row["source"]["path"],
                        generated_at=row["source"]["generated_at"])
        evaluation = evaluate_forecast(forecast, bars, sessions, cutoff.isoformat())
        fields = ("horizon_sessions", "due_date", "predicted_return_pct", "range_pct", "reason", "evidence_ids")
        excerpt = {key: _article_reason(original[key]) if key == "reason" else original[key]
                   for key in fields if key in original}
        result[horizon] = dict(original=excerpt, evaluation=evaluation, progress=progress)
    return result


def _selection_input(row, bars, sessions, latest, summaries):
    result = dict(row)
    review = (summaries or {}).get(row["symbol"]) or {}
    unavailable = "待按本周冻结证据核验。" if summaries is None else "本次复盘没有该股的新增业务证据。"
    result["current_change"] = review.get("summary") or unavailable
    result["evidence"] = list(review.get("evidence_ids") or [])
    # Review history/evaluation IDs mix business, price and interpretation. Without
    # a typed business-evidence catalog they cannot prove industrial fulfillment.
    result["business_evidence_ids"] = []
    result["validation_status"] = "仍待验证" if summaries is None or result["evidence"] else "资料不足"
    original = row.get("quarter_outlook") or {}
    result["quarter_progress"] = _progress(bars, original.get("reference_date"), latest, sessions)
    return result


def _hotspot_inputs(hotspots, reviews):
    # Review hotspot identifiers are exact names. Selection h1/h2 identifiers
    # are report-local, so matching their numbers across reports is unsafe.
    by_name = {}
    for review in reviews or []:
        by_name.setdefault(review["hotspot"], []).append(review)
    result = []
    for hotspot in hotspots:
        matches = by_name.get(hotspot["name"], [])
        review = matches[0] if len(matches) == 1 else {}
        evidence = review.get("evidence_ids") or []
        change = review.get("summary") if evidence else None
        unavailable = "待按本周冻结证据核验。" if reviews is None else "本周缺少与周一同名热点可对应的复盘证据。"
        result.append(dict(hotspot, weekly_evidence_ids=evidence if change else [], current_change=change or unavailable))
    return result


def _read_review(root, day):
    report_path = root / "复盘" / f"{day}.json"
    fields = {"ok", "status", "report_kind", "data_identity", "mock", "is_mock", "task_id", "as_of",
              "cutoff", "generated_at", "lessons", "lesson_registry", "limitations", "stock_reviews",
              "hotspot_reviews", "weekly_baseline_path", "weekly_baseline_sha256", "weekly_raw_sha256",
              "errors", "summary"}
    review, digest = _project(report_path, fields)
    validate_report_identity(review)
    if (review.get("ok") is not True or review.get("status") != "SUCCESS" or review.get("errors")
            or review.get("report_kind") != "review" or _day(review["as_of"]) != day):
        raise ValueError("只有成功的同日真实复盘可生成复盘公众号")
    task = review["task_id"]
    if not re.fullmatch(r"review-[a-zA-Z0-9_-]+", task):
        raise ValueError("复盘任务身份无效")
    return review, _source(report_path, digest, task_id=task, kind="review")


def build_monday_comparison(baseline, raw, cutoff, *, stock_reviews=None, hotspot_reviews=None):
    """Compare Monday's frozen cohort using the same market snapshot as the review."""
    from src.research.weekend_review import FORECAST_HORIZONS, review_metrics

    sessions, latest = _complete_sessions(raw, cutoff)
    completed = {session for session in sessions if latest and session <= latest}
    bars = {symbol: [bar for bar in rows if bar.get("date") in completed]
            for symbol, rows in raw.get("bars", {}).items()}
    summaries = {row["symbol"]: row for row in stock_reviews} if stock_reviews is not None else None
    selection = [_selection_input(row, bars.get(row["symbol"], []), sessions, latest, summaries)
                 for row in baseline["selection_rows"]]
    holding = [_holding_input(row, bars.get(row["symbol"], []), sessions, latest, cutoff)
               for row in baseline["holding_rows"]]
    by_horizon = {h: [row[h]["evaluation"] for row in holding if row[h]["evaluation"]] for h in FORECAST_HORIZONS}
    metrics = review_metrics([item for group in by_horizon.values() for item in group])
    metrics.update(selection_count=len(selection), holding_count=len(holding),
                   by_horizon={h: review_metrics(group) for h, group in by_horizon.items()})
    limitations = []
    if not baseline["selection_source"]:
        limitations.append("本周缺少周一基线：未找到可确认发布时间的成功选股原报告。")
    if not holding:
        limitations.append("本周缺少周一基线：未找到可确认发布时间的成功个股预测原报告。")
    if not latest:
        limitations.append("冻结的交易日历没有可确认的完整交易日，无法计算价格进展。")
    limitations.append("季度情景只观察进展；板块或个股涨跌无法单独验证产业传导。")
    return dict(monday=baseline["monday"], latest_complete_session=latest, selection_rows=selection,
                holding_rows=holding, hotspots=_hotspot_inputs(baseline["hotspots"], hotspot_reviews),
                metrics=metrics, limitations=limitations)


def build_weekly_article_inputs(root, day):
    """Join a successful review's immutable evidence to the original Monday cohort."""
    root, day = Path(root).resolve(), _day(day)
    review, review_source = _read_review(root, day)
    cutoff = cutoff_datetime(review["cutoff"])
    if cutoff.date().isoformat() != day or cutoff > cutoff_datetime(review["generated_at"]):
        raise ValueError("复盘截止时间与发布时间不一致")
    task = review["task_id"]
    path = root / "复盘" / "周一基线" / f"{day}.json"
    if review.get("weekly_baseline_path"):
        if Path(review["weekly_baseline_path"]) != path or not path.is_file():
            raise ValueError("复盘引用的周一基线缺失")
        if _digest(path.read_bytes()) != review.get("weekly_baseline_sha256"):
            raise ValueError("复盘引用的周一基线哈希校验失败")
    else:
        # Compatibility for successful reviews published before baseline capture existed.
        path = capture_monday_baseline(root, review["cutoff"])
    baseline = read_monday_baseline(path)
    if baseline["monday"] != _monday(day):
        raise ValueError("冻结基线日期与复盘周不一致")
    raw_path = root / day / "runs" / task / "base" / "review_raw.json"
    raw, raw_sha = _project(raw_path, {"calendar", "bars", "price_scale"})
    if review.get("weekly_raw_sha256") and review["weekly_raw_sha256"] != raw_sha:
        raise ValueError("复盘冻结行情哈希校验失败")
    comparison = build_monday_comparison(baseline, raw, cutoff, stock_reviews=review.get("stock_reviews") or [],
                                         hotspot_reviews=review.get("hotspot_reviews") or [])
    comparison["limitations"][:0] = review.get("limitations") or []
    baseline_source = _source(path, _digest(path.read_bytes()), kind="monday_baseline")
    sources = [review_source, baseline_source, _source(raw_path, raw_sha, kind="review_raw")]
    if baseline["selection_source"]:
        sources.append(dict(baseline["selection_source"], provenance_only=True))
    original_holdings = {row["source"]["path"]: row["source"] for row in comparison["holding_rows"]}
    sources.extend(dict(source, provenance_only=True) for source in original_holdings.values())
    lessons = review.get("lesson_registry") or review.get("lessons") or []
    lesson_fields = ("id", "topic", "status", "observation", "adjustment", "verification", "evidence_ids")
    return dict(comparison, as_of=day, cutoff=cutoff.isoformat(),
                review_summary=review.get("summary"), review_task_id=task,
                lessons=[{key: item[key] for key in lesson_fields if key in item} for item in lessons],
                sources=sources)
