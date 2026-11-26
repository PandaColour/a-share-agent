from copy import deepcopy
import pytest


def records():
    return {
        'financial': {'id':'financial','ok':True,'data_identity':'real','api':'fina_indicator',
            'params':{'ts_code':'300274.SZ'},'available_at':'2026-10-31',
            'rows':[{'ts_code':'300274.SZ','end_date':'20260930','ann_date':'20261030'}]},
        'segment': {'id':'segment','ok':True,'data_identity':'real','api':'announcement_text',
            'params':{'ts_code':'300274.SZ'},'available_at':'2026-08-31',
            'rows':[{'ts_code':'300274.SZ','title':'2026年半年度报告','text':'储能收入下降13%'}]},
        'filing': {'id':'filing','ok':True,'data_identity':'real','api':'announcement_text',
            'params':{'ts_code':'300274.SZ'},'available_at':'2026-10-31',
            'rows':[{'ts_code':'300274.SZ','title':'2026年第三季度报告','text':'储能收入下降13%，毛利率下降7个百分点。'}]}}


def candidate():
    return {'symbol':'300274.SZ','invalidation_conditions':['储能持续增长的前提被财报反证'],
            'financial_baseline':{'latest_period':'20260930','status':'AVAILABLE','segment_period':'20260630','evidence_ids':['financial','filing','segment']}}


def review():
    return {'financial_review':{'latest_period':'20260930','latest_evidence_ids':['financial','filing'],
            'segment_status':'VERIFIED','segment_reason':'核对实际分部，不能以行业增长代替公司增长',
            'segment_evidence_ids':['segment']},
            'invalidation_reviews':[{'condition':'储能持续增长的前提被财报反证','status':'NOT_TRIGGERED',
                'reason':'测试条件未发生','evidence_ids':['filing']}]}


def test_latest_financial_period_cannot_be_replaced_by_half_year():
    from src.research.selection_financials import financial_gate
    r=review();r['financial_review']['latest_period']='20260630'
    gaps, veto=financial_gate(r,candidate(),records(),'2026-11-24')
    assert gaps and not veto


def test_missing_segment_data_blocks_approval_not_industry_observation():
    from src.research.selection_financials import financial_gate
    r=review();r['financial_review']['segment_status']='UNKNOWN'
    gaps,veto=financial_gate(r,candidate(),records(),'2026-11-24')
    assert gaps and not veto


def test_already_triggered_invalidation_cannot_enter_pool():
    from src.research.selection_financials import financial_gate
    r=review();r['invalidation_reviews'][0]['status']='TRIGGERED'
    gaps,veto=financial_gate(r,candidate(),records(),'2026-11-24')
    assert veto and gaps


def test_future_condition_pending_is_not_a_factual_refutation():
    from src.research.selection_financials import financial_gate
    r=review();r['invalidation_reviews'][0]['status']='PENDING'
    gaps,veto=financial_gate(r,candidate(),records(),'2026-11-24')
    assert not veto and not gaps


def test_missing_invalidation_check_and_wrong_company_fail_closed():
    from src.research.selection_financials import financial_gate
    r=review();r['invalidation_reviews']=[]
    assert financial_gate(r,candidate(),records(),'2026-11-24')[0]
    r=review();c=records();c['financial']['params']['ts_code']='000001.SZ'
    assert financial_gate(r,candidate(),c,'2026-11-24')[0]


def test_failed_financial_collection_is_pending():
    from src.research.selection_financials import financial_gate
    c=candidate();c['financial_baseline']={'status':'UNAVAILABLE','latest_period':None}
    assert financial_gate(review(),c,records(),'2026-11-24')[0]


def test_old_official_report_does_not_count_as_latest_financial_review():
    from src.research.selection_financials import financial_gate
    catalog=records();catalog['filing']['rows'][0]['title']='2026年半年度报告'
    assert financial_gate(review(),candidate(),catalog,'2026-11-24')[0]


def test_collector_reads_beyond_first_twenty_pages_and_keeps_failure_visible(tmp_path):
    from src.research.selection_financials import collect_financial_baselines
    calls=[]
    class Service:
        def __init__(self,*a,**k):pass
        def query(self,api,params):
            calls.append((api,dict(params)))
            r={'id':str(len(calls)),'api':api,'params':params,'ok':True,'data_identity':'real','available_at':'2026-10-31'}
            if api=='fina_indicator': r['rows']=[{'ts_code':'300274.SZ','end_date':'20260930','ann_date':'20261030'}]
            elif api=='announcement_search':
                title='2026年半年度报告' if params['keyword']=='半年度报告' else '2026年第三季度报告'
                r['rows']=[{'ts_code':'300274.SZ','title':title,'announcement_id':title,'published_at':'2026-10-30'}]
            else: r['rows']=[{'ts_code':'300274.SZ','page_count':45,'text':'分部数据'}]
            return r
    c=candidate();catalog={}
    collect_financial_baselines([c],catalog,tmp_path,'2026-11-24',service_factory=Service)
    starts=[p['page_start'] for api,p in calls if api=='announcement_text']
    assert 21 in starts and 41 in starts
    assert c['financial_baseline']['latest_period']=='20260930'
    assert len(catalog)==len(calls)


def test_host_veto_overrides_agent_approve_in_full_selection(tmp_path):
    from test_industrial_selection import payloads,run_selector
    values=payloads()
    item=values['SKEPTIC']['reviews'][0]['invalidation_reviews'][0]
    item.update(status='TRIGGERED',reason='公司公告已取消扩产，既有关键前提不成立')
    result,_=run_selector(tmp_path,values)
    assert not result['selected_stocks']
    assert result['rejected_candidates'][0]['review']['requested_verdict']=='APPROVE'


def test_host_missing_latest_report_defers_agent_approve_in_full_selection(tmp_path):
    from test_industrial_selection import payloads,run_selector
    values=payloads();values['SKEPTIC']['reviews'][0]['financial_review']['latest_period']='20260630'
    result,_=run_selector(tmp_path,values)
    assert not result['selected_stocks']
    assert result['pending_candidates'][0]['review']['verdict']=='PENDING'


def test_newer_official_filing_overrides_stale_indicator_baseline():
    from src.research.selection_financials import financial_gate
    c=candidate(); c['financial_baseline']['latest_period']='20260630'
    r=review();r['financial_review']['latest_period']='20260630'
    catalog=records();catalog['financial']['rows'][0]['end_date']='20260630'
    r['financial_review']['latest_evidence_ids']=['financial','segment']
    assert financial_gate(r,c,catalog,'2026-11-24')[0]


def test_obsolete_segment_report_cannot_support_current_segment_review():
    from src.research.selection_financials import financial_gate
    catalog=records();catalog['segment']['rows'][0]['title']='2024年年度报告'
    assert financial_gate(review(),candidate(),catalog,'2026-11-24')[0]
