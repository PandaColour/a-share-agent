"""Editorial limits never change research admission or manual tracking state."""
from copy import deepcopy
import pytest
from src.research.wechat_topics import select_article_topics
from src.research.wechat_article import validate_article_text
from test_wechat_cards import article


def topic(key, symbol=None):
    return dict(id=key, article_id=key, stock_links=[] if symbol is None else [dict(symbol=symbol)])


@pytest.mark.parametrize('count,expected', [(0,0),(1,1),(2,2),(11,2)])
def test_default_topic_count_uses_available_real_material(count, expected):
    context=dict(hotspots=[topic(str(i)) for i in range(count)],new_stocks=[],tracking_signals=[])
    result=select_article_topics(context,{})
    assert len(result['hotspots'])==expected
    assert result['available_hotspot_count']==count


def test_stock_topics_precede_empty_topics_and_preserve_research_order():
    topics=[topic('empty'),topic('first','000001.SZ'),topic('other'),topic('pending','000002.SZ')]
    topics[-1]['stock_links'][0]['selection_status']='PENDING'
    context=dict(hotspots=topics,new_stocks=[],tracking_signals=[])
    before=deepcopy(context)
    assert [r['id'] for r in select_article_topics(context,{})['hotspots']]==['first','pending']
    assert context==before


def test_max_three_keeps_unfeatured_manual_tracking_and_deduplicates_new():
    symbols=[f'{i:06}.SZ' for i in range(1,5)]
    context=dict(hotspots=[topic('empty')]+[topic(s,s) for s in symbols],
                 new_stocks=[dict(symbol=s) for s in symbols],tracking_signals=[])
    holdings={s:dict(symbol=s,tracking_status='watch') for s in symbols}
    result=select_article_topics(context,holdings)
    assert [h['id'] for h in result['hotspots']]==symbols[:3]
    assert [s['symbol'] for s in result['new_stocks']]==symbols[:3]
    assert [s['symbol'] for s in result['tracking_signals']]==symbols[3:]
    holdings[symbols[-1]]['tracking_status']=''
    assert select_article_topics(context,holdings)['tracking_signals']==[]
    assert len(context['new_stocks'])==4


def test_agent_cannot_expand_past_three_hotspots():
    report=article()
    for index in (3,4):
        report['text']['hotspots'].append(dict(deepcopy(report['text']['hotspots'][0]),id=f'hotspot-{index}'))
        report['inputs']['hotspots'].append(dict(deepcopy(report['inputs']['hotspots'][0]),article_id=f'hotspot-{index}'))
    with pytest.raises(ValueError,match='最多展示 3'):
        validate_article_text(report['text'],report['inputs'])


def test_agent_cannot_reorder_stock_priority_or_omit_all_selected_topics():
    report=article()
    report['text']['hotspots'].reverse()
    with pytest.raises(ValueError,match='顺序'):
        validate_article_text(report['text'],report['inputs'])
    report['text']['hotspots']=[]
    with pytest.raises(ValueError,match='精选热点'):
        validate_article_text(report['text'],report['inputs'])


def test_combined_hotspot_text_cannot_exceed_three_hundred_characters():
    report=article()
    card=report['text']['hotspots'][0]
    card.update(production='生'*150,consumption='消'*150)
    with pytest.raises(ValueError,match='300 字'):
        validate_article_text(report['text'],report['inputs'])
