"""Preserve first observations and expose verified older policy context."""
from __future__ import annotations

from datetime import datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfo


SHANGHAI = ZoneInfo("Asia/Shanghai")
ACTIVE = {"有效", "是", "现行有效", "继续有效", "有效执行", "有效期内"}
INACTIVE = {"无效", "否", "废止", "已废止", "失效", "已失效", "已废止或失效"}
VERSION_FIELDS = (
    "content_hash", "document_version", "policy_stage", "official_validity",
    "effective_date", "expiration_date",
)


def _stamp(value):
    try:
        stamp = datetime.fromisoformat(value) if isinstance(value, str) else value
        if stamp and not stamp.tzinfo:
            stamp = stamp.replace(tzinfo=SHANGHAI)
        return stamp.astimezone(SHANGHAI) if stamp else None
    except (AttributeError, TypeError, ValueError):
        return None


def _available(row):
    stamps = [_stamp(row.get(name)) for name in ("available_at", "observed_at")]
    return max(stamps) if all(stamps) else None


def policy_lifecycle(row, cutoff):
    """Return the policy status supported by its official text and labels."""
    at = _stamp(cutoff)
    if not at:
        raise ValueError("invalid policy cutoff")
    stage = row.get("policy_stage")
    validity = str(row.get("official_validity") or "").strip()
    effective = _stamp(row.get("effective_date"))
    expiration = _stamp(row.get("expiration_date"))
    if stage == "consultation":
        return "consultation"
    if stage == "repeal":
        return "repeal" if effective and effective.date() < at.date() else "repeal_announced"
    if validity in INACTIVE or (expiration and expiration.date() < at.date()):
        return "inactive"
    if effective and effective.date() > at.date():
        return "scheduled"
    if validity in ACTIVE or (effective and effective.date() < at.date()):
        return "effective"
    if stage in {"issued", "revision"}:
        return "issued"
    return "unknown"


def _identity(row):
    issuer = row.get("issuer")
    number = row.get("document_number")
    if issuer and number:
        return _normalize(issuer), _normalize(number)
    return row["id"],


def _normalize(value):
    return "".join(str(value).split())


def _fingerprint(row):
    return tuple(row.get(field) for field in VERSION_FIELDS)


def _eligible(row, at):
    if row.get("kind") != "policy" or row.get("data_identity") != "real" or not row.get("id"):
        return False
    available = _available(row)
    published = _stamp(row.get("published_at"))
    artifact = row.get("artifact_path")
    return bool(available and available <= at and published and published <= at
                and isinstance(artifact, str) and Path(artifact).is_file())


def _save(directory, row):
    material = json.dumps([_identity(row), _fingerprint(row), _available(row).isoformat()], ensure_ascii=False)
    path = directory / (hashlib.sha256(material.encode()).hexdigest() + ".json")
    with NamedTemporaryFile(mode="w", dir=directory, encoding="utf-8", delete=False) as temp:
        temporary_path = Path(temp.name)
        try:
            json.dump(row, temp, ensure_ascii=False, indent=2)
        except BaseException:
            temporary_path.unlink(missing_ok=True)
            raise
    try:
        os.link(temporary_path, path)
    except FileExistsError:
        pass
    finally:
        temporary_path.unlink(missing_ok=True)


def _read(directory, at):
    for path in directory.glob("*.json"):
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        if isinstance(row, dict) and _eligible(row, at):
            yield row


def _older_than_window(row, at):
    published = _stamp(row["published_at"])
    baseline = at - timedelta(days=30)
    previous_window = at - timedelta(hours=48)
    if row.get("time_precision") in {"date", "day"}:
        return baseline.date() <= published.date() < previous_window.date()
    return baseline <= published < previous_window


def update_policy_history(directory, records, *, cutoff):
    """Archive observed versions and return effective 30-day policy background."""
    at = _stamp(cutoff)
    if not at:
        raise ValueError("invalid policy cutoff")
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    archived = sorted(_read(directory, at), key=_available)
    latest = {_identity(row): row for row in archived}
    for row in sorted((item for item in records if _eligible(item, at)), key=_available):
        previous = latest.get(_identity(row))
        if previous is not None and _fingerprint(previous) == _fingerprint(row):
            if _available(previous) <= _available(row):
                continue
        _save(directory, row)
        if previous is None or _available(previous) <= _available(row) or _fingerprint(previous) == _fingerprint(row):
            latest[_identity(row)] = row

    return [
        {**row, "lifecycle_status": "effective", "policy_background": True, "window_eligible": False}
        for row in sorted(latest.values(), key=lambda item: item["published_at"], reverse=True)
        if policy_lifecycle(row, at) == "effective" and _older_than_window(row, at)
    ]
