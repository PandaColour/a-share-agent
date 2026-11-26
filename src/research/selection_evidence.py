"""Frozen evidence inventory and company-thesis assembly for real selection."""
from copy import deepcopy
from src.research.evidence_scope import evidence_available_at


def base_catalog(snapshot):
    catalog = {}
    for row in snapshot['news']:
        catalog[row['id']] = dict(row, kind='news', data_identity='real')
    for row in snapshot.get('social_attention', []):
        catalog[row['id']] = dict(row, kind='social', data_identity='real')
    market = snapshot['market']
    for row in market.get('indices', []):
        if 'id' in row:
            catalog[row['id']] = dict(row, kind='market', data_identity='real')
    breadth = market.get('breadth', {})
    if isinstance(breadth, dict) and breadth.get('id'):
        catalog[breadth['id']] = dict(breadth, kind='market', data_identity='real')
    for key in snapshot['evidence_ids']:
        catalog.setdefault(key, {'id':key, 'kind':'market', 'data_identity':'real',
                                 'snapshot_id':snapshot['snapshot_id'], 'as_of':snapshot['as_of']})
    for record in catalog.values():
        if record.get('kind') == 'market':
            record.setdefault('as_of', snapshot['as_of'])
    return catalog


def add_supplements(catalog, rows):
    if not isinstance(rows, list):
        raise ValueError('supplemental_evidence 必须为列表')
    for row in rows:
        if (not isinstance(row, dict) or row.get('ok') is not True or row.get('data_identity') != 'real'
                or not isinstance(row.get('id'), str)):
            raise ValueError('拒绝无真实来源的补充证据')
        if row['id'] in catalog and catalog[row['id']] != row:
            raise ValueError('证据 ID 冲突')
        catalog[row['id']] = deepcopy(row)


def evidence_index(catalog, as_of):
    """The full records are available in inputs/evidence_catalog.json, not hidden."""
    return [dict({k:row[k] for k in ('id','kind','api','params','source','source_url','published_at','available_at','artifact_path') if k in row},
                 available_by_research_cutoff=evidence_available_at(row, as_of))
            for row in catalog.values()]


def attach_thesis(row, review, hotspots, chains, catalog):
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
    thesis.update(hypothesis=row['selection_reason'], hotspot_context=deepcopy(groups),
        financial_baseline=deepcopy(row.get('financial_baseline')),
        supply_chains=deepcopy(graphs), review=deepcopy(review), evidence_catalog=deepcopy(list(catalog.values())),
        observation_notes=deepcopy(result['observation_notes']), tracking_priority=result['tracking_priority'],
        hotspot_roles=deepcopy(row['hotspot_roles']), quarter_outlook=deepcopy(result['quarter_outlook']),
        status={'APPROVE':'ACTIVE','PENDING':'PENDING','REJECT':'REJECTED'}[review['verdict']])
    result['thesis'] = thesis
    return result
