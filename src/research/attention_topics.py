"""Validate semantic theme discovery; host computes identity and attention change."""
from copy import deepcopy
from src.research.selection_contracts import objects, refs, text, strings, choice
from src.research.evidence_scope import evidence_available_at
from src.research.attention_history import stable_topic_id
from src.research.attention_metrics import compare_attention


def validate_topic_payload(payload, catalog, cutoff):
    context=payload.get('market_context')
    if not isinstance(context,dict):raise ValueError('v5缺少market_context')
    for key in ('domestic_summary','policy_summary','us_summary'):text(context.get(key),'market_context.'+key)
    used=refs(context.get('evidence_ids'),catalog,required=False)
    themes=objects(payload.get('attention_topics'),'attention_topics');ids=set()
    for topic in themes:
        key=text(topic.get('id'),'attention_topic.id')
        if key in ids:raise ValueError('attention_topic.id重复')
        ids.add(key)
        topic['id'] = key
        for field in ('name','summary'):text(topic.get(field),'attention_topic.'+field)
        strings(topic.get('aliases',[]),'aliases')
        strings(topic.get('missing_information',[]),'missing_information')
        choice(topic.get('research_status'),{'DISCOVERED','NEEDS_VERIFICATION','RESEARCHABLE'},'research_status')
        cited=refs(topic.get('evidence_ids'),catalog)
        for side in ('bull_case','bear_case','neutral_case','catalysts'):
            for claim in objects(topic.get(side,[]),side):
                text(claim.get('claim'),side+'.claim'); cited+=refs(claim.get('evidence_ids'),catalog)
        if topic['research_status']=='RESEARCHABLE' and not any(catalog[r].get('kind') in {'news','policy'} for r in cited):
            raise ValueError('可研究主题缺少新闻或官方政策事实起点')
        used+=cited
    if any(not evidence_available_at(catalog[r],cutoff) for r in used):raise ValueError('市场主题引用不可得证据')
    return themes,deepcopy(context)


def assemble_attention(payload, hotspots, snapshot, catalog, cutoff):
    topics,context=validate_topic_payload(payload,catalog,cutoff)
    known={t['id']:t for t in topics}
    for h in hotspots:
        match=known.get(h.get('attention_topic_id')) or next((t for t in topics if t['name']==h['name']),None)
        if match is None:
            match=dict(id=h['id'],name=h['name'],aliases=[],summary=h['attention']['summary'],
                       bull_case=[],bear_case=[],evidence_ids=h['evidence_ids'],research_status='RESEARCHABLE',
                       missing_information=h.get('missing_information',[]))
            if match['id'] in known:match['id']='hotspot:'+h['id']
            topics.append(match);known[match['id']]=match
        facts = [key for key in h['evidence_ids'] if catalog[key].get('kind') in {'news', 'policy'}]
        match['evidence_ids'] = list(dict.fromkeys(match['evidence_ids'] + facts))
        match['research_status']='RESEARCHABLE'
        h['attention_topic_id']=match['id']
    # New supplements can validate a topic but cannot change the frozen window sample.
    rows=snapshot.get('commentary',[])
    stable_topics = {}
    for topic in topics:
        topic['topic_id']=stable_topic_id(topic['name'], topic.get('aliases', []),
            snapshot.get('attention_history', []) + [{'attention_topics': list(stable_topics.values())}])
        existing = stable_topics.setdefault(topic['topic_id'], topic)
        if existing is not topic:
            existing['aliases'] = list(dict.fromkeys(existing.get('aliases', []) +
                                                    [topic['name']] + topic.get('aliases', [])))
            if topic['summary'] != existing['summary']:
                existing['summary'] += '；' + topic['summary']
            for field in ('evidence_ids', 'missing_information', 'industry_themes',
                          'bull_case', 'bear_case', 'neutral_case', 'catalysts'):
                if isinstance(topic.get(field), list):
                    values = existing.setdefault(field, [])
                    values.extend(entry for entry in topic[field] if entry not in values)
            if topic['research_status'] == 'RESEARCHABLE' or existing['research_status'] == 'DISCOVERED':
                existing['research_status'] = topic['research_status']
            known[topic['id']] = existing
    for topic in stable_topics.values():
        member_ids=list(topic['evidence_ids'])
        for side in ('bull_case','bear_case','neutral_case','catalysts'):
            member_ids.extend(r for claim in topic.get(side,[]) for r in claim['evidence_ids'])
        topic['attention_change']=compare_attention(member_ids,rows,snapshot.get('context_sources',[]),snapshot['as_of'],
                                                    calendar_comparable=snapshot.get('attention_calendar_comparable',False))
    for hotspot in hotspots:
        topic = known[hotspot['attention_topic_id']]
        hotspot.update(attention_topic_id=topic['id'], topic_id=topic['topic_id'])
    return {'attention_topics':list(stable_topics.values()),'market_context':context}


def validate_saved_attention(report, catalog):
    validate_topic_payload(report,catalog,report.get('research_cutoff') or report.get('as_of'))
    topics = {}
    for topic in report['attention_topics']:
        topic_id = topic.get('topic_id')
        if not isinstance(topic_id, str) or not topic_id.startswith('topic:') or topic_id in topics:
            raise ValueError('v5主题 topic_id 无效或重复')
        topics[topic_id] = topic
        change=topic.get('attention_change')
        if not isinstance(change,dict):raise ValueError('v5主题缺少宿主热度比较')
        choice(change.get('status'),{'NEW_IN_SAMPLE','RISING','STABLE','FALLING','NOT_COMPARABLE','SOURCE_DIVERGENCE'},'attention_change.status')
    for hotspot in report.get('hotspots', []):
        topic = topics.get(hotspot.get('topic_id'))
        if (not topic or topic['research_status'] != 'RESEARCHABLE'
                or hotspot.get('attention_topic_id', topic['id']) != topic['id']):
            raise ValueError('v5正式热点 topic_id 未关联可研究主题')
