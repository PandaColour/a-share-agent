"""Validate industrial claims and admission separately from agent prose."""
from copy import deepcopy
import math

from src.research.report_narratives import validate_business_model
from src.research.evidence_scope import BUSINESS_APIS, evidence_matches_symbol, evidence_available_at

HOTSPOT_TYPES = {'REAL_DEMAND', 'SUPPLY_CHANGE', 'CAPEX', 'POLICY', 'FINANCIAL_EVENT', 'SPECULATION'}
CLAIM_KINDS = {'FACT', 'INFERENCE', 'HYPOTHESIS'}
CHECKS = ('business_link', 'transmission', 'expectation_gap', 'timing')
ADMISSION_CHECKS = ('business_link', 'transmission', 'timing')
COMPANY_APIS = BUSINESS_APIS
DISCLOSURE_APIS = {'fina_mainbz', 'announcement_text'}


def text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'缺少 {field}')
    return value.strip()


def objects(value, field):
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise ValueError(f'{field} 必须为对象列表')
    return deepcopy(value)


def strings(value, field, *, required=False):
    if (not isinstance(value, list) or (required and not value)
            or any(not isinstance(v, str) or not v.strip() for v in value)):
        raise ValueError(f'{field} 必须为字符串列表')
    return list(dict.fromkeys(value))


def refs(value, catalog, *, required=True):
    if required and isinstance(value, list) and not value:
        raise ValueError('evidence_ids 必须为非空字符串列表；缺少真实证据，不能用未验证标签代替依据')
    values = strings(value, 'evidence_ids', required=required)
    if any(v not in catalog for v in values):
        raise ValueError('引用不存在的 evidence_ids')
    return values


def choice(value, choices, field):
    if not isinstance(value, str) or value not in choices:
        raise ValueError(f'{field} 非法: {value}')
    return value


def days(value, field):
    if value is None:
        return None
    if (not isinstance(value, list) or len(value) != 2
            or any(type(v) is not int or v < 0 for v in value) or value[0] > value[1]):
        raise ValueError(f'{field} 必须为有序非负天数区间或 null')
    return value


def quantitative(value, field, lower=None, upper=None):
    if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or (lower is not None and value < lower)
            or (upper is not None and value > upper)):
        raise ValueError(f'{field} 必须为有效数值或 null')
    return value


def scoped(record, symbol):
    return evidence_matches_symbol(record, symbol)


def validate_hotspots(payload, catalog, *, as_of=None, version=4):
    from src.research.attention_contracts import validate_attention
    summary = text(payload.get('market_summary'), 'market_summary')
    groups = objects(payload.get('hotspots'), 'hotspots')
    missing_news = []
    for g in groups:
        g['evidence_ids'] = refs(g.get('evidence_ids'), catalog)
        if not any(catalog[r].get('kind') in ({'news', 'policy'} if version >= 5 else {'news'}) for r in g['evidence_ids']):
            missing_news.append(f"{g.get('id')}（{g.get('name')}）")
    if missing_news:
        raise ValueError('热点缺少实际新闻证据：' + '、'.join(missing_news)
                         + '；正式主题需相关真实新闻（v5也接受官方政策原文）；纯评论/社交保留待核实线索，禁止无关证据凑数')
    seen = set()
    topic_ids = {topic['id'].strip() for topic in objects(payload.get('attention_topics', []), 'attention_topics')
                 if isinstance(topic.get('id'), str)} if version >= 5 else set()
    for g in groups:
        key = text(g.get('id'), 'hotspot.id')
        if key in seen:
            raise ValueError('热点 ID 重复')
        seen.add(key)
        if version >= 5 and g.get('attention_topic_id') is not None:
            topic_id = text(g['attention_topic_id'], 'attention_topic_id')
            if topic_id not in topic_ids:
                raise ValueError('attention_topic_id 必须指向已声明的市场线索')
            g['attention_topic_id'] = topic_id
        for k in ('name', 'heat_reason'):
            g[k] = text(g.get(k), k)
        choice(g.get('hotspot_type'), HOTSPOT_TYPES, 'hotspot_type')
        choice(g.get('demand_status'), {'SUPPORTED', 'HYPOTHESIS', 'UNKNOWN'}, 'demand_status')
        g['business_model'] = validate_business_model(g.get('business_model'))
        g['observations'] = objects(g.get('observations'), 'observations')
        if not g['observations']:
            raise ValueError('热点缺少事实与推断分离的 observations')
        for claim in g['observations']:
            text(claim.get('claim'), 'claim')
            choice(claim.get('kind'), CLAIM_KINDS, 'claim.kind')
            refs(claim.get('evidence_ids'), catalog)
        strings(g.get('missing_information'), 'missing_information')
        validate_attention(g, catalog, as_of, version=version)
        unavailable = _unavailable_references(g, catalog, as_of)
        if unavailable:
            raise ValueError('热点引用在研究截止时点不可得或时间未知，须移除相关事实并披露缺口：' + ', '.join(sorted(unavailable)))
        g['selected_symbols'] = []
    return summary, groups


def validate_chains(payload, hotspots, catalog, *, as_of=None):
    from src.research.attention_contracts import validate_flow_process
    chains = objects(payload.get('supply_chains'), 'supply_chains')
    _validate_edge_evidence(chains, catalog)
    seen = set()
    for graph in chains:
        key = graph.get('hotspot_id')
        if key not in {g['id'] for g in hotspots} or key in seen:
            raise ValueError('产业图 hotspot_id 未知或重复')
        seen.add(key)
        try:
            validate_flow_process(graph, catalog)
        except ValueError as exc:
            raise ValueError(f'supply_chains[{key}]: {exc}') from exc
        if _unavailable_references(graph, catalog, as_of):
            raise ValueError('产业过程引用在研究截止时点不可得或时间未知')
        nodes = objects(graph.get('nodes'), 'nodes')
        ids = set()
        for node in nodes:
            node_id = text(node.get('id'), 'node.id')
            if node_id in ids:
                raise ValueError('产业节点重复')
            ids.add(node_id)
            text(node.get('name'), 'node.name')
            text(node.get('role'), 'node.role')
        if nodes and graph.get('trigger_node_id') not in ids:
            raise ValueError('产业图缺少热点变化源头 trigger_node_id')
        edge_ids = set()
        for edge in objects(graph.get('edges'), 'edges'):
            edge_id = text(edge.get('id'), 'edge.id')
            if (edge_id in edge_ids or edge.get('from_node') not in ids or edge.get('to_node') not in ids
                    or edge.get('from_node') == edge.get('to_node')):
                raise ValueError(
                    f'supply_chains[{key}].edges[{edge_id}]: 产业关系节点或边无效；'
                    f'from_node={edge.get("from_node")!r}, to_node={edge.get("to_node")!r}, '
                    f'已定义节点={sorted(ids)}，检查重复边、自环及未定义节点，不能为缩短输出删除仍被引用的节点')
            edge_ids.add(edge_id)
            text(edge.get('mechanism'), 'mechanism')
            days(edge.get('transmission_days'), 'transmission_days')
            choice(edge.get('confidence'), {'low', 'medium', 'high'}, 'confidence')
            choice(edge.get('status'), {'SUPPORTED', 'HYPOTHESIS', 'UNVERIFIED'}, 'edge.status')
            strings(edge.get('constraints'), 'constraints')
            strings(edge.get('observables'), 'observables', required=True)
            elastic = edge.get('demand_elasticity')
            if not isinstance(elastic, dict):
                raise ValueError('缺少 demand_elasticity')
            quantitative(elastic.get('value'), 'demand_elasticity.value')
            text(elastic.get('unit'), 'demand_elasticity.unit')
            text(elastic.get('basis'), 'demand_elasticity.basis')
            refs(elastic.get('evidence_ids'), catalog, required=elastic.get('value') is not None)
    if seen != {g['id'] for g in hotspots}:
        raise ValueError('产业图未覆盖全部热点，缺资料应返回空图及解释')
    return chains


def _validate_edge_evidence(chains, catalog):
    """Report all edge citation defects together without changing the research."""
    errors = []
    for graph in chains:
        for edge in objects(graph.get('edges'), 'edges'):
            try:
                refs(edge.get('evidence_ids'), catalog)
            except ValueError as exc:
                errors.append(f"supply_chains[{graph.get('hotspot_id')}].edges[{edge.get('id')}]: {exc}")
    if errors:
        raise ValueError('产业传导证据校验失败：' + '；'.join(errors)
                         + '。HYPOTHESIS/UNVERIFIED 仍须引用事实起点；确无依据则移入 missing_information，不得补造或机械复制相邻边引用。')


def _expectation_gaps(row, catalog):
    gap = row.get('expectation_gap')
    if not isinstance(gap, dict):
        raise ValueError('缺少 expectation_gap')
    choice(gap.get('status'), {'UNDERPRICED', 'PARTLY_PRICED', 'PRICED_IN', 'UNKNOWN'}, 'expectation_gap.status')
    text(gap.get('analysis'), 'expectation_gap.analysis')
    price_refs = refs(gap.get('price_evidence_ids'), catalog, required=False)
    business_refs = refs(gap.get('business_evidence_ids'), catalog, required=False)
    dates = set()
    for key in price_refs:
        record = catalog[key]
        if scoped(record, row['symbol']):
            points = record.get('rows', [])
            if record.get('api') == 'base_stock':
                points = [r.get('daily_quote', {}) for r in points]
            if record.get('api') in {'daily', 'daily_basic', 'base_stock'}:
                dates.update(str(r['trade_date']).replace('-', '') for r in points if r.get('trade_date'))
    reasons = []
    if gap['status'] == 'UNKNOWN':
        reasons.append('市场预期差尚未核实')
    elif gap['status'] == 'PRICED_IN':
        reasons.append('没有确认剩余未定价空间')
    if len(dates) < 2:
        reasons.append('预期差缺少多期市场反应证据，单日强弱不能证明未定价')
    if not any(catalog[r].get('kind') == 'news' or
               (scoped(catalog[r], row['symbol']) and catalog[r].get('api') in COMPANY_APIS) for r in business_refs):
        reasons.append('预期差缺少业务变化证据')
    return reasons


def _unavailable_references(value, catalog, as_of):
    if as_of is None:
        return set()
    found = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if key == 'evidence_ids' or key.endswith('_evidence_ids'):
                found.update(r for r in item if r in catalog and not evidence_available_at(catalog[r], as_of))
            else:
                found.update(_unavailable_references(item, catalog, as_of))
    elif isinstance(value, list):
        for item in value:
            found.update(_unavailable_references(item, catalog, as_of))
    return found


def _reject_price_forecasts(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if key.startswith(('forecast_', 'predicted_')):
                raise ValueError('选股阶段禁止预测字段')
            _reject_price_forecasts(item)
    elif isinstance(value, list):
        for item in value:
            _reject_price_forecasts(item)


def validate_candidates(payload, hotspots, chains, universe, catalog, *, as_of=None):
    from src.research.attention_contracts import validate_hotspot_roles
    from src.research.quarter_outlook import validate_quarter_outlook
    rows = objects(payload.get('candidates'), 'candidates')
    graphs = {g['hotspot_id']: g for g in chains}
    seen = set()
    for row in rows:
        symbol = row.get('symbol')
        if not isinstance(symbol, str) or symbol not in universe or symbol in seen:
            raise ValueError('重复或真实目录外股票')
        seen.add(symbol)
        _reject_price_forecasts(row)
        row['name'] = universe[symbol]['name']
        row['industry'] = universe[symbol].get('industry', '')
        group_ids = strings(row.get('hotspot_ids'), 'hotspot_ids', required=True)
        if not set(group_ids) <= set(graphs):
            raise ValueError('未知 hotspot_ids')
        validate_hotspot_roles(row, catalog)
        validate_quarter_outlook(row, universe[symbol], catalog, as_of)
        links = objects(row.get('chain_refs'), 'chain_refs')
        if {g.get('hotspot_id') for g in links} != set(group_ids):
            raise ValueError('chain_refs 未覆盖关联热点')
        for link in links:
            keys = strings(link.get('edge_ids'), 'edge_ids', required=True)
            edges = {e['id']:e for e in graphs[link['hotspot_id']]['edges']}
            if not set(keys) <= set(edges):
                raise ValueError('chain_refs 引用未知 edge')
            path = [edges[key] for key in keys]
            if path[0]['from_node'] != graphs[link['hotspot_id']]['trigger_node_id']:
                raise ValueError('受益路径必须从热点变化源头开始，不能跳过上游约束')
            if any(left['to_node'] != right['from_node'] for left, right in zip(path, path[1:])):
                raise ValueError('chain_refs 必须为有序连续受益路径')
            if link.get('beneficiary_node_id') != path[-1]['to_node']:
                raise ValueError('受益公司必须映射到路径终点 beneficiary_node_id')
            if len({path[0]['from_node'], *(e['to_node'] for e in path)}) != len(path) + 1:
                raise ValueError('候选受益路径不能循环论证')
        for key in ('selection_reason', 'next_stage_catalyst'):
            row[key] = text(row.get(key), key)
        row['business_model'] = validate_business_model(row.get('business_model'))
        refs(row.get('evidence_ids'), catalog)
        strings(row.get('invalidation_conditions'), 'invalidation_conditions', required=True)
        strings(row.get('missing_information'), 'missing_information')
        roles = strings(row.get('company_roles'), 'company_roles', required=True)
        if not set(roles) <= {'producer', 'consumer', 'service_provider'}:
            raise ValueError('company_roles 无效')
        choice(row.get('evidence_quality'), {'low', 'medium', 'high'}, 'evidence_quality')
        horizon = days(row.get('catalyst_horizon_days'), 'catalyst_horizon_days')
        exposure = row.get('business_exposure')
        if not isinstance(exposure, dict):
            raise ValueError('缺少 business_exposure')
        numeric = False
        for key in ('revenue_pct', 'profit_pct'):
            quantitative(exposure.get(key), key, 0, 100)
            numeric |= exposure.get(key) is not None
        text(exposure.get('basis'), 'business_exposure.basis')
        exposure_refs = refs(exposure.get('evidence_ids'), catalog, required=numeric)
        if numeric and not any(catalog[r].get('api') in DISCLOSURE_APIS and scoped(catalog[r], symbol) for r in exposure_refs):
            raise ValueError('定量业务暴露度缺少对应公司披露证据')
        claims = objects(row.get('key_claims'), 'key_claims')
        claim_ids = set()
        business_fact = False
        for claim in claims:
            key = text(claim.get('id'), 'claim.id')
            if key in claim_ids:
                raise ValueError('重复 claim.id')
            claim_ids.add(key)
            text(claim.get('claim'), 'claim')
            choice(claim.get('kind'), CLAIM_KINDS, 'claim.kind')
            if type(claim.get('critical')) is not bool:
                raise ValueError('claim.critical 必须为布尔值')
            cited = refs(claim.get('evidence_ids'), catalog)
            if claim['kind'] == 'FACT' and claim['critical']:
                business_fact |= any(scoped(catalog[r], symbol) and catalog[r].get('api') in COMPANY_APIS for r in cited)
        if not claims or not any(c['critical'] for c in claims):
            raise ValueError('缺少可复核的关键主张')
        plans = objects(row.get('verification_plan'), 'verification_plan')
        if not plans:
            raise ValueError('缺少 verification_plan')
        for plan in plans:
            text(plan.get('indicator'), 'verification_plan.indicator')
            text(plan.get('expected_change'), 'verification_plan.expected_change')
            if type(plan.get('check_after_days')) is not int or plan['check_after_days'] < 1:
                raise ValueError('check_after_days 必须为正整数')
            refs(plan.get('evidence_ids'), catalog)
        # Uncertain pricing or catalyst dates affect observation priority, not
        # whether an evidenced industrial hypothesis deserves continued study.
        row['observation_notes'] = _expectation_gaps(row, catalog)
        row['validation_gaps'] = []
        used_path = [e for link in links for e in graphs[link['hotspot_id']]['edges'] if e['id'] in link['edge_ids']]
        used_hotspots = [g for g in hotspots if g['id'] in group_ids]
        if row.get('event_watch') is not None:
            if not isinstance(row['event_watch'], dict):
                raise ValueError('event_watch 必须是对象或 null')
            refs(row['event_watch'].get('evidence_ids'), catalog)
        admission = {k:v for k,v in row.items() if k != 'quarter_outlook'}
        unavailable = _unavailable_references([admission, used_path, used_hotspots], catalog, as_of)
        if unavailable:
            row['validation_gaps'].append('引用证据在研究截止时点不可得或时间未知：' + ', '.join(sorted(unavailable)))
        for claim in claims:
            if claim['critical'] and claim['kind'] == 'FACT' and not any(
                    scoped(catalog[r], symbol) and catalog[r].get('api') in COMPANY_APIS
                    for r in claim['evidence_ids']):
                row['validation_gaps'].append(f"关键公司事实 {claim['id']} 缺少对应公司业务证据")
        if not business_fact:
            row['validation_gaps'].append('缺少同公司真实资料支持的关键业务事实')
        if not any(c['critical'] and c['kind'] == 'INFERENCE' for c in claims):
            row['validation_gaps'].append('缺少独立可反证的关键受益推断')
        if horizon is None:
            row['observation_notes'].append('催化兑现窗口未知，按验证计划持续观察')
        if any(g['hotspot_type'] == 'REAL_DEMAND' and g['demand_status'] == 'UNKNOWN'
               for g in hotspots if g['id'] in group_ids):
            row['validation_gaps'].append('热点需求变化尚未核实')
        if any(e['status'] == 'UNVERIFIED' for link in links for e in graphs[link['hotspot_id']]['edges'] if e['id'] in link['edge_ids']):
            row['validation_gaps'].append('受益路径包含未核实的产业关系')
    return rows


def validate_reviews(payload, candidates, catalog, *, as_of=None):
    from src.research.quarter_outlook import validate_quarter_review
    rows = objects(payload.get('reviews'), 'reviews')
    by_symbol = {r['symbol']:r for r in candidates}
    output = {}
    for review in rows:
        symbol = review.get('symbol')
        if symbol not in by_symbol or symbol in output:
            raise ValueError('反证包含未知或重复股票')
        candidate = by_symbol[symbol]
        validate_quarter_review(review, candidate, catalog, as_of)
        requested = choice(review.get('verdict'), {'APPROVE', 'PENDING', 'REJECT'}, 'verdict')
        text(review.get('reason'), 'review.reason')
        refs(review.get('evidence_ids'), catalog)
        checks = review.get('checks')
        if not isinstance(checks, dict) or not set(CHECKS) <= set(checks):
            raise ValueError('反证缺少完整 checks')
        for key in CHECKS:
            choice(checks[key], {'PASS', 'UNKNOWN', 'FAIL'}, f'checks.{key}')
        claims = {c['id']:c for c in candidate['key_claims']}
        assessed = {}
        gate = list(candidate['validation_gaps'])
        from src.research.selection_financials import financial_gate
        financial_gaps, financial_veto = financial_gate(review, candidate, catalog, as_of)
        gate.extend(financial_gaps)
        unavailable = _unavailable_references({k:v for k,v in review.items() if k != 'quarter_review'}, catalog, as_of)
        if unavailable:
            gate.append('审核引用证据在研究截止时点不可得或时间未知：' + ', '.join(sorted(unavailable)))
        contradicted = financial_veto
        for item in objects(review.get('claim_reviews'), 'claim_reviews'):
            key = item.get('claim_id')
            if key not in claims or key in assessed:
                raise ValueError('反证主张 ID 未知或重复')
            status = choice(item.get('status'), {'SUPPORTED', 'UNVERIFIED', 'CONTRADICTED'}, 'claim_review.status')
            text(item.get('reason'), 'claim_review.reason')
            refs(item.get('evidence_ids'), catalog, required=status != 'UNVERIFIED')
            if (status == 'SUPPORTED' and claims[key]['critical'] and claims[key]['kind'] == 'FACT'
                    and not any(scoped(catalog[r], symbol) and catalog[r].get('api') in COMPANY_APIS
                                for r in item['evidence_ids'])):
                gate.append(f'关键事实 {key} 的支持性审核缺少对应公司业务证据')
            assessed[key] = status
            if claims[key]['critical'] and status != 'SUPPORTED':
                gate.append(f'关键主张 {key} 为 {status}')
                contradicted |= status == 'CONTRADICTED'
        if set(assessed) != set(claims):
            raise ValueError('反证未覆盖全部关键主张')
        for item in objects(review.get('counter_evidence'), 'counter_evidence'):
            text(item.get('claim'), 'counter_evidence.claim')
            refs(item.get('evidence_ids'), catalog)
        strings(review.get('required_followup'), 'required_followup')
        gate += [f'{key} 检查为 {checks[key]}' for key in ADMISSION_CHECKS if checks[key] != 'PASS']
        notes = list(candidate.get('observation_notes', []))
        if checks['expectation_gap'] != 'PASS':
            notes.append(f"expectation_gap 检查为 {checks['expectation_gap']}；不构成买入依据，继续核查预期差")
        notes = list(dict.fromkeys(notes))
        verdict = requested
        if contradicted or any(checks[k] == 'FAIL' for k in ADMISSION_CHECKS):
            verdict = 'REJECT'
        elif gate and requested == 'APPROVE':
            verdict = 'PENDING'
        review.update(requested_verdict=requested, verdict=verdict, gate_reasons=gate,
                      observation_notes=notes, tracking_priority='LOW' if notes else 'NORMAL',
                      approve=verdict == 'APPROVE')
        output[symbol] = review
    if set(output) != set(by_symbol):
        raise ValueError('反证未覆盖全部候选')
    return output
