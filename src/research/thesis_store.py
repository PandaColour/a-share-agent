"""Immutable research-thesis history and explicit publication/verification state.

Archive status records a research verdict, not publication. Only refs present in
``published.json`` were committed with a successful selection report and pool.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile

from src.utils.hold_stock_io import atomic_write_text, validate_stock_symbol

_ARCHIVE_FIELDS = {'thesis_id', 'version', 'thesis_ref', 'publication_state'}


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def archive_thesis(thesis, output_dir):
    """Return a full thesis carrying its stable ID, content version and immutable ref."""
    content = copy.deepcopy({key: value for key, value in thesis.items() if key not in _ARCHIVE_FIELDS})
    symbol = validate_stock_symbol(content.get('symbol'))
    if content.get('status') not in {'ACTIVE', 'PENDING', 'REJECTED'}:
        raise ValueError('研究假设状态无效')
    if not isinstance(content.get('hypothesis'), str) or not content['hypothesis'].strip():
        raise ValueError('研究假设缺少原始论据')
    for key in ('hotspot_context', 'supply_chains', 'verification_plan', 'invalidation_conditions',
                'key_claims', 'evidence_catalog'):
        if not isinstance(content.get(key), list):
            raise ValueError(f'研究假设缺少完整 {key}')
    identity = {'symbol': symbol,
                'hotspots': sorted(hotspot.get('name', '') for hotspot in content['hotspot_context']),
                'nodes': sorted({(str(node.get('name') or node.get('id', '')), str(node.get('role', '')))
                                 for graph in content['supply_chains'] for node in graph.get('nodes', [])})}
    thesis_id = symbol + '-' + hashlib.sha256(_json(identity).encode()).hexdigest()[:20]
    version = hashlib.sha256(_json(content).encode()).hexdigest()
    path = Path(output_dir).resolve() / 'theses' / thesis_id / f'{version}.json'
    archived = dict(content, thesis_id=thesis_id, version=version, thesis_ref=str(path),
                    publication_state='ARCHIVED_NOT_PUBLISHED')
    serialized = _json(archived)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Link a fully flushed temporary document without replacing any existing version.
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                         prefix='.thesis-', suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(serialized)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError:
            if path.read_text(encoding='utf-8') != serialized:
                raise ValueError(f'不可变假设档案已存在且内容不符: {path}')
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return archived


def archive_report_theses(report, output_dir):
    """Attach immutable refs to all candidate groups, retaining full source evidence."""
    archived = {}
    for group in ('stocks', 'selected_stocks', 'pending_candidates', 'rejected_candidates'):
        for row in report.get(group, []):
            source = row.get('thesis')
            if source is None:
                if report.get('report_version', 1) >= 3:
                    raise ValueError(f"{group}/{row.get('symbol')}: 缺少研究假设")
                continue
            if source.get('symbol') != row.get('symbol'):
                raise ValueError('候选与研究假设股票代码不一致')
            required_status = {'stocks': 'ACTIVE', 'selected_stocks': 'ACTIVE',
                               'pending_candidates': 'PENDING', 'rejected_candidates': 'REJECTED'}[group]
            admitted_pending = group in {'stocks', 'selected_stocks'} and row.get('selection_status') == 'PENDING'
            if admitted_pending:
                required_status = 'PENDING'
            if source.get('status') != required_status:
                raise ValueError(f'{group}: 候选与假设审核状态不一致')
            if group in {'stocks', 'selected_stocks'}:
                expected_verdict = 'PENDING' if admitted_pending else 'APPROVE'
                if (source.get('review') or {}).get('verdict') != expected_verdict:
                    raise ValueError('新增股票必须保留匹配的假设状态和审核结论')
            item = archive_thesis(source, output_dir)
            row['thesis'] = dict(item, publication_state='PUBLISHED')
            row.update({key: item[key] for key in ('thesis_id', 'version', 'thesis_ref')})
            archived[item['thesis_ref']] = row['thesis']
    theses = []
    for source in report.get('research_theses', []):
        item = archive_thesis(source, output_dir)
        published = dict(item, publication_state='PUBLISHED')
        theses.append(published)
        archived[item['thesis_ref']] = published
    if report.get('report_version', 1) >= 3:
        # Preserve candidate archives even if a producer omitted a redundant top-level list.
        report['research_theses'] = list(archived.values())
    elif theses:
        report['research_theses'] = theses
    return list(archived.values())


def publish_thesis_refs(theses, output_dir):
    """Add published refs; never invalidate absent prior-day theses.

    Caller must include this registry in its pool/report rollback transaction.
    """
    if not theses:
        return
    path = Path(output_dir) / 'theses' / 'published.json'
    registry = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    for thesis in theses:
        registry[thesis['thesis_ref']] = {'thesis_id': thesis['thesis_id'], 'version': thesis['version'],
                                        'status': thesis['status'], 'publication_state': 'PUBLISHED'}
    atomic_write_text(path, json.dumps(registry, ensure_ascii=False, indent=2, allow_nan=False))


def reconcile_report_publication(report, output_dir):
    """Keep failed-run artifacts honest after restoring the publication registry."""
    path = Path(output_dir) / 'theses' / 'published.json'
    registry = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    theses = list(report.get('research_theses', []))
    for group in ('stocks', 'selected_stocks', 'pending_candidates', 'rejected_candidates'):
        theses.extend(row['thesis'] for row in report.get(group, []) if isinstance(row.get('thesis'), dict))
    for thesis in theses:
        thesis['publication_state'] = ('PUBLISHED' if thesis.get('thesis_ref') in registry
                                       else 'ARCHIVED_NOT_PUBLISHED')


def assess_thesis(thesis, roles):
    """Conservatively combine independent EVENT/RISK assessment without price gates."""
    if not isinstance(thesis, dict) or not thesis.get('hypothesis'):
        return {'status': 'UNAVAILABLE', 'reason': '旧股票池缺少原始投资假设，长期有效性未知',
                'evidence_ids': [], 'role_assessments': {}}
    assessments = {role: copy.deepcopy(roles.get(role, {}).get('thesis_assessment') or {
        'status': 'UNAVAILABLE', 'reason': f'{role} 未提供原假设验证', 'evidence_ids': []})
        for role in ('EVENT', 'RISK')}
    statuses = [row['status'] for row in assessments.values()]
    if 'INVALIDATED' in statuses:
        status = 'INVALIDATED'
    elif all(value == 'SUPPORTED' for value in statuses):
        status = 'SUPPORTED'
    elif 'UNAVAILABLE' in statuses:
        status = 'UNAVAILABLE'
    else:
        status = 'PENDING'
    return {'status': status,
            'reason': '；'.join(f"{role}: {value['reason']}" for role, value in assessments.items()),
            'evidence_ids': sorted({ref for value in assessments.values() for ref in value['evidence_ids']}),
            'role_assessments': assessments}
