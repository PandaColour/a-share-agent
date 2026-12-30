"""Directory lookups and completeness checks for formal selection hotspots."""
from collections import defaultdict
import re
from unicodedata import normalize

from src.research.evidence_scope import evidence_available_at, is_business_evidence
from src.research.selection_contracts import choice, objects, refs, strings, text
from src.research.selection_evidence import referenced_evidence_ids


def _compact(value):
    return ''.join(normalize('NFKC', value).upper().split())


def _directory_index(universe):
    names = defaultdict(set)
    for symbol, row in universe.items():
        name = re.sub(r'-(?:U|W|UW|WD)$', '', _compact(row['name']))
        if len(name) >= 3:
            names[name].add(symbol)
            if re.fullmatch('[零一二三四五六七八九]+', name):
                number = name.translate(str.maketrans('零一二三四五六七八九', '0123456789'))
                for suffix in ('集团', '公司'):
                    names[number + suffix].add(symbol)
        names[symbol.split('.')[0]].add(symbol)
    # Prefer the longest listed name at a given position.
    ordinary = [('(?<![0-9.])' if n[0].isdigit() else '') + re.escape(n)
                for n in sorted(names, key=len, reverse=True) if not n.isdigit()]
    pattern = r'(?<![0-9])\d{6}(?![0-9])'
    if ordinary:
        pattern += '|' + '|'.join(ordinary)
    matcher = re.compile(pattern)

    def matches(value):
        return {s for n in matcher.findall(normalize('NFKC', value).upper()) for s in names.get(n, ())}

    return matches


_ROUNDUP = re.compile(r'涨停|跌停|跟涨|跟跌|涨幅|跌幅|收评|午评|早评|领涨|领跌|涨超|跌超')


def _mentions(record, matches):
    body = '\n'.join(str(record.get(k) or '') for k in ('title', 'content', 'summary', 'text'))
    symbols = matches(body)
    if len(symbols) <= 3 or not _ROUNDUP.search(body):
        return symbols, symbols
    # A closing recap often lists many unrelated sectors. Keep price lists as leads,
    # but still require decisions for the headline and substantive sentences.
    headline = re.match(r'【([^】]+)】', body)
    direct = matches(headline[1]) if headline else set()
    for sentence in re.split(r'[。；\n]', body):
        if not _ROUNDUP.search(sentence):
            direct.update(matches(sentence))
    return symbols, direct


def company_search(hotspots, chains, topics, universe, catalog, as_of):
    """Match named leads across industries. A mention alone never proves exposure."""
    matches = _directory_index(universe)
    by_topic = {t['topic_id']: t for t in topics}
    graphs = {g['hotspot_id']: g for g in chains}
    plan = {}
    for h in hotspots:
        sources = [h, graphs[h['id']], by_topic.get(h.get('topic_id'))]
        ids = referenced_evidence_ids(sources, catalog)
        facts = sorted(k for k in ids if catalog[k].get('kind') in ('news', 'policy')
                       and not catalog[k].get('historical') and evidence_available_at(catalog[k], as_of))
        hits, mentions = defaultdict(list), set()
        for key in facts:
            symbols, direct = _mentions(catalog[key], matches)
            mentions.update(symbols)
            for symbol in direct:
                hits[symbol].append(key)
        plan[h['id']] = dict(
            name=h['name'], evidence_ids=facts, other_mentions=sorted(mentions - hits.keys()),
            named_companies=[dict(symbol=s, name=universe[s]['name'], evidence_ids=hits[s]) for s in sorted(hits)])
    return plan


def _validate_event(row, plan, catalog, as_of):
    event = row.get('event_watch')
    if event is None:
        return
    if not isinstance(event, dict) or event.get('hotspot_id') not in row['hotspot_ids']:
        raise ValueError('event_watch 须指向该候选关联的热点')
    key = event['hotspot_id']
    signal = text(event.get('demand_signal'), 'event_watch.demand_signal')
    pending = text(event.get('pending_confirmation'), 'event_watch.pending_confirmation')
    cited = refs(event.get('evidence_ids'), catalog)
    if not set(cited) <= set(plan[key]['evidence_ids']):
        raise ValueError('事件观察须引用对应热点本轮可得的新闻或政策依据')
    business = {k for role in row['hotspot_roles'] if role['hotspot_id'] == key
                for k in role['evidence_ids'] if is_business_evidence(catalog[k], row['symbol'])
                and catalog[k].get('api') in {'stock_company', 'announcement_text', 'fina_mainbz', 'ths_operating'}
                and catalog[k].get('rows') and evidence_available_at(catalog[k], as_of)}
    claims = [c for c in row['key_claims'] if c['critical']]
    if not business or not any(c['kind'] == 'FACT' and business.intersection(c['evidence_ids']) for c in claims):
        raise ValueError('事件观察需用同股已核验主营业务事实支撑对应热点角色')
    if not any(c['kind'] == 'INFERENCE' for c in claims):
        raise ValueError('事件观察缺少可反证的受益推断')
    row['event_watch'] = dict(hotspot_id=key, demand_signal=signal, pending_confirmation=pending, evidence_ids=cited)
    row['validation_gaps'].append('事件驱动待验证：' + pending)


def _no_match(screen, universe):
    terms = strings(screen.get('search_terms'), 'search_terms', required=True)
    reason = text(screen.get('no_match_reason'), 'no_match_reason')
    for term in terms:
        query = _compact(term)
        if any(query in _compact(r['name']) or query in _compact(r.get('industry') or '')
               or query in s for s, r in universe.items()):
            raise ValueError(f'目录命中「{term}」，须列明核查过的股票及逐股结论')
    return dict(search_terms=terms, no_match_reason=reason)


def validate_screening(payload, candidates, plan, universe, catalog, as_of):
    """Require a disposition per (hotspot, named issuer), including zero-proposal topics."""
    proposed = defaultdict(set)
    for row in candidates:
        _validate_event(row, plan, catalog, as_of)
        for key in row['hotspot_ids']:
            proposed[key].add(row['symbol'])
    screens = {}
    for item in objects(payload.get('company_screening', []), 'company_screening'):
        key = text(item.get('hotspot_id'), 'hotspot_id')
        if key not in plan or key in screens:
            raise ValueError(f'公司覆盖审查热点未知或重复：{key}')
        screens[key] = item
    errors, coverage = [], {}
    for key, entry in plan.items():
        item = screens.get(key, {})
        named = {r['symbol']: r['evidence_ids'] for r in entry['named_companies']}
        checked = set(proposed[key])
        excluded = []
        for row in objects(item.get('excluded', []), 'excluded'):
            symbol = text(row.get('symbol'), 'excluded.symbol')
            if symbol not in universe or symbol in checked:
                raise ValueError(f'{key} 排除项不在目录、重复或与提案冲突：{symbol}')
            checked.add(symbol)
            reason = text(row.get('reason'), 'excluded.reason')
            category = choice(row.get('category'), {'UNRELATED', 'UNVERIFIED_BUSINESS',
                              'NO_DEMAND_SIGNAL', 'COUNTER_EVIDENCE'}, 'excluded.category')
            cited = refs(row.get('evidence_ids'), catalog)
            allowed = named.get(symbol, entry['evidence_ids'])
            if any(not evidence_available_at(catalog[k], as_of) or
                   (k not in allowed and not is_business_evidence(catalog[k], symbol)) for k in cited):
                raise ValueError(f'{key} {symbol} 排除依据须为对应点名证据、热点依据或同股可得业务资料')
            excluded.append(dict(symbol=symbol, name=universe[symbol]['name'], category=category,
                                 reason=reason, evidence_ids=cited))
        coverage[key] = dict(named_companies=entry['named_companies'], excluded=excluded)
        missing = sorted(set(named) - checked)
        if missing:
            errors.append(f'{key} 未逐股提案或说明排除依据：{", ".join(missing)}')
        elif not checked and entry['other_mentions']:
            errors.append(f'{key} 有综述提及的公司，须结合产业链核查并记录具体股票')
        elif not checked:
            if not item:
                errors.append(f'{key} 未检索关联上市公司')
            else:
                coverage[key].update(_no_match(item, universe))
        elif item.get('no_match_reason'):
            errors.append(f'{key} 已核查公司，不得同时宣称没有匹配')
    if errors:
        raise ValueError('热点公司覆盖审查未通过：' + '；'.join(errors))
    return coverage
