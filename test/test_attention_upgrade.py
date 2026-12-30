from datetime import timedelta
from copy import deepcopy
import json
import pytest
from test_market_news import NOW, Response, Client, provider_class
from test_industrial_selection import payloads, snapshot


def test_news_paginates_instead_of_treating_first_page_as_48_hours(tmp_path):
    pages=[]
    def get(url, **kwargs):
        if 'sina.com.cn' not in url: raise ConnectionError()
        page=kwargs['params']['page'];pages.append(page)
        hours={1:1,2:30,3:50}[page]
        return Response({'result':{'data':{'feed':{'list':[
            {'id':page,'create_time':(NOW-timedelta(hours=hours)).isoformat(),'rich_text':'实际新闻'+str(page)}]}}}})
    p=provider_class()(tmp_path,client=Client(),http_get=get,clock=lambda:NOW)
    sources=[]; rows=p._news(NOW,tmp_path,sources)
    assert pages==[1,2,3]
    assert len(rows)==2
    assert any(s.get('coverage_status')=='COMPLETE' for s in sources)


def test_repeating_page_is_partial_not_full_history(tmp_path):
    def get(url, **kwargs):
        if 'sina.com.cn' not in url:raise ConnectionError()
        return Response({'result':{'data':{'feed':{'list':[
            {'id':1,'create_time':NOW.isoformat(),'rich_text':'实际新闻'}]}}}})
    sources=[]
    provider_class()(tmp_path,client=Client(),http_get=get,clock=lambda:NOW)._news(NOW,tmp_path,sources)
    assert any(s.get('coverage_status')=='PARTIAL' and s.get('stop_reason')=='repeated_page' for s in sources)


def test_policy_is_valid_factual_anchor_only_in_new_contract(tmp_path):
    from src.research.selection_contracts import validate_hotspots
    p=payloads()['HOTSPOT'];h=p['hotspots'][0]
    h['evidence_ids']=['policy:1'];h['attention']['news_evidence_ids']=[]
    h['attention']['policy_evidence_ids']=['policy:1'];h['observations'][0]['evidence_ids']=['policy:1']
    artifact = tmp_path/'policy.html'
    artifact.write_text('<p>官方政策原文</p>')
    catalog={'policy:1':dict(kind='policy',data_identity='real',published_at=NOW.isoformat(),
        available_at=NOW.isoformat(), observed_at=NOW.isoformat(), artifact_path=str(artifact),
        url='https://www.gov.cn/zhengce/example.htm')}
    # All nested original news refs must refer to the actual policy.
    p=json.loads(json.dumps(p).replace('news:1','policy:1'))
    result=validate_hotspots(p,catalog,as_of=NOW.isoformat(),version=5)
    assert result[1][0]['attention']['coverage']=='POLICY_ONLY'
    with pytest.raises(ValueError):validate_hotspots(p,catalog,as_of=NOW.isoformat())


def test_partial_source_cannot_produce_attention_rise():
    from src.research.attention_metrics import compare_attention
    rows=[]
    for w in range(2):
        for i in range(25):
            rows.append(dict(id=f'{w}-{i}',source='ths',author=f'a{i}',content=f'内容{w}-{i}',
                published_at=(NOW-timedelta(hours=2+24*w)).isoformat(), observed_at=NOW.isoformat(),
                available_at=NOW.isoformat(), kind='commentary',data_identity='real'))
    members=[r['id'] for r in rows if (r['id'].startswith('0-') or r['id']=='1-0')]
    source=dict(source='ths',coverage_status='PARTIAL',window_start=(NOW-timedelta(hours=48)).isoformat(),window_end=NOW.isoformat())
    result=compare_attention(members,rows,[source],NOW.isoformat())
    assert result['status']=='NOT_COMPARABLE'
    source['coverage_status']='COMPLETE'
    result=compare_attention(members,rows,[source],NOW.isoformat())
    assert result['status']=='RISING'


def test_duplicate_author_and_unknown_dates_cannot_create_false_heat():
    from src.research.attention_metrics import compare_attention
    rows=[dict(id=str(i),source='ths',author='same',content='转载',published_at=NOW.isoformat(),
               observed_at=NOW.isoformat(), available_at=NOW.isoformat(), kind='commentary',
               data_identity='real') for i in range(100)]
    result=compare_attention([r['id'] for r in rows],rows,[dict(source='ths',coverage_status='COMPLETE',
        window_start=(NOW-timedelta(hours=48)).isoformat(),window_end=NOW.isoformat())],NOW.isoformat())
    assert result['status']=='NOT_COMPARABLE'


def test_v5_pipeline_preserves_comment_only_clue_and_policy_hotspot(tmp_path):
    from src.research.market_selection import MarketSelectionAgents
    from src.research.desktop_report import validate_report
    from test_industrial_selection import financial_fixture
    from types import SimpleNamespace
    values=payloads(); data=snapshot();data['attention_version']=5
    data['commentary']=[dict(id='comment:1',source='ths',kind='commentary',data_identity='real',
        published_at='2026-11-20T09:00:00+08:00',available_at='2026-11-20T10:00:00+08:00',content='华为产业链讨论')]
    values['HOTSPOT'].update(market_context=dict(domestic_summary='谨慎',policy_summary='无新增政策',us_summary='行情缺失',evidence_ids=['news:1']),
        attention_topics=[dict(id='a1',name='华为概念',aliases=['华为产业链'],summary='市场讨论',
            bull_case=[dict(claim='有关注',evidence_ids=['comment:1'])],bear_case=[],
            evidence_ids=['comment:1'],research_status='NEEDS_VERIFICATION',missing_information=['待补业务事实'])])
    class Runtime:
        def execute(self,task,**kwargs):return SimpleNamespace(status=SimpleNamespace(value='SUCCESS'),payload=values[task.role])
    selector=MarketSelectionAgents(tmp_path,settings={'default_backend':'dsh','role_backends':{}},runtime=Runtime(),financial_collector=financial_fixture)
    result=selector.select(data)
    assert result['report_version']==5
    clue=next(t for t in result['attention_topics'] if t['name']=='华为概念')
    assert clue['attention_change']['status']=='NOT_COMPARABLE'
    assert clue['topic_id'].startswith('topic:')
    report=dict(result,stocks=result['selected_stocks'],ok=True,data_identity='real',report_kind='selection',
        market=data['market'],news=data['news'],commentary=data['commentary'],as_of=data['as_of'])
    validate_report(report)
    report['commentary']=[]
    with pytest.raises(ValueError):validate_report(report)


def test_attention_history_excludes_future_and_keeps_stable_alias(tmp_path):
    from src.research.attention_history import save_attention_history, load_attention_history, stable_topic_id
    work = tmp_path / 'run1'
    work.mkdir()
    (work / 'outcome.json').write_text('{}')
    report=dict(ok=True,data_identity='real',report_version=5,task_id='run1',as_of=NOW.isoformat(),
        research_artifacts=str(work),
        attention_topics=[dict(topic_id='topic:old',name='华为概念',aliases=['华为产业链'])])
    save_attention_history(tmp_path,report,clock=lambda: NOW)
    assert load_attention_history(tmp_path,(NOW-timedelta(seconds=1)).isoformat())==[]
    prior=load_attention_history(tmp_path,(NOW+timedelta(days=1)).isoformat())
    assert stable_topic_id('华为产业链',[],prior)=='topic:old'


def test_v5_prompt_package_keeps_every_record_and_context(tmp_path):
    from src.research.selection_input_package import write_input_package
    from src.research.selection_shapes import selection_shape
    records={str(i):dict(id=str(i), kind='news', title=f'标题{i}', source='新闻源',
                         published_at=NOW.isoformat(), content='正文'*100, summary='摘要'*100)
             for i in range(12)}
    records['0'].update(kind='policy', issuer='发布机关', stage='征求意见', historical=True,
                        duplicate_of='earlier')
    for key in ('1', '2'):
        records[key].update(content='精简样本', summary='简短摘要')
    context={'research_timing':{'mode':'live'},'history':{'original':'完整原始分析'}}
    result=write_input_package(tmp_path,context,records,batch_chars=500)
    manifest=json.loads((tmp_path/result['input_manifest']).read_text())
    def resolve(value):
        if isinstance(value, dict):
            if '$ref' in value:
                return resolve(json.loads((tmp_path/value['$ref']).read_text()))
            if 'join' in value:
                joined = [item for part in value['parts'] for item in resolve(part)]
                return dict(joined) if value['join']=='object' else joined
            if 'text_parts' in value:
                return ''.join(resolve(value['text_parts']))
            return {key:resolve(child) for key,child in value.items()}
        if isinstance(value,list):return [resolve(child) for child in value]
        return value
    index=resolve(manifest['evidence_index'])
    assert [row['id'] for row in index] == list(records)
    assert all('content' not in row and len(row['summary_excerpt']) <= 160 for row in index)
    assert index[0]['issuer'] == '发布机关' and index[0]['stage'] == '征求意见'
    assert index[0]['historical'] and index[0]['duplicate_of'] == 'earlier'
    assert all(isinstance(row['body_path'], str) and isinstance(row['body_item'], int) for row in index)
    assert index[1]['body_path'] == index[2]['body_path']
    assert [row['body_item'] for row in index[1:3]] == [0, 1]
    restored=[resolve({'$ref': row['body_path']})[row['body_item']] for row in index]
    audit=json.loads((tmp_path/manifest['audit_path']).read_text())
    assert all(row['bytes']<=500 for row in audit['files'])
    assert json.loads((tmp_path/'inputs/context_full.json').read_text())==context
    assert restored==list(records.values())
    assert len(json.dumps(result,ensure_ascii=False))<1000
    assert 'market_context' in selection_shape('HOTSPOT',5)
    assert 'market_context' not in selection_shape('HOTSPOT',4)
    company = selection_shape('COMPANY', 5)
    assert company.pop('company_screening')[0]['excluded']
    assert company['candidates'][0].pop('event_watch')['demand_signal']
    assert company == selection_shape('COMPANY', 4)


def test_holding_handoff_retains_referenced_policy_commentary_and_us_context():
    from src.research.evidence_scope import filter_evidence_records
    records = [dict(id=kind, kind=kind, data_identity='real', published_at=NOW.isoformat(),
                    available_at=NOW.isoformat(), **({'symbol':'SPX'} if kind=='overseas_market' else {}))
               for kind in ('policy','commentary','overseas_market')]
    assert filter_evidence_records(records, '000001.SZ', NOW.isoformat()) == records
    future=dict(records[0], available_at=(NOW+timedelta(hours=1)).isoformat())
    assert filter_evidence_records([future], '000001.SZ', NOW.isoformat()) == []


def test_later_roles_get_referenced_evidence_without_losing_complete_archive(tmp_path):
    from src.research.selection_input_package import write_input_package
    catalog={'used':{'id':'used','content':'真实正文'},'unused':{'id':'unused','content':'其他原文'}}
    context={'research_timing':{'mode':'live'},'hotspots':[{'evidence_ids':['used']}],
             'news':list(catalog.values())}
    result=write_input_package(tmp_path,context,catalog,role='INDUSTRY')
    assert result['evidence_count']==1
    assert result['full_evidence_count']==2
    manifest=json.loads((tmp_path/result['input_manifest']).read_text())
    assert json.loads((tmp_path/manifest['evidence_index']['$ref']).read_text()) == [catalog['used']]
    original=json.loads((tmp_path/'inputs/context_full.json').read_text())
    assert len(original['news'])==2


def test_long_scalar_and_long_object_key_are_lossless_and_bounded(tmp_path):
    from src.research.selection_input_package import _TreeWriter
    writer=_TreeWriter(tmp_path,256)
    value={'丰'*200:'丰'*10000, 'other':['value', {'nested':'长'*300}]}
    ref=writer.write(value,'test')
    def resolve(node):
        if isinstance(node,dict):
            if '$ref' in node:return resolve(json.loads((tmp_path/node['$ref']).read_text()))
            if 'text_parts' in node:return ''.join(resolve(node['text_parts']))
            if 'join' in node:
                entries=[item for part in node['parts'] for item in resolve(part)]
                return dict(entries) if node['join']=='object' else entries
            return {k:resolve(v) for k,v in node.items()}
        if isinstance(node,list):return [resolve(v) for v in node]
        return node
    assert resolve(ref)==value
    assert max(record['bytes'] for record in writer.files)<=256


def test_v5_history_is_available_locally_and_cannot_be_promoted_to_new_source():
    from src.research.selection_evidence import base_catalog
    data=snapshot();data['attention_version']=5
    old={'id':'history:1','original_evidence_id':'news:1','historical':True,'kind':'news',
         'data_identity':'real','content':'历史原文','published_at':'2026-11-19T10:00:00+08:00'}
    data['historical_evidence']=[old];data['evidence_ids'].append(old['id'])
    catalog=base_catalog(data)
    assert catalog[old['id']]['content']=='历史原文'
    assert catalog['news:1']['content']=='下游新增订单'
    data['evidence_ids'].append('missing:1')
    with pytest.raises(ValueError,match='原始记录'):base_catalog(data)


def test_historical_company_evidence_keeps_original_api_and_company_scope():
    from src.research.selection_evidence import historical_source_records
    old={'id':'history:company','historical':True,'ok':True,'data_identity':'real',
         'api':'stock_company','params':{'ts_code':'000001.SZ'},'available_at':NOW.isoformat()}
    assert list(historical_source_records({'historical_evidence':[old]}))==[old]
