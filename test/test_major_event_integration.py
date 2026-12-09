"""Cross-stage evidence handoff and no invention of company business facts."""
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import patch
import pytest

AS_OF = '2026-12-04T11:30:00+08:00'
NEWS = dict(id='news:hearing', kind='news', data_identity='real', source='sina_7x24',
    title='黄仁勋出席美国参议院听证会，回应AI芯片出口管制',
    content='英伟达CEO黄仁勋出席参议院银行委员会公开听证会，回应芯片出口管制与人工智能供应链风险。',
    published_at='2026-12-04T00:24:00+08:00', available_at='2026-12-04T08:38:00+08:00',
    url='https://example.com/hearing')
STOCK = dict(symbol='601138.SH', name='工业富联', business_model={
    'production':'AI服务器、GPU机柜和高速交换机', 'upstream':'GPU芯片、PCB、光模块',
    'downstream':'云计算服务商'}, evidence_ids=['company:601138.SH'])


def test_linked_news_enters_holding_input_without_becoming_company_filing():
    from src.research.event_context import attach_stock_events
    from src.research.evidence_scope import is_business_evidence
    stock = deepcopy(STOCK)
    attach_stock_events(stock, [NEWS], AS_OF)
    assert stock['major_events']
    assert NEWS['id'] in stock['evidence_ids']
    assert stock['major_event_evidence'][0]['id'] == NEWS['id']
    assert not is_business_evidence(stock['major_event_evidence'][0], stock['symbol'])
    assert 'symbol' not in stock['major_event_evidence'][0]


def test_holding_collector_retains_sector_news_without_company_name(tmp_path):
    from src.research.holding_inputs import HoldingEvidenceProvider
    client=SimpleNamespace(query=lambda *a,**k: [])
    def get(*a,**k): raise RuntimeError('offline social')
    with patch('src.research.market_news.MarketNewsProvider._news',return_value=[NEWS]):
        value=HoldingEvidenceProvider(client=client,http_get=get).collect(
            STOCK['symbol'], STOCK['name'], {'first_selected_at':'2026-12-01'}, AS_OF, tmp_path)
    assert NEWS['id'] in {x['id'] for x in value['market_event_records']}
    assert NEWS['id'] not in {x['id'] for x in value['records']}


def test_monitor_receives_linked_event_before_company_only_news_limit(tmp_path):
    from src.research.intraday_service import IntradayService
    from src.research.intraday_state import local_time
    service=IntradayService(tmp_path,client=object(),clock=lambda:local_time(AS_OF))
    stock=deepcopy(STOCK)|{'buy_flag':'watch'}
    feed={'snapshot_id':'feed1','completed_at':AS_OF,'items':[NEWS]}
    bar={'symbol':stock['symbol'],'time':AS_OF,'close':42.90,'id':'q1','vol':100}
    context=service._context(stock,bar,{'news':feed},tmp_path/'task',local_time(AS_OF))
    assert context['major_events']
    assert NEWS['id'] in context['evidence_ids']
    assert NEWS['id'] in {x['id'] for x in context['events']['news']}
    assert 'monitor_quality' in context


@pytest.mark.parametrize('time_key', ['available_at', 'observed_at', 'published_at'])
def test_future_industry_event_not_passed_to_monitor(tmp_path, time_key):
    from src.research.intraday_service import IntradayService
    from src.research.intraday_state import local_time
    service=IntradayService(tmp_path,client=object(),clock=lambda:local_time(AS_OF))
    stock=deepcopy(STOCK)|{'buy_flag':'watch'}
    feed={'snapshot_id':'feed1','completed_at':AS_OF,'items':[NEWS|{'title':'工业富联 AI服务器重大事件', time_key:'2026-12-04T12:00:00+08:00'}]}
    context=service._context(stock,{'id':'q1','time':AS_OF,'close':42.9}, {'news':feed},tmp_path/'task',local_time(AS_OF))
    assert context['major_events'] == []
    assert NEWS['id'] not in context['evidence_ids']


def test_selection_cannot_silently_ignore_major_event(tmp_path):
    from src.research.market_selection import MarketSelectionAgents
    snapshot={'snapshot_id':'s','as_of':AS_OF,'attention_version':4,'universe':[]}
    class Runtime:
        def execute(self,*a,**k):return SimpleNamespace(status=SimpleNamespace(value='SUCCESS'),payload={'market_summary':'omits event'})
    agent=MarketSelectionAgents(tmp_path,settings={'default_backend':'dsh','role_backends':{}},runtime=Runtime())
    agent._evidence_cutoff=AS_OF
    agent._live_research=False
    context={'major_events':[{'event_id':'e1','evidence_ids':[NEWS['id']]}]}
    with patch('src.research.market_selection.load_app_config',return_value={'agent_max_retries':0}):
        with pytest.raises(ValueError,match='event_assessments|事件'):
            agent._validated_stage('HOTSPOT',snapshot,context,{NEWS['id']:NEWS},lambda p:p)


def test_failed_monitor_preserves_last_valid_after_repeated_failures(tmp_path, monkeypatch):
    from src.research.intraday_service import IntradayService
    from src.research.intraday_state import episode_key, local_time
    from src.qt.intraday_view import decision_text
    stock=deepcopy(STOCK)|{'buy_flag':'watch'}
    service=IntradayService(tmp_path,client=object(),clock=lambda:local_time(AS_OF))
    monkeypatch.setattr(service,'_still_active',lambda s:True)
    good={'symbol':stock['symbol'],'episode':episode_key(stock),'status':'success','as_of':AS_OF,
          'completed_at':AS_OF,'quote':{'id':'q','close':42.9,'time':AS_OF},
          'decision':{'label':'高点卖出','reason':'原风险未解除','change':'保持'}}
    service.store.publish_result(good)
    for _ in range(10):
        failed=service._status(stock,local_time(AS_OF),'本轮校验未通过')
    label,detail,price=decision_text(failed,AS_OF)
    assert '高点卖出' in label and '本轮未完成，沿用上次结果' in label
    assert '2026-12-04 11:30:00' in label
    assert '本轮校验未通过' in detail and '原风险未解除' in detail
    assert '42.90' in price
    assert failed['status']=='unavailable'


def test_monitor_previous_day_signal_does_not_skip_new_day_confirmation(tmp_path):
    from src.research.intraday_service import IntradayService
    from src.research.intraday_state import episode_key, local_time
    stock=deepcopy(STOCK)|{'buy_flag':'watch'}
    service=IntradayService(tmp_path,client=object())
    service.store.publish_result({'symbol':stock['symbol'],'episode':episode_key(stock),'status':'success',
        'as_of':'2026-12-03T15:00:00+08:00','quote':{'time':'2026-12-03T15:00:00+08:00'},
        'decision':{'label':'上升买入'}})
    context=service._context(stock,{'id':'q','time':AS_OF,'close':42.9},{},tmp_path/'task',local_time(AS_OF))
    assert context['monitor_quality']['previous_label'] is None


def test_monitor_repairs_invalid_event_coverage_with_same_evidence_files(tmp_path):
    from src.research.intraday_service import IntradayService
    from src.research.contracts.task import AgentTask
    from src.research.major_events import build_major_events
    from src.research.intraday_state import write_json
    service=IntradayService(tmp_path,client=object())
    work=tmp_path/'task';write_json(work/'inputs/activity.json',{'id':'activity:test'})
    events=build_major_events([NEWS],AS_OF)
    context={'symbol':'601138.SH','quote':{'id':'q','time':AS_OF,'close':42.9},
             'bars':[],'evidence_ids':['q',NEWS['id']],'major_events':events}
    value={'label':'下跌等待','reason':'待观察','change':'暂无确认','evidence_ids':['q',NEWS['id']]}
    class Runtime:
        calls=[]
        def execute(self,task,**kwargs):
            self.calls.append(task)
            payload=deepcopy(value)
            if len(self.calls)==2:
                assert (Path(task.output_dir)/'inputs/activity.json').exists()
                payload['event_assessments']=[{'event_id':events[0]['event_id'],'status':'uncertain',
                    'reason':'有服务器业务关联，订单影响尚未披露','evidence_ids':[NEWS['id']]}]
            return SimpleNamespace(status=SimpleNamespace(value='SUCCESS'),payload=payload)
    from pathlib import Path
    runtime=Runtime()
    task=AgentTask(task_id='test-monitor',role='MONITOR',as_of=AS_OF,snapshot_id='s',
                   stock_code='601138.SH',output_dir=str(work),agent_type='dsh')
    result=service._execute_monitor(runtime,task,context)
    assert len(runtime.calls)==2
    assert result['event_assessments'][0]['status']=='uncertain'
    assert runtime.calls[0].task_id!=runtime.calls[1].task_id


def test_late_completed_previous_judgment_not_visible_at_earlier_cutoff(tmp_path):
    from src.research.intraday_service import IntradayService
    from src.research.intraday_state import episode_key, local_time
    stock=deepcopy(STOCK)|{'buy_flag':'watch'}
    service=IntradayService(tmp_path,client=object())
    service.store.publish_result({'symbol':stock['symbol'],'episode':episode_key(stock),'status':'success',
        'as_of':'2026-12-04T11:25:00+08:00', 'completed_at':'2026-12-04T11:35:00+08:00',
        'quote':{'time':'2026-12-04T11:25:00+08:00'},'decision':{'label':'上升买入'}})
    context=service._context(stock,{'id':'q','time':AS_OF,'close':42.9},{},tmp_path/'task',local_time(AS_OF))
    assert context['monitor_quality']['previous_label'] is None


def test_cancel_then_resume_cannot_revive_old_monitor_attempt(tmp_path):
    from src.research.intraday_service import IntradayService
    from src.research.contracts.task import AgentTask
    service=IntradayService(tmp_path,client=object())
    class Runtime:
        calls=0
        def execute(self,task,**kwargs):
            self.calls+=1
            service.cancel(); service.resume()
            return SimpleNamespace(status=SimpleNamespace(value='SUCCESS'),payload={})
    runtime=Runtime()
    task=AgentTask(task_id='test-cancel',role='MONITOR',as_of=AS_OF,snapshot_id='s',
                   stock_code='601138.SH',output_dir=str(tmp_path/'task'),agent_type='dsh')
    with pytest.raises(ValueError,match='已取消'):
        service._execute_monitor(runtime,task,{'symbol':'601138.SH','evidence_ids':[]})
    assert runtime.calls==1
