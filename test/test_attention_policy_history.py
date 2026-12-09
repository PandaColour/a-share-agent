from datetime import datetime

from src.research.attention_policy_history import update_policy_history


CUTOFF = datetime.fromisoformat("2026-12-02T12:00:00+08:00")


def policy(tmp_path, key, **changes):
    raw = tmp_path / (key + ".html")
    raw.write_text("政策原文", encoding="utf-8")
    record = {
        "id": key, "kind": "policy", "data_identity": "real", "content_hash": "abc",
        "available_at": "2026-11-24T16:20:00+08:00",
        "observed_at": "2026-11-24T16:20:00+08:00",
        "published_at": "2026-11-24", "time_precision": "date",
        "policy_stage": "issued", "issuer": "北京市人民政府",
        "document_number": key, "artifact_path": str(raw),
    }
    return dict(record, **changes)


def test_policy_history_keeps_first_observation_and_only_verified_background(tmp_path):
    path = tmp_path / "history"
    early = policy(tmp_path, "early", official_validity="有效")
    unknown = policy(tmp_path, "unknown")
    later = dict(early, available_at="2026-12-02T11:35:00+08:00", observed_at="2026-12-02T11:35:00+08:00")

    assert update_policy_history(path, [early, unknown], cutoff=CUTOFF) == [
        dict(early, lifecycle_status="effective", policy_background=True, window_eligible=False),
    ]
    assert update_policy_history(path, [later], cutoff=CUTOFF) == [
        dict(early, lifecycle_status="effective", policy_background=True, window_eligible=False),
    ]


def test_policy_history_filters_future_recent_consultation_and_expired(tmp_path):
    candidates = [
        policy(tmp_path, "future", available_at="2026-12-02T13:00:00+08:00", official_validity="有效"),
        policy(tmp_path, "recent", published_at="2026-12-01", official_validity="有效"),
        policy(tmp_path, "expired", expiration_date="2026-11-30", official_validity="有效"),
        policy(tmp_path, "draft", policy_stage="consultation", official_validity="有效"),
        policy(tmp_path, "repeal", policy_stage="repeal", official_validity="有效"),
        policy(tmp_path, "planned", effective_date="2026-12-28", official_validity="有效"),
        policy(tmp_path, "stale", published_at="2026-10-01", official_validity="有效"),
        policy(tmp_path, "mock", data_identity="mock", official_validity="有效"),
    ]
    assert update_policy_history(tmp_path / "history", candidates, cutoff=CUTOFF) == []


def test_newer_official_status_supersedes_archived_version(tmp_path):
    early = policy(tmp_path, "versioned", official_validity="有效")
    inactive = dict(early, official_validity="失效", available_at="2026-12-02T11:00:00+08:00",
                    observed_at="2026-12-02T11:00:00+08:00")
    path = tmp_path / "history"
    assert len(update_policy_history(path, [early], cutoff=CUTOFF)) == 1
    assert update_policy_history(path, [inactive], cutoff=CUTOFF) == []
    assert len(list(path.glob("*.json"))) == 2
