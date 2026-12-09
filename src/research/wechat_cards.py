"""Content contract for multi-hotspot, slide-like Word articles."""
import json
import re

LAYOUT = 'hotspot-cards'

# Calendar/reporting dates are allowed in news cards, not in stock introductions
# or business-model explanations. Quantitative windows such as 60日均线 remain valid.
_EDITORIAL_DATE = re.compile(
    r'(?<!\d)(?:19|20)\d{2}(?!\d)|\d{1,2}\s*月|\d{1,2}[-/]\d{1,2}'
    r'|今天|今日|昨日|昨天|明天|本周|上周|本月|上月|今年|去年'
    r'|上半年|下半年|前三季度|第?[一二三四1-4]季度|\bQ[1-4]\b', re.I)


def article_identity_label(source):
    return {'今天发现':'新增观察', '历史跟踪':'持续跟踪'}.get(source.get('discovery_label'), '观察中')


def _without_editorial_date(value):
    if _EDITORIAL_DATE.search(value):
        raise ValueError('非新闻文案不显示日期/财报期间；应概括事实，不要仅删日期保留失去口径的数字')


def prepare_hotspots(context, selected, holdings):
    """Give each editorial topic a stable key, including earlier same-day admissions."""
    known = {row['symbol']: row for row in context['new_stocks']}
    known.update(selected)
    for index, hotspot in enumerate(context['hotspots'], 1):
        hotspot['article_id'] = f'hotspot-{index}'
        links = []
        for symbol in dict.fromkeys(hotspot.get('selected_symbols', [])):
            if symbol not in known:
                continue
            row = known[symbol]
            roles = [r for r in row.get('hotspot_roles') or [] if r.get('hotspot_id') == hotspot.get('id')]
            links.append(dict(symbol=symbol, name=row.get('name') or symbol, roles=roles,
                              discovery_label=holdings.get(symbol, {}).get('discovery_label', '入池日期待补'),
                              selection_status=row.get('selection_status'), review=row.get('review')))
        hotspot['stock_links'] = links
    return context


def _short(row, key, limit):
    value = row.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > limit or '\n' in value:
        raise ValueError(f'{key} 必须为 1—{limit} 字单行短句')
    return value


def _luminance(color):
    rgb = [int(color[i:i+2], 16)/255 for i in (1, 3, 5)]
    linear = [v/12.92 if v <= .04045 else ((v+.055)/1.055)**2.4 for v in rgb]
    return sum(v*w for v, w in zip(linear, (.2126, .7152, .0722)))


def contrast(a, b):
    light, dark = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (light+.05)/(dark+.05)


def validate_cards(text, context):
    _short(text, 'title', 46)
    _short(text, 'deck', 60)
    design = text.get('design', {})
    if not isinstance(design, dict):
        raise ValueError('design 必须为设计对象')
    for key in ('background', 'ink', 'accent'):
        if not re.fullmatch(r'#[0-9a-fA-F]{6}', str(design.get(key, ''))):
            raise ValueError('design 必须指定 background/ink/accent 六位颜色')
    if contrast(design['background'], design['ink']) < 4.5 or contrast(design['background'], design['accent']) < 3:
        raise ValueError('背景与文字/强调色对比不足，请调整设计颜色')
    if not isinstance(design.get('style'), str) or design['style'] not in {'editorial', 'gallery', 'brief'}:
        raise ValueError('design.style 应为 editorial/gallery/brief')
    sources = {h['article_id']: h for h in context['hotspots']}
    cards = text.get('hotspots')
    if not isinstance(cards, list) or any(not isinstance(c, dict) for c in cards):
        raise ValueError('hotspots 必须逐热点返回图解卡片')
    if len(cards) > 3:
        raise ValueError('公众号最多展示 3 个精选热点')
    ids = [c.get('id') for c in cards]
    if any(not isinstance(key, str) for key in ids) or len(ids) != len(set(ids)) or ids != list(sources):
        raise ValueError('必须按输入顺序覆盖精选热点，不能遗漏、重复、增添热点或打乱股票优先顺序')
    for card in cards:
        source = sources[card['id']]
        for key, limit in [('headline', 34), ('tension', 160), ('evidence_note', 120),
                           ('production', 160), ('consumption', 160), ('next_step', 100)]:
            _short(card, key, limit)
        for key in ('production', 'consumption', 'next_step'):
            _without_editorial_date(card[key])
        model = card.get('business_model')
        if not isinstance(model, dict):
            raise ValueError('每个热点都必须解释商业模式')
        for key, limit in [('payer', 50), ('product', 50), ('revenue', 80), ('bottleneck', 80)]:
            _short(model, key, limit)
            _without_editorial_date(model[key])
        if not isinstance(card.get('metrics'), list) or len(card['metrics']) > 4:
            raise ValueError('每个热点最多四个有原文依据的数字卡，无数据则空数组')
        facts = json.dumps({k: source.get(k) for k in ('observations', 'heat_reason', 'business_model', 'news')}, ensure_ascii=False)
        for metric in card['metrics']:
            if not isinstance(metric, dict):
                raise ValueError('数字卡必须为结构对象')
            value = _short(metric, 'value', 14)
            if re.search(r'上调|下调|至|→|由|从', value):
                raise ValueError('数字卡只放一个数值及单位，变动关系放短句中')
            label = _short(metric, 'label', 24)
            quote = _short(metric, 'quote', 250)
            if quote not in facts or value not in quote or label not in quote:
                raise ValueError('数字、口径标签、引用原句必须逐字匹配该热点已核验资料')
        visible = ''.join(card[k] for k in ('tension', 'evidence_note', 'production', 'consumption', 'next_step'))
        visible += ''.join(model[k] for k in ('payer', 'product', 'revenue', 'bottleneck'))
        visible += ''.join(m['value'] + m['label'] for m in card['metrics'])
        if len(visible) > 300:
            raise ValueError('每个热点正文合计最多 300 字，请保留生产消费逻辑并精简重复说明')
        query = card.get('image_query', '')
        if not isinstance(query, str) or len(query) > 80 or '\n' in query:
            raise ValueError('image_query 为不超过80字的主题检索词，不填网址')
        names = {r.get('name') for r in source.get('stock_links', []) if r.get('name')}
        if any(name in card[k] for name in names for k in ('production', 'consumption')):
            raise ValueError('生产消费节点不重复股票名称，名称由程序挂在节点下面')
    for section in ('new_stocks', 'tracking_signals'):
        entries = text.get(section)
        if not isinstance(entries, list) or any(not isinstance(r, dict) for r in entries):
            raise ValueError('公众号股票段落格式错误')
        if [r.get('symbol') for r in entries] != [r['symbol'] for r in context[section]]:
            raise ValueError('公众号股票集合/顺序与核验名单不一致')
        for row in entries:
            _short(row, 'reason', 90 if section == 'new_stocks' else 50)
            _without_editorial_date(row['reason'])
    for row, source in zip(text['new_stocks'], context['new_stocks']):
        h = sources.get(row.get('hotspot_id')) if isinstance(row.get('hotspot_id'), str) else None
        if h is None or row['symbol'] not in h.get('selected_symbols', []):
            raise ValueError('新增股票必须挂在真实入选的热点下')
        roles = [r for r in source.get('hotspot_roles') or [] if r.get('hotspot_id') == h.get('id')]
        if not roles:
            raise ValueError('新增股票缺少该热点的端归属记录，不能推测端归属')
        if not isinstance(row.get('side'), str) or row['side'] not in {'PRODUCTION', 'CONSUMPTION'} or (roles and row['side'] not in {r.get('side') for r in roles}):
            raise ValueError('股票端归属必须与该热点选股报告一致')
    return text
