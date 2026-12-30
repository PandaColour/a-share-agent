"""Shared structured business-model contract for selection and stock reports."""
BUSINESS_MODEL_SHAPE = {
    'production': '生产什么产品或提供什么服务，核心生产过程与能力',
    'upstream': '上游供应商、原材料、设备或技术依赖及约束',
    'downstream': '下游客户与消费场景，需求如何形成并传导',
    'profit_model': '收入来源、成本、定价与利润兑现机制',
}


def validate_business_model(value):
    if not isinstance(value, dict):
        raise ValueError('缺少结构化 business_model')
    result = {}
    for key in BUSINESS_MODEL_SHAPE:
        text = value.get(key)
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f'business_model 缺少 {key}')
        result[key] = text.strip()
    return result


def business_markdown(model):
    if not isinstance(model, dict):
        return []
    lines = []
    for key, title in (('production', '生产与核心能力'), ('upstream', '上游生产与供应'),
                       ('downstream', '下游消费与需求'), ('profit_model', '收入与利润逻辑')):
        lines.extend([f'### {title}', '', str(model.get(key) or '资料不足'), ''])
    return lines


def selection_pool_summary(report):
    parts = [f"本轮入选 {len(report.get('stocks', []))}"]
    if 'tracking_pool_count' in report:
        parts.append(f"发布时持续跟踪池 {report['tracking_pool_count']}")
    for key, label in (('newly_added_count', '新增'), ('reselected_count', '再次入选'),
                       ('retained_count', '保留旧任务')):
        if key in report:
            parts.append(f"{label} {report[key]}")
    return ' · '.join(parts)


def screening_lines(hotspot):
    audit = hotspot.get('company_screening') or {}
    labels = {'APPROVE': '通过', 'PENDING': '待验证', 'REJECT': '审核未通过'}
    lines = []
    if audit.get('no_match_reason'):
        lines.append(f"目录检索「{'、'.join(audit['search_terms'])}」未匹配。{audit['no_match_reason']}")
    for row in audit.get('reviewed', []) + audit.get('excluded', []):
        label = labels.get(row.get('verdict'), '未提案')
        reasons = [row['reason'], *row.get('gate_reasons', [])]
        lines.append(f"{row['name']}（{row['symbol']}）· {label}　" + '；'.join(reasons))
    return lines


def narrative_markdown(report):
    """Use the same stored narratives in aggregate and daily readable reports."""
    lines = []
    stocks = {row['symbol']: row for row in report.get('stocks', [])}
    if report.get('report_kind') == 'selection':
        for hotspot in report.get('hotspots', []):
            lines.extend([f"## 热点：{hotspot['name']}", '', '### 当前热点原因', '', hotspot['heat_reason'], ''])
            lines.extend(attention_markdown(hotspot, report.get('supply_chains', [])))
            lines.extend(business_markdown(hotspot.get('business_model')))
            if screened := screening_lines(hotspot):
                lines.extend(['### 上市公司核查', '', *('- ' + line for line in screened), ''])
            lines.extend(['### 下一阶段候选股票与入选理由', ''])
            candidates = [stocks[s] for s in hotspot.get('selected_symbols', []) if s in stocks]
            if not candidates:
                lines.extend(['当前没有通过审核的候选股票。', ''])
            for row in candidates:
                lines.extend([f"**{row['symbol']} {row.get('name', '')}**", ''])
                if event := row.get('event_watch'):
                    lines.extend(['事件驱动 · 待验证', '', event['demand_signal'], '', event['pending_confirmation'], ''])
                names = {h['id']: h['name'] for h in report.get('hotspots', [])}
                for role in row.get('hotspot_roles', []):
                    side = {'PRODUCTION': '生产端', 'CONSUMPTION': '消费端'}.get(role['side'], role['side'])
                    lines.extend([f"所属热点及位置：{names.get(role['hotspot_id'], role['hotspot_id'])} · {side}", '', role['business_link'], ''])
                lines.extend(['选择理由：', '',
                    row.get('selection_reason', ''), '',
                    '下一阶段催化与兑现条件：' + row.get('next_stage_catalyst', ''), '',
                    '失效条件：' + '；'.join(row.get('invalidation_conditions', [])), ''])
                lines.extend(quarter_markdown(row.get('quarter_outlook')))
                lines.extend(['观察资格不代表买入，也不要求五日上涨。', ''])
                priority = row.get('tracking_priority') or (row.get('thesis') or {}).get('tracking_priority')
                if priority:
                    lines.extend(['观察优先级：' + {'NORMAL': '常规', 'LOW': '较低'}.get(priority, priority), ''])
                notes = row.get('observation_notes') or (row.get('thesis') or {}).get('observation_notes') or []
                if notes:
                    lines.extend(['观察中的待验证事项：' + '；'.join(notes), ''])
    else:
        for row in stocks.values():
            holding = row.get('holding_analysis')
            if holding:
                lines.extend(holding_markdown(row))
                continue
            if not row.get('business_model') and not row.get('prediction_reason'):
                continue
            lines.extend([f"## {row['symbol']} {row.get('name', '')}：商业模式与预测理由", ''])
            lines.extend(business_markdown(row.get('business_model')))
            lines.extend(['### 五日预测理由', '', row.get('prediction_reason') or '未提供', ''])
    return lines


def holding_markdown(row):
    from src.research.forecast_reference import reference_description
    holding = row['holding_analysis']
    origin, research = holding['provenance'], holding['research']
    event, flow = research['EVENT'], research['FLOW']
    lines = [f"## {row['symbol']} {row.get('name', '')}：持股研究", '',
             f"身份：{origin['category']}", '']
    lines += [reference_description(row), '']
    conclusion = holding.get('final_conclusion')
    if conclusion:
        lines += [f"### 最终结论：{conclusion['label']}", '', conclusion['reason'], '']
        for key, title in (('position_reason','价格位置依据'), ('trend_reason','趋势依据'),
                           ('risk_reason','风险与反证')):
            lines += [f"**{title}**：{conclusion[key]}", '']
        lines += ['证据引用：' + '、'.join(conclusion['evidence_ids']), '',
                  '改变结论的条件：' + '；'.join(conclusion['change_conditions']), '']
    else:
        lines += ['历史报告未生成三态结论，请重新分析。', '']
    from src.research.holding_origin_view import origin_sections
    for title, detail in origin_sections(row):
        lines += [f'### {title}', '', detail if isinstance(detail, str) else json_text(detail), '']
    lines += business_markdown(row.get('business_model'))
    for title, detail in [('过去表现',holding['past_performance']), ('生产端状态',event.get('production_state')),
                          ('消费端状态',event.get('consumption_state')), ('热点是否启动',event.get('hotspot_activation')),
                          ('资金与事件',flow.get('financial_events_analysis')), ('情绪与股价',flow.get('sentiment_price'))]:
        lines += [f'### {title}', '', json_text(detail), '']
    for key, label in [('week','一周（5交易日）'), ('month','一月（20交易日）')]:
        result = holding[key]
        lines += [f'### {label}', '', f"相对基准收盘的期末目标涨跌：{result.get('predicted_return_pct')}%；情景区间：{result.get('range_pct')}；"
                  f"到期：{result.get('due_date')}", '', result['reason'], '']
        if result.get('reference'):
            lines += [f"期末目标价：{result.get('target_price')} 元；目标价区间：{result.get('target_price_range')}；"
                      '从分析时点起剩余涨幅：无法计算（缺少当前行情）。', '']
    lines += ['未来图形为模型情景，不是真实OHLC；量化基线与Agent判断分别展示。', '',
              f"![历史K线与预测情景]({holding['chart_path']})", '', '### 量化基线', '',
              json_text(holding['quantitative']), '', '### 资料覆盖', '', json_text(holding['coverage']), '']
    return lines


def json_text(value):
    if isinstance(value, str):
        return value
    import json
    return '```json\n' + json.dumps(value, ensure_ascii=False, indent=2) + '\n```'


def attention_markdown(hotspot, graphs):
    attention = hotspot.get('attention')
    if not attention:
        return []
    def cell(value):
        return str(value).replace('|', '\\|').replace('\n', '<br>')
    graph = next((g for g in graphs if g.get('hotspot_id') == hotspot['id']), {})
    def side(key):
        return '<br>'.join(cell(x['name'] + '：' + x['mechanism']) for x in graph.get(key, [])) or '证据不足'
    center = cell(hotspot['name'] + '：' + attention['summary'] + '；为什么热：' + attention['why_now'])
    lines = ['| 生产输入 | 当前热点 | 消费输出 |', '|---|---|---|',
             f"| {side('production_inputs')} | {center} | {side('consumption_outputs')} |", '',
             '新闻依据：' + '、'.join(attention['news_evidence_ids']), '',
             '社交依据：' + ('、'.join(attention['social_evidence_ids']) or '暂无相关社交证据，仅新闻支持'), '',
             '### 下一阶段热点推演', '']
    for item in graph.get('next_hotspots', []):
        lines.extend([f"**{item['name']}**", '', item['transmission_path'], '',
                      '触发条件：' + item['trigger'], '', '验证方法：' + item['verification'], '',
                      '风险：' + '；'.join(item['risks']), ''])
    return lines


def quarter_markdown(value):
    if not value:
        return ['季度情景：历史报告未提供。', '']
    lines = ['### 未来一季度价格情景', '', f"研究窗口：{value['start_date']} 至 {value['end_date']}（三自然月）", '']
    if value['status'] == 'SCENARIO':
        lines.extend([f"基准：{value['reference_date']} 收盘 {value['reference_close']} 元；期末价格区间 {value['price_range']} 元，涨跌幅区间 {value['return_range_pct']}%。", ''])
    else:
        lines.extend(['证据不足，暂不提供数值区间。以下审核说明中引用的原提案区间均已撤回，不作为有效预测。', ''])
    lines.extend([value['reason'], ''])
    for key, label in (('assumptions', '假设'), ('catalysts', '催化'), ('risks', '风险')):
        lines.extend([label + '：' + '；'.join(value.get(key, [])), ''])
    if value['status'] == 'SCENARIO':
        lines.extend(['独立审核与局限：' + (value.get('review') or {}).get('reason', '未提供'), ''])
    lines.extend(['这是有条件的季度期末情景，不是季度内最高最低价、五日预测或收益保证。', ''])
    return lines
