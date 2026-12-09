"""Shared, secret-free backend preferences for desktop and CLI research."""
from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
import tempfile

SUPPORTED_BACKENDS = ('codex', 'claude', 'dsh')
SELECTION_ROLES = ('HOTSPOT', 'INDUSTRY', 'COMPANY', 'SKEPTIC')
RESEARCH_ROLES = (*SELECTION_ROLES, 'PRICE', 'EVENT', 'FLOW', 'RISK', 'MEDIA', 'MONITOR')
DEFAULT_SETTINGS_PATH = Path(__file__).resolve().parents[2] / 'config' / 'research_agents.json'


def validate_agent_settings(settings: Mapping) -> dict:
    if not isinstance(settings, Mapping):
        raise ValueError('Agent 设置必须为 JSON 对象')
    backend = settings.get('default_backend', 'dsh')
    if backend not in SUPPORTED_BACKENDS:
        raise ValueError(f'不支持的默认后端：{backend}；仅支持 codex、claude、dsh')
    roles = settings.get('role_backends', {})
    if not isinstance(roles, Mapping):
        raise ValueError('role_backends 必须为角色到后端的 JSON 对象')
    for role, selected in roles.items():
        if role not in RESEARCH_ROLES:
            raise ValueError(f'未知研究角色：{role}')
        if selected not in SUPPORTED_BACKENDS:
            raise ValueError(f'{role} 不支持后端：{selected}；仅支持 codex、claude、dsh')
    return {'default_backend': backend, 'role_backends': dict(roles)}


def load_agent_settings(path=None) -> dict:
    source = Path(path).expanduser() if path is not None else DEFAULT_SETTINGS_PATH
    if not source.exists():
        return validate_agent_settings({})
    return validate_agent_settings(json.loads(source.read_text(encoding='utf-8')))


def save_agent_settings(settings, path=None) -> None:
    validated = validate_agent_settings(settings)
    target = Path(path).expanduser() if path is not None else DEFAULT_SETTINGS_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    pending = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=target.parent,
                                         prefix=target.name + '.', suffix='.tmp', delete=False) as stream:
            pending = Path(stream.name)
            json.dump(validated, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
        pending.replace(target)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


def resolve_agent_settings(args) -> dict:
    """Merge saved preferences with explicit CLI/desktop overrides once per run."""
    if getattr(args, '_agent_settings_resolved', False):
        return validate_agent_settings({'default_backend': args.backend, 'role_backends': args.role_backends})
    settings = load_agent_settings(getattr(args, 'agent_config', None))
    backend = getattr(args, 'backend', None)
    if backend is not None and getattr(args, 'backend_explicit', True):
        settings['default_backend'] = backend
    overrides = getattr(args, 'role_backends', None)
    if isinstance(overrides, str):
        try:
            overrides = json.loads(overrides)
        except json.JSONDecodeError as exc:
            raise ValueError('--role-backends 必须为合法 JSON 对象') from exc
    if overrides is not None:
        validated = validate_agent_settings({'role_backends': overrides})
        settings['role_backends'].update(validated['role_backends'])
    return validate_agent_settings(settings)
