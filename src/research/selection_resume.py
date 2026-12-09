"""Validate frozen real selection inputs and audit every resumed source artifact."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re

from src.research.agent_settings import SELECTION_ROLES
from src.research.evidence_scope import evidence_available_at
from src.research.industrial_evidence import cutoff_datetime
from src.utils.hold_stock_io import validate_stock_symbol

_IDENTITY_FIELDS = {'task_id', 'snapshot_id', 'as_of', 'stock_code'}


def _validate_frozen_news(snapshot):
    news = snapshot.get('news')
    if not isinstance(news, list):
        raise ValueError('续跑冻结快照缺少 news 列表')
    if not all(isinstance(row, dict) and isinstance(row.get('id'), str) and row['id'] for row in news):
        raise ValueError('续跑冻结新闻缺少证据 ID')
    if snapshot.get('attention_version') != 5:
        if not news:
            raise ValueError('续跑冻结快照缺少非空 news')
        return
    policies = snapshot.get('policies', [])
    if not isinstance(policies, list) or any(
            not isinstance(row, dict) or not isinstance(row.get('id'), str) or not row['id'].strip()
            or row.get('kind') != 'policy' or row.get('data_identity') != 'real' for row in policies):
        raise ValueError('续跑冻结政策证据身份或 ID 无效')
    if not news and not any(row.get('available_at') and (row.get('url') or row.get('source_url'))
                            and evidence_available_at(row, snapshot['as_of']) for row in policies):
        raise ValueError('续跑冻结快照缺少新闻或在截止时点可得的官方政策证据')


def _source_bytes(root, relative, expected_hash=None):
    relative = Path(relative)
    resolved = (root/relative).resolve(strict=True)
    if relative.is_absolute() or not resolved.is_relative_to(root) or not resolved.is_file():
        raise ValueError(f'续跑来源文件无效或越出 run 目录: {relative}')
    raw = resolved.read_bytes()
    if expected_hash is not None and hashlib.sha256(raw).hexdigest() != expected_hash:
        raise ValueError(f'续跑来源文件在证明记录后发生变化: {relative}')
    return raw


def _verify_replay_proof(root, directory, role, payload, snapshot, audit, hashes, ancestors):
    if audit.get('origin') != 'replayed' or audit.get('role') != role:
        raise ValueError(f'续跑 {role} 重放来源角色或 origin 无效')
    if not all(isinstance(audit.get(key), str) and Path(audit[key]).is_absolute()
               for key in ('source_run', 'source_workspace')):
        raise ValueError('重放证明缺少原来源的绝对路径')
    source = Path(audit['source_run']).resolve(strict=True)
    original_snapshot, original_proof = _load_selection_resume(source, ancestors)
    source_hashes = audit.get('source_hashes')
    if not isinstance(source_hashes, dict) or source_hashes != original_proof['resume_file_hashes']:
        raise ValueError('重放来源文件 hash 与原始核验记录不一致')
    # Recheck every referenced source read, including nested replay proofs.
    for relative, expected in source_hashes.items():
        _source_bytes(source, relative, expected)
    workspace = Path(audit['source_workspace']).resolve(strict=True)
    if str(workspace) != original_proof['resume_stage_dirs'].get(role):
        raise ValueError('重放来源工作目录不对应已核验原角色')
    if original_snapshot != snapshot:
        raise ValueError('重放来源与当前冻结快照内容不一致')
    original_reports = json.loads(_source_bytes(source, 'role_reports.json', source_hashes['role_reports.json']))
    if original_reports.get(role) != payload:
        raise ValueError('重放阶段与原始 role_reports 结果不一致')
    source_result = str(workspace.relative_to(source)/'result.json')
    target_result = str(directory.relative_to(root)/'result.json')
    if hashes[target_result] != source_hashes.get(source_result):
        raise ValueError('重放 result 与原来源文件 hash 不一致')


def load_selection_resume(run_dir):
    """Return ``(snapshot, provenance)`` from a verified, read-only source run.

    ``resume_stage_dirs`` maps each saved role to its exact successful task
    directory, including a repair directory where applicable. Stage business
    contracts are deliberately revalidated by the current selector before replay.
    """
    return _load_selection_resume(run_dir, frozenset())


def _load_selection_resume(run_dir, ancestors):
    root = Path(run_dir).expanduser().resolve(strict=True)
    if root in ancestors or len(ancestors) >= 32:
        raise ValueError("续跑重放来源存在循环或来源链过长")
    ancestors = ancestors | {root}
    if not root.is_dir():
        raise ValueError('续跑来源必须为已有真实研究 run 目录')
    hashes = {}

    def read(relative):
        raw = _source_bytes(root, relative)
        try:
            value = json.loads(raw)
        except (UnicodeError, ValueError) as exc:
            raise ValueError(f'续跑来源 JSON 无效: {relative}') from exc
        if not isinstance(value, dict):
            raise ValueError(f'续跑来源必须为 JSON 对象: {relative}')
        hashes[str(relative)] = hashlib.sha256(raw).hexdigest()
        return value

    snapshot = read(Path('base/market.json'))
    if (snapshot.get('data_identity') != 'real' or snapshot.get('mock', False) is not False
            or snapshot.get('is_mock', False) is not False):
        raise ValueError('续跑仅接受原冻结真实市场快照')
    if not isinstance(snapshot.get('snapshot_id'), str) or not snapshot['snapshot_id'].strip():
        raise ValueError('续跑快照缺少 snapshot_id')
    try:
        cutoff_datetime(snapshot['as_of'])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError('续跑快照 as_of 无效') from exc
    for key, kind in (('market', dict), ('universe', list)):
        if not isinstance(snapshot.get(key), kind) or not snapshot[key]:
            raise ValueError(f'续跑冻结快照缺少非空 {key}')
    _validate_frozen_news(snapshot)
    for row in snapshot['universe']:
        if not isinstance(row, dict):
            raise ValueError('续跑上市股票目录无效')
        validate_stock_symbol(row.get('ts_code'))
    reports = read(Path('role_reports.json'))
    if not reports or not set(reports) <= set(SELECTION_ROLES):
        raise ValueError('续跑 role_reports 缺少已完成的选股阶段或含未知角色')
    stage_dirs = {}
    for role, payload in reports.items():
        if not isinstance(payload, dict) or not payload:
            raise ValueError(f'续跑 {role} 原阶段结果无效')
        if payload.get('data_identity', 'real') != 'real':
            raise ValueError(f'续跑 {role} 拒绝模拟阶段结果')
        matches = []
        for directory in sorted((root/'agents').glob(role.lower()+'*')):
            if not re.fullmatch(role.lower() + r'(?:-repair-\d+)?', directory.name):
                continue
            if not (directory/'result.json').exists():
                continue
            meta_paths = ([directory/'meta.json'] if (directory/'meta.json').exists()
                          else sorted((directory/'turns').glob('*/meta.json'), reverse=True))
            replay_path = directory/'replay_audit.json'
            if not meta_paths and not replay_path.exists():
                continue
            relative = directory.relative_to(root)
            # Only matching tasks are candidates. Failed/older repair tasks stay untouched.
            result = read(relative/'result.json')
            if any(result.get(key) != value for key, value in payload.items()):
                continue
            if set(result) - set(payload) - _IDENTITY_FIELDS:
                continue
            identity = {key: result.get(key, payload.get(key)) for key in _IDENTITY_FIELDS}
            if (identity['snapshot_id'] != snapshot['snapshot_id'] or identity['as_of'] != snapshot['as_of']
                    or not isinstance(identity['task_id'], str) or not identity['task_id']):
                continue
            if any(key in payload and payload[key] != identity[key] for key in _IDENTITY_FIELDS):
                continue
            if replay_path.exists():
                audit = read(replay_path.relative_to(root))
                _verify_replay_proof(root, directory, role, payload, snapshot, audit, hashes, ancestors)
                matches.append(directory.resolve())
                continue
            for meta_path in meta_paths:
                metadata = read(meta_path.relative_to(root))
                if (metadata.get('task_id') == identity['task_id'] and metadata.get('role') == role
                        and metadata.get('status') == 'SUCCESS'
                        and metadata.get('backend') in {'codex', 'claude', 'dsh'}):
                    matches.append(directory.resolve())
                    break
        if len(matches) != 1:
            raise ValueError(f'续跑 {role} 缺少唯一匹配的真实成功 result/meta 或快照身份不一致')
        stage_dirs[role] = str(matches[0])
    frozen_cutoff = snapshot['as_of']
    for directory in stage_dirs.values():
        audit_path = Path(directory)/'contract_validation.json'
        if not audit_path.exists():
            continue
        relative = audit_path.relative_to(root)
        audit = json.loads(_source_bytes(root, relative))
        if not isinstance(audit, dict) or not audit.get('ok') or not audit.get('research_cutoff'):
            continue
        # Legacy schema-only audits never participated in replay hashes. Only
        # the new timestamp-bearing proof changes the frozen evidence boundary.
        audit = read(relative)
        boundary = cutoff_datetime(audit['research_cutoff'])
        original = cutoff_datetime(snapshot['as_of'])
        validated = cutoff_datetime(audit.get('validated_at', audit['research_cutoff']))
        if (audit.get('snapshot_as_of') != snapshot['as_of'] or boundary < original
                or boundary.date() != original.date() or boundary > validated):
            raise ValueError('归档研究核验截止时间无效')
        if boundary > cutoff_datetime(frozen_cutoff):
            frozen_cutoff = audit['research_cutoff']
    return snapshot, {'resume_from': str(root), 'resume_snapshot_id': snapshot['snapshot_id'],
                      'resume_research_cutoff': frozen_cutoff,
                      'resume_as_of': snapshot['as_of'], 'resume_file_hashes': hashes,
                      'resume_stage_dirs': stage_dirs}
