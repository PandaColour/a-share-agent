"""Host-owned event evidence handoff, separate from company business facts."""
from copy import deepcopy

from src.research.major_events import build_major_events, link_stock_events
from src.research.evidence_scope import evidence_available_at, source_timestamp
from src.research.industrial_evidence import cutoff_datetime


EVENT_ASSESSMENT_SHAPE = [{'event_id': 'major_events 中的 event_id，逐项覆盖',
    'status': 'adopted/excluded/uncertain',
    'reason': '具体传导、公司敞口与判断影响；排除也需理由，不把关联推断当公司事实',
    'evidence_ids': ['该事件已有证据 ID，可附公司敞口证据']}]


def event_record_available_at(record, as_of):
    """Published content and actual observation must both precede the frozen input."""
    if not evidence_available_at(record, as_of):
        return False
    try:
        cutoff = cutoff_datetime(as_of)
        return all(not record.get(key) or source_timestamp(record[key]) <= cutoff
                   for key in ('observed_at', 'collected_at'))
    except (ValueError, TypeError, OverflowError):
        return False


def attach_stock_events(stock, records, as_of):
    """Mutate the prepared input only; never rewrite original thesis or sources."""
    catalog = {r['id']: r for r in records if isinstance(r, dict) and r.get('id')
               and event_record_available_at(r, as_of)}
    all_events = link_stock_events(build_major_events(list(catalog.values()), as_of), stock, as_of, max_events=None)
    events = all_events[:5]
    ids = {ref for event in events for ref in event['evidence_ids']}
    stock['major_events'] = events
    stock['major_event_coverage'] = {'matched':len(all_events), 'included':len(events),
        'note':'基于可得新闻和业务关联的有限候选；关联为推断，未匹配不代表没有风险'}
    stock['major_event_evidence'] = [deepcopy(catalog[ref]) for ref in sorted(ids) if ref in catalog]
    stock['evidence_ids'] = sorted(set(stock.get('evidence_ids', [])) | ids)
    return events


def current_event_evidence(stock, as_of):
    """Only the host-selected, time-valid event records enter the role whitelist."""
    ids = {ref for event in stock.get('major_events', []) for ref in event['evidence_ids']}
    return [r for r in stock.get('major_event_evidence', [])
            if r.get('id') in ids and event_record_available_at(r, as_of)]
