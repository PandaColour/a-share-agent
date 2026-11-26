"""Host evidence boundary: offline fixtures are explicitly synthetic test inputs."""
import json
from datetime import datetime
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

from src.agents.data_skill_service import DataSkillService
from src.research.tushare_skill import validate_query


def base_file(tmp_path, **changes):
    snapshot = {'data_identity':'real', 'as_of':'2026-11-20T15:30:00+08:00',
                'snapshot_id':'test', 'universe':[{'ts_code':'000001.SZ','name':'测试输入',
                'daily_quote':{'ts_code':'000001.SZ','trade_date':'20261120','close':12}}]}
    snapshot.update(changes)
    (tmp_path/'inputs').mkdir(exist_ok=True)
    (tmp_path/'inputs/base_data.json').write_text(json.dumps(snapshot))


def test_base_stock_reuses_host_snapshot_without_network_budget(tmp_path):
    base_file(tmp_path)
    client = Mock()
    svc = DataSkillService(tmp_path, as_of='2026-11-20T15:30:00+08:00',symbols=['000001.SZ'],client=client)
    svc._queries = 20
    for _ in range(22):
        row = svc.query('base_stock', {'ts_code':'000001.SZ'})
        assert row['ok'], row
        assert row['rows'][0]['daily_quote']['close'] == 12
        assert row['params']['ts_code'] == '000001.SZ'
        assert row['source'] == 'base_stock'
        assert row['available_at'] <= svc.as_of
    assert svc._queries == 20
    client.query.assert_not_called()
    assert len(svc.evidence()) == 22


@pytest.mark.parametrize('changes',[
    {'as_of':'2026-11-21'}, {'data_identity':'mock'},
    {'universe':[{'ts_code':'000001.SZ','daily_quote':{'trade_date':'20261121'}}]},
    {'universe':[{'ts_code':'000001.SZ','daily_quote':{'ts_code':'600519.SH','trade_date':'20261120'}}]},
])
def test_base_stock_rejects_wrong_identity_or_future(tmp_path, changes):
    base_file(tmp_path, **changes)
    svc = DataSkillService(tmp_path,as_of='2026-11-20T15:30:00+08:00',symbols=['000001.SZ'])
    assert not svc.query('base_stock', {'ts_code':'000001.SZ'})['ok']
    assert svc.evidence() == []


def test_base_stock_requires_explicit_scope(tmp_path):
    base_file(tmp_path)
    for scope in (None, [], ['600519.SH']):
        svc = DataSkillService(tmp_path,as_of='2026-11-20',symbols=scope)
        assert not svc.query('base_stock', {'ts_code':'000001.SZ'})['ok']


def test_main_business_has_no_fabricated_publication_date(tmp_path):
    now = datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()
    client = Mock()
    client.query.return_value = [{'ts_code':'000001.SZ','end_date':'20251231','bz_item':'测试输入','bz_sales':1}]
    svc = DataSkillService(tmp_path,as_of=now,symbols=['000001.SZ'],client=client)
    result = svc.query('fina_mainbz', {'ts_code':'000001.SZ','period':'20251231','type':'P'})
    assert result['ok'], result
    assert result['point_in_time'] is False
    assert result['available_at'] == result['collected_at']
    assert 'ann_date' not in result['rows'][0]
    historical = DataSkillService(tmp_path/'past',as_of='2025-12-31',symbols=['000001.SZ'],client=client)
    assert not historical.query('fina_mainbz', {'ts_code':'000001.SZ','period':'20241231'})['ok']
    assert client.query.call_count == 1


@pytest.mark.parametrize('api,params',[
    ('announcement_search',{'ts_code':'000001.SZ','keyword':'订单','start_date':'20260101','end_date':'20261120'}),
    ('announcement_text',{'ts_code':'000001.SZ','announcement_id':'1225022887','page_start':1,'page_count':3}),
])
def test_official_query_contract(api, params):
    validated, _ = validate_query(api,params,'',as_of='2026-11-20',symbols=['000001.SZ'])
    assert validated['ts_code'] == '000001.SZ'
    with pytest.raises(ValueError):
        validate_query(api,dict(params,url='https://attacker.invalid'),'',as_of='2026-11-20',symbols=['000001.SZ'])


def test_announcement_text_requires_host_registered_search(tmp_path):
    service = DataSkillService(tmp_path,as_of='2026-11-20',symbols=['000001.SZ'])
    response = service.query('announcement_text',{'ts_code':'000001.SZ','announcement_id':'1225022887'})
    assert not response['ok']
    assert response.get('error_code') == 'announcement_not_registered'


def test_official_search_filters_future_and_uses_verified_company_mapping(tmp_path):
    from src.research.industrial_evidence import OfficialDisclosureClient
    published = int(datetime(2026,11,18,12,tzinfo=ZoneInfo('Asia/Shanghai')).timestamp()*1000)
    announcement = {'secCode':'000001','announcementId':'1234567890','announcementTitle':'订单公告',
                    'announcementTime':published,'adjunctUrl':'finalpage/2026-11-18/1234567890.PDF'}
    payloads = [{'stockList':[{'code':'000001','orgId':'verifiedorg'}]},
                {'announcements':[announcement,dict(announcement,announcementId='1234567891',announcementTime=published+3*86400000)]}]
    client = OfficialDisclosureClient()
    client._json = Mock(side_effect=payloads)
    rows = client.search({'ts_code':'000001.SZ','start_date':'20260101','end_date':'20261120'},'2026-11-20')
    assert len(rows) == 1
    assert rows[0]['published_at'] == '2026-11-18T12:00:00+08:00'
    assert rows[0]['source_url'] == 'https://static.cninfo.com.cn/finalpage/2026-11-18/1234567890.PDF'
    assert client._json.call_args.kwargs['data']['stock'] == '000001,verifiedorg'


def test_official_pdf_rejects_untrusted_domain_and_redirects():
    from src.research.industrial_evidence import OfficialDisclosureClient, EvidenceUnavailable
    client = OfficialDisclosureClient()
    with pytest.raises(EvidenceUnavailable, match='untrusted_source'):
        client._download('https://static.cninfo.com.cn.attacker.invalid/a.pdf',limit=100)
    with pytest.raises(EvidenceUnavailable, match='untrusted_source'):
        client._download('https://static.cninfo.com.cn/finalpage/../a.pdf',limit=100)
    response = Mock(status_code=302, headers={'Location':'http://127.0.0.1/private'})
    client.session.request = Mock(return_value=response)
    with pytest.raises(EvidenceUnavailable, match='source_redirect_rejected'):
        client._download('https://static.cninfo.com.cn/finalpage/2026-11-18/1234567890.PDF',limit=100)
    assert client.session.request.call_args.kwargs['allow_redirects'] is False


def test_official_text_is_page_bounded_and_contains_source_and_hash(tmp_path):
    from io import BytesIO
    from pypdf import PdfWriter
    from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
    from src.research.industrial_evidence import OfficialDisclosureClient
    writer = PdfWriter()
    page = writer.add_blank_page(width=300,height=300)
    font = DictionaryObject({NameObject('/Type'):NameObject('/Font'), NameObject('/Subtype'):NameObject('/Type1'), NameObject('/BaseFont'):NameObject('/Helvetica')})
    page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/F1'):writer._add_object(font)})})
    stream = DecodedStreamObject(); stream.set_data(b'BT /F1 12 Tf 10 100 Td (Business revenue 123) Tj ET')
    page[NameObject('/Contents')] = writer._add_object(stream)
    writer.add_blank_page(width=300,height=300)
    data = BytesIO(); writer.write(data)
    doc = {'ts_code':'000001.SZ','announcement_id':'1234567890','title':'test fixture',
           'published_at':'2026-11-18T12:00:00+08:00','available_at':'2026-11-18T12:00:00+08:00',
           'source_url':'https://static.cninfo.com.cn/finalpage/2026-11-18/1234567890.PDF'}
    client = OfficialDisclosureClient(); client._download = Mock(return_value=data.getvalue())
    rows = client.text(doc,{'page_start':1,'page_count':1},tmp_path)
    assert 'Business revenue 123' in rows[0]['text']
    assert rows[0]['page_count'] == 2 and rows[0]['truncated'] is True
    assert rows[0]['pages'][0]['page'] == 1
    assert len(rows[0]['sha256']) == 64
    assert list(tmp_path.glob('*.pdf'))


def test_base_input_frozen_before_model_can_modify_file(tmp_path):
    base_file(tmp_path)
    svc = DataSkillService(tmp_path,as_of='2026-11-20T15:30:00+08:00',symbols=['000001.SZ'])
    path = tmp_path/'inputs/base_data.json'
    changed = json.loads(path.read_text()); changed['universe'][0]['daily_quote']['close'] = 999
    path.write_text(json.dumps(changed))
    assert svc.query('base_stock',{'ts_code':'000001.SZ'})['rows'][0]['daily_quote']['close'] == 12


def test_mainbz_permission_denied_remains_gap_and_never_leaks_credentials(tmp_path):
    client = Mock(); client.query.side_effect = RuntimeError('Tushare fina_mainbz unavailable code=2002')
    now = datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()
    svc = DataSkillService(tmp_path,as_of=now,symbols=['000001.SZ'],client=client)
    result = svc.query('fina_mainbz',{'ts_code':'000001.SZ','period':'20251231'})
    assert not result['ok'] and 'rows' not in result
    assert result['error_code'] == 'tushare_permission_or_api_unavailable'
    assert svc.evidence() == []


def test_official_text_cannot_cross_company_and_search_provenance_retained(tmp_path):
    svc = DataSkillService(tmp_path,as_of='2026-11-20',symbols=['000001.SZ','600519.SH'])
    doc = {'ts_code':'000001.SZ','announcement_id':'1234567890','title':'test fixture',
           'published_at':'2026-11-18T12:00:00+08:00','available_at':'2026-11-18T12:00:00+08:00',
           'source_url':'https://static.cninfo.com.cn/finalpage/2026-11-18/1234567890.PDF'}
    svc.disclosures.search = Mock(return_value=[doc])
    svc.disclosures.text = Mock(return_value=[dict(doc,text='test fixture')])
    search = svc.query('announcement_search',{'ts_code':'000001.SZ'})
    assert search['ok']
    assert not svc.query('announcement_text',{'ts_code':'600519.SH','announcement_id':'1234567890'})['ok']
    assert svc.disclosures.text.call_count == 0
    text = svc.query('announcement_text',{'ts_code':'000001.SZ','announcement_id':'1234567890'})
    assert text['ok'] and text['published_at'] == doc['published_at']
    assert text['search_evidence_id'] == search['id']


def test_identity_fields_required_even_when_requesting_only_segment_revenue():
    params, fields = validate_query('fina_mainbz',{'ts_code':'000001.SZ','period':'20251231'},'bz_sales',as_of='2026-11-20',symbols=['000001.SZ'])
    assert {'ts_code','end_date','bz_sales'} <= set(fields.split(','))


def test_malformed_api_and_empty_search_do_not_become_success_evidence(tmp_path):
    svc = DataSkillService(tmp_path,as_of='2026-11-20',symbols=['000001.SZ'])
    assert not svc.query([], {})['ok']
    svc.disclosures.search = Mock(return_value=[])
    result = svc.query('announcement_search',{'ts_code':'000001.SZ'})
    assert not result['ok']
    assert result['error_code'] == 'no_available_records'
    assert svc.evidence() == []


@pytest.mark.parametrize('date',['2026-11-21','20261131','20261301','00000000'])
def test_base_quote_rejects_malformed_or_future_date(tmp_path,date):
    base_file(tmp_path,universe=[{'ts_code':'000001.SZ','daily_quote':{'ts_code':'000001.SZ','trade_date':date}}])
    svc = DataSkillService(tmp_path,as_of='2026-11-20T15:30:00+08:00',symbols=['000001.SZ'])
    assert not svc.query('base_stock',{'ts_code':'000001.SZ'})['ok']


def test_official_download_stops_at_size_boundary():
    from src.research.industrial_evidence import OfficialDisclosureClient, EvidenceUnavailable
    client = OfficialDisclosureClient()
    response = Mock(status_code=200,headers={})
    response.iter_content.return_value = [b'123',b'456']
    client.session.request = Mock(return_value=response)
    with pytest.raises(EvidenceUnavailable, match='source_too_large'):
        client._download('https://static.cninfo.com.cn/finalpage/2026-11-18/1234567890.PDF',limit=5)
    response.close.assert_called_once()


@pytest.mark.parametrize('api',['daily','index_daily','adj_factor','daily_basic'])
def test_historical_daily_apis_available_by_source_close_at_precise_cutoff(tmp_path,api):
    from src.research.evidence_scope import evidence_available_at
    client = Mock()
    client.query.return_value = [
        {'ts_code':'000001.SZ','trade_date':'20261118','close':12},
        {'ts_code':'000001.SZ','trade_date':'20261119','close':13},
    ]
    svc = DataSkillService(tmp_path,as_of='2026-11-19T17:00:00+08:00',symbols=['000001.SZ'],client=client)
    response = svc.query(api,{'ts_code':'000001.SZ','start_date':'20261118','end_date':'20261119'})
    assert response['ok'], response
    assert response['point_in_time'] is True
    assert response['available_at'] == '2026-11-19T15:00:00+08:00'
    assert response['collected_at'] > svc.as_of
    assert evidence_available_at(response,svc.as_of)


def test_financial_availability_uses_announcement_date_not_reporting_period(tmp_path):
    from src.research.evidence_scope import evidence_available_at
    client = Mock()
    client.query.return_value = [{'ts_code':'000001.SZ','ann_date':'20261118','end_date':'20260930','roe':8.0}]
    svc = DataSkillService(tmp_path,as_of='2026-11-19T17:00:00+08:00',symbols=['000001.SZ'],client=client)
    response = svc.query('fina_indicator',{'ts_code':'000001.SZ'})
    assert response['ok'], response
    assert response['point_in_time'] is True
    assert response['available_at'] == '2026-11-18T23:59:59.999999+08:00'
    assert evidence_available_at(response,svc.as_of)


@pytest.mark.parametrize('api,row,cutoff',[
    ('daily',{'ts_code':'000001.SZ','trade_date':'20261119','close':12},'2026-11-19T14:59:59+08:00'),
    ('fina_indicator',{'ts_code':'000001.SZ','ann_date':'20261119','end_date':'20260930'},'2026-11-19T17:00:00+08:00'),
])
def test_dated_source_after_precise_cutoff_never_enters_host_evidence(tmp_path,api,row,cutoff):
    client = Mock(); client.query.return_value = [row]
    svc = DataSkillService(tmp_path,as_of=cutoff,symbols=['000001.SZ'],client=client)
    response = svc.query(api,{'ts_code':'000001.SZ'})
    assert not response['ok']
    assert response['error_code'] == 'source_not_available_at_cutoff'
    assert svc.evidence() == []


@pytest.mark.parametrize('api,row',[
    ('daily',{'ts_code':'000001.SZ','close':12}),
    ('fina_indicator',{'ts_code':'000001.SZ','end_date':'20260930','roe':8}),
    ('stock_company',{'ts_code':'000001.SZ','main_business':'test fixture'}),
])
def test_missing_source_dates_or_current_profile_never_gets_pit_claim(tmp_path,api,row):
    from src.research.evidence_scope import evidence_available_at
    client = Mock(); client.query.return_value = [row]
    svc = DataSkillService(tmp_path,as_of='2026-11-19T17:00:00+08:00',symbols=['000001.SZ'],client=client)
    response = svc.query(api,{'ts_code':'000001.SZ'})
    assert response['ok'], response
    assert response['point_in_time'] is False
    assert response['available_at'] == response['collected_at']
    assert not evidence_available_at(response,svc.as_of)
