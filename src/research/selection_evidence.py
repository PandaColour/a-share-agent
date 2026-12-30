"""Frozen evidence inventory and company-thesis assembly for real selection."""
from copy import deepcopy
from pathlib import Path
from urllib.parse import urlsplit

from src.research.evidence_scope import evidence_available_at, source_timestamp


def validate_policy_record(row):
    if row.get('kind') != 'policy' or row.get('data_identity') != 'real':
        raise ValueError('官方政策证据类型或数据身份无效')
    try:
        url = urlsplit(row.get('url') or row.get('source_url') or '')
        host = url.hostname or ''
        observed, available = row['observed_at'], row['available_at']
        artifact = Path(row['artifact_path'])
        if (url.scheme not in {'http', 'https'} or (host != 'gov.cn' and not host.endswith('.gov.cn'))
                or url.username is not None or url.password is not None
                or len(observed) <= 10 or len(available) <= 10
                or source_timestamp(observed) > source_timestamp(available)
                or not artifact.is_absolute() or not artifact.is_file()):
            raise ValueError('来源、可得时间或原文归档无效')
    except (KeyError, OSError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError('官方政策证据缺少可核验的政务链接、可得时间或原文归档') from exc


def frozen_source_records(source, *, version):
    for kind, field in (('news', 'news'), ('social', 'social_attention'), ('policy', 'policies'),
                        ('commentary', 'commentary'), ('overseas_market', 'overseas_market')):
        records = source.get(field, [])
        if version >= 5 and not isinstance(records, list):
            raise ValueError(f'{field} 证据集合必须为列表')
        for row in records:
            if version >= 5:
                if (not isinstance(row, dict) or not isinstance(row.get('id'), str) or not row['id'].strip()
                        or row.get('kind', kind) != kind or row.get('data_identity', 'real') != 'real'
                        or row.get('mock', False) is not False or row.get('is_mock', False) is not False):
                    raise ValueError(f'{field} 证据类型或数据身份冲突')
                if kind == 'policy':
                    validate_policy_record(row)
                    row = {'issuer': None, **row}
            yield dict(row, kind=kind, data_identity='real')


def historical_source_records(source):
    for row in source.get('historical_evidence', []):
        valid_type = (row.get('kind') in {'news','social','policy','commentary','overseas_market','market',
                                        'company','business','financial','filing','announcement'}
                      or (row.get('ok') is True and isinstance(row.get('api'), str)))
        if (row.get('data_identity') != 'real' or row.get('historical') is not True
                or not valid_type
                or not str(row.get('id','')).startswith('history:')):
            raise ValueError('历史证据来源或身份无效')
        if row.get('kind') == 'policy':
            validate_policy_record(row)
        yield deepcopy(row)


def base_catalog(snapshot):
    catalog = {}
    for row in frozen_source_records(snapshot, version=snapshot.get('attention_version', 4)):
        if row['id'] in catalog and catalog[row['id']] != row:
            raise ValueError('冻结证据 ID 冲突')
        catalog[row['id']] = row
    for row in historical_source_records(snapshot):
        if row['id'] in catalog and catalog[row['id']] != row:
            raise ValueError('历史证据 ID 冲突')
        catalog[row['id']] = row
    market = snapshot['market']
    for row in market.get('indices', []):
        if 'id' in row:
            catalog[row['id']] = dict(row, kind='market', data_identity='real')
    breadth = market.get('breadth', {})
    if isinstance(breadth, dict) and breadth.get('id'):
        catalog[breadth['id']] = dict(breadth, kind='market', data_identity='real')
    for key in snapshot['evidence_ids']:
        if snapshot.get('attention_version', 4) >= 5 and key not in catalog:
            raise ValueError('v5证据索引包含没有原始记录的ID：' + str(key))
        catalog.setdefault(key, {'id':key, 'kind':'market', 'data_identity':'real',
                                 'snapshot_id':snapshot['snapshot_id'], 'as_of':snapshot['as_of']})
    for record in catalog.values():
        if record.get('kind') == 'market':
            record.setdefault('as_of', snapshot['as_of'])
    return catalog


def add_supplements(catalog, rows):
    if not isinstance(rows, list):
        raise ValueError('supplemental_evidence 必须为列表')
    supplements = {}
    for row in rows:
        if (not isinstance(row, dict) or row.get('ok') is not True or row.get('data_identity') != 'real'
                or not isinstance(row.get('id'), str)):
            raise ValueError('拒绝无真实来源的补充证据')
        original = supplements.get(row['id'], catalog.get(row['id']))
        if original is not None and original != row:
            raise ValueError('证据 ID 冲突')
        if row.get('kind') == 'policy' and row['id'] not in catalog:
            raise ValueError('政策原文须由宿主采集，模型补证不能新增官方政策证据')
        supplements[row['id']] = deepcopy(row)
    catalog.update(supplements)


def evidence_index(catalog, as_of):
    """The full records are available in inputs/evidence_catalog.json, not hidden."""
    return [dict({k:row[k] for k in ('id','kind','api','params','source','source_url','published_at','available_at','artifact_path') if k in row},
                 available_by_research_cutoff=evidence_available_at(row, as_of))
            for row in catalog.values()]


def attach_thesis(row, review, hotspots, chains, catalog, *, attention_context=None):
    from src.research.quarter_outlook import reviewed_quarter
    result = deepcopy(row)
    result['review'] = review
    result['skeptic_reason'] = review['reason']
    result['observation_notes'] = deepcopy(review.get('observation_notes', []))
    result['tracking_priority'] = review.get('tracking_priority', 'NORMAL')
    result['quarter_outlook_proposal'] = deepcopy(row['quarter_outlook'])
    result['quarter_outlook'] = reviewed_quarter(row['quarter_outlook'], review['quarter_review'])
    groups = [g for g in hotspots if g['id'] in row['hotspot_ids']]
    graphs = [g for g in chains if g['hotspot_id'] in row['hotspot_ids']]
    # Freeze the supplied evidence, including counter-evidence; future pool writes
    # cannot change the evidence behind this hypothesis.
    thesis = {k:deepcopy(row[k]) for k in ('symbol','business_exposure','expectation_gap','catalyst_horizon_days',
        'verification_plan','invalidation_conditions','key_claims','missing_information','company_roles')}
    if row.get('event_watch'):
        thesis['event_watch'] = deepcopy(row['event_watch'])
    used = referenced_evidence_ids([row, review, groups, graphs, attention_context], catalog)
    thesis.update(hypothesis=row['selection_reason'], hotspot_context=deepcopy(groups),
        financial_baseline=deepcopy(row.get('financial_baseline')),
        supply_chains=deepcopy(graphs), review=deepcopy(review), evidence_catalog=deepcopy([catalog[key] for key in sorted(used)]),
        observation_notes=deepcopy(result['observation_notes']), tracking_priority=result['tracking_priority'],
        hotspot_roles=deepcopy(row['hotspot_roles']), quarter_outlook=deepcopy(result['quarter_outlook']),
        status={'APPROVE':'ACTIVE','PENDING':'PENDING','REJECT':'REJECTED'}[review['verdict']])
    if attention_context:
        thesis.update(deepcopy(attention_context))
    result['thesis'] = thesis
    return result


def referenced_evidence_ids(value, catalog):
    """Preserve every referenced original record, without copying unrelated corpus per stock."""
    if isinstance(value, str):return {value} if value in catalog else set()
    children = value.values() if isinstance(value, dict) else value if isinstance(value, list) else []
    result = set()
    for child in children:result.update(referenced_evidence_ids(child, catalog))
    return result
