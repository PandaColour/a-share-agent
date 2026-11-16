# -*- coding: utf-8 -*-
"""
V2 研究配置装配（AC-05～07）。

命名空间：system_settings.v2_research（CD-02）。
默认仅填充内存视图，不隐式写回用户配置文件。
迁移仅允许对临时副本执行；破坏性迁移需 confirm=True。
"""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, MutableMapping, Optional

from config.config_manager import ConfigManager
from src.research.contracts.validation import redact_secrets

V2_NAMESPACE_PATH = "system_settings.v2_research"

V2_RESEARCH_DEFAULTS: dict[str, Any] = {
    "backend": "",
    "task_assignments": {},
    "concurrency": 2,
    "timeout_seconds": 300,
    "work_dir": "research_workspace",
    "watchlist_pool_size": 50,
    "industry_cycle_days": 30,
    "tracking_cycle_days": 1,
    "data_source_ref": "system_settings.data_sources",
    "risk_parameters": {},
    "engine": "legacy",
    "api_key": "",
    # R-004 消费槽（DEC-04）：唯一命名空间 backends.deepseek
    "backends": {
        "deepseek": {
            "enabled": False,
            "base_url": "https://api.deepseek.com",
            "model": "deepseek-flash",
            "timeout_seconds": 60,
        }
    },
}


class MissingBackendError(ValueError):
    """V2 启用但 Backend 缺失时的可诊断错误。"""

    def __init__(self, message: str = "", *, missing_key: str = "backend") -> None:
        self.missing_key = missing_key
        self.error_code = "V2_BACKEND_MISSING"
        super().__init__(
            message
            or (
                f"[{self.error_code}] missing required key "
                f"{V2_NAMESPACE_PATH}.{missing_key}"
            )
        )


class MigrationAuthorizationError(PermissionError):
    """破坏性迁移未获授权。"""

    def __init__(self, message: str = "destructive migration requires confirm=True") -> None:
        self.error_code = "MIGRATION_CONFIRM_REQUIRED"
        super().__init__(f"[{self.error_code}] {message}")


@dataclass(frozen=True)
class V2ResearchConfig:
    """内存中的 V2 研究配置视图。"""

    backend: str = ""
    task_assignments: Mapping[str, Any] = field(default_factory=dict)
    concurrency: int = 2
    timeout_seconds: int = 300
    work_dir: str = "research_workspace"
    watchlist_pool_size: int = 50
    industry_cycle_days: int = 30
    tracking_cycle_days: int = 1
    data_source_ref: str = "system_settings.data_sources"
    risk_parameters: Mapping[str, Any] = field(default_factory=dict)
    engine: str = "legacy"
    api_key: str = ""

    def to_dict(self, *, redact: bool = False) -> dict[str, Any]:
        data = {
            "backend": self.backend,
            "task_assignments": dict(self.task_assignments),
            "concurrency": self.concurrency,
            "timeout_seconds": self.timeout_seconds,
            "work_dir": self.work_dir,
            "watchlist_pool_size": self.watchlist_pool_size,
            "industry_cycle_days": self.industry_cycle_days,
            "tracking_cycle_days": self.tracking_cycle_days,
            "data_source_ref": self.data_source_ref,
            "risk_parameters": dict(self.risk_parameters),
            "engine": self.engine,
            "api_key": self.api_key,
        }
        return redact_secrets(data) if redact else data

    def require_backend(self) -> str:
        """engine=v2 时要求非空 backend；否则返回当前 backend。"""
        if str(self.engine).lower() == "v2" and not str(self.backend or "").strip():
            raise MissingBackendError()
        return self.backend


def merge_v2_defaults(raw: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """用文档化默认值填充缺失键；不删除已有键。"""
    merged = copy.deepcopy(V2_RESEARCH_DEFAULTS)
    if raw:
        for key, value in raw.items():
            if key in merged:
                merged[key] = copy.deepcopy(value)
            else:
                # 保留未知扩展键于内存视图，但不进入正式 Schema 强制
                merged[key] = copy.deepcopy(value)
    return merged


def load_v2_research_config(manager: ConfigManager) -> V2ResearchConfig:
    """从 ConfigManager 读取 V2 命名空间并装配内存视图。"""
    raw = manager.get(V2_NAMESPACE_PATH, None)
    merged = merge_v2_defaults(raw if isinstance(raw, Mapping) else None)
    return V2ResearchConfig(
        backend=str(merged.get("backend") or ""),
        task_assignments=dict(merged.get("task_assignments") or {}),
        concurrency=int(merged.get("concurrency") or 2),
        timeout_seconds=int(merged.get("timeout_seconds") or 300),
        work_dir=str(merged.get("work_dir") or "research_workspace"),
        watchlist_pool_size=int(merged.get("watchlist_pool_size") or 50),
        industry_cycle_days=int(merged.get("industry_cycle_days") or 30),
        tracking_cycle_days=int(merged.get("tracking_cycle_days") or 1),
        data_source_ref=str(
            merged.get("data_source_ref") or "system_settings.data_sources"
        ),
        risk_parameters=dict(merged.get("risk_parameters") or {}),
        engine=str(merged.get("engine") or "legacy"),
        api_key=str(merged.get("api_key") or ""),
    )


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def migrate_config_copy(
    source_config: Path,
    dest_config: Path,
    *,
    destructive: bool = False,
    confirm: bool = False,
    write_defaults: bool = True,
) -> dict[str, Any]:
    """
    对临时副本执行配置迁移（补 V2 默认键）。

    - destructive=True 且 confirm=False → 拒绝且不改 dest
    - 默认不修改 source_config
    """
    if destructive and not confirm:
        raise MigrationAuthorizationError()

    source_config = Path(source_config)
    dest_config = Path(dest_config)
    dest_config.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source_config, dest_config)

    with dest_config.open("r", encoding="utf-8") as fh:
        data: MutableMapping[str, Any] = json.load(fh)

    if write_defaults:
        system = data.setdefault("system_settings", {})
        if not isinstance(system, dict):
            raise ValueError("system_settings must be an object")
        existing = system.get("v2_research")
        if destructive and confirm:
            # 破坏性：重置为默认（仅副本）
            system["v2_research"] = copy.deepcopy(V2_RESEARCH_DEFAULTS)
        else:
            system["v2_research"] = merge_v2_defaults(
                existing if isinstance(existing, Mapping) else None
            )

    with dest_config.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")

    return dict(data)
