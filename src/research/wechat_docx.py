"""The approved portrait Word layout and self-contained article reader."""
from io import BytesIO
import hashlib
from lxml import etree as ET
from zipfile import ZipFile, BadZipFile
import json
from pathlib import Path
from docx import Document
from docx.shared import Mm, Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn



def build_article_docx(report, assets=None):
    if report['text'].get('layout') == 'hotspot-cards':
        from src.research.wechat_card_docx import build_cards_docx
        return _embed_report(build_cards_docx(report, assets), report)
    r = report
    t=r['text']; context=r['inputs']
    doc=Document();section=doc.sections[0]
    section.page_width=Mm(150);section.page_height=Mm(267)
    section.top_margin=Mm(11);section.bottom_margin=Mm(11)
    section.left_margin=Mm(11);section.right_margin=Mm(11)
    section.header_distance=Mm(4);section.footer_distance=Mm(4)
    for name in ('Normal','Title','Heading 1','Heading 2'):
        style=doc.styles[name];style.font.name='Heiti SC';style.font.color.rgb=RGBColor.from_string('000000')
        style._element.get_or_add_rPr().get_or_add_rFonts().set(qn('w:eastAsia'),'Heiti SC')
        style.paragraph_format.space_after=Pt(4)
        style.paragraph_format.line_spacing=1.2
    # Clear inherited theme fonts and the template's Title underline.
    for style in doc.styles:
        for border in list(style.element.iter(qn('w:pBdr'))):
            border.getparent().remove(border)
        for fonts in style.element.iter(qn('w:rFonts')):
            for key in list(fonts.attrib):
                if 'theme' in key.lower(): del fonts.attrib[key]
    normal=doc.styles['Normal'];normal.font.size=Pt(10.5)
    normal.paragraph_format.widow_control=True

    def run(p, text, size=10.5, color='263849', bold=False):
        rr=p.add_run(text);rr.font.name='Heiti SC';rr.font.size=Pt(size);rr.font.bold=bold;rr.font.color.rgb=RGBColor.from_string(color)
        rr._element.get_or_add_rPr().get_or_add_rFonts().set(qn('w:eastAsia'),'Heiti SC')
        return rr

    def p(text='',size=10.5,color='263849',bold=False,indent=0,after=4,keep=False):
        pp=doc.add_paragraph();pp.paragraph_format.space_after=Pt(after);pp.paragraph_format.keep_with_next=keep
        pp.paragraph_format.left_indent=Mm(indent)
        if text:run(pp,text,size,color,bold)
        return pp

    def branch(pp):
        props=pp._p.get_or_add_pPr();b=OxmlElement('w:pBdr');left=OxmlElement('w:left')
        for k,v in {'val':'single','sz':'10','color':'BE9B50','space':'7'}.items():left.set(qn('w:'+k),v)
        b.append(left);props.append(b)

    title=doc.add_paragraph(style='Title');title.paragraph_format.space_after=Pt(3)
    run(title,t['title'],18,'000000',True)
    p('研究日期 '+context['as_of'],8.5,'8A7A58',after=10,keep=True)
    hot=p('',after=10,keep=True)
    shd=OxmlElement('w:shd');shd.set(qn('w:fill'),'0F2743');hot._p.get_or_add_pPr().append(shd)
    hot.paragraph_format.left_indent=Mm(3);hot.paragraph_format.right_indent=Mm(3)
    hot.paragraph_format.space_before=Pt(8)
    box=OxmlElement('w:pBdr')
    for edge in ('top','left','bottom','right'):
        line=OxmlElement('w:'+edge)
        for k,v in {'val':'single','sz':'4','color':'0F2743','space':'6'}.items():line.set(qn('w:'+k),v)
        box.append(line)
    hot._p.get_or_add_pPr().append(box)
    run(hot,'当前热点\n',11,'D4AF54',True);run(hot,t['hotspots'],11,'FFFFFF')
    for side,key,label in [('PRODUCTION','production','生产输入'),('CONSUMPTION','consumption','消费输出')]:
        h=p(label,11,'987317',True,indent=5,after=3,keep=True);branch(h)
        body=p(t[key],10.5,indent=5,after=5,keep=True);branch(body)
        for row,src in zip(t['new_stocks'],context['new_stocks']):
            if row['side']!=side:continue
            stock=p(src['name']+'  '+src.get('discovery_label',''),11,'0F2743',True,indent=10,after=2,keep=True);branch(stock)
            pp=p('观察中，期待爆发  ·  '+src['holding_conclusion']['label'],9,'987317',indent=10,after=2,keep=True);branch(pp)
            pp=p(row['reason'],10,indent=10,after=8,keep=True);branch(pp)

    p('',after=2,keep=True)
    table=doc.add_table(rows=1,cols=3);table.alignment=WD_TABLE_ALIGNMENT.CENTER;table.autofit=False
    widths=[Mm(29),Mm(28),Mm(71)]
    for col,w in zip(table.columns,widths):col.width=w
    pr=table._tbl.tblPr
    borders=OxmlElement('w:tblBorders')
    for edge in ('top','left','bottom','right','insideH','insideV'):
        el=OxmlElement('w:'+edge)
        for k,v in {'val':'single','sz':'4','color':'D9D9D9'}.items():el.set(qn('w:'+k),v)
        borders.append(el)
    pr.append(borders)

    def format_cell(cell,index,fill,header=False):
        cell.width=widths[index];cell.vertical_alignment=WD_CELL_VERTICAL_ALIGNMENT.CENTER
        props=cell._tc.get_or_add_tcPr();shd=OxmlElement('w:shd');shd.set(qn('w:fill'),fill);props.append(shd)
        margins=OxmlElement('w:tcMar')
        for edge in ('top','bottom','left','right'):
            el=OxmlElement('w:'+edge);el.set(qn('w:w'),'85');el.set(qn('w:type'),'dxa');margins.append(el)
        props.append(margins)
        pp=cell.paragraphs[0];pp.paragraph_format.space_after=Pt(0);pp.paragraph_format.space_before=Pt(0);pp.paragraph_format.line_spacing=1.15
        if index==1:pp.alignment=WD_ALIGN_PARAGRAPH.CENTER
        return pp
    for i,label in enumerate(('名称','当前结论','一句理由')):
        pp=format_cell(table.rows[0].cells[i],i,'0F2743',True);run(pp,label,9.5,'FFFFFF',True)
    repeat=OxmlElement('w:tblHeader');table.rows[0]._tr.get_or_add_trPr().append(repeat)
    for idx,(row,src) in enumerate(zip(t['tracking_signals'],context['tracking_signals'])):
        from src.research.wechat_tracking import tracking_labels
        start, change, color = tracking_labels(src)
        rr=table.add_row();cant=OxmlElement('w:cantSplit');rr._tr.get_or_add_trPr().append(cant)
        for i,value in enumerate((src['name'],src['conclusion']['label'],row['reason'])):
            pp=format_cell(rr.cells[i],i,'FFFFFF' if idx%2==0 else 'F2F5F8')
            run(pp,value,9.5,'263849',i==0)
            if i==0 and src.get('discovery_label'):
                run(pp,'\n'+src['discovery_label'],8,'77818C')
            if i==0:
                run(pp,'\n'+start,7.5,'77818C')
            elif i==1:
                run(pp,'\n'+change,8,color.lstrip('#'))
    if not t['tracking_signals']:
        rr=table.add_row();merged=rr.cells[0].merge(rr.cells[-1]);run(merged.paragraphs[0],'暂无其他跟踪股票',9.5)
    foot=p('研究观察，不代表收益承诺',8,'8A7A58',after=0)
    foot.alignment=WD_ALIGN_PARAGRAPH.CENTER
    foot.paragraph_format.space_before=Pt(7)
    doc.core_properties.title=t['title'];doc.core_properties.author='';doc.core_properties.subject='产业热点与股票跟踪'
    buffer = BytesIO()
    doc.save(buffer)
    # Check all source text and labels are in the native Word document.
    alltext='\n'.join(pp.text for pp in doc.paragraphs)+'\n'+'\n'.join(c.text for tbl in doc.tables for rr in tbl.rows for c in rr.cells)
    for value in [t[k] for k in ('title','hotspots','production','consumption')]+[row['reason'] for key in ('new_stocks','tracking_signals') for row in t[key]]:
        assert value in alltext,value
    for key in ('new_stocks','tracking_signals'):
        for src in context[key]:assert alltext.count(src['name'])==1,src['name']
    return _embed_report(buffer.getvalue(), report)


METADATA_PART = 'customXml/ashare-article.xml'


def _embed_report(data, report):
    """Keep preview metadata inside the DOCX so no JSON sidecar is needed."""
    ns = 'http://schemas.openxmlformats.org/package/2006/relationships'
    metadata = {key:report[key] for key in ('ok','report_kind','mode','data_identity','task_id','as_of','generated_at','stocks','errors','text','backend') if key in report}
    metadata['article_version'] = 6 if report['text'].get('layout') == 'weekly-review' else 5 if report['text'].get('layout') == 'hotspot-cards' else 4
    if report.get('illustrations'):
        metadata['illustrations'] = report['illustrations']
    context = report['inputs']
    if report['text'].get('layout') == 'weekly-review':
        metadata['inputs'] = context
    else:
        metadata['inputs'] = {'as_of':context['as_of']}
        if report['text'].get('layout') == 'hotspot-cards':
            metadata['inputs']['hotspots'] = context['hotspots']
        for key in ('new_stocks','tracking_signals'):
            metadata['inputs'][key] = [{k:row[k] for k in ('symbol','name','hotspot_roles','holding_conclusion','conclusion','discovery_label','tracking_performance') if k in row} for row in context[key]]
    result = BytesIO()
    with ZipFile(BytesIO(data)) as source, ZipFile(result,'w') as dest:
        metadata['document_sha256'] = hashlib.sha256(source.read('word/document.xml')).hexdigest()
        for item in source.infolist():
            raw = source.read(item.filename)
            if item.filename == 'word/_rels/document.xml.rels':
                rels = ET.fromstring(raw)
                ids = {el.get('Id') for el in rels}
                rid = 'rIdArticle'
                while rid in ids: rid += 'x'
                ET.SubElement(rels, '{'+ns+'}Relationship', Id=rid,
                              Type='http://schemas.openxmlformats.org/officeDocument/2006/relationships/customXml',
                              Target='../'+METADATA_PART)
                raw = ET.tostring(rels, encoding='utf-8', xml_declaration=True)
            dest.writestr(item,raw)
        element = ET.Element('article', {'xmlns':'urn:a-share-agent:article:v1'})
        element.text = json.dumps(metadata,ensure_ascii=False,allow_nan=False)
        dest.writestr(METADATA_PART, ET.tostring(element,encoding='utf-8',xml_declaration=True))
    return result.getvalue()


def read_article_docx(path):
    from src.research.desktop_report import validate_report
    from src.research.wechat_article import validate_article_text
    try:
        with ZipFile(path) as z:
            report = json.loads(ET.fromstring(z.read(METADATA_PART)).text)
            digest = hashlib.sha256(z.read('word/document.xml')).hexdigest()
        if report.get('document_sha256') != digest:
            raise ValueError('Word 正文已被修改，请使用文档应用打开查看')
        validate_report(report)
        if report.get('report_kind') != 'article':
            raise ValueError('不是自媒体文档')
        if report.get('mode') == 'weekly_article':
            from src.research.weekly_article import validate_weekly_text
            validate_weekly_text(report.get('text'), report['inputs'])
        else:
            validate_article_text(report.get('text'),report['inputs'])
        return report
    except (BadZipFile, KeyError, ET.ParseError, TypeError, AttributeError) as exc:
        raise ValueError('Word 文档缺少有效的自媒体内容') from exc


def article_preview(path):
    """Read the Word content in document order, including all table cells."""
    from docx.text.paragraph import Paragraph
    from docx.table import Table
    document = Document(path)
    lines = []
    for element in document.element.body:
        if element.tag == qn('w:p'):
            lines.append(Paragraph(element,document).text)
        elif element.tag == qn('w:tbl'):
            for row in Table(element,document).rows:
                seen, cells = set(), []
                for cell in row.cells:
                    if cell._tc not in seen:
                        cells.append(cell.text.replace('\n',' · '))
                        seen.add(cell._tc)
                lines.append('  |  '.join(cells))
    return '\n'.join(lines)
