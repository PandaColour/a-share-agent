"""Selection-only attention → production/consumption → company → quarter presentation."""
from html import escape

SIDE_LABELS = {'PRODUCTION': '生产端', 'CONSUMPTION': '消费端'}


def safe(value):
    return escape(str(value or '资料不足')).replace('\n', '<br>')


def paragraph(title, value):
    return f'<h3>{safe(title)}</h3><p>{safe(value)}</p>'


def evidence_html(ids, catalog, *, numbers=None, compact=False):
    items = []
    for key in ids:
        record = catalog.get(key, {})
        title = record.get('title') or record.get('name') or record.get('api') or key
        if compact and len(title) > 90:
            title = title[:90] + '…'
        if numbers:
            title = f'[{numbers[key]}] ' + title
        source = record.get('source') or record.get('platform') or ''
        when = record.get('published_at') or record.get('observed_at') or ''
        rank = f" · 平台排名 {record['rank']}" if record.get('rank') is not None else ''
        items.append(f'<li>{safe(title)}<br><small>{safe(source)} {safe(when)}{safe(rank) if rank else ""}</small></li>')
    return '<ul>' + ''.join(items) + '</ul>' if items else '<p>未取得对应来源</p>'


def _references(ids, numbers):
    return ' '.join(f'[{numbers[key]}]' for key in ids) or '暂无'


def _side_items(items, numbers):
    return ''.join(paragraph(item.get('name'), item.get('mechanism')) +
                   '<small>依据：' + _references(item.get('evidence_ids', []), numbers) + '</small>'
                   for item in items) or '<p>资料不足，尚未建立对应关系。</p>'


def attention_table_html(hotspot, graphs, catalog, *, contextual=False):
    attention = hotspot.get('attention') or {}
    production = [item for graph in graphs for item in graph.get('production_inputs', [])]
    consumption = [item for graph in graphs for item in graph.get('consumption_outputs', [])]
    upcoming = [item for graph in graphs for item in graph.get('next_hotspots', [])]
    policy_ids = attention.get('policy_evidence_ids', []) if contextual else []
    commentary_ids = attention.get('commentary_evidence_ids', []) if contextual else []
    ids = list(dict.fromkeys(attention.get('news_evidence_ids', []) + attention.get('social_evidence_ids', []) +
                            policy_ids + commentary_ids +
                            [key for item in production + consumption + upcoming for key in item.get('evidence_ids', [])]))
    numbers = {key:index+1 for index,key in enumerate(ids)}
    center = paragraph(hotspot.get('name'), attention.get('summary') or hotspot.get('heat_reason'))
    reason_title = '当前催化与研究理由' if contextual else '为什么现在热'
    center += paragraph(reason_title, attention.get('why_now') or hotspot.get('heat_reason'))
    if attention:
        if not contextual or attention.get('news_evidence_ids'):
            center += '<b>新闻关注依据</b>' + evidence_html(attention.get('news_evidence_ids', []), catalog, numbers=numbers, compact=True)
        if policy_ids:
            center += '<b>官方政策依据</b>' + evidence_html(policy_ids, catalog, numbers=numbers, compact=True)
        if commentary_ids:
            center += '<b>市场评论观点</b>' + evidence_html(commentary_ids, catalog, numbers=numbers, compact=True)
        center += '<b>社交关注依据</b>' + evidence_html(attention.get('social_evidence_ids', []), catalog, numbers=numbers, compact=True)
        if not attention.get('social_evidence_ids'):
            center += '<p>社交关注未验证。</p>' if contextual else '<p>本主题仅有新闻依据，社交关注未验证。</p>'
    else:
        center += '<p>旧报告未提供结构化注意力证据。</p>'
    html = ('<table width="100%" cellspacing="0" cellpadding="12" border="1" style="border-color:#d8e2eb;">'
            '<tr bgcolor="#e9f1f7"><th width="30%">生产输入</th><th width="40%">当前热点</th><th width="30%">消费输出</th></tr>'
            f'<tr><td valign="top">{_side_items(production, numbers)}</td><td valign="top" bgcolor="#f6faff">{center}</td>'
            f'<td valign="top">{_side_items(consumption, numbers)}</td></tr></table>')
    missing = [item for graph in graphs for item in graph.get('missing_information', [])]
    if missing:
        html += paragraph('当前证据缺口', '；'.join(missing))
    html += '<h2>下一阶段热点推演</h2>'
    if not upcoming:
        html += '<p>尚无可验证的下一热点推演；旧报告不会自动补造。</p>'
    for item in upcoming:
        html += paragraph(item.get('name', '') + ' · ' + SIDE_LABELS.get(item.get('side'), '待核验'), item.get('transmission_path'))
        html += paragraph('触发条件', item.get('trigger'))
        html += paragraph('接下来如何验证', item.get('verification'))
        html += paragraph('什么情况会阻断传导', '；'.join(item.get('risks', [])))
        html += '<small>推演依据：' + _references(item.get('evidence_ids', []), numbers) + '</small>'
    if ids:
        html += '<h3>证据来源</h3>' + evidence_html(ids, catalog, numbers=numbers)
    return html


def hotspot_roles_html(row, names):
    roles = row.get('hotspot_roles') or (row.get('thesis') or {}).get('hotspot_roles') or []
    if not roles:
        return '<p>旧报告未提供热点端归属，请重新运行选股分析。</p>'
    html = '<h3>热点归属与生产／消费角色</h3>'
    for role in roles:
        name = names.get(role.get('hotspot_id'), role.get('hotspot_id', '未提供'))
        html += paragraph(f"{name} · {SIDE_LABELS.get(role.get('side'), '待核验')}", role.get('business_link'))
    return html


def quarter_html(value):
    html = '<h3>未来一个季度 · 价格波动情景</h3>'
    if not isinstance(value, dict):
        return html + '<p>旧报告未提供季度情景，请重新运行选股分析。</p>'
    html += f"<p>研究窗口：{safe(value.get('start_date'))} → {safe(value.get('end_date'))}（三自然月）</p>"
    if value.get('status') != 'SCENARIO':
        return html + paragraph('证据不足，暂不提供数值区间',
            '以下为审核说明，其中引用的原提案区间均已撤回，不作为有效预测。') + paragraph('审核依据', value.get('reason'))
    band, prices = value.get('return_range_pct'), value.get('price_range')
    direction = {'UP': '偏上行', 'DOWN': '偏下行', 'RANGE': '区间波动', 'UNCERTAIN': '方向不确定'}.get(value.get('direction'), '未知')
    html += f"<p>真实基准：{safe(value.get('reference_date'))} 收盘 {safe(value.get('reference_close'))} 元 · {direction}</p>"
    if band and prices:
        html += f'<p><b>期末价格情景：{prices[0]:.2f}～{prices[1]:.2f} 元</b><br>相对基准涨跌幅：{band[0]:+.2f}%～{band[1]:+.2f}%</p>'
    html += paragraph('预测理由', value.get('reason'))
    for key, title in (('assumptions', '成立假设'), ('catalysts', '季度内催化'), ('risks', '反向风险')):
        html += paragraph(title, '；'.join(value.get(key, [])))
    html += paragraph('独立审核与局限', (value.get('review') or {}).get('reason'))
    html += '<p><small>这是附条件的季度期末区间，不是期间最高最低价保证，也不是五日预测。</small></p>'
    return html


def selection_card_html(row, names, label=None):
    title = f"{row['symbol']} {row.get('name', '')}" + (f' · {label}' if label else '')
    html = f'<h2>{safe(title)}</h2>' + hotspot_roles_html(row, names)
    html += paragraph('为什么选择', row.get('selection_reason') or (row.get('review') or {}).get('reason'))
    html += paragraph('下一阶段催化与验证', row.get('next_stage_catalyst'))
    html += quarter_html(row.get('quarter_outlook') or (row.get('thesis') or {}).get('quarter_outlook'))
    return html
