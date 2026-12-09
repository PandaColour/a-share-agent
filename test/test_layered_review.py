from copy import deepcopy
import pytest
from src.research.review_scope import filter_review_feedback, validate_lesson_scope, weekly_focus


def lesson(level,symbols=(),hotspots=()):
    return dict(level=level,symbols=list(symbols),hotspots=list(hotspots),topic=level,evidence_ids=['history:000001.SZ:a'])


def test_feedback_scope_does_not_leak_other_stocks_or_unscoped_records():
    rows=[lesson('STOCK',['000001.SZ']),lesson('STOCK',['000002.SZ']),lesson('HOTSPOT',[],['算力建设']),lesson('HOTSPOT',[],['电池']),lesson('GENERAL'),{'topic':'旧经验'}]
    feedback={'status':'AVAILABLE','summary':'包括其他个股的总结','lesson_registry':deepcopy(rows),'lessons':rows,'pending_lessons':rows,'expired_lessons':rows,'retired_lessons':rows}
    selected=filter_review_feedback(feedback,symbols=['000001.SZ'],hotspots=['算力建设'])
    for key in ('lessons','pending_lessons','expired_lessons','retired_lessons','lesson_registry'):
        assert selected[key]==[rows[0],rows[2],rows[4]]
    assert selected.get('summary')!='包括其他个股的总结'
    assert len(feedback['lessons'])==6
    assert filter_review_feedback(feedback)['lessons']==[rows[4]]


def test_active_legacy_lesson_routes_only_to_supported_stocks_without_rewriting():
    row = dict(id='legacy', level='UNSCOPED', status='ACTIVE', symbols=[], hotspots=[],
               topic='口径核验', original={'topic':'口径核验'},
               evidence_ids=['history:000001.SZ:original'],
               history=[{'status':'ACTIVE', 'evidence_ids':['history:000002.SZ:confirmation']}])
    feedback = dict(lessons=[row], lesson_registry=[row])
    before = deepcopy(feedback)
    for symbol in ('000001.SZ','000002.SZ'):
        selected = filter_review_feedback(feedback, symbols=[symbol])
        assert [r['id'] for r in selected['lessons']] == ['legacy']
        assert selected['lessons'][0]['level'] == 'UNSCOPED'
        assert selected['lessons'][0]['original'] == row['original']
        assert selected['lessons'][0]['routing_scope']['symbols'] == ['000001.SZ','000002.SZ']
        assert selected['lessons'][0] == selected['lesson_registry'][0]
    assert filter_review_feedback(feedback, symbols=['000003.SZ'])['lessons'] == []
    assert filter_review_feedback(feedback, hotspots=['口径核验'])['lessons'] == []
    assert filter_review_feedback(feedback)['lessons'] == []
    assert feedback == before


@pytest.mark.parametrize('status', ['PENDING','EXPIRED','INVALID','SUPERSEDED'])
def test_legacy_routing_never_revives_inactive_lesson(status):
    row = dict(level='UNSCOPED', status=status, evidence_ids=['history:000001.SZ:original'],
               history=[{'status':'ACTIVE','evidence_ids':['history:000002.SZ:confirmation']}])
    result = filter_review_feedback({'lessons':[row], 'lesson_registry':[row]}, symbols=['000002.SZ'])
    assert result['lessons'] == result['lesson_registry'] == []


def test_new_review_cannot_activate_unscoped_legacy_lesson():
    from src.research.review_scope import validate_layered_result
    ref = 'history:000001.SZ:new'
    old = dict(id='legacy', level='UNSCOPED', status='PENDING', evidence_ids=[])
    context = dict(focus_evidence_ids=[ref], evidence_ids=[ref], focus_symbols=['000001.SZ'],
                   hotspot_groups={}, review_feedback={'lesson_registry':[old]})
    payload = dict(lessons=[], stock_reviews=[dict(symbol='000001.SZ',summary='复核',evidence_ids=[ref])],hotspot_reviews=[])
    update = dict(lesson_id='legacy',status='ACTIVE',reason='新增证据',evidence_ids=[ref])
    with pytest.raises(ValueError, match='未分层'):
        validate_layered_result(payload, context, [update])


def test_scope_cannot_claim_unrelated_stock_or_hotspot():
    context={'stocks':{'000001.SZ':{}},'hotspot_groups':{'算力建设':{'symbols':['000001.SZ']}}}
    validate_lesson_scope(lesson('STOCK',['000001.SZ']),context)
    with pytest.raises(ValueError):validate_lesson_scope(lesson('STOCK',['000002.SZ']),context)
    with pytest.raises(ValueError):validate_lesson_scope(lesson('HOTSPOT',[],['电池']),context)
    with pytest.raises(ValueError):validate_lesson_scope(lesson('STOCK',[]),context)


def test_weekly_focus_does_not_rescore_old_maturity_and_includes_closed_cycle():
    evaluations=[{'id':'old','history_id':'h1','symbol':'000001.SZ','status':'MATURED','due_date':'2026-11-20','generated_at':'2026-11-13T10:00:00+08:00'},
        {'id':'due','history_id':'h2','symbol':'000002.SZ','status':'MATURED','due_date':'2026-11-27','generated_at':'2026-11-20T10:00:00+08:00'},
        {'id':'pending','history_id':'h3','symbol':'000003.SZ','status':'PENDING','due_date':'2026-12-03','generated_at':'2026-11-26T10:00:00+08:00'}]
    context={'cutoff':'2026-11-27T18:00:00+08:00','stocks':{'000001.SZ':{'history':{'previous_reports':[{'id':'h1','generated_at':'2026-11-13T10:00:00+08:00'}]}},'000002.SZ':{'history':{'previous_reports':[]}}},'evaluations':evaluations}
    weekly_focus(context,previous_evaluations=[])
    assert context['review_window']['start']=='2026-11-23'
    assert set(context['focus_evidence_ids'])=={'due','h2','pending','h3'}
    assert context['evaluations'][0]['review_role']=='BACKGROUND'
    assert context['evaluations'][1]['review_role']=='DUE_THIS_WEEK'
    assert context['evaluations'][2]['review_role']=='NEW_THIS_WEEK'


def test_cleaned_or_retired_stock_keeps_forecast_evidence(tmp_path):
    import json
    from src.research.review_history import capture_review_histories
    from src.research.pool_retirement import retire_inactive_stocks
    from test_weekend_review import seed_history
    source=seed_history(tmp_path)
    pool=json.loads((tmp_path/'hold_stock.json').read_text())
    pool['hold_stocks'][0]['first_selected_at']='2026-09-01'
    (tmp_path/'hold_stock.json').write_text(json.dumps(pool))
    initial=capture_review_histories(tmp_path,'2026-11-10T18:00:00+08:00')
    assert len(initial['000001.SZ']['history']['previous_reports'])==1
    retire_inactive_stocks(tmp_path,'2026-11-10T18:00:00+08:00')
    source.unlink()
    restored=capture_review_histories(tmp_path,'2026-11-11T18:00:00+08:00')
    history=restored['000001.SZ']['history']
    assert len(history['previous_reports'])==1
    assert history['previous_reports'][0]['generated_at']=='2026-11-02T19:00:00+08:00'
    assert history['previous_reports'][0]['week']['predicted_return_pct']==3
    assert restored['000001.SZ']['pool_status']=='retired'


def test_same_case_cannot_be_republished_as_new_lesson_and_general_needs_multiple_stocks():
    from src.research.weekend_review import validate_review_lessons
    refs=['history:000001.SZ:old','history:000001.SZ:new','history:000002.SZ:new']
    base=dict(topic='旧趋势',observation='偏差',adjustment='核验',verification='等待证据',applicability='适用场景',level='GENERAL',symbols=[],hotspots=[],evidence_ids=[refs[0]])
    old=dict(base,id='lesson-one',status='PENDING',history=[{'evidence_ids':[refs[0]]}])
    context=dict(scope_version=2,evidence_ids=refs,focus_evidence_ids=refs[1:],focus_symbols=['000001.SZ','000002.SZ'],
        stocks={'000001.SZ':{},'000002.SZ':{}},hotspot_groups={},review_feedback={'lesson_registry':[old]})
    payload=dict(summary='本周核验',lessons=[],lesson_updates=[dict(lesson_id='lesson-one',status='ACTIVE',reason='后续支持',evidence_ids=[refs[1]])],
        stock_reviews=[dict(symbol=s,summary='本股变化',evidence_ids=[r]) for s,r in zip(context['focus_symbols'],refs[1:])],hotspot_reviews=[])
    with pytest.raises(ValueError,match='两只股票'):validate_review_lessons(payload,context)
    payload['lesson_updates'][0]['evidence_ids']=refs[1:]
    assert validate_review_lessons(payload,context)['lesson_updates'][0]['status']=='ACTIVE'
    payload.update(lesson_updates=[],lessons=[dict(base,evidence_ids=refs[1:])])
    with pytest.raises(ValueError,match='相同层级'):validate_review_lessons(payload,context)


def test_sold_stock_is_reviewed_at_maturity_without_reentering_pool(tmp_path):
    import json
    from test_weekend_review import seed_history,PricePort,Runtime,args
    from src.research.weekend_review import run_weekend_review
    seed_history(tmp_path)
    path=tmp_path/'hold_stock.json';pool=json.loads(path.read_text())
    pool['hold_stocks'][0].update(buy_flag='sell',sold_at='2026-11-06T10:00:00+08:00')
    path.write_text(json.dumps(pool));original=path.read_bytes()
    result=run_weekend_review(args(tmp_path),price_port=PricePort(),runtime=Runtime())
    assert result['ok'] and result['metrics']['matured_count']==1
    assert result['history']['000001.SZ']['pool_status']=='sell'
    assert path.read_bytes()==original


def test_new_admission_cycles_keep_their_own_history(tmp_path):
    import json
    from test_weekend_review import seed_history
    from src.research.review_history import capture_review_histories
    source=seed_history(tmp_path)
    old=json.loads((tmp_path/'hold_stock.json').read_text())['hold_stocks'][0]
    new=dict(old,first_selected_at='2026-11-06T10:00:00+08:00',tracking_history=[dict(old,buy_flag='sell')])
    (tmp_path/'hold_stock.json').write_text(json.dumps({'hold_stocks':[new]}))
    report=json.loads(source.read_text());report.update(task_id='new-cycle',generated_at='2026-11-09T19:00:00+08:00',as_of='2026-11-09')
    (source.parent/'2026-11-09.json').write_text(json.dumps(report))
    result=capture_review_histories(tmp_path,'2026-11-10T18:00:00+08:00')['000001.SZ']['history']
    assert len(result['cycles'])==2 and len(result['previous_reports'])==2
    assert result['previous_reports'][0]['cycle_id']!=result['previous_reports'][1]['cycle_id']
    assert result['cycles'][0]['entered_at']=='2026-11-02T09:00:00+08:00'


def test_next_week_reuses_settled_evidence_without_refetching_old_stock(tmp_path):
    from test_weekend_review import seed_history,PricePort,Runtime,args
    from src.research.weekend_review import run_weekend_review
    seed_history(tmp_path)
    first=run_weekend_review(args(tmp_path),price_port=PricePort(),runtime=Runtime())
    assert first['ok']
    class NoFetch:
        def __init__(self):self.client=self
        def query(self,*args):raise AssertionError('old settled calendar fetched again')
        def get_bars(self,*args):raise AssertionError('old settled price fetched again')
    options=args(tmp_path);options.as_of='2026-11-17T18:00:00+08:00'
    runtime=Runtime()
    result=run_weekend_review(options,price_port=NoFetch(),runtime=runtime)
    assert result['ok'] and not runtime.calls
    assert result['metrics']['matured_count']==0 and result['historical_metrics']['matured_count']==1
    assert result['evaluations'][0]['review_role']=='BACKGROUND'
    assert result['evaluations'][0]['due_date']=='2026-11-09'


def test_selection_feedback_is_relevant_to_each_stage(tmp_path):
    import json
    from types import SimpleNamespace
    from test_industrial_selection import snapshot,payloads,financial_fixture
    from src.research.market_selection import MarketSelectionAgents
    outputs=payloads();calls=[]
    rows=[lesson('GENERAL'),lesson('HOTSPOT',[],['终端扩产']),lesson('HOTSPOT',[],['其他']),lesson('STOCK',['000001.SZ']),lesson('STOCK',['000002.SZ'])]
    rows.append(dict(id='legacy', level='UNSCOPED', status='ACTIVE',
                     evidence_ids=['history:000001.SZ:confirmed'], topic='旧经验'))
    def execute(task, *, message):
        from pathlib import Path
        context=json.loads((Path(task.output_dir)/'inputs/context.json').read_text())
        picked=context['review_feedback']['lessons']
        expected={'HOTSPOT':[rows[0]],'INDUSTRY':rows[:2],'COMPANY':rows[:2],'SKEPTIC':[rows[0],rows[1],rows[3],rows[5]]}[task.role]
        assert [{k:v for k,v in row.items() if k != 'routing_scope'} for row in picked]==expected
        calls.append(task.role)
        return SimpleNamespace(status=SimpleNamespace(value='SUCCESS'),payload=outputs[task.role])
    agents=MarketSelectionAgents(tmp_path,settings={'default_backend':'dsh','role_backends':{}},
        runtime=SimpleNamespace(execute=execute),review_feedback={'status':'AVAILABLE','lessons':rows},financial_collector=financial_fixture)
    agents.select(snapshot())
    assert len(calls)==4


def test_hotspots_follow_forecast_cycle_not_latest_admission():
    from src.research.review_scope import focus_hotspot_groups, validate_hotspot_evidence
    symbol='000001.SZ'
    old='history:000001.SZ:old';new='history:000001.SZ:new'
    context={'focus_symbols':[symbol],'focus_evidence_ids':[old,new],'evaluations':[],
        'stocks':{symbol:{'hotspots':['旧热点','新热点'],'history':{
            'cycles':[{'cycle_id':'a','hotspots':['旧热点']},{'cycle_id':'b','hotspots':['新热点']}],
            'previous_reports':[{'id':old,'cycle_id':'a'},{'id':new,'cycle_id':'b'}]}}}}
    context['hotspot_groups']=focus_hotspot_groups(context)
    assert context['hotspot_groups']['旧热点']['evidence_ids']==[old]
    validate_hotspot_evidence(['旧热点'],[old],context)
    with pytest.raises(ValueError,match='入池周期'):
        validate_hotspot_evidence(['新热点'],[old],context)
