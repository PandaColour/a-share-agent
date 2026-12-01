"""The real selection path must expose and enforce industrial reasoning."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from src.research.market_selection import MarketSelectionAgents


def model():
    return dict(production='生产设备', upstream='材料与零件', downstream='终端工厂', profit_model='订单交付确认收入')


def evidence():
    return [dict(id='company:1', api='stock_company', params={'ts_code':'000001.SZ'},
                 source='tushare', ok=True, data_identity='real',available_at='2026-11-19', rows=[{'ts_code':'000001.SZ','main_business':'设备'}]),
            dict(id='prices:1', api='daily', params={'ts_code':'000001.SZ'},
                 ok=True, data_identity='real', rows=[{'ts_code':'000001.SZ','trade_date':'20261119','close':10},
                                                     {'ts_code':'000001.SZ','trade_date':'20261120','close':9.8}])]


def snapshot():
    return dict(snapshot_id='real-fixture',as_of='2026-11-20',data_identity='real',
                market={'breadth':{'id':'market:1'}}, news=[{'id':'news:1','published_at':'2026-11-20T10:00:00+08:00','content':'下游新增订单'}],
                universe=[{'ts_code':'000001.SZ','name':'测试企业','industry':'设备','daily_quote':{'ts_code':'000001.SZ','trade_date':'20261120','close':9.8}}],
                evidence_ids=['market:1','news:1'])


def financial_fixture(candidates, catalog, directory, as_of):
    for row in candidates:
        symbol=row['symbol']
        catalog['finance:1']={'id':'finance:1','ok':True,'data_identity':'real','api':'fina_indicator',
            'params':{'ts_code':symbol},'available_at':'2026-10-31',
            'rows':[{'ts_code':symbol,'end_date':'20260930','ann_date':'20261030'}]}
        catalog['filing:1']={'id':'filing:1','ok':True,'data_identity':'real','api':'announcement_text',
            'params':{'ts_code':symbol},'available_at':'2026-10-31',
            'rows':[{'ts_code':symbol,'title':'2026年第三季度报告','text':'主营设备收入、毛利核验'}]}
        catalog['segment:1']=deepcopy(catalog['filing:1'])
        catalog['segment:1']['id']='segment:1'
        catalog['segment:1']['rows'][0]['title']='2026年半年度报告'
        row['financial_baseline']={'status':'AVAILABLE','latest_period':'20260930','segment_period':'20260630',
                                   'evidence_ids':['finance:1','filing:1']}


def payloads():
    refs=['market:1','news:1']
    hotspot=dict(id='h1',name='终端扩产',hotspot_type='CAPEX',demand_status='SUPPORTED',
                 attention={'summary':'新闻关注终端扩产','why_now':'新增扩产计划引发讨论',
                            'news_evidence_ids':['news:1'],'social_evidence_ids':[]},
                 heat_reason='真实扩产计划形成设备需求',business_model=model(),evidence_ids=refs,
                 observations=[dict(claim='扩产计划已披露',kind='FACT',evidence_ids=['news:1'])],missing_information=[])
    edge=dict(id='e1',from_node='customer',to_node='equipment',mechanism='扩产带来设备采购',
              transmission_days=[30,180],demand_elasticity={'value':None,'unit':'收入增速/需求增速','basis':'尚无量化证据','evidence_ids':[]},
              constraints=['预算与交付'],evidence_ids=['news:1'],confidence='medium',status='HYPOTHESIS',observables=['订单公告'])
    graph=dict(hotspot_id='h1',trigger_node_id='customer',nodes=[{'id':'customer','name':'工厂','role':'DEMAND'},
                                    {'id':'equipment','name':'设备','role':'PRODUCTION'}],edges=[edge],
               production_inputs=[{'name':'生产设备','mechanism':'扩产需要新增设备','evidence_ids':['news:1']}],
               consumption_outputs=[{'name':'终端工厂','mechanism':'工厂采购设备交付终端产品','evidence_ids':['news:1']}],
               next_hotspots=[{'name':'设备订单','side':'PRODUCTION','transmission_path':'终端扩产→设备采购',
                               'trigger':'预算落地','verification':'观察新增订单公告','risks':['扩产取消'],
                               'evidence_ids':['news:1']}],missing_information=[])
    company=dict(symbol='000001.SZ',hotspot_ids=['h1'],chain_refs=[{'hotspot_id':'h1','edge_ids':['e1'],'beneficiary_node_id':'equipment'}],
        hotspot_roles=[{'hotspot_id':'h1','side':'PRODUCTION','business_link':'设备供应支持终端扩产','evidence_ids':['company:1']}],
        quarter_outlook={'status':'INSUFFICIENT_EVIDENCE','reference_date':None,'reference_close':None,
                         'direction':'UNCERTAIN','return_range_pct':None,'reason':'尚无足够价格情景依据',
                         'assumptions':[],'catalysts':[],'risks':['扩产取消'],'evidence_ids':[]},
        selection_reason='主营设备服务真实扩产需求；近期下跌不是排除理由',next_stage_catalyst='订单交付验证',
        business_model=model(),business_exposure={'revenue_pct':None,'profit_pct':None,'basis':'主营业务核实，分部占比未知','evidence_ids':['company:1']},
        expectation_gap={'status':'PARTLY_PRICED','analysis':'比较近期行情与订单逻辑，不用当天涨跌决定准入',
                         'price_evidence_ids':['prices:1'],'business_evidence_ids':['company:1','news:1']},
        catalyst_horizon_days=[30,180],verification_plan=[{'indicator':'订单','expected_change':'新增订单披露','check_after_days':30,'evidence_ids':['news:1']}],
        company_roles=['producer'],evidence_quality='medium',missing_information=['分部占比未知'],
        invalidation_conditions=['扩产取消'],evidence_ids=refs+['company:1','prices:1'],
        key_claims=[{'id':'business','claim':'公司主营设备','kind':'FACT','critical':True,'evidence_ids':['company:1']},
                    {'id':'benefit','claim':'扩产可能带动公司订单','kind':'INFERENCE','critical':True,'evidence_ids':['company:1','news:1']}])
    review=dict(financial_review={'latest_period':'20260930','latest_evidence_ids':['finance:1','filing:1'],
            'segment_status':'VERIFIED','segment_reason':'核对主营设备分部','segment_evidence_ids':['segment:1']},
        invalidation_reviews=[{'condition':'扩产取消','status':'NOT_TRIGGERED','reason':'核验扩产仍在继续','evidence_ids':['filing:1']}],
        symbol='000001.SZ',verdict='APPROVE',reason='业务关系成立且可持续观察，不以当天价格判断假设',
        quarter_review={'status':'INSUFFICIENT_EVIDENCE','reason':'价格区间证据不足，不影响观察资格','evidence_ids':[]},
        evidence_ids=refs+['company:1','prices:1'],checks={k:'PASS' for k in ('business_link','transmission','expectation_gap','timing')},
        claim_reviews=[{'claim_id':c['id'],'status':'SUPPORTED','reason':'已核对','evidence_ids':c['evidence_ids']} for c in company['key_claims']],
        counter_evidence=[{'claim':'预算可能削减','evidence_ids':['news:1']}],required_followup=['定期看订单'])
    return {'HOTSPOT':{'market_summary':'大盘风险偏好低，独立研究产业逻辑','hotspots':[hotspot]},
            'INDUSTRY':{'supply_chains':[graph]},
            'COMPANY':{'candidates':[company],'supplemental_evidence':evidence()},
            'SKEPTIC':{'reviews':[review]}}


def run_selector(tmp_path, values):
    calls=[]
    class Runtime:
        def execute(self, task, **kwargs):
            calls.append(task)
            assert task.timeout_seconds is None
            return SimpleNamespace(status=SimpleNamespace(value='SUCCESS'),payload=values[task.role])
    selector=MarketSelectionAgents(tmp_path,settings={'default_backend':'dsh','role_backends':{}},runtime=Runtime(),financial_collector=financial_fixture)
    result=selector.select(snapshot())
    return result,calls


def test_social_only_hotspots_report_all_missing_news_without_changing_payload():
    from src.research.selection_contracts import validate_hotspots
    values = payloads()['HOTSPOT']
    first = values['hotspots'][0]
    first['evidence_ids'] = ['social:1']
    first['attention']['news_evidence_ids'] = []
    first['attention']['social_evidence_ids'] = ['social:1']
    second = deepcopy(first)
    second.update(id='h2', name='另一个纯社交主题')
    values['hotspots'].append(second)
    before = deepcopy(values)
    with pytest.raises(ValueError) as failure:
        validate_hotspots(values, {'social:1': {'kind': 'social'}})
    assert 'h1' in str(failure.value) and 'h2' in str(failure.value)
    assert '新闻' in str(failure.value)
    assert values == before


def test_unverified_edges_report_all_missing_evidence_but_allow_unknown_elasticity():
    from src.research.selection_contracts import validate_chains
    values = payloads()
    chains = values['INDUSTRY']
    catalog = {'news:1': {'kind': 'news'}}
    # An unknown elasticity may have no citations; the causal edge still has a factual anchor.
    assert validate_chains(chains, values['HOTSPOT']['hotspots'], catalog)
    edge = chains['supply_chains'][0]['edges'][0]
    edge.update(status='UNVERIFIED', evidence_ids=[])
    second = deepcopy(edge)
    second['id'] = 'e2'
    chains['supply_chains'][0]['edges'].append(second)
    before = deepcopy(chains)
    with pytest.raises(ValueError) as failure:
        validate_chains(chains, values['HOTSPOT']['hotspots'], catalog)
    message = str(failure.value)
    assert 'h1' in message and 'e1' in message and 'e2' in message
    assert '非空' in message and 'evidence_ids' in message
    assert chains == before


def test_four_roles_preserve_unpriced_industrial_hypothesis(tmp_path):
    result,calls=run_selector(tmp_path,payloads())
    assert [c.role for c in calls]==['HOTSPOT','INDUSTRY','COMPANY','SKEPTIC']
    assert result['report_version']==4
    selected=result['selected_stocks'][0]
    assert selected['thesis']['catalyst_horizon_days']==[30,180]
    assert selected['thesis']['business_exposure']['revenue_pct'] is None
    assert selected['thesis']['supply_chains'][0]['edges'][0]['transmission_days']==[30,180]
    assert selected['thesis']['evidence_catalog']
    assert result['hotspots'][0]['selected_symbols']==['000001.SZ']


def test_unverified_critical_claim_cannot_enter_pool_despite_agent_approval(tmp_path):
    values=payloads();values['SKEPTIC']['reviews'][0]['claim_reviews'][0]['status']='UNVERIFIED'
    result,_=run_selector(tmp_path,values)
    assert result['selected_stocks']==[]
    assert result['pending_candidates'][0]['thesis']['status']=='PENDING'
    assert result['hotspots'][0]['selected_symbols']==[]
    assert result['pending_candidates'][0]['review']['gate_reasons']


def test_unknown_expectation_gap_can_be_observed_without_claiming_underpricing(tmp_path):
    values=payloads();values['COMPANY']['candidates'][0]['expectation_gap']['status']='UNKNOWN'
    values['SKEPTIC']['reviews'][0]['checks']['expectation_gap']='UNKNOWN'
    result,_=run_selector(tmp_path,values)
    row=result['selected_stocks'][0]
    assert row['expectation_gap']['status']=='UNKNOWN'
    assert row['tracking_priority']=='LOW'
    assert '预期差' in ' '.join(row['observation_notes'])
    assert row['thesis']['observation_notes']==row['observation_notes']
    assert row['review']['gate_reasons']==[]


@pytest.mark.parametrize('mutation', ['unknown_edge','forged_reference','quantitative_exposure_without_disclosure'])
def test_invalid_industrial_claims_rejected(tmp_path,mutation):
    values=payloads();row=values['COMPANY']['candidates'][0]
    if mutation=='unknown_edge':row['chain_refs'][0]['edge_ids']=['fake']
    if mutation=='forged_reference':row['key_claims'][0]['evidence_ids']=['fake']
    if mutation=='quantitative_exposure_without_disclosure':row['business_exposure']['revenue_pct']=60
    with pytest.raises(ValueError):run_selector(tmp_path,values)


def test_single_day_quote_does_not_establish_expectation_gap(tmp_path):
    values=payloads();values['COMPANY']['supplemental_evidence'][1]['rows'].pop()
    result,_=run_selector(tmp_path,values)
    row=result['selected_stocks'][0]
    assert row['tracking_priority']=='LOW'
    assert any('多期市场反应' in note for note in row['observation_notes'])


def test_empty_hotspots_finish_without_invented_candidates(tmp_path):
    values=payloads();values['HOTSPOT']['hotspots']=[];values['INDUSTRY']['supply_chains']=[]
    values['COMPANY']['candidates']=[];values['SKEPTIC']['reviews']=[]
    result,_=run_selector(tmp_path,values)
    assert result['hotspots']==[] and result['selected_stocks']==[]


def test_disconnected_edges_do_not_form_a_beneficiary_path(tmp_path):
    values=payloads(); graph=values['INDUSTRY']['supply_chains'][0]
    graph['edges'].append(dict(graph['edges'][0],id='e2'))
    values['COMPANY']['candidates'][0]['chain_refs'][0]['edge_ids']=['e1','e2']
    with pytest.raises(ValueError,match='连续受益路径'):
        run_selector(tmp_path,values)


def test_company_cannot_map_itself_to_unrelated_chain_node(tmp_path):
    values=payloads()
    values['COMPANY']['candidates'][0]['chain_refs'][0]['beneficiary_node_id']='customer'
    with pytest.raises(ValueError,match='路径终点'):
        run_selector(tmp_path,values)


def test_base_quote_combines_with_history_without_requerying_current_day(tmp_path):
    values=payloads(); records=values['COMPANY']['supplemental_evidence']
    records[1]['rows'].pop()
    records.append(dict(id='base:1',api='base_stock',params={'ts_code':'000001.SZ'},ok=True,
        data_identity='real',as_of='2026-11-20',rows=[{'ts_code':'000001.SZ','daily_quote':{'trade_date':'20261120','close':9.8}}]))
    values['COMPANY']['candidates'][0]['expectation_gap']['price_evidence_ids'].append('base:1')
    result,_=run_selector(tmp_path,values)
    assert result['selected_stocks']


def test_business_fact_without_benefit_inference_remains_pending(tmp_path):
    values=payloads()
    values['COMPANY']['candidates'][0]['key_claims'][1]['kind']='FACT'
    result,_=run_selector(tmp_path,values)
    assert not result['selected_stocks']
    assert '关键受益推断' in ' '.join(result['pending_candidates'][0]['review']['gate_reasons'])


def test_one_valid_fact_cannot_hide_other_unsupported_company_facts(tmp_path):
    values=payloads()
    values['COMPANY']['candidates'][0]['key_claims'].append(dict(
        id='orders',claim='公司新增100亿元订单',kind='FACT',critical=True,evidence_ids=['market:1']))
    values['SKEPTIC']['reviews'][0]['claim_reviews'].append(dict(
        claim_id='orders',status='SUPPORTED',reason='声称已核实',evidence_ids=['market:1']))
    result,_=run_selector(tmp_path,values)
    assert not result['selected_stocks'] and result['pending_candidates']


def test_skeptic_cannot_replace_company_fact_evidence_with_market_quote(tmp_path):
    values=payloads();values['SKEPTIC']['reviews'][0]['claim_reviews'][0]['evidence_ids']=['market:1']
    result,_=run_selector(tmp_path,values)
    assert not result['selected_stocks'] and result['pending_candidates']


def test_market_quote_cannot_prove_business_change_for_expectation_gap(tmp_path):
    values=payloads();values['COMPANY']['candidates'][0]['expectation_gap']['business_evidence_ids']=['market:1']
    result,_=run_selector(tmp_path,values)
    row=result['selected_stocks'][0]
    assert any('预期差缺少业务变化证据' in note for note in row['observation_notes'])
    assert row['tracking_priority']=='LOW'


def test_unknown_catalyst_date_is_observation_note_not_a_required_forecast(tmp_path):
    values=payloads();values['COMPANY']['candidates'][0]['catalyst_horizon_days']=None
    result,_=run_selector(tmp_path,values)
    row=result['selected_stocks'][0]
    assert row['catalyst_horizon_days'] is None
    assert row['verification_plan']
    assert row['tracking_priority']=='LOW'
    assert any('窗口未知' in note for note in row['observation_notes'])


def test_priced_in_is_a_priority_note_not_business_invalidation(tmp_path):
    values=payloads();values['COMPANY']['candidates'][0]['expectation_gap']['status']='PRICED_IN'
    values['SKEPTIC']['reviews'][0]['checks']['expectation_gap']='FAIL'
    result,_=run_selector(tmp_path,values)
    row=result['selected_stocks'][0]
    assert row['review']['verdict']=='APPROVE'
    assert row['tracking_priority']=='LOW'
    assert any('未定价' in note for note in row['observation_notes'])


@pytest.mark.parametrize('check',['business_link','transmission','timing'])
def test_core_checks_still_block_observation(tmp_path,check):
    values=payloads();values['SKEPTIC']['reviews'][0]['checks'][check]='UNKNOWN'
    result,_=run_selector(tmp_path,values)
    assert result['pending_candidates'] and not result['selected_stocks']
    values['SKEPTIC']['reviews'][0]['checks'][check]='FAIL'
    result,_=run_selector(tmp_path/'failed',values)
    assert result['rejected_candidates'] and not result['selected_stocks']


def test_pending_agent_opinion_is_not_silently_promoted(tmp_path):
    values=payloads();values['SKEPTIC']['reviews'][0]['verdict']='PENDING'
    result,_=run_selector(tmp_path,values)
    assert not result['selected_stocks'] and result['pending_candidates']


def test_future_benefit_inference_does_not_require_realized_orders(tmp_path):
    values=payloads();values['INDUSTRY']['supply_chains'][0]['edges'][0]['status']='HYPOTHESIS'
    result,_=run_selector(tmp_path,values)
    row=result['selected_stocks'][0]
    assert row['tracking_priority']=='NORMAL'
    assert row['thesis']['supply_chains'][0]['edges'][0]['status']=='HYPOTHESIS'


def test_nested_price_forecast_cannot_leak_into_selection(tmp_path):
    values=payloads()
    values['COMPANY']['candidates'][0]['expectation_gap']['forecast_return_5d_pct']=8.0
    with pytest.raises(ValueError,match='选股阶段禁止预测字段'):
        run_selector(tmp_path,values)


def test_path_cannot_skip_unverified_transmission_from_the_hotspot(tmp_path):
    values=payloads();graph=values['INDUSTRY']['supply_chains'][0]
    graph['edges'][0]['status']='UNVERIFIED'
    graph['nodes'].append(dict(id='parts',name='零件',role='INPUT'))
    graph['edges'].append(dict(graph['edges'][0],id='e2',from_node='equipment',to_node='parts',status='SUPPORTED'))
    values['COMPANY']['candidates'][0]['chain_refs'][0].update(edge_ids=['e2'],beneficiary_node_id='parts')
    with pytest.raises(ValueError,match='源头'):
        run_selector(tmp_path,values)


@pytest.mark.parametrize('change',['future','unknown_date','wrong_company_rows'])
def test_company_evidence_requires_source_time_and_consistent_company(tmp_path,change):
    values=payloads();company=values['COMPANY']['supplemental_evidence'][0]
    if change=='future': company['available_at']='2026-11-21'
    elif change=='unknown_date': company.pop('available_at')
    else: company['rows'][0]['ts_code']='600519.SH'
    if change=='wrong_company_rows':
        with pytest.raises(ValueError,match='同公司真实业务证据'):
            run_selector(tmp_path,values)
        return
    result,_=run_selector(tmp_path,values)
    assert not result['selected_stocks'] and result['pending_candidates']


def test_business_schema_error_gets_new_task_and_explicit_feedback(tmp_path):
    values=payloads();calls=[]
    class Runtime:
        def execute(self,task,**kwargs):
            calls.append(task)
            response=deepcopy(values[task.role])
            if task.role=='INDUSTRY' and sum(t.role=='INDUSTRY' for t in calls)==1:
                response['supply_chains'][0]['edges'][0]['transmission_days']=120
                response['supplemental_evidence']=evidence()
            elif task.role=='INDUSTRY':
                assert 'transmission_days' in kwargs['message'] and '校验' in kwargs['message']
                assert task.task_id != next(t.task_id for t in calls if t.role=='INDUSTRY')
                assert task.timeout_seconds is None
            return SimpleNamespace(status=SimpleNamespace(value='SUCCESS'),payload=response)
    result=MarketSelectionAgents(tmp_path,settings={'default_backend':'dsh','role_backends':{}},runtime=Runtime(),financial_collector=financial_fixture).select(snapshot())
    assert result['selected_stocks']
    assert [t.role for t in calls]==['HOTSPOT','INDUSTRY','INDUSTRY','COMPANY','SKEPTIC']
    assert (tmp_path/'agents/industry/contract_validation.json').is_file()
    assert result['supplemental_evidence']['INDUSTRY']==evidence()


def test_business_repair_budget_exhaustion_stops_before_company(tmp_path):
    from unittest.mock import patch
    values=payloads();values['INDUSTRY']['supply_chains'][0]['edges'][0]['transmission_days']=120
    calls=[]
    class Runtime:
        def execute(self,task,**kwargs):
            calls.append(task.role)
            return SimpleNamespace(status=SimpleNamespace(value='SUCCESS'),payload=values[task.role])
    with patch('src.research.market_selection.load_app_config',return_value={'agent_max_retries':1}):
        with pytest.raises(ValueError,match='transmission_days'):
            MarketSelectionAgents(tmp_path,settings={'default_backend':'dsh','role_backends':{}},runtime=Runtime(),financial_collector=financial_fixture).select(snapshot())
    assert calls==['HOTSPOT','INDUSTRY','INDUSTRY']


def test_hotspot_cannot_pass_future_company_profile_as_known_fact(tmp_path):
    values=payloads();record=evidence()[0];record['available_at']='2026-11-21'
    values['HOTSPOT']['supplemental_evidence']=[record]
    values['HOTSPOT']['hotspots'][0]['observations'].append(dict(
        claim='本公司业务属于该热点',kind='FACT',evidence_ids=['company:1']))
    with pytest.raises(ValueError,match='热点引用.*截止'):
        run_selector(tmp_path,values)


def test_supply_change_does_not_require_demand_growth_to_be_known(tmp_path):
    values=payloads();values['HOTSPOT']['hotspots'][0].update(hotspot_type='SUPPLY_CHANGE',demand_status='UNKNOWN')
    result,_=run_selector(tmp_path,values)
    assert result['selected_stocks']
    values['HOTSPOT']['hotspots'][0]['hotspot_type']='REAL_DEMAND'
    result,_=run_selector(tmp_path/'real-demand',values)
    assert result['pending_candidates'] and not result['selected_stocks']


def archived_selection(tmp_path, values):
    root=tmp_path/'archived';data=snapshot();records={}
    for role,payload in values.items():
        task_id=data['snapshot_id']+'-'+role
        value=dict(payload,task_id=task_id,snapshot_id=data['snapshot_id'],as_of=data['as_of'])
        records[role]=value
        work=root/'agents'/role.lower();work.mkdir(parents=True)
        (work/'result.json').write_text(json.dumps(value))
        (work/'meta.json').write_text(json.dumps(dict(task_id=task_id,role=role,status='SUCCESS',backend='dsh')))
    (root/'base').mkdir();(root/'base/market.json').write_text(json.dumps(data))
    (root/'role_reports.json').write_text(json.dumps(records))
    return root


def test_resume_revalidates_real_records_without_copying_old_sessions(tmp_path):
    source=archived_selection(tmp_path,payloads())
    class Runtime:
        def execute(self,task,**kwargs):
            assert task.role=='SKEPTIC'
            return SimpleNamespace(status=SimpleNamespace(value='SUCCESS'),payload=payloads()['SKEPTIC'])
    result=MarketSelectionAgents(tmp_path/'resumed',settings={'default_backend':'dsh','role_backends':{}},
                                 runtime=Runtime(),financial_collector=financial_fixture,resume_dir=source).select(snapshot())
    assert result['selected_stocks']
    assert [a['origin'] for a in result['stage_attempts']]==['replayed']*3+['executed']
    assert not list((tmp_path/'resumed').rglob('session.json'))
    assert len(list((tmp_path/'resumed').rglob('replay_audit.json')))==3


def test_repairing_replayed_upstream_invalidates_all_downstream_records(tmp_path):
    original=payloads();future=evidence()[0];future.update(id='future:profile',available_at='2026-11-21')
    original['HOTSPOT']['supplemental_evidence']=[future]
    original['HOTSPOT']['hotspots'][0]['observations'].append(dict(
        claim='截止后公司简介',kind='FACT',evidence_ids=['future:profile']))
    source=archived_selection(tmp_path,original);calls=[]
    corrected=payloads()
    class Runtime:
        def execute(self,task,**kwargs):
            calls.append(task)
            assert '-resume-' in task.task_id
            if task.role=='HOTSPOT':assert 'validation_feedback' in kwargs['message']
            return SimpleNamespace(status=SimpleNamespace(value='SUCCESS'),payload=corrected[task.role])
    result=MarketSelectionAgents(tmp_path/'resumed',settings={'default_backend':'dsh','role_backends':{}},
                                 runtime=Runtime(),financial_collector=financial_fixture,resume_dir=source).select(snapshot())
    assert [t.role for t in calls]==['HOTSPOT','INDUSTRY','COMPANY','SKEPTIC']
    assert result['selected_stocks']
    assert [a['origin'] for a in result['stage_attempts']]==['replayed']+['executed']*4


def test_resume_rejects_source_changed_after_integrity_check(tmp_path):
    source=archived_selection(tmp_path,payloads())
    selector=MarketSelectionAgents(tmp_path/'resumed',settings={'default_backend':'dsh','role_backends':{}},
                                   runtime=SimpleNamespace(),resume_dir=source)
    path=source/'agents/hotspot/result.json'
    content=json.loads(path.read_text());content['market_summary']='modified'
    path.write_text(json.dumps(content))
    with pytest.raises(ValueError,match='核验后发生变化'):
        selector.select(snapshot())
