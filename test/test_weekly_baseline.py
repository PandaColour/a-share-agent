import hashlib
import json

import pytest

from src.research.weekly_article import _verify_sources
from src.research.weekly_baseline import build_weekly_article_inputs, capture_monday_baseline


MONDAY = "2026-11-30"
SATURDAY = "2026-12-05"
SYMBOL = "000951.SZ"


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


def report(kind, task, generated_at, stocks, **fields):
    return dict(report_kind=kind, task_id=task, generated_at=generated_at, stocks=stocks,
                data_identity="real", ok=True, **fields)


def review(root):
    task = "review-abc"
    write(root / "复盘" / f"{SATURDAY}.json",
          report("review", task, f"{SATURDAY}T16:00:00+08:00", [], as_of=SATURDAY,
                 status="SUCCESS", cutoff=f"{SATURDAY}T15:00:00+08:00", lessons=[]))
    sessions = ["2026-11-27", MONDAY, "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-07"]
    calendar = [{"cal_date": day.replace("-", ""), "is_open": 1} for day in sessions]
    bars = {SYMBOL: [{"date": day, "close": value} for day, value in zip(sessions, [100, 101, 102, 103, 104, 105, 1000])]}
    write(root / SATURDAY / "runs" / task / "base" / "review_raw.json", dict(calendar=calendar,bars=bars))


def prediction(anchor, task="prediction-mon"):
    row = dict(symbol=SYMBOL, name="中国重汽", last_bar_date=anchor, reference_close=100,
               predicted_return_5d_pct=4.0, forecast_range_5d_pct=[3.0, 6.0],
               prediction_reason="周一看法", decision="OBSERVE")
    publication = "14:00:00" if anchor < MONDAY else "16:00:00"
    return report("prediction", task, f"{MONDAY}T{publication}+08:00", [row])


def test_absent_monday_does_not_use_tuesday(tmp_path):
    review(tmp_path)
    write(tmp_path / "大盘/2026-12-01.json",
          report("selection", "selection-tue", "2026-12-01T12:00:00+08:00", [{"symbol": SYMBOL}]))
    result = build_weekly_article_inputs(tmp_path, SATURDAY)
    assert result["selection_rows"] == result["holding_rows"] == []
    assert any("本周缺少周一基线" in reason for reason in result["limitations"])


@pytest.mark.parametrize("anchor,status,progress,actual", [
    ("2026-11-27", "MATURED", 5.0, 5.0),
    (MONDAY, "PENDING", (105 / 101 - 1) * 100, None),
])
def test_week_endpoint_and_pending_progress(tmp_path, anchor, status, progress, actual):
    review(tmp_path)
    write(tmp_path / SYMBOL / f"{MONDAY}.json", prediction(anchor))
    result = build_weekly_article_inputs(tmp_path, SATURDAY)
    row, = result["holding_rows"]
    assert row["symbol"] == SYMBOL
    assert result["latest_complete_session"] == "2026-12-04"
    assert row["week"]["evaluation"]["status"] == status
    assert row["week"]["progress"]["return_pct"] == pytest.approx(progress)
    if actual is None:
        assert row["week"]["evaluation"]["actual_return_pct"] is None
    else:
        assert row["week"]["evaluation"]["actual_return_pct"] == pytest.approx(actual)


def test_last_successful_monday_and_frozen_candidate_survive_retention(tmp_path):
    review(tmp_path)
    daily = write(tmp_path / "大盘" / f"{MONDAY}.json",
                  report("selection", "selection-early", f"{MONDAY}T01:00:00+08:00", []))
    run = tmp_path / MONDAY / "runs"
    latest = write(run / "selection-late" / "outcome.json",
                   report("selection", "selection-late", "2026-11-30T07:59:00+00:00", [],
                          pending_candidates=[dict(symbol=SYMBOL, name="中国重汽", selection_reason="验证销量")]))
    write(run / "selection-tue" / "outcome.json",
          report("selection", "selection-tue", "2026-11-30T16:01:00+00:00", []))
    capture_monday_baseline(tmp_path, SATURDAY)
    daily.unlink()
    latest.unlink()
    result = build_weekly_article_inputs(tmp_path, SATURDAY)
    row, = result["selection_rows"]
    assert row["source"]["task_id"] == "selection-late"
    assert row["original_reason"] == "验证销量"
    assert row["selection_status"] == "PENDING"
    source = next(item for item in result["sources"] if item["path"] == str(latest))
    assert source["provenance_only"] is True
    _verify_sources(result)


def test_corrupt_frozen_baseline_is_not_rebuilt(tmp_path):
    path = capture_monday_baseline(tmp_path, SATURDAY)
    envelope = json.loads(path.read_text(encoding="utf-8"))
    envelope["record"]["monday"] = "2026-12-01"
    write(path, envelope)
    with pytest.raises(ValueError, match="哈希"):
        capture_monday_baseline(tmp_path, SATURDAY)


def test_holding_uses_individual_publication_time(tmp_path):
    review(tmp_path)
    write(tmp_path / SYMBOL / f"{MONDAY}.json", prediction("2026-11-27"))
    run = tmp_path / MONDAY / "runs"
    aggregate = prediction(MONDAY, "holding-batch")
    aggregate["stock_runs"] = [{"symbol": SYMBOL}]
    write(run / "holding-batch/outcome.json", aggregate)
    failed = prediction(MONDAY, "prediction-failed")
    failed["ok"] = False
    write(run / "prediction-failed/outcome.json", failed)
    late = prediction(MONDAY, "prediction-late")
    late.update(generated_at="2026-12-01T09:00:00+08:00", as_of=MONDAY)
    write(run / "prediction-late/outcome.json", late)
    row, = build_weekly_article_inputs(tmp_path, SATURDAY)["holding_rows"]
    assert row["source"]["task_id"] == "prediction-mon"
    assert row["week"]["evaluation"]["status"] == "MATURED"


def test_hotspot_evidence_requires_exact_topic_match(tmp_path):
    review(tmp_path)
    business_model = dict.fromkeys(("production", "upstream", "downstream", "profit_model"), "原产业逻辑")
    hotspots = [dict(id=str(i), name=name, heat_reason="周一热点", business_model=business_model,
                     evidence_ids=["news:monday"], selected_symbols=[])
                for i, name in enumerate(("算力供电与光互连标签", "新能源重卡与绿色货运"))]
    write(tmp_path / "大盘" / f"{MONDAY}.json", report(
        "selection", "selection-mon", f"{MONDAY}T12:00:00+08:00", [], hotspots=hotspots))
    review_path = tmp_path / "复盘" / f"{SATURDAY}.json"
    archived = json.loads(review_path.read_text())
    archived["hotspot_reviews"] = [
        dict(hotspot="新能源重卡与绿色货运", summary="新增交付线索", evidence_ids=["history:exact"]),
        dict(hotspot="AI机房供电散热", summary="机房散热进展", evidence_ids=["history:different"]),
    ]
    write(review_path, archived)
    missing, matched = build_weekly_article_inputs(tmp_path, SATURDAY)["hotspots"]
    assert missing["weekly_evidence_ids"] == []
    assert "缺少" in missing["current_change"]
    assert matched["current_change"] == "新增交付线索"
    assert matched["weekly_evidence_ids"] == ["history:exact"]


def test_review_cannot_use_altered_frozen_prices(tmp_path):
    review(tmp_path)
    review_path = tmp_path / "复盘" / f"{SATURDAY}.json"
    raw_path = tmp_path / SATURDAY / "runs/review-abc/base/review_raw.json"
    archived = json.loads(review_path.read_text())
    archived["weekly_raw_sha256"] = hashlib.sha256(raw_path.read_bytes()).hexdigest()
    write(review_path, archived)
    context = build_weekly_article_inputs(tmp_path, SATURDAY)
    raw = json.loads(raw_path.read_text())
    raw["bars"][SYMBOL][0]["close"] = 200
    write(raw_path, raw)
    with pytest.raises(ValueError, match="复盘冻结行情哈希校验失败"):
        build_weekly_article_inputs(tmp_path, SATURDAY)
    with pytest.raises(ValueError, match="review_raw.json"):
        _verify_sources(context)
