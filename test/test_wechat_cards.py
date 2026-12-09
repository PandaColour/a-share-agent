from copy import deepcopy
from io import BytesIO
from zipfile import ZipFile
import pytest
from PIL import Image

from src.research.wechat_article import validate_article_text
from src.research.wechat_docx import build_article_docx, read_article_docx, article_preview
from src.research.wechat_cards import prepare_hotspots
from test_wechat_article import _written_payload


def article():
    stocks = [dict(symbol='002837.SZ',name='英维克',hotspot_roles=[dict(hotspot_id='h1',side='PRODUCTION'),dict(hotspot_id='h2',side='CONSUMPTION')],
                   discovery_label='今天发现',holding_conclusion=dict(label='下探等待'))]
    context = dict(as_of='2026-11-25',new_stocks=stocks,tracking_signals=[],hotspots=[
        dict(id='h1',name='算力',selected_symbols=['002837.SZ'],observations=[dict(claim='设备收入100亿元。')]),
        dict(id='h2',name='节能',selected_symbols=['002837.SZ'],observations=[])])
    prepare_hotspots(context, {s['symbol']:s for s in stocks}, {s['symbol']:s for s in stocks})
    text = _written_payload(dict(title='双热点观察',new_stocks=[dict(symbol='002837.SZ',reason='配套需求待验证')],tracking_signals=[]))['text']
    text['hotspots'].append(dict(deepcopy(text['hotspots'][0]),id='hotspot-2',headline='节能需求'))
    text['hotspots'][0]['metrics']=[dict(value='100亿元',label='设备收入',quote='设备收入100亿元。')]
    return dict(ok=True,report_kind='article',mode='article',data_identity='real',task_id='article-test',
                as_of=context['as_of'],generated_at=context['as_of']+'T10:00:00+08:00',stocks=[],errors=[],text=text,inputs=context)


def test_multiple_hotspots_native_docx_roundtrip(tmp_path):
    report=article();validate_article_text(report['text'],report['inputs'])
    path=tmp_path/'article.docx';path.write_bytes(build_article_docx(report))
    assert read_article_docx(path)['text']==report['text']
    visible=article_preview(path)
    assert '算力' in visible and '节能' in visible
    assert visible.count('商业模式')==2 and visible.count('配套需求待验证')==1
    assert '详见「算力」' in visible and '100亿元' in visible.replace(' ', '')
    assert '新增观察' in visible and '今天发现' not in visible
    assert report['inputs']['as_of'] not in visible
    assert read_article_docx(path)['inputs']['as_of']==report['inputs']['as_of']


@pytest.mark.parametrize('change,match', [
    ('drop','热点'),('duplicate','热点'),('wrong_hotspot','热点'),('wrong_side','端归属'),
    ('bad_number','逐字'),('bad_label','逐字'),('low_contrast','对比'),('long_model','单行'),
    ('comparison_value','一个数值'),('duplicate_stock_name','重复股票名称'),('missing_role','端归属')])
def test_contract_prevents_omissions_misattribution_and_unreadable_design(change,match):
    report=article();t=report['text']
    if change=='drop':t['hotspots'].pop()
    if change=='duplicate':t['hotspots'].append(deepcopy(t['hotspots'][0]))
    if change=='wrong_hotspot':t['new_stocks'][0]['hotspot_id']='unknown'
    if change=='wrong_side':t['new_stocks'][0]['side']='CONSUMPTION'
    if change=='bad_number':t['hotspots'][0]['metrics'][0]['value']='999亿元'
    if change=='bad_label':t['hotspots'][0]['metrics'][0]['label']='净利润'
    if change=='low_contrast':t['design']['ink']=t['design']['background']
    if change=='long_model':t['hotspots'][0]['business_model']['payer']='字'*51
    if change=='comparison_value':t['hotspots'][0]['metrics'][0]['value']='由90上调至100亿元'
    if change=='duplicate_stock_name':t['hotspots'][0]['production']='英维克提供液冷'
    if change=='missing_role':report['inputs']['new_stocks'][0]['hotspot_roles']=[]
    with pytest.raises(ValueError,match=match):validate_article_text(t,report['inputs'])


def test_no_hotspot_no_watch_buy_still_produces_word(tmp_path):
    report=article();report['inputs'].update(hotspots=[],new_stocks=[])
    report['text'].update(hotspots=[],new_stocks=[])
    validate_article_text(report['text'],report['inputs'])
    path=tmp_path/'empty.docx';path.write_bytes(build_article_docx(report))
    assert '暂无选出关联股票的热点' in article_preview(path)
    assert '暂无其他跟踪股票' in article_preview(path)


def test_image_is_embedded_with_credit_and_not_an_external_image_link(tmp_path):
    report=article();image=tmp_path/'photo.jpg';Image.new('RGB',(400,250),'navy').save(image)
    assets={'hotspot-1':dict(path=str(image),credit='Test photographer',source_url='https://example.org/photo',
                           license='CC0',license_url='https://creativecommons.org/publicdomain/zero/1.0/')}
    path=tmp_path/'article.docx';path.write_bytes(build_article_docx(report,assets=assets))
    with ZipFile(path) as z:
        assert any(p.startswith('word/media/') for p in z.namelist())
        xml=z.read('word/document.xml').decode()
        assert 'Test photographer' in xml and '非所述公司或订单现场' in xml
        assert str(tmp_path) not in xml


def test_image_provider_failure_uses_diagram_and_keeps_writing(tmp_path,monkeypatch):
    import src.research.wechat_images as images
    def failed(query):raise ValueError('unavailable')
    monkeypatch.setattr(images,'_openverse',failed);monkeypatch.setattr(images,'_nasa',failed)
    assert images.collect_images([dict(id='h1',image_query='servers')],tmp_path/'images')=={}


def test_image_downloader_rejects_html_and_internal_addresses(tmp_path,monkeypatch):
    import src.research.wechat_images as images
    monkeypatch.setattr(images.socket,'getaddrinfo',lambda *a,**kw:[(0,0,0,'',('127.0.0.1',443))])
    with pytest.raises(ValueError,match='公网'):images._public_url('https://localhost/image.jpg')
    monkeypatch.setattr(images,'_get',lambda *a,**kw:b'<html>not an image</html>')
    with pytest.raises(OSError):images._download(dict(url='https://example.org/image.jpg'),tmp_path/'image.jpg')


@pytest.mark.parametrize('reason',['2026上半年温控占比过半','11月25日加入观察','三季度盈利转亏','今天走势向上'])
def test_stock_prose_rejects_dates_but_keeps_source_metadata(reason):
    report=article();report['text']['new_stocks'][0]['reason']=reason
    with pytest.raises(ValueError,match='非新闻'):validate_article_text(report['text'],report['inputs'])


def test_news_date_and_quantitative_window_are_allowed():
    report=article()
    report['text']['hotspots'][0]['tension']='11月25日新闻披露订单增长，利润兑现待观察'
    report['text']['new_stocks'][0]['reason']='股价处于60日均线下，配套需求待验证'
    validate_article_text(report['text'],report['inputs'])


@pytest.mark.parametrize('tracked', [False, True])
def test_existing_selection_only_refers_to_tracking_table_when_listed(tmp_path, tracked):
    report = article()
    report['text']['new_stocks'] = []
    report['inputs']['new_stocks'] = []
    if tracked:
        report['text']['tracking_signals'] = [dict(symbol='002837.SZ', reason='等待需求兑现')]
        report['inputs']['tracking_signals'] = [dict(symbol='002837.SZ', name='英维克',
            discovery_label='历史跟踪', conclusion=dict(label='下探等待'))]
    path = tmp_path/'existing.docx'
    path.write_bytes(build_article_docx(report))
    visible = article_preview(path)
    assert ('状态见跟踪表' in visible) is tracked
    assert ('尚未加入持续跟踪' in visible) is not tracked


def test_empty_hotspot_has_analysis_and_no_opportunity_label(tmp_path):
    report = article()
    report['inputs']['hotspots'][1]['stock_links'] = []
    path = tmp_path/'topics.docx'
    path.write_bytes(build_article_docx(report))
    visible = article_preview(path)
    assert '当前热点' in visible and '目前没有发现机会' in visible
    assert visible.index('当前热点') < visible.index('商业模式')
    assert visible.count('商业模式') == 2


def test_pending_candidate_keeps_unverified_identity(tmp_path):
    report = article()
    report['inputs']['new_stocks'][0]['selection_status'] = 'PENDING'
    path = tmp_path/'pending.docx'
    path.write_bytes(build_article_docx(report))
    assert '待验证候选' in article_preview(path)
    assert '由用户决定是否持续跟踪' in article_preview(path)
