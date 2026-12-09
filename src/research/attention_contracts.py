"""Evidence-backed attention themes, production/consumption process and company mapping."""
from src.research.evidence_scope import evidence_available_at

SIDES = {'PRODUCTION', 'CONSUMPTION'}


def validate_attention(hotspot, catalog, as_of, *, version=4):
    from src.research.selection_contracts import text, refs
    value = hotspot.get('attention')
    if not isinstance(value, dict):
        raise ValueError('热点缺少 attention 注意力分析')
    for key in ('summary', 'why_now'):
        text(value.get(key), 'attention.' + key)
    news = refs(value.get('news_evidence_ids'), catalog, required=version < 5)
    social = refs(value.get('social_evidence_ids'), catalog, required=False)
    policy = refs(value.get('policy_evidence_ids', []), catalog, required=False) if version >= 5 else []
    commentary = refs(value.get('commentary_evidence_ids', []), catalog, required=False) if version >= 5 else []
    if not news and not policy:
        raise ValueError('正式热点缺少新闻或官方政策事实起点')
    if policy:
        from src.research.selection_evidence import validate_policy_record
        for key in policy:
            validate_policy_record(catalog[key])
    for kind, ids in (('news', news), ('social', social), ('policy', policy), ('commentary', commentary)):
        if any(catalog[key].get('kind') != kind or
               (as_of is not None and not evidence_available_at(catalog[key], as_of)) for key in ids):
            raise ValueError('注意力引用类型或可得时点不符：' + kind)
    value['coverage'] = ('NEWS_AND_SOCIAL' if social else 'NEWS_ONLY') if version < 5 else (
        'MULTI_SOURCE' if sum(bool(v) for v in (news,policy,social,commentary)) > 1 else 'POLICY_ONLY' if policy else 'NEWS_ONLY')


def validate_flow_process(graph, catalog):
    from src.research.selection_contracts import text, objects, refs, choice, strings
    strings(graph.get('missing_information'), 'missing_information')
    for side in ('production_inputs', 'consumption_outputs'):
        for entry in objects(graph.get(side), side):
            text(entry.get('name'), side + '.name')
            text(entry.get('mechanism'), side + '.mechanism')
            refs(entry.get('evidence_ids'), catalog)
    for entry in objects(graph.get('next_hotspots'), 'next_hotspots'):
        for key in ('name', 'transmission_path', 'trigger', 'verification'):
            text(entry.get(key), 'next_hotspots.' + key)
        choice(entry.get('side'), SIDES, 'next_hotspots.side')
        strings(entry.get('risks'), 'next_hotspots.risks', required=True)
        refs(entry.get('evidence_ids'), catalog)
    if any(not graph.get(key) for key in ('production_inputs', 'consumption_outputs', 'next_hotspots')):
        strings(graph.get('missing_information'), '缺少两端或下一热点时必须说明 missing_information', required=True)


def validate_hotspot_roles(row, catalog):
    from src.research.selection_contracts import text, objects, refs, choice, scoped, COMPANY_APIS
    roles = objects(row.get('hotspot_roles'), 'hotspot_roles')
    seen = set()
    for role in roles:
        side = choice(role.get('side'), SIDES, 'hotspot_roles.side')
        key = (role.get('hotspot_id'), side)
        if key[0] not in row['hotspot_ids'] or key in seen:
            raise ValueError('热点端角色重复或未关联该热点')
        seen.add(key)
        text(role.get('business_link'), 'hotspot_roles.business_link')
        cited = refs(role.get('evidence_ids'), catalog)
        if not any(scoped(catalog[r], row['symbol']) and catalog[r].get('api') in COMPANY_APIS for r in cited):
            raise ValueError('热点端角色缺少同公司真实业务证据')
    if {key[0] for key in seen} != set(row['hotspot_ids']):
        raise ValueError('hotspot_roles 未覆盖全部关联热点')


def validate_process_report(report):
    """Reject incomplete new reports while leaving historical versions readable."""
    from src.research.selection_contracts import text, objects, choice, strings, refs, _unavailable_references
    from src.research.quarter_outlook import validate_quarter_display
    from src.research.selection_evidence import frozen_source_records
    version = report.get('report_version', 4)
    catalog = {}
    for row in report.get('research_theses', []):
        for record in row.get('evidence_catalog', []):
            if version >= 5 and record.get('kind') == 'policy':
                continue
            catalog[record['id']] = record
    if version >= 5:
        frozen = {}
        for record in frozen_source_records(report, version=version):
            if record['id'] in frozen and frozen[record['id']] != record:
                raise ValueError('报告冻结证据 ID 冲突')
            frozen[record['id']] = record
        catalog.update(frozen)
    else:
        for kind, key in (('news', 'news'), ('social', 'social_attention')):
            for record in report.get(key, []):
                catalog[record['id']] = dict(record, kind=kind)
                catalog[record['id']].setdefault('data_identity', report.get('data_identity'))
    if version >= 5:
        from src.research.selection_evidence import historical_source_records
        for record in historical_source_records(report):
            if record['id'] in frozen and frozen[record['id']] != record:
                raise ValueError('报告历史证据 ID 冲突')
            frozen[record['id']] = record
            catalog[record['id']] = record
    for records in report.get('supplemental_evidence', {}).values():
        for record in records:
            if version >= 5:
                if record.get('kind') == 'policy' and catalog.get(record['id']) != record:
                    raise ValueError('报告补证不能新增官方政策证据')
                if record['id'] in frozen and frozen[record['id']] != record:
                    raise ValueError('报告补证不能覆盖冻结证据')
            catalog[record['id']] = record
    market = report.get('market') or {}
    for record in [*market.get('indices', []), market.get('breadth', {})]:
        if record.get('id'):
            catalog[record['id']] = dict(record, kind='market', data_identity=report.get('data_identity'),
                                         as_of=report.get('research_cutoff') or report.get('as_of'))
    hotspots = objects(report.get('hotspots'), 'hotspots')
    ids = {h['id'] for h in hotspots}
    for h in hotspots:
        if version >= 5:
            refs(h.get('evidence_ids'), catalog)
            for item in objects(h.get('observations', []), 'observations'):
                refs(item.get('evidence_ids'), catalog)
            if _unavailable_references(h, catalog, report.get('research_cutoff') or report.get('as_of')):
                raise ValueError('v5热点引用尚不可得的证据')
        attention = h.get('attention')
        if not isinstance(attention, dict):
            raise ValueError('v4报告缺少注意力分析')
        for key in ('summary', 'why_now'):
            text(attention.get(key), 'attention.' + key)
        strings(attention.get('news_evidence_ids'), 'news_evidence_ids', required=version < 5)
        strings(attention.get('social_evidence_ids'), 'social_evidence_ids')
        original_coverage = attention.get('coverage')
        validate_attention(h, catalog, report.get('research_cutoff') or report.get('as_of'), version=version)
        if original_coverage != attention['coverage']:
            raise ValueError('报告注意力覆盖标记不一致')
    graphs = objects(report.get('supply_chains'), 'supply_chains')
    if {g.get('hotspot_id') for g in graphs} != ids or len(graphs) != len(ids):
        raise ValueError('v4报告产业表未覆盖热点')
    for graph in graphs:
        validate_flow_process(graph, catalog)
    for group in ('stocks', 'pending_candidates', 'rejected_candidates'):
        for row in objects(report.get(group, []), group):
            roles = objects(row.get('hotspot_roles'), 'hotspot_roles')
            if not roles or not {r.get('hotspot_id') for r in roles} <= ids:
                raise ValueError('v4报告股票热点端归属无效')
            for role in roles:
                choice(role.get('side'), SIDES, 'hotspot_roles.side')
                text(role.get('business_link'), 'business_link')
            validate_hotspot_roles(row, catalog)
            validate_quarter_display(row.get('quarter_outlook'))

    if version >= 5:
        from src.research.attention_topics import validate_saved_attention
        validate_saved_attention(report, catalog)
