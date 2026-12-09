"""Select material news evidence and trace possible transmission to stock businesses."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta
from hashlib import sha256
import re
from unicodedata import normalize
from urllib.parse import urldefrag, urlsplit

from src.research.evidence_scope import evidence_available_at, source_timestamp
from src.research.industrial_evidence import cutoff_datetime


# Entries are ordered by event priority. The initial focus keeps the vocabulary
# reproducible and keeps broad market commentary out of per-company contexts.
_EVENT_TYPES = {
    'hearing': r'听证|出庭作证|\bhearing\b|testifies? before',
    'export_controls': r'出口(?:管制|限制|禁令|许可|审批)|对华禁售|export (?:controls?|restrictions?|licen[cs]es?|ban)|embargo',
    'regulation': r'监管新规|反垄断调查|监管调查|管制措施|制裁|禁令|征收关税|加征关税|subpoena|传票|regulatory investigation|antitrust|sanctions|tariffs',
    'supply_disruption': r'停产|断供|召回|供应中断|减产|断航|减供|supply disruption|production halt|supply shortage',
    'demand_shift': r'(?:订单|采购|需求|资本开支|产能)(?:骤降|骤减|激增|翻倍|大幅下调|大幅上调|削减|暂停)|capex (?:cuts|surge)|orders? (?:surge|collapse)',
}
_SECTORS = {
    'ai_chips': r'英伟达|黄仁勋|nvidia|jensen huang|(?<![a-z0-9])gpu(?![a-z0-9])|\baccelerators?\b|ai\s*芯片|人工智能芯片|算力芯片|显卡',
    'servers': r'服务器|云服务设备|算力集群|机柜|\bservers?\b|data center equipment',
    'optical_interconnect': r'光模块|光互连|光通信|光收发|光器件|(?<![a-z0-9])cpo(?![a-z0-9])|optical (?:transceiver|interconnect|module)',
    'printed_circuit_boards': r'电路板|(?<![a-z0-9])pcbs?(?![a-z0-9])|(?<![a-z0-9])hdi(?![a-z0-9])|覆铜板|printed circuit boards?',
    'semiconductors': r'半导体|晶圆|芯片|semiconductors?|\bwafers?\b',
    'pharmaceuticals': r'医药|药品|制药|创新药|生物药|pharma(?:ceuticals?)?|biotech',
    'energy': r'原油|天然气|石油|电力|油气|能源|crude oil|natural gas|electricity',
    'metals': r'有色金属|稀土|铜矿|铝矿|钢铁|锂矿|rare earth|copper|aluminium|aluminum|steel',
    'transport': r'航运|船运|海运|港口|物流|shipping|freight|logistics',
    'automotive': r'汽车|整车|电动车|动力电池|automotive|electric vehicles?',
}
_AI_CHAIN = ('ai_chips', 'servers', 'optical_interconnect', 'printed_circuit_boards')
_EVENT_PATTERNS = {kind: re.compile(pattern, re.I) for kind, pattern in _EVENT_TYPES.items()}
_SECTOR_PATTERNS = {sector: re.compile(pattern, re.I) for sector, pattern in _SECTORS.items()}
_UNVERIFIED = re.compile(r'传闻|传言|网传|未经证实|尚未证实|消息人士|知情人士|据传|拟议中|rumou?r|unconfirmed|sources familiar', re.I)
_HEADLINE = re.compile(r'^【([^】]{8,200})】')
_HEARING_SUBSTANCE = re.compile(r'芯片|人工智能|出口|供应|订单|采购|监管|反垄断|药品|产能|export|chip|artificial intelligence|supply|antitrust', re.I)
_TITLE_PREFIX = re.compile(r'^\s*(?:[【\[（(]?(?:转载|快讯|滚动|更新)[】\]）):： ]+)+')
_MAX_LINKED_EVENTS = 5
_RECENT_WINDOW = timedelta(days=3)
_STOCK_FIELDS = (
    'industry', 'sector', 'main_business', 'business_scope', 'business_description',
    'introduction', 'business', 'products', 'main_products', 'stock_company',
    'fina_mainbz', 'company_roles', 'business_model', 'business_exposure',
    'hypothesis', 'selection_reason', 'hotspot_roles',
)
_NESTED_BUSINESS_FIELDS = {
    *_STOCK_FIELDS, 'bz_item', 'description', 'role', 'name', 'product', 'segment',
    'summary', 'basis', 'revenue_segments', 'mechanism', 'reason',
    'production', 'upstream', 'downstream', 'profit_model',
}


def _text(value):
    return value.strip() if isinstance(value, str) else ''


def _normalized(value):
    return ''.join(char for char in normalize('NFKC', value).casefold() if char.isalnum())


def _matches(text, patterns):
    return [key for key, pattern in patterns.items() if pattern.search(text)]


def _classify(title, content, official):
    # A headline controls topic selection when it identifies a sector. Otherwise
    # use the same passage as the event cue, avoiding unrelated article paragraphs.
    passages = [part.strip() for part in re.split(r'[。！？\n]+', content[:1800]) if part.strip()]
    event_type = next(iter(_matches(title, _EVENT_PATTERNS)), None)
    for passage in [title, *passages[:4]]:
        types = _matches(passage, _EVENT_PATTERNS)
        if event_type and event_type not in types and passage != title:
            continue
        kind = event_type or next(iter(types), None) or ('regulation' if official else None)
        sectors = _matches(title, _SECTOR_PATTERNS) or _matches(passage, _SECTOR_PATTERNS)
        if not kind or not sectors:
            continue
        linked_text = title + ' ' + passage
        if 'ai_chips' in sectors and (kind in {'export_controls', 'supply_disruption', 'demand_shift'}
                or _EVENT_PATTERNS['export_controls'].search(linked_text)
                or re.search(r'AI\s*芯片|人工智能|(?<![a-z0-9])gpu(?![a-z0-9])|\bai\s+(?:chips?|accelerators?)\b', linked_text, re.I)):
            sectors = list(dict.fromkeys([*_AI_CHAIN, *sectors]))
        if kind == 'hearing':
            detail = next((part for part in passages[:4] if _EVENT_PATTERNS['export_controls'].search(part)), '')
            if not _HEARING_SUBSTANCE.search(linked_text) and not detail:
                continue
            if detail and 'ai_chips' in sectors:
                sectors = list(dict.fromkeys([*_AI_CHAIN, *sectors]))
            passage = detail or passage
        if 'ai_chips' in sectors and 'semiconductors' in sectors:
            sectors.remove('semiconductors')
        return kind, sectors, passage
    return None


def _record_times(record, cutoff):
    if not evidence_available_at(record, cutoff.isoformat()):
        return None
    try:
        published = source_timestamp(record['published_at'])
        times = [source_timestamp(record[key]) for key in ('available_at', 'observed_at', 'collected_at')
                 if record.get(key) is not None]
        available = max(times, default=published)
        # Date-only official pages may be observed on the publication date.
        if record.get('kind') == 'policy' and record.get('time_precision') == 'date' and available.date() == published.date():
            return (published, available) if available <= cutoff else None
        return (published, available) if published <= available <= cutoff else None
    except (KeyError, ValueError, TypeError, OverflowError):
        return None


def _fingerprints(record, title, content, url, published):
    identifier = record['id']
    keys = {('id', identifier), ('url', urldefrag(url).url)}
    duplicate_of = _text(record.get('duplicate_of'))
    if duplicate_of:
        keys.add(('id', duplicate_of))
    for key in ('event_cluster_id', 'content_hash'):
        value = _text(record.get(key))
        if value:
            keys.add((key, value))
    normalized = _normalized(content)
    if len(normalized) >= 16:
        keys.add(('content', normalized))
    normalized_title = _normalized(title)
    if len(normalized_title) >= 8:
        keys.add(('title', published.date().isoformat() + ':' + normalized_title))
    return keys


def _deduplicate(candidates):
    groups = {}
    members = {}
    for keyset, event, order in candidates:
        owners = {members[key] for key in keyset if key in members}
        representative = (event, order)
        for owner in owners:
            previous_keys, previous = groups.pop(owner)
            keyset.update(previous_keys)
            representative = min(representative, previous, key=lambda pair: pair[1])
        owner = representative[0]['event_id']
        groups[owner] = (keyset, representative)
        members.update(dict.fromkeys(keyset, owner))
    return [event for _, (event, _) in groups.values()]


def _rank(event):
    return (
        0 if event['timing'] == 'recent' else 1,
        1 if event['verification'] == 'unverified' else 0,
        tuple(_EVENT_TYPES).index(event['event_type']),
        -source_timestamp(event['published_at']).timestamp(),
        event['event_id'],
    )


def build_major_events(records, as_of):
    """Rank available events. Each candidate cites one original evidence record."""
    cutoff = cutoff_datetime(as_of)
    candidates = []
    for record in records.values() if isinstance(records, Mapping) else records:
        if not isinstance(record, dict) or record.get('kind') not in {'news', 'policy'}:
            continue
        if any(record.get(key) for key in ('mock', 'is_mock', 'synthetic')):
            continue
        identifier = _text(record.get('id'))
        source = _text(record.get('source')) or _text(record.get('issuer'))
        url = _text(record.get('url')) or _text(record.get('source_url'))
        title = _TITLE_PREFIX.sub('', _text(record.get('title')))
        content = _text(record.get('content')) or _text(record.get('summary'))
        embedded = _HEADLINE.match(title)
        if embedded:
            title = embedded[1]
        body_headline = _HEADLINE.match(content)
        if body_headline and _normalized(body_headline[1]) == _normalized(title):
            content = content[body_headline.end():].lstrip()
        try:
            parsed_url = urlsplit(url)
            valid_url = parsed_url.scheme in {'http', 'https'} and parsed_url.hostname and not parsed_url.username
        except ValueError:
            valid_url = False
        if not (identifier and source and title and valid_url):
            continue
        official = record.get('kind') == 'policy' and (
            parsed_url.hostname == 'gov.cn' or parsed_url.hostname.endswith('.gov.cn'))
        times = _record_times(record, cutoff)
        classification = _classify(title, content, official)
        if not times or not classification:
            continue
        published, available = times
        kind, sectors, excerpt = classification
        stable_ref = record.get('event_cluster_id') or record.get('duplicate_of') or identifier
        event = {
            'event_id': 'major-event:' + sha256(str(stable_ref).encode()).hexdigest()[:20],
            'event_type': kind,
            'title': title[:220],
            'excerpt': excerpt[:480],
            'source': source,
            'url': url,
            'published_at': record['published_at'],
            'available_at': available.isoformat(),
            'time_precision': record.get('time_precision') or ('date' if len(record['published_at']) == 10 else 'timestamp'),
            'timing': 'recent' if cutoff - published <= _RECENT_WINDOW else 'background',
            'verification': ('official' if official else
                             'unverified' if _UNVERIFIED.search(title + ' ' + content[:360]) else 'reported'),
            'sectors': sectors,
            'evidence_ids': [identifier],
        }
        origin = _text(record.get('raw_path')) or _text(record.get('artifact_path'))
        if origin:
            event['raw_path'] = origin
        candidates.append((_fingerprints(record, title, content, url, published), event,
                           (bool(record.get('duplicate_of')), bool(embedded), published, identifier)))
    return sorted(_deduplicate(candidates), key=_rank)


def _business_fragments(value, field, evidence_ids, cutoff, depth=0):
    if depth > 4:
        return
    if isinstance(value, str) and value.strip():
        yield field, value.strip(), evidence_ids
    elif isinstance(value, Mapping):
        try:
            if any(value.get(key) and source_timestamp(value[key], key) > cutoff
                   for key in ('as_of', 'available_at', 'observed_at', 'published_at', 'collected_at')):
                return
        except (ValueError, TypeError, OverflowError):
            return
        refs = value.get('evidence_ids')
        if isinstance(refs, list):
            evidence_ids = [ref for ref in refs if isinstance(ref, str)]
        if isinstance(value.get('id'), str):
            evidence_ids = [value['id']]
        for key, item in value.items():
            if key in _NESTED_BUSINESS_FIELDS:
                yield from _business_fragments(item, f'{field}.{key}', evidence_ids, cutoff, depth + 1)
    elif isinstance(value, list):
        for item in value[:30]:
            yield from _business_fragments(item, field, evidence_ids, cutoff, depth + 1)


def _stock_fragments(stock, as_of):
    company = stock.get('company')
    cutoff = cutoff_datetime(as_of)
    contexts = [('', stock, [])]
    if isinstance(company, Mapping):
        symbol = stock.get('symbol') or company.get('ts_code')
        company_id = f'company:{symbol}'
        stock_refs = stock.get('evidence_ids')
        refs = [company_id] if symbol and isinstance(stock_refs, list) and company_id in stock_refs else []
        contexts.append(('company.', company, refs))
    thesis = stock.get('thesis')
    if isinstance(thesis, Mapping):
        contexts.append(('thesis.', thesis, []))
    for prefix, context, refs in contexts:
        try:
            if any(context.get(key) and source_timestamp(context[key], key) > cutoff
                   for key in ('as_of', 'available_at', 'observed_at', 'published_at')):
                continue
        except (ValueError, TypeError, OverflowError):
            continue
        for field in _STOCK_FIELDS:
            yield from _business_fragments(context.get(field), prefix + field, refs, cutoff)


def link_stock_events(events, stock, as_of, *, max_events=_MAX_LINKED_EVENTS):
    """Attach bounded, explicitly inferred event exposure to a stock's own fields."""
    cutoff = cutoff_datetime(as_of)
    company = stock.get('company') or {}
    names = [stock.get('name'), stock.get('symbol'), stock.get('ts_code')]
    if isinstance(company, Mapping):
        names.extend([company.get('name'), company.get('ts_code')])
    aliases = [_text(name).casefold() for name in names if len(_text(name)) >= 3]
    business = [
        (field, excerpt, evidence_ids, _matches(excerpt, _SECTOR_PATTERNS))
        for field, excerpt, evidence_ids in _stock_fragments(stock, as_of)
    ]
    linked = []
    for event in events:
        published = source_timestamp(event['published_at'])
        coarse_publication = event.get('time_precision') == 'date' and event.get('verification') == 'official'
        if (source_timestamp(event['available_at']) > cutoff
                or (published.date() > cutoff.date() if coarse_publication else published > cutoff)):
            continue
        event_text = (event['title'] + ' ' + event['excerpt']).casefold()
        name_match = next((name for name in aliases if name in event_text), None)
        sectors = []
        basis = []
        for field, excerpt, refs, matches in business:
            overlaps = [sector for sector in matches if sector in event['sectors']]
            if not overlaps:
                continue
            for sector in overlaps:
                if sector not in sectors:
                    sectors.append(sector)
            if len(basis) < 4:
                start = max(0, _SECTOR_PATTERNS[overlaps[0]].search(excerpt).start() - 65)
                basis.append({'field': field, 'excerpt': excerpt[start:start + 180], 'evidence_ids': refs})
        if not name_match and not sectors:
            continue
        if name_match and not basis:
            basis.append({'field': 'event_company_mention', 'excerpt': name_match,
                          'evidence_ids': event['evidence_ids']})
        linked.append(dict(event, relationship='direct_mention' if name_match else 'inferred_supply_chain',
                           matched_sectors=sectors, stock_basis=basis, impact_status='unconfirmed',
                           timing='recent' if cutoff - published <= _RECENT_WINDOW else 'background'))
    linked.sort(key=lambda event: (0 if event['relationship'] == 'direct_mention' else 1, _rank(event)))
    return linked[:max_events]


def validate_event_assessments(payload, events, allowed_ids):
    """Require each supplied event to receive a reasoned, source-cited assessment."""
    expected = {event['event_id']: set(event['evidence_ids']) for event in events}
    assessments = payload.get('event_assessments', [] if not expected else None)
    if not isinstance(assessments, list):
        raise ValueError('event_assessments 必须列出每项传入事件的判断')
    seen = set()
    allowed = set(allowed_ids)
    for assessment in assessments:
        if not isinstance(assessment, dict):
            raise ValueError('event_assessments 每项必须含事件 ID、状态、理由和证据')
        event_id = _text(assessment.get('event_id'))
        if event_id not in expected or event_id in seen:
            raise ValueError(f'event_assessments 包含未知或重复事件：{event_id}')
        if assessment.get('status') not in ('adopted', 'excluded', 'uncertain') or not _text(assessment.get('reason')):
            raise ValueError(f'event_assessments 缺少合法状态或理由：{event_id}')
        refs = assessment.get('evidence_ids')
        if (not isinstance(refs, list) or any(not isinstance(ref, str) or ref not in allowed for ref in refs)
                or not set(refs) & expected[event_id]):
            raise ValueError(f'event_assessments 必须引用该事件的白名单原始证据：{event_id}')
        seen.add(event_id)
    if missing := set(expected) - seen:
        raise ValueError('event_assessments 缺少事件：' + ', '.join(sorted(missing)))
