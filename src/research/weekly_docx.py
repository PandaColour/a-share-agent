"""Portrait weekly review. All prices, returns and score labels come from Python."""
from io import BytesIO
from docx import Document
from docx.shared import Mm, Pt
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from src.research.wechat_card_docx import _shade, _cell_margins, _write, _paragraph as _base_paragraph

STATUS = {'MATURED':'已到期', 'PENDING':'未到期', 'DATA_UNAVAILABLE':'行情缺失',
          'INVALID_FORECAST':'原预测无效', 'CALENDAR_MISMATCH':'日历待核验',
          'POSTHOC_EXCLUDED':'事后发布，排除评分', 'PUBLICATION_UNKNOWN':'发布时间不明，不评分',
          'ANCHOR_NOT_AVAILABLE':'基准行情不可核验', 'NO_FORECAST':'未记录预测'}


def _paragraph(parent, text, size=10, color='#243644', bold=False, *, keep=False):
    paragraph = _base_paragraph(parent, text, size, color, bold)
    paragraph.paragraph_format.keep_with_next = bold or keep
    return paragraph


def _label(value):
    if isinstance(value, dict):
        return str(value.get('label') or value.get('summary') or value.get('reason') or '')
    return str(value or '未记录')


def _pct(value):
    return f'{value:+.2f}%' if isinstance(value,(int,float)) and not isinstance(value,bool) else '不可计算'


def forecast_cell(value, label):
    original = value.get('original') or {}
    evaluation = value.get('evaluation') or {}
    progress = value.get('progress') or {}
    band = original.get('range_pct')
    if not original and not evaluation:
        return label+'未记录预测，不评分'
    lines = [f"{label}原预测：{_pct(original.get('predicted_return_pct'))}"]
    if isinstance(band, list) and len(band)==2:
        lines.append(f'区间 {_pct(band[0])} ～ {_pct(band[1])}')
    due = evaluation.get('due_date') or original.get('due_date')
    if due: lines.append('到期 '+str(due))
    status = evaluation.get('status') or 'DATA_UNAVAILABLE'
    lines.append(STATUS.get(status, '无法核验，不评分'))
    if status == 'MATURED':
        lines.append('到期涨跌 '+_pct(evaluation.get('actual_return_pct')))
        if evaluation.get('direction_hit') is not None:
            lines.append('方向'+('命中' if evaluation['direction_hit'] else '未中')+'，区间'+('命中' if evaluation.get('interval_hit') else '未中'))
    elif progress.get('return_pct') is not None:
        lines.append('截至 '+str(progress.get('end_date') or '')+' 过程涨跌 '+_pct(progress['return_pct']))
    if status not in {'MATURED','PENDING'} and evaluation.get('reason'):
        lines.append(evaluation['reason'])
    return '\n'.join(lines)


def _table(doc, headings, widths, background, ink):
    table = doc.add_table(rows=1,cols=len(headings));table.autofit=False
    for col,width in zip(table.columns,widths): col.width=Mm(width)
    for i,heading in enumerate(headings):
        c=table.rows[0].cells[i];c.width=Mm(widths[i]);_shade(c,background);_cell_margins(c,90)
        _write(c.paragraphs[0],heading,9,ink,True)
        c.paragraphs[0].paragraph_format.keep_with_next=True
    table.rows[0]._tr.get_or_add_trPr().append(OxmlElement('w:tblHeader'))
    return table


def _row(table, texts, index):
    row=table.add_row()
    row._tr.get_or_add_trPr().append(OxmlElement('w:cantSplit'))
    for i,(cell,text) in enumerate(zip(row.cells,texts)):
        cell.width=table.columns[i].width
        _shade(cell,'#F0F4F5' if index%2==0 else '#FFFFFF');_cell_margins(cell,100)
        _write(cell.paragraphs[0],text,9,'#243644',i==0)


def build_weekly_docx(report):
    text,context=report['text'],report['inputs']
    doc=Document();sec=doc.sections[0]
    sec.page_width=Mm(150);sec.page_height=Mm(267)
    sec.top_margin=sec.bottom_margin=Mm(10);sec.left_margin=sec.right_margin=Mm(10)
    normal=doc.styles['Normal'];normal.font.name='Heiti SC';normal.font.size=Pt(10)
    for style in doc.styles:
        for node in list(style.element.iter(qn('w:pBdr'))):node.getparent().remove(node)
        for fonts in style.element.iter(qn('w:rFonts')):
            for key in list(fonts.attrib):
                if 'theme' in key.lower(): del fonts.attrib[key]
            fonts.set(qn('w:eastAsia'),'Heiti SC')
    bg,ink,accent=(text['design'][k] for k in ('background','ink','accent'))
    cover=doc.add_table(rows=1,cols=1).cell(0,0);_shade(cover,bg);_cell_margins(cover,200)
    _write(cover.paragraphs[0],'周末复盘',10,accent,True)
    _paragraph(cover,text['title'],23,ink,True)
    _paragraph(cover,text['deck'],11,ink)
    _paragraph(doc,f"复盘周：{context['monday']} 至 {context['as_of']}\n行情截止：{context.get('latest_complete_session') or '未取得完整行情'}",8,'#637889')
    _paragraph(doc,'周一判断 → 本周证据 → 验证结果',12,bold=True)
    week_metrics = (context.get('metrics',{}).get('by_horizon') or {}).get('week') or {}
    count = week_metrics.get('matured_count',0)
    if count:
        measured = [row['week']['evaluation'] for row in context['holding_rows']
                    if (row.get('week',{}).get('evaluation') or {}).get('status')=='MATURED']
        direction = sum(bool(row.get('direction_hit')) for row in measured)
        interval = sum(bool(row.get('interval_hit')) for row in measured)
        _paragraph(doc,f'周预测到期 {len(measured)} 项　方向命中 {direction} 项　区间命中 {interval} 项',9)
        _paragraph(doc,'样本仅来自周一原预测；方向与幅度分开核对。',8,'#637889')
    hotspot_names = {h.get('id'):h['name'] for h in context['hotspots']}
    for hot in text['hotspots']:
        _paragraph(doc,hot['name'],15,bold=True)
        evidence = next((h for h in context['hotspots'] if h['name']==hot['name']), {})
        change = hot['change'] if evidence.get('weekly_evidence_ids') else '本周缺少可核验的热点变化证据，暂不能判断传导兑现。'
        _paragraph(doc,change,10)
        table=_table(doc,['生产端','消费端'],[65,65],bg,ink)
        _row(table,[hot['production'],hot['consumption']],0)
        _paragraph(doc,'下一步看：'+hot['next_check'],9,'#637889')
    _paragraph(doc,'选股逻辑，兑现到哪一步',15,bold=True)
    if not context['selection_rows']:
        _paragraph(doc,'本周缺少周一选股基线，不以其他日期替代。',10)
    else:
        table=_table(doc,['名称与归属','周一关注逻辑','本周验证'],[29,49,52],bg,ink)
        for i,(src,note) in enumerate(zip(context['selection_rows'],text['selection_notes'])):
            roles=[]
            for role in src.get('hotspot_roles',[]):
                if isinstance(role,dict):
                    name=role.get('hotspot_name') or role.get('name') or hotspot_names.get(role.get('hotspot_id')) or role.get('hotspot_id') or ''
                    side={'PRODUCTION':'生产端','CONSUMPTION':'消费端','BOTH':'生产与消费端'}.get(role.get('side'),role.get('side') or '')
                    roles.append(f'{name} {side}'.strip())
            original=note['original_summary'] if src.get('original_reason') else '周一原报告未记录选股理由'
            quarter = src.get('quarter_outlook') or {}
            band = quarter.get('return_range_pct')
            if isinstance(band,list) and len(band)==2:
                original += '\n原季度区间 '+_pct(band[0])+' ～ '+_pct(band[1])
            if quarter.get('reference_date'):
                base = quarter.get('reference_close')
                original += '\n基准 '+quarter['reference_date']+(f'，{base:.2f}元' if isinstance(base,(int,float)) else '')
            if quarter.get('end_date'): original += '\n截止 '+quarter['end_date']
            if not quarter: original += '\n原季度预测未记录'
            progress = src.get('quarter_progress') or {}
            result = note['assessment']+'\n'+note['reason']
            if progress.get('return_pct') is not None:
                result += '\n过程涨跌 '+_pct(progress['return_pct'])+'\n基准 '+str(progress.get('start_date'))+' 至 '+str(progress.get('end_date'))
            else:
                result += '\n过程涨跌无法计算：基准或截止行情缺失'
            if src['symbol'] not in {row['symbol'] for row in context['holding_rows']}:
                result += '\n未找到周一持股预测'
            admission = '\n待验证候选' if src.get('selection_status') == 'PENDING' else ''
            _row(table,[src['name']+'\n'+src['symbol']+admission+('\n'+'；'.join(roles) if roles else ''),original,result],i)
        _paragraph(doc,'季度情景只观察进展，一周变化不能判定季度预测胜负。',8,'#637889')
    _paragraph(doc,'持股预测，对照原始判断',15,bold=True)
    if not context['holding_rows']:
        _paragraph(doc,'本周缺少周一持股基线，不以其他日期替代。',10)
    for src,note in zip(context['holding_rows'],text['holding_notes']):
        _paragraph(doc,src['name']+'  '+src['symbol'],12,bold=True)
        _paragraph(doc,'周一结论：'+_label(src.get('original_conclusion')),10,keep=True)
        generated = (src.get('source') or {}).get('generated_at')
        if generated: _paragraph(doc,'原报告发布：'+str(generated)[:16].replace('T',' '),8,'#637889',keep=True)
        anchor=src.get('anchor') or {};price=anchor.get('price')
        price_text=f'{price:.2f} 元' if isinstance(price,(int,float)) else '价格未记录'
        _paragraph(doc,'原预测基准：'+str(anchor.get('date') or '日期未记录')+'，'+price_text,8,'#637889',keep=True)
        table=_table(doc,['一周预测核对','一月预测进展'],[65,65],bg,ink)
        _row(table,[forecast_cell(src.get('week') or {},'一周'),forecast_cell(src.get('month') or {},'一月')],0)
        _paragraph(doc,note['reason'],10)
    _paragraph(doc,'下一周，改进什么',15,bold=True)
    for index,lesson in enumerate(text['lessons'],1):
        _paragraph(doc,f'{index:02d}  '+lesson,10)
    limits=context.get('limitations') or []
    _paragraph(doc,'核对口径',10,bold=True)
    _paragraph(doc,'只核对原预测基准至到期收盘的价格变化；未到期仅列过程涨跌。价格表现不等于成交收益，也不能单独证明产业逻辑兑现。',8,'#637889')
    for line in dict.fromkeys(limits):_paragraph(doc,str(line),8,'#637889')
    _paragraph(doc,'研究观察，不代表收益承诺。',8,'#637889')
    doc.core_properties.title=text['title'];doc.core_properties.author='';doc.core_properties.subject='周一基线的周末复盘'
    data=BytesIO();doc.save(data);return data.getvalue()
