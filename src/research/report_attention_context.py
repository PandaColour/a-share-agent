"""Read frozen attention context shared by report presentations."""


def attention_evidence_catalog(report):
    catalog = {}
    for thesis in report.get('research_theses', []):
        catalog.update({row['id']: row for row in thesis.get('evidence_catalog', [])})
    for key, kind in (('news', 'news'), ('social_attention', 'social'), ('commentary', 'commentary'),
                      ('policies', 'policy'), ('overseas_market', 'overseas_market')):
        catalog.update({row['id']: {'kind': kind, **row} for row in report.get(key, [])})
    catalog.update({row['id']: row for row in report.get('historical_evidence', [])})
    for rows in report.get('supplemental_evidence', {}).values():
        catalog.update({row['id']: row for row in rows})
    market = report.get('market') or {}
    for row in [*market.get('indices', []), market.get('breadth', {})]:
        if row.get('id'):
            catalog[row['id']] = {'kind': 'market', **row}
    return catalog


def attention_topics_by_id(report):
    return {row.get('topic_id') or row.get('id'): row for row in report.get('attention_topics', [])}


def cited_evidence_ids(value):
    """Collect reference fields on a report object, including nested summaries and chains."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key.endswith('evidence_ids') and isinstance(item, list):
                yield from (entry for entry in item if isinstance(entry, str))
            else:
                yield from cited_evidence_ids(item)
    elif isinstance(value, list):
        for item in value:
            yield from cited_evidence_ids(item)
