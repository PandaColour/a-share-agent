from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import json
import pytest

TZ = ZoneInfo('Asia/Shanghai')
def at(value):
    return datetime.fromisoformat('2026-11-27T' + value).replace(tzinfo=TZ)


def test_monitor_slots_exclude_lunch_and_after_close():
    from src.research.intraday_state import monitor_slot
    assert monitor_slot(at('09:29:59')) is None
    assert monitor_slot(at('09:35:12')).strftime('%H:%M') == '09:35'
    assert monitor_slot(at('11:30:12')).strftime('%H:%M') == '11:30'
    assert monitor_slot(at('11:31:00')) is None
    assert monitor_slot(at('12:50:00')) is None
    assert monitor_slot(at('13:05:12')).strftime('%H:%M') == '13:05'
    assert monitor_slot(at('15:00:12')).strftime('%H:%M') == '15:00'
    assert monitor_slot(at('15:01:00')) is None


def test_pool_filters_and_episode_changes():
    from src.research.intraday_state import active_stocks, episode_key
    rows = [{'symbol': f'00000{i}.SZ', 'buy_flag': flag} for i, flag in enumerate(['', 'watch', 'buy', 'sell'])]
    assert len(active_stocks(rows)) == 2
    a = rows[1] | {'watch_started_at': '2026-11-26T10:00:00+08:00'}
    assert episode_key(a) != episode_key(a | {'watch_started_at': '2026-11-27T10:00:00+08:00'})


def test_quote_rejects_forming_stale_and_invalid_bars():
    from src.research.intraday_state import validate_bar
    row = dict(ts_code='000977.SZ', time='2026-11-27 10:00:00', open=10, close=11, high=11, low=9, vol=100, amount=1000)
    assert validate_bar(row, '000977.SZ', at('10:00:00'), at('10:00:12'))['close'] == 11
    for update in ({'time':'2026-11-27 10:05:00'}, {'time':'2026-11-26 15:00:00'}, {'close':float('nan')}, {'high':9}):
        with pytest.raises(ValueError):
            validate_bar(row | update, '000977.SZ', at('10:00:00'), at('10:00:12'))


def test_completed_snapshots_frozen_and_previous_success_survives_error(tmp_path):
    from src.research.intraday_state import MonitorStore
    store = MonitorStore(tmp_path)
    first = store.publish_feed('news', [{'id':'n1','title':'订单'}], [], at('10:00:00'))
    frozen = store.feeds(at('10:00:01'))
    store.publish_feed('news', [{'id':'n2'}], [], at('10:00:02'))
    assert frozen['news']['items'][0]['id'] == 'n1'
    assert store.feeds(at('10:00:01'))['news']['snapshot_id'] == first['snapshot_id']
    store.publish_feed('news', [], [{'status':'unavailable'}], at('10:00:03'), error='unavailable')
    assert store.feeds(at('10:00:04'))['news']['items'][0]['id'] == 'n2'
    assert store.feeds(at('10:00:04'))['news']['last_error'] == 'unavailable'


def test_monitor_output_is_evidence_bound():
    from src.research.intraday_state import validate_decision
    value = {'label':'上升买入','reason':'低位后放量回升', 'evidence_ids':['quote:000977.SZ:10:00'], 'change':'转强'}
    assert validate_decision(value, {'quote:000977.SZ:10:00'}) == value
    for update in ({'label':'买买买'}, {'reason':''}, {'evidence_ids':['fake']}, {'evidence_ids':[]}):
        with pytest.raises(ValueError):
            validate_decision(value | update, {'quote:000977.SZ:10:00'})


def test_prompt_audit_fixed_rules_dynamic_input():
    from src.agents.prompt_audit import prompt_audit
    a = prompt_audit('MONITOR', '新闻 A', '完整输入 A', '')
    b = prompt_audit('MONITOR', '新闻 B', '完整输入 B', '')
    assert a['template_bundle_sha256'] == b['template_bundle_sha256']
    assert a['message_sha256'] != b['message_sha256']
    assert a['staged_prompt_sha256'] != b['staged_prompt_sha256']
    assert 'monitor.md' in a['templates']


def test_calendar_cached_once_and_closed_day_does_not_fetch_suspensions(tmp_path):
    from src.research.intraday_service import IntradayService
    class Client:
        def __init__(self): self.calls=[]
        def query(self, api, params, fields):
            self.calls.append(api)
            return [{'cal_date':params.get('start_date'), 'is_open': 0}]
    client=Client()
    service=IntradayService(tmp_path, client=client, clock=lambda:at('10:00:00'))
    assert service.calendar()['is_open'] is False
    assert service.calendar()['is_open'] is False
    assert client.calls == ['trade_cal']


def test_calendar_failure_not_treated_as_closed(tmp_path):
    from src.research.intraday_service import IntradayService
    class Client:
        def query(self,*args): return []
    service=IntradayService(tmp_path, client=Client(), clock=lambda:at('10:00:00'))
    with pytest.raises(ValueError): service.calendar()


def test_concurrent_stock_dedup_and_sell_during_analysis(tmp_path):
    from src.research.intraday_service import IntradayService
    from src.research.intraday_state import write_json
    from src.research.contracts.task import AgentResult
    import threading
    entered=threading.Event();release=threading.Event()
    stock={'symbol':'000977.SZ','name':'浪潮信息','buy_flag':'watch'}
    write_json(tmp_path/'hold_stock.json', {'hold_stocks':[stock]})
    class Runtime:
        def execute(self, task, *, message):
            entered.set();release.wait(3)
            data=json.loads(message.split('## 本轮输入\n')[1])
            return AgentResult(task_id=task.task_id,status='SUCCESS',as_of=task.as_of,payload={
                'label':'下跌等待','reason':'等待确认','change':'首次基线', 'evidence_ids':[data['quote']['id']]})
        def cancel(self,task_id): release.set()
    service=IntradayService(tmp_path, client=object(), runtime_factory=Runtime, clock=lambda:at('10:00:12'))
    bar={'symbol':'000977.SZ','id':'q1','time':at('10:00:00').isoformat(),'close':10,'vol':100}
    args=(stock,bar,{}, {'default_backend':'codex','role_backends':{}})
    worker=threading.Thread(target=service.analyze_stock,args=args);worker.start()
    assert entered.wait(2)
    assert service.analyze_stock(*args) is None
    write_json(tmp_path/'hold_stock.json', {'hold_stocks':[stock|{'buy_flag':'sell'}]})
    release.set();worker.join(3)
    assert not (tmp_path/'盯盘/latest/000977.SZ.json').exists()


def test_social_baseline_and_stable_dedup():
    from src.research.intraday_feeds import social_changes, deduplicate
    rows=[{'source':'weibo','keyword':'算力','rank':2,'heat':100,'id':'a'}]
    assert social_changes(rows, [])['baseline_only']
    changed=social_changes([rows[0]|{'rank':1,'heat':140,'id':'b'}],rows)
    assert changed['comparisons'][0]['heat_change'] == 40
    assert len(deduplicate([{'id':'a','title':'订单增长','content':'订单增长'}, {'id':'b','title':'订单增长','content':'订单增长'}])) == 1


def test_daily_halt_and_timed_resumption():
    from src.research.intraday_state import is_suspended
    halt={'ts_code':'000977.SZ','suspend_type':'S','suspend_timing':None}
    assert is_suspended('000977.SZ', [halt], at('10:00:00'))
    timed=halt|{'suspend_timing':'09:30-10:30'}
    assert is_suspended('000977.SZ',[timed],at('10:00:00'))
    assert not is_suspended('000977.SZ',[timed],at('10:35:00'))


def test_missing_feed_is_explicit_and_prior_report_kept(tmp_path):
    from src.research.intraday_service import IntradayService
    service=IntradayService(tmp_path,client=object(),clock=lambda:at('10:00:12'))
    stock={'symbol':'000977.SZ','buy_flag':'watch','selection_reason':'原始理由'}
    bar={'symbol':stock['symbol'],'time':at('10:00:00').isoformat(),'id':'q1'}
    context=service._context(stock,bar,{},tmp_path/'task',at('10:00:12'))
    assert context['coverage']['news'].get('status') == 'unavailable'
    assert context['coverage']['social'].get('status') == 'unavailable'
    assert (tmp_path/'task/inputs/pool_entry.json').exists()


def test_feed_marks_only_new_items_after_consumed_snapshot(tmp_path):
    from src.research.intraday_service import IntradayService
    from src.research.intraday_state import episode_key
    service=IntradayService(tmp_path,client=object(),clock=lambda:at('10:00:12'))
    stock={'symbol':'000977.SZ','name':'浪潮信息','buy_flag':'watch'}
    service.store.publish_result({'symbol':stock['symbol'],'episode':episode_key(stock),'as_of':at('09:55:00').isoformat(),
                                  'seen_event_ids':['n1'], 'status':'success'})
    feed={'snapshot_id':'news1','completed_at':at('10:00:00').isoformat(),'items':[
        {'id':'n1','data_identity':'real','title':'浪潮信息旧消息', 'published_at':at('09:50:00').isoformat(), 'available_at':at('09:50:00').isoformat()}, {'id':'n2','data_identity':'real','title':'浪潮信息新消息', 'published_at':at('09:59:00').isoformat(), 'available_at':at('09:59:00').isoformat()}]}
    context=service._context(stock,{'id':'q1','time':at('10:00:00').isoformat()}, {'news':feed},tmp_path/'task',at('10:00:12'))
    assert [r['id'] for r in context['events']['news'] if r['new_since_previous_monitor']] == ['n2']


def test_partial_source_failure_is_degraded(tmp_path):
    from src.research.intraday_service import IntradayService
    service=IntradayService(tmp_path,client=object())
    stock={'symbol':'000977.SZ','buy_flag':'watch'}
    feed={'snapshot_id':'n','completed_at':at('10:00:00').isoformat(),'items':[],
          'sources':[{'source':'one','status':'ok'},{'source':'two','status':'unavailable'}]}
    context=service._context(stock,{'id':'q','time':at('10:00:00').isoformat()}, {'news':feed},tmp_path/'task',at('10:00:12'))
    assert context['coverage']['news']['status'] == 'degraded'


def test_opening_boundary_waits_for_complete_bar(tmp_path):
    from src.research.intraday_service import IntradayService
    from src.research.intraday_state import write_json
    class Client:
        def query(self, *args): raise AssertionError('no five-minute bar at session opening')
    service=IntradayService(tmp_path,client=Client(),clock=lambda:at('09:30:12'))
    service._calendar={'date':'2026-11-27','is_open':True,'suspensions':[]}
    write_json(tmp_path/'hold_stock.json',{'hold_stocks':[{'symbol':'000977.SZ','buy_flag':'watch'}]})
    results=service.monitor({'default_backend':'dsh','role_backends':{}})
    assert results[0]['status'] == 'unavailable'
    assert '完整' in results[0]['message']


def test_service_initialization_does_not_load_credentials_on_ui_thread(tmp_path, monkeypatch):
    import src.research.intraday_service as module
    def unavailable(): raise ValueError('配置暂不可用')
    monkeypatch.setattr(module, 'TushareResearchClient', unavailable)
    service=module.IntradayService(tmp_path)
    with pytest.raises(ValueError, match='配置暂不可用'):
        service.calendar()


def test_prior_bars_are_citable_but_future_bars_are_not(tmp_path):
    from src.research.intraday_service import IntradayService
    from src.research.intraday_state import write_json, validate_decision
    service=IntradayService(tmp_path,client=object())
    stock={'symbol':'000977.SZ','buy_flag':'watch'}
    old={'id':'old','time':at('09:55:00').isoformat()}
    current={'id':'now','time':at('10:00:00').isoformat()}
    future={'id':'future','time':at('10:05:00').isoformat()}
    write_json(service.store.root/'2026-11-27/000977.SZ/bars.json',[old,future])
    context=service._context(stock,current,{},tmp_path/'task',at('10:00:12'))
    assert 'old' in context['evidence_ids']
    assert 'future' not in context['evidence_ids']
    assert all(b['id'] != 'future' for b in context['bars'])
    assert validate_decision({'label':'下跌等待','reason':'较上一根走弱','change':'回落','evidence_ids':['old','now']},set(context['evidence_ids']))
