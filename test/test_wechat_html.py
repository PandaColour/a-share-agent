from html import escape
import pytest
from src.research.wechat_article import validate_article_text
from src.research.wechat_html import validate_article_html


def html_for(text,context):
    sections=[f'<section id="hotspots"><h2>一、最近热点</h2><p>{escape(text["hotspots"])}</p></section>',
              f'<section id="logic"><h2>二、生产热点消费</h2><p>{escape(text["logic"])}</p></section>']
    for key,section_id in [('new_stocks','new-stocks'),('tracking_signals','tracking-signals')]:
        items=''
        for r,source in zip(text[key],context[key]):
            label='观察中，期待爆发' if key=='new_stocks' else source['conclusion']['label']
            items+=f'<article data-symbol="{r["symbol"]}"><h3>{escape(source.get("name") or r["symbol"])} {r["symbol"]} {label}</h3><p>{escape(r["reason"])}</p></article>'
        sections.append(f'<section id="{section_id}">{items or "本段暂无符合条件的股票。"}</section>')
    return '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><title>'+escape(text['title'])+'</title></head><body><h1>'+escape(text['title'])+'</h1>'+''.join(sections)+'</body></html>'


def content():
    context={'hotspots':[{'id':'h1'}], 'new_stocks':[{'symbol':'002837.SZ','name':'英维克'}], 'tracking_signals':[]}
    text={'title':'长文标题'*30,'hotspots':'热点因果分析。'*120,'logic':'生产消费传导。'*200,
          'new_stocks':[{'symbol':'002837.SZ','reason':'下探等待，仍需观察。'*100}], 'tracking_signals':[]}
    return text,context


def test_unlimited_text_and_html_correspondence():
    text,context=content()
    validate_article_text(text,context)
    assert validate_article_html(html_for(text,context),text,context)


@pytest.mark.parametrize('extra',['<script>alert(1)</script>','<img src="https://external/x">',
    '<p onclick="alert(1)">x</p>','<section style="background:url(file:///tmp/x)">x</section>',
    '<meta http-equiv="refresh" content="0;url=https://example.com">'])
def test_active_or_external_content_rejected(extra):
    text,context=content()
    with pytest.raises(ValueError):validate_article_html(html_for(text,context).replace('</body>',extra+'</body>'),text,context)


def test_missing_text_and_repeated_stocks_rejected():
    text,context=content();html=html_for(text,context)
    with pytest.raises(ValueError):validate_article_html(html.replace(escape(text['logic']),'遗漏正文'),text,context)
    with pytest.raises(ValueError):validate_article_html(html.replace('本段暂无符合条件的股票。','<article data-symbol="002837.SZ">重复</article>'),text,context)


@pytest.mark.parametrize('style',["background-image:image-set('https://example.com/pixel.png' 1x)",
    'opacity:0.0','opacity:.0','opacity:0!important'])
def test_css_must_not_fetch_resources_or_hide_content(style):
    text,context=content()
    with pytest.raises(ValueError):
        validate_article_html(html_for(text,context).replace('<body>',f'<body style="{style}">'),text,context)


def test_body_extraction_handles_greater_than_inside_attribute():
    from src.research.wechat_html import html_body
    text,context=content();html=html_for(text,context).replace('<body>','<body aria-label="供给 > 消费">')
    validate_article_html(html,text,context)
    assert html_body(html).startswith('<h1>')


def test_duplicate_without_data_attribute_is_rejected():
    text,context=content()
    html=html_for(text,context).replace('本段暂无符合条件的股票。','本段暂无符合条件的股票。<h3>英维克 002837.SZ 上升买入</h3>')
    with pytest.raises(ValueError):validate_article_html(html,text,context)


def test_decorative_heading_between_complete_paragraphs_allowed():
    text,context=content();text['hotspots']='第一段完整正文。\n\n第二段完整正文。'
    html=html_for(text,context).replace('第一段完整正文。\n\n第二段完整正文。','第一段完整正文。</p><h3>小标题</h3><p>第二段完整正文。')
    validate_article_html(html,text,context)
    with pytest.raises(ValueError):validate_article_html(html.replace('第二段完整正文。','漏文'),text,context)


def test_graph_nodes_allow_labels_between_complete_source_lines():
    text, context = content()
    text['logic'] = '生产输入：设备。\n当前热点：扩产。\n消费输出：算力。'
    html = html_for(text, context).replace(text['logic'], '生产输入：设备。<b>传导↓</b>当前热点：扩产。<b>买单↓</b>消费输出：算力。')
    validate_article_html(html, text, context)
    with pytest.raises(ValueError):
        validate_article_html(html.replace('当前热点：扩产。', ''), text, context)


def compact_content():
    text = dict(layout='relationship-table',title='算力链的生产与消费',production='供电与散热',
                hotspots='算力建设升温',consumption='云厂商买单',
                new_stocks=[dict(symbol='002837.SZ',side='PRODUCTION',reason='液冷设备承接配套需求。')],
                tracking_signals=[dict(symbol='000977.SZ',reason='价格低位，尚无上升趋势。')])
    context = dict(as_of='2026-11-25',new_stocks=[dict(symbol='002837.SZ',name='英维克',hotspot_roles=[dict(side='PRODUCTION')],holding_conclusion=dict(label='下探等待'))],
                   tracking_signals=[dict(symbol='000977.SZ',name='浪潮信息',conclusion=dict(label='下探等待'))])
    html = '''<!DOCTYPE html><html><head><title>算力链的生产与消费</title></head><body>
<h1>算力链的生产与消费</h1><section id="relationship"><table><tbody><tr>
<td id="production">供电与散热<div data-symbol="002837.SZ">英维克<br>观察中，期待爆发<br>下探等待<br>液冷设备承接配套需求。</div></td>
<td id="current-hotspot">算力建设升温</td><td id="consumption">云厂商买单</td>
</tr></tbody></table></section><section id="tracking-signals"><table>
<thead><tr><th>名称</th><th>当前结论</th><th>一句理由</th></tr></thead><tbody>
<tr data-symbol="000977.SZ"><td>浪潮信息</td><td>下探等待</td><td>价格低位，尚无上升趋势。</td></tr>
</tbody></table></section></body></html>'''
    return text, context, html


def test_compact_relationship_and_tracking_table():
    from src.research.wechat_article import article_markdown
    text, context, html = compact_content()
    validate_article_text(text, context)
    validate_article_html(html, text, context)
    md = article_markdown(text, context)
    assert md.count('英维克') == 1 and md.count('浪潮信息') == 1
    assert '| 名称 | 当前结论 | 一句理由 |' in md
    assert '今日新增选股' not in md


@pytest.mark.parametrize('bad', ['wrong_side','detached','extra_column','missing_label','duplicate_name'])
def test_compact_rejects_wrong_placement_and_table(bad):
    text, context, html = compact_content()
    if bad == 'wrong_side':
        text['new_stocks'][0]['side'] = 'CONSUMPTION'
        with pytest.raises(ValueError): validate_article_text(text, context)
        return
    if bad == 'detached':
        html = html.replace('供电与散热<div','供电与散热</td><td><div')
    elif bad == 'extra_column':
        html = html.replace('<td>浪潮信息</td>', '<td>浪潮信息</td><td>多余</td>')
    elif bad == 'missing_label':
        html = html.replace('<td>下探等待</td>', '<td>未知</td>')
    else:
        html = html.replace('</body>', '<p>英维克</p></body>')
    with pytest.raises(ValueError): validate_article_html(html, text, context)


def test_compact_rejects_long_reason_but_legacy_remains_readable():
    text, context, _ = compact_content()
    text['tracking_signals'][0]['reason'] = '说明'*30
    with pytest.raises(ValueError, match='36字'): validate_article_text(text, context)
    text, context = content()
    validate_article_text(text, context)
    validate_article_html(html_for(text, context), text, context)


def test_compact_empty_pool_keeps_diagram_and_empty_table():
    import re
    text, context, html = compact_content()
    for key in ('new_stocks','tracking_signals'):
        text[key] = []; context[key] = []
    html = re.sub(r'<div data-symbol="002837.SZ">.*?</div>', '', html)
    html = re.sub(r'<tr data-symbol="000977.SZ">.*?</tr>', '<tr><td colspan="3">暂无其他跟踪股票。</td></tr>', html)
    validate_article_text(text, context)
    validate_article_html(html, text, context)
