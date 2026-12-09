"""Native, editable portrait cards with content-selected color and image treatments."""
from io import BytesIO
from pathlib import Path
import re

from docx import Document
from docx.shared import Mm, Pt, RGBColor
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from src.research.wechat_cards import article_identity_label


def _shade(cell, color):
    shade = OxmlElement('w:shd')
    shade.set(qn('w:fill'), color.lstrip('#'))
    cell._tc.get_or_add_tcPr().append(shade)


def _cell_margins(cell, size=100):
    margins = OxmlElement('w:tcMar')
    for edge in ('top', 'bottom', 'left', 'right'):
        node = OxmlElement('w:'+edge)
        node.set(qn('w:w'), str(size)); node.set(qn('w:type'), 'dxa')
        margins.append(node)
    cell._tc.get_or_add_tcPr().append(margins)


def _write(p, text, size=10, color='#243644', bold=False):
    run = p.add_run(str(text))
    run.font.name = 'Heiti SC'; run.font.size = Pt(size)
    run.font.bold = bold; run.font.color.rgb = RGBColor.from_string(color.lstrip('#'))
    run._element.get_or_add_rPr().get_or_add_rFonts().set(qn('w:eastAsia'), 'Heiti SC')
    p.paragraph_format.space_after = Pt(3)
    p.paragraph_format.line_spacing = 1.12
    return run


def _paragraph(parent, text, size=10, color='#243644', bold=False):
    p = parent.add_paragraph()
    _write(p, text, size, color, bold)
    return p


def _link(p, text, url, color='#637889'):
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    link = OxmlElement('w:hyperlink')
    link.set(qn('r:id'), p.part.relate_to(url, RT.HYPERLINK, is_external=True))
    run = OxmlElement('w:r'); props = OxmlElement('w:rPr')
    ink = OxmlElement('w:color'); ink.set(qn('w:val'), color.lstrip('#')); props.append(ink)
    size = OxmlElement('w:sz'); size.set(qn('w:val'), '13'); props.append(size)
    run.append(props); node = OxmlElement('w:t'); node.text = text; run.append(node)
    link.append(run); p._p.append(link)


def _headline(title):
    """Break long titles at a clause boundary instead of leaving a lone final word."""
    if len(title) >= 14:
        for separator in re.finditer(r'[，：；]', title):
            if min(separator.start(), len(title) - separator.end()) >= 5:
                return title[:separator.end()] + '\n' + title[separator.end():]
    return title


class CardWriter:
    def __init__(self, report, assets):
        self.report, self.text, self.context = report, report['text'], report['inputs']
        self.design, self.assets = self.text['design'], assets or {}
        self.doc = Document()
        sec = self.doc.sections[0]
        sec.page_width, sec.page_height = Mm(150), Mm(267)
        sec.top_margin = sec.bottom_margin = Mm(10)
        sec.left_margin = sec.right_margin = Mm(10)
        normal = self.doc.styles['Normal']
        normal.font.name = 'Heiti SC'; normal.font.size = Pt(10)
        normal.paragraph_format.space_after = Pt(3)
        for style in self.doc.styles:
            for node in list(style.element.iter(qn('w:pBdr'))):
                node.getparent().remove(node)
        self.sources = {h['article_id']: h for h in self.context['hotspots']}
        self.new = {r['symbol']: r for r in self.context['new_stocks']}
        self.tracked_symbols = {r['symbol'] for r in self.text['tracking_signals']}
        self.introduced = set()

    def table(self, rows, cols, widths=None):
        table = self.doc.add_table(rows=rows, cols=cols)
        table.alignment = WD_TABLE_ALIGNMENT.CENTER; table.autofit = False
        for column, width in zip(table.columns, widths or [130/cols]*cols):
            column.width = Mm(width)
        for row in table.rows:
            node = OxmlElement('w:cantSplit'); row._tr.get_or_add_trPr().append(node)
            for cell in row.cells:
                _cell_margins(cell)
                cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
        return table

    def overview(self):
        _paragraph(self.doc, _headline(self.text['title']), 22, bold=True)
        _paragraph(self.doc, self.text['deck'], 11)
        _paragraph(self.doc, '当前热点', 16, bold=True)
        for index, card in enumerate(self.text['hotspots'], 1):
            _paragraph(self.doc, f"{index:02d}  {self.sources[card['id']]['name']}", 11)
        _paragraph(self.doc, '逐个热点拆解：为什么热 → 生产端 → 消费端 → 机会与验证', 9, '#637889')

    def hero(self, card, first):
        bg, ink, accent = (self.design[k] for k in ('background', 'ink', 'accent'))
        table = self.table(1, 1)
        cell = table.cell(0, 0); _shade(cell, bg); _cell_margins(cell, 190)
        _write(cell.paragraphs[0], '产业观察  /  '+self.sources[card['id']]['name'], 8, accent, True)
        title = self.text['title'] if first else card['headline']
        title = _headline(title)
        p = cell.add_paragraph(style='Title')
        _write(p, title, 22 if self.design['style'] == 'editorial' else 19, ink, True)
        if first:
            _paragraph(cell, self.text['deck'], 10, ink)
        elif card['id'] not in self.assets:
            _paragraph(cell, card['tension'], 10, ink)
        self.doc.add_paragraph().paragraph_format.space_after = Pt(0)

    def metrics(self, card):
        if not card['metrics']:
            return
        count = len(card['metrics'])
        columns = 2 if count == 4 else count
        table = self.table((count+columns-1)//columns, columns)
        bg, ink, accent = (self.design[k] for k in ('background', 'ink', 'accent'))
        for cell in table._cells:
            _shade(cell, bg)
        for cell, metric in zip(table._cells, card['metrics']):
            number = re.fullmatch(r'([+-]?[\d.]+)(.*)', metric['value'])
            if number:
                _write(cell.paragraphs[0], number.group(1), 21, accent, True)
                _write(cell.paragraphs[0], ' '+number.group(2), 9, ink)
            else:
                _write(cell.paragraphs[0], metric['value'], 17, accent, True)
            _paragraph(cell, metric['label'], 8, ink)
        _paragraph(self.doc, card['evidence_note'], 7, '#697582')

    def picture(self, card):
        asset = self.assets.get(card['id'])
        if not asset or not Path(asset['path']).is_file():
            return False
        from PIL import Image
        with Image.open(asset['path']) as image:
            width, height = image.size
        # Preserve the whole photo and its aspect ratio in a short portrait-document band.
        table = self.table(1, 2, [60, 70])
        ratio = min(57/width, 34/height)
        p = table.cell(0, 0).paragraphs[0]
        p.add_run().add_picture(asset['path'], width=Mm(width*ratio), height=Mm(height*ratio))
        cell = table.cell(0, 1)
        _write(cell.paragraphs[0], '兑现关口', 11, bold=True)
        _paragraph(cell, card['tension'], 10)
        p = self.doc.add_paragraph()
        _write(p, '行业配图，非所述公司或订单现场 · ', 6.5, '#637889')
        _link(p, asset['credit']+' · 图片来源', asset['source_url'])
        if asset.get('license_url'):
            _link(p, '  /  '+asset['license'], asset['license_url'])
        return True

    def business(self, card):
        _paragraph(self.doc, '商业模式  钱如何变成利润', 12, bold=True).paragraph_format.keep_with_next = True
        model = card['business_model']
        table = self.table(2, 2)
        for index, (label, key) in enumerate([('01 谁付钱', 'payer'), ('02 买什么', 'product'),
                                             ('03 谁赚钱', 'revenue'), ('04 卡在哪里', 'bottleneck')]):
            cell = table.cell(index//2, index%2)
            _shade(cell, self.design['background'])
            _write(cell.paragraphs[0], label, 9, self.design['accent'], True)
            _paragraph(cell, model[key], 10, self.design['ink'])

    def chain(self, card):
        _paragraph(self.doc, '生产与消费  下一步传到哪里', 12, bold=True).paragraph_format.keep_with_next = True
        for side, key, label in [('PRODUCTION', 'production', '生产端'), ('CONSUMPTION', 'consumption', '消费端')]:
            p = self.doc.add_paragraph()
            _write(p, label+'  →  ', 10, bold=True); _write(p, card[key], 10)
            for row in self.text['new_stocks']:
                if row['hotspot_id'] != card['id'] or row['side'] != side:
                    continue
                src = self.new[row['symbol']]
                p = self.doc.add_paragraph(); p.paragraph_format.left_indent = Mm(4)
                p.paragraph_format.keep_with_next = True
                _write(p, src['name']+'  '+article_identity_label(src), 11, bold=True)
                identity = '待验证候选 · 由用户决定是否持续跟踪' if src.get('selection_status') == 'PENDING' else '观察中，期待爆发'
                _paragraph(self.doc, identity+' · '+src['holding_conclusion']['label'], 8, '#8B6A25').paragraph_format.keep_with_next = True
                _paragraph(self.doc, row['reason'], 10)
                self.introduced.add(row['symbol'])
            # Existing selections stay attached to their real endpoint, without repeating their analysis.
            links = []
            for link in self.sources[card['id']].get('stock_links', []):
                if not any(r.get('side') == side for r in link['roles']):
                    continue
                primary = next((r for r in self.text['new_stocks'] if r['symbol'] == link['symbol']), None)
                if primary and primary['hotspot_id'] == card['id']:
                    continue
                identity = article_identity_label(link)
                if primary:
                    suffix = '详见「'+self.sources[primary['hotspot_id']]['name']+'」'
                elif link['symbol'] in self.tracked_symbols:
                    suffix = '状态见跟踪表'
                else:
                    identity, suffix = ('待验证候选' if link.get('selection_status') == 'PENDING' else '研究候选'), '尚未加入持续跟踪'
                links.append(link['name']+' · '+identity+' · '+suffix)
            for label in links:
                _paragraph(self.doc, '↳ '+label, 8, '#637889')
        if not self.sources[card['id']].get('stock_links'):
            _paragraph(self.doc, '目前没有发现机会', 10, '#637889', True)
        self.doc.paragraphs[-1].paragraph_format.keep_with_next = True
        _paragraph(self.doc, '下一步  '+card['next_step'], 9, bold=True)

    def tracking(self):
        from src.research.wechat_tracking import tracking_labels
        if not self.text['tracking_signals']:
            _paragraph(self.doc, '暂无其他跟踪股票', 9, '#697582')
            _paragraph(self.doc, '研究观察，不代表收益承诺', 8, '#697582')
            return
        if self.text['hotspots']:
            self.doc.add_page_break()
        _paragraph(self.doc, '当前跟踪状态', 20, bold=True)
        table = self.table(1, 3, [30, 27, 73])
        for cell, label in zip(table.rows[0].cells, ('名称', '当前结论', '一句理由')):
            _shade(cell, self.design['background']); _write(cell.paragraphs[0], label, 10, self.design['ink'], True)
        repeat = OxmlElement('w:tblHeader'); table.rows[0]._tr.get_or_add_trPr().append(repeat)
        for index, (row, src) in enumerate(zip(self.text['tracking_signals'], self.context['tracking_signals'])):
            cells = table.add_row().cells
            no_split = OxmlElement('w:cantSplit'); table.rows[-1]._tr.get_or_add_trPr().append(no_split)
            for cell in cells:
                _cell_margins(cell, 120); _shade(cell, '#F2F5F7' if index % 2 == 0 else '#FFFFFF')
            _write(cells[0].paragraphs[0], src['name'], 10, bold=True)
            _paragraph(cells[0], article_identity_label(src), 8, '#697582')
            start, change, color = tracking_labels(src)
            _paragraph(cells[0], start, 7.5, '#697582')
            _write(cells[1].paragraphs[0], src['conclusion']['label'], 10)
            _paragraph(cells[1], change, 8, color)
            _write(cells[2].paragraphs[0], row['reason'], 10)
        dates = sorted({s.get('tracking_performance', {}).get('quote_date') for s in self.context['tracking_signals']}
                       - {None, ''})
        if dates:
            _paragraph(self.doc, '价格截至 '+ ' / '.join(dates)+' 收盘。涨跌按跟踪起点前最近完整收盘价、同份复权行情计算，非成交收益。', 7, '#697582')
        _paragraph(self.doc, '研究观察，不代表收益承诺', 8, '#697582')

    def build(self):
        if self.text['hotspots']:
            self.overview()
        for index, card in enumerate(self.text['hotspots']):
            self.doc.add_page_break()
            self.hero(card, False)
            has_picture = False
            if self.design['style'] == 'gallery':
                has_picture = self.picture(card)
            self.metrics(card)
            if not card['metrics']:
                _paragraph(self.doc, card['evidence_note'], 8, '#697582')
            if self.design['style'] != 'gallery':
                has_picture = self.picture(card)
            self.business(card); self.chain(card)
        if not self.text['hotspots']:
            _paragraph(self.doc, self.text['title'], 20, bold=True)
            _paragraph(self.doc, self.text['deck'])
            _paragraph(self.doc, '暂无选出关联股票的热点。')
        self.tracking()
        self.doc.core_properties.title = self.text['title']
        self.doc.core_properties.author = ''
        output = BytesIO(); self.doc.save(output)
        return output.getvalue()


def build_cards_docx(report, assets=None):
    return CardWriter(report, assets).build()
