"""Validate static AI-designed HTML and its correspondence to the research draft."""
from html.parser import HTMLParser
import re

SECTION_IDS = ('hotspots', 'logic', 'new-stocks', 'tracking-signals')
COMPACT_IDS = ('relationship', 'tracking-signals')
TAGS = set('html head meta title body section article div span p h1 h2 h3 h4 h5 h6 strong b em i u s small br hr ul ol li blockquote table thead tbody tfoot tr th td sup sub code pre'.split())
VOID = {'meta','br','hr'}
CSS_FUNCTIONS = {'rgb','rgba','hsl','hsla','linear-gradient','radial-gradient',
                 'repeating-linear-gradient','repeating-radial-gradient','conic-gradient','calc','min','max','clamp'}
ATTRS = {'style','class','id','data-symbol','lang','dir','role','aria-label','colspan','rowspan','cellpadding','cellspacing','width','align','valign','border'}


def _plain(value):
    return re.sub(r'\s+', '', value)


def _contains_paragraphs(rendered, source):
    """Allow decorative headings between complete paragraphs, never lost prose."""
    cursor = 0
    rendered = _plain(rendered)
    for paragraph in re.split(r'\n+', source):
        value = _plain(paragraph)
        if not value:
            continue
        found = rendered.find(value, cursor)
        if found < 0:
            return False
        cursor = found + len(value)
    return True


class _ArticleParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.sections = {}
        self.stocks = {}
        self.document_text = []
        self.html_count = self.body_count = 0
        self.nodes = {}
        self.tracking_tables = 0

    def handle_starttag(self, tag, attrs):
        if tag not in TAGS:
            raise ValueError(f'HTML 包含不支持的标签 {tag}；只允许静态正文与内联样式')
        values = dict(attrs)
        if len(values) != len(attrs):
            raise ValueError('HTML 属性重复')
        if tag == 'meta':
            if set(values) <= {'charset'} and values.get('charset','').lower() == 'utf-8':
                return
            if set(values) <= {'name','content'} and values.get('name') == 'viewport':
                return
            raise ValueError('HTML meta 仅允许 charset 和 viewport')
        if set(values) - ATTRS:
            raise ValueError('HTML 包含外部资源、事件或非静态属性')
        style = values.get('style') or ''
        if re.search(r'url\s*\(|@|expression\s*\(|behavior\s*:|-moz-binding|\\|/\*|<|>',style,re.I):
            raise ValueError('HTML 样式不能加载外部内容或执行代码')
        functions = {name.lower() for name in re.findall(r'([\w-]+)\s*\(', style)}
        if functions - CSS_FUNCTIONS:
            raise ValueError('HTML 包含不允许的 CSS 函数')
        opacity = re.search(r'(?:^|;)\s*opacity\s*:\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))(?:\s*!important)?\s*(?:;|$)',style,re.I)
        if opacity and float(opacity[1]) <= 0:
            raise ValueError('HTML 正文不能透明')
        if re.search(r'(display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?:[;\s]|$))',style,re.I):
            raise ValueError('HTML 正文不能隐藏')
        section = self.stack[-1][1] if self.stack else None
        symbol = self.stack[-1][2] if self.stack else None
        section_id = values.get('id')
        if section_id in SECTION_IDS + COMPACT_IDS:
            if section or section_id in self.sections:
                raise ValueError('HTML 四个章节必须独立且不能重复')
            section = section_id
            self.sections[section] = []
        if 'data-symbol' in values:
            symbol = values['data-symbol']
            if section not in {'new-stocks','tracking-signals','relationship'} or symbol in self.stocks:
                raise ValueError('HTML 股票只能出现在对应章节，不能重复')
            self.stocks[symbol] = {'section':section,'text':[], 'tag':tag, 'cells':0,
                                   'ancestors':[item[3] for item in self.stack]}
        if section_id in {'production','current-hotspot','consumption'}:
            if section_id in self.nodes or section != 'relationship':
                raise ValueError('三段节点必须唯一且位于关系图内')
            self.nodes[section_id] = []
        if tag == 'table' and section == 'tracking-signals':
            self.tracking_tables += 1
        if tag == 'td' and symbol:
            self.stocks[symbol]['cells'] += 1
        if tag == 'html':self.html_count += 1
        if tag == 'body':self.body_count += 1
        if tag not in VOID:
            self.stack.append((tag,section,symbol,section_id))

    def handle_endtag(self, tag):
        if tag in VOID:return
        if not self.stack or self.stack[-1][0] != tag:
            raise ValueError(f'HTML 标签未正确闭合：{tag}')
        self.stack.pop()

    def handle_data(self, data):
        if not self.stack:return
        if any(item[0] == 'body' for item in self.stack):
            self.document_text.append(data)
        _, section, symbol, _ = self.stack[-1]
        for item in self.stack:
            if item[3] in self.nodes:self.nodes[item[3]].append(data)
        if section:self.sections[section].append(data)
        if symbol:self.stocks[symbol]['text'].append(data)


def validate_article_html(html, text, context):
    if not isinstance(html,str) or not html.strip():
        raise ValueError('自媒体 Agent 必须返回完整的 payload.html 长文排版')
    parser = _ArticleParser()
    parser.feed(html)
    parser.close()
    if parser.stack or parser.html_count != 1 or parser.body_count != 1:
        raise ValueError('HTML 必须为完整且正确闭合的单一文档')
    if text.get('layout') == 'relationship-table':
        return _validate_compact_html(parser, html, text, context)
    if tuple(parser.sections) != SECTION_IDS:
        raise ValueError('HTML 必须按顺序包含 hotspots、logic、new-stocks、tracking-signals 四部分')
    if _plain(text['title']) not in _plain(''.join(parser.document_text)):
        raise ValueError('HTML 缺少正文标题')
    for section in ('hotspots','logic'):
        if not _contains_paragraphs(''.join(parser.sections[section]), text[section]):
            raise ValueError(f'HTML {section} 正文与 text 不一致；允许拆段但不能改写或遗漏')
    expected = {}
    for key, section_id in (('new_stocks','new-stocks'),('tracking_signals','tracking-signals')):
        for row, source in zip(text[key], context[key]):
            expected[row['symbol']] = section_id
            stock = parser.stocks.get(row['symbol'],{})
            rendered = _plain(''.join(stock.get('text',[])))
            label = '观察中，期待爆发' if key == 'new_stocks' else source['conclusion']['label']
            for value in (row['reason'],row['symbol'],source.get('name') or row['symbol'],label):
                if not _contains_paragraphs(rendered, value):
                    raise ValueError(f'HTML {row["symbol"]} 缺少股票名称、定位、结论或完整理由')
        if not text[key] and not re.search(r'暂无|没有|无符合', ''.join(parser.sections[section_id])):
            raise ValueError('HTML 无股票时必须如实说明')
    for section in ('new-stocks','tracking-signals'):
        visible = ''.join(parser.sections[section])
        codes = set(re.findall(r'(?<![0-9])([0-9]{6}\.(?:SH|SZ|BJ))\b',visible))
        if codes != {symbol for symbol, target in expected.items() if target == section}:
            raise ValueError('HTML 正文股票代码与章节名单不一致')
    tracking_text = _plain(''.join(parser.sections['tracking-signals']))
    if any(source.get('name') and _plain(source['name']) in tracking_text for source in context['new_stocks']):
        raise ValueError('第四部分不能重复第三部分股票')
    if {s:r['section'] for s,r in parser.stocks.items()} != expected:
        raise ValueError('HTML 股票集合与四段去重名单不一致')
    return html



def _validate_compact_html(parser, html, text, context):
    if tuple(parser.sections) != COMPACT_IDS:
        raise ValueError('图解仅允许关系图和跟踪表两个部分')
    if set(parser.nodes) != {'production','current-hotspot','consumption'}:
        raise ValueError('关系图必须包含生产输入、当前热点、消费输出三个节点')
    if _plain(text['title']) not in _plain(''.join(parser.document_text)):
        raise ValueError('HTML 缺少标题')
    for key, node in (('production','production'),('hotspots','current-hotspot'),('consumption','consumption')):
        if not _contains_paragraphs(''.join(parser.nodes[node]), text[key]):
            raise ValueError('关系图节点缺少对应短句')
    expected = {}
    for key, section in (('new_stocks','relationship'),('tracking_signals','tracking-signals')):
        for row, source in zip(text[key], context[key]):
            symbol = row['symbol']
            expected[symbol] = section
            stock = parser.stocks.get(symbol, {})
            rendered = ''.join(stock.get('text', []))
            values = [source.get('name') or symbol, row['reason']]
            if source.get('discovery_label'):
                values.append(source['discovery_label'])
            if key == 'new_stocks':
                if row['side'].lower() not in stock.get('ancestors', []):
                    raise ValueError('选中股票必须挂在对应生产端或消费端节点下面')
                values += ['观察中，期待爆发', source['holding_conclusion']['label']]
            else:
                values += [source['conclusion']['label']]
                if stock.get('tag') != 'tr' or stock.get('cells') != 3:
                    raise ValueError('跟踪股票必须是三列表格的一行')
            if any(not _contains_paragraphs(rendered, value) for value in values):
                raise ValueError('股票缺少名称、结论或一句理由')
    if {s:r['section'] for s,r in parser.stocks.items()} != expected:
        raise ValueError('图表股票集合与核验名单不一致')
    tracking = ''.join(parser.sections['tracking-signals'])
    if parser.tracking_tables != 1 or any(h not in tracking for h in ('名称','当前结论','一句理由')):
        raise ValueError('跟踪表必须包含名称、当前结论、一句理由三列')
    if not text['tracking_signals'] and not re.search(r'暂无|没有',tracking):
        raise ValueError('空跟踪表必须如实说明')
    if any(s.get('name') and s['name'] in tracking for s in context['new_stocks']):
        raise ValueError('跟踪表不能重复关系图中的股票')
    # Each stock name is rendered once; prevent repeated stock descriptions.
    visible = _plain(''.join(parser.document_text))
    names = [s.get('name') or s['symbol'] for k in ('new_stocks','tracking_signals') for s in context[k]]
    if any(visible.count(_plain(name)) != 1 for name in names):
        raise ValueError('每只股票只展示一次，删除重复说明')
    return html


def html_body(html):
    """Validated inline-styled body fragment for the rich-text clipboard."""
    class BodyParser(HTMLParser):
        start = end = None

        def body_offset(self):
            line, column = self.getpos()
            return sum(len(value)+1 for value in html.split('\n')[:line-1])+column

        def handle_starttag(self, tag, attrs):
            if tag == 'body':
                self.start = self.body_offset()+len(self.get_starttag_text())

        def handle_endtag(self, tag):
            if tag == 'body':
                self.end = self.body_offset()

    parser = BodyParser()
    parser.feed(html)
    parser.close()
    if parser.start is None or parser.end is None:
        raise ValueError('HTML 缺少 body')
    return html[parser.start:parser.end]
