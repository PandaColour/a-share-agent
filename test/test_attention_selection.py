"""Process semantics and quarter scenarios; isolated contract fixtures, no market output."""
from copy import deepcopy
import pytest
from test_industrial_selection import payloads, run_selector


def scenario(values):
    row=values['COMPANY']['candidates'][0]
    row['quarter_outlook'].update(status='SCENARIO',reference_date='2026-11-20',reference_close=9.8,
        direction='RANGE',return_range_pct=[-15,25],reason='量价基准与订单两种条件对应不同估值情景',
        assumptions=['订单按期兑现'],catalysts=['订单披露'],risks=['扩产取消'],evidence_ids=['prices:1','company:1'])
    values['SKEPTIC']['reviews'][0]['quarter_review'].update(status='PASS',reason='条件情景有依据，非确定收益',evidence_ids=['prices:1','company:1'])


def test_process_survives_into_thesis_and_news_only_is_explicit(tmp_path):
    result,_=run_selector(tmp_path,payloads())
    assert result['hotspots'][0]['attention']['coverage']=='NEWS_ONLY'
    row=result['selected_stocks'][0]
    assert row['hotspot_roles'][0]['side']=='PRODUCTION'
    assert row['thesis']['hotspot_roles']==row['hotspot_roles']
    assert row['thesis']['supply_chains'][0]['next_hotspots'][0]['name']=='设备订单'


@pytest.mark.parametrize('mutation',['missing_attention','false_social','missing_input','missing_role','wrong_role','wrong_company'])
def test_missing_or_forged_process_is_not_published_as_complete(tmp_path,mutation):
    values=payloads()
    if mutation=='missing_attention':values['HOTSPOT']['hotspots'][0].pop('attention')
    if mutation=='false_social':values['HOTSPOT']['hotspots'][0]['attention']['social_evidence_ids']=['news:1']
    if mutation=='missing_input':values['INDUSTRY']['supply_chains'][0].pop('production_inputs')
    if mutation=='missing_role':values['COMPANY']['candidates'][0].pop('hotspot_roles')
    if mutation=='wrong_role':values['COMPANY']['candidates'][0]['hotspot_roles'][0]['side']='OTHER'
    if mutation=='wrong_company':values['COMPANY']['candidates'][0]['hotspot_roles'][0]['evidence_ids']=['news:1']
    with pytest.raises(ValueError):run_selector(tmp_path,values)


def test_quarter_has_real_price_anchor_three_calendar_months_and_audited_conditions(tmp_path):
    values=payloads();scenario(values)
    result,_=run_selector(tmp_path,values)
    q=result['selected_stocks'][0]['quarter_outlook']
    assert q['horizon_months']==3 and q['start_date']=='2026-11-20' and q['end_date']=='2027-02-20'
    assert q['price_range']==[8.33,12.25]
    assert q['return_range_pct']==[-15,25] and q['status']=='SCENARIO'
    assert q['review']['status']=='PASS'


@pytest.mark.parametrize('mutation',['price','date','range','future','wrong_company'])
def test_quarter_rejects_untraceable_numeric_scenarios(tmp_path,mutation):
    values=payloads();scenario(values);q=values['COMPANY']['candidates'][0]['quarter_outlook']
    if mutation=='price':q['reference_close']=19.8
    if mutation=='date':q['reference_date']='2026-11-19'
    if mutation=='range':q['return_range_pct']=[-110,25]
    if mutation=='future':values['COMPANY']['supplemental_evidence'][1]['available_at']='2026-11-22'
    if mutation=='wrong_company':values['COMPANY']['supplemental_evidence'][1]['params']['ts_code']='600519.SH'
    with pytest.raises(ValueError):run_selector(tmp_path,values)


def test_quarter_review_can_remove_numbers_without_removing_observation(tmp_path):
    values=payloads();scenario(values)
    values['SKEPTIC']['reviews'][0]['quarter_review'].update(status='INSUFFICIENT_EVIDENCE',reason='数值推导依据不足')
    result,_=run_selector(tmp_path,values)
    row=result['selected_stocks'][0];q=row['quarter_outlook']
    assert q['status']=='INSUFFICIENT_EVIDENCE' and q['return_range_pct'] is None and q['price_range'] is None
    assert row['quarter_outlook_proposal']['return_range_pct']==[-15,25]
    assert row['thesis']['quarter_outlook']==q


def test_insufficient_quarter_must_not_disguise_a_number(tmp_path):
    values=payloads();values['COMPANY']['candidates'][0]['quarter_outlook']['return_range_pct']=[-5,20]
    with pytest.raises(ValueError):run_selector(tmp_path,values)


def test_one_quarter_does_not_allow_five_day_fields(tmp_path):
    values=payloads();scenario(values)
    values['COMPANY']['candidates'][0]['quarter_outlook']['predicted_return_5d_pct']=2
    with pytest.raises(ValueError,match='选股阶段禁止预测字段'):run_selector(tmp_path,values)


def test_saved_v4_requires_process_and_quarter_fields(tmp_path):
    from src.research.desktop_report import validate_report
    values=payloads();scenario(values)
    result,_=run_selector(tmp_path,values)
    report=dict(result,stocks=result['selected_stocks'],ok=True,data_identity='real',report_kind='selection')
    validate_report(report)
    for mutation in ('attention','hotspot_roles','quarter_outlook'):
        broken=deepcopy(report)
        (broken['hotspots'][0] if mutation=='attention' else broken['stocks'][0]).pop(mutation)
        with pytest.raises(ValueError):validate_report(broken)


def test_readable_report_includes_three_column_process_and_quarter(tmp_path):
    from src.research.report_narratives import narrative_markdown
    values=payloads();scenario(values)
    result,_=run_selector(tmp_path,values)
    report=dict(result,stocks=result['selected_stocks'],report_kind='selection')
    text='\n'.join(narrative_markdown(report))
    for expected in ('| 生产输入 | 当前热点 | 消费输出 |','下一阶段热点推演','终端扩产 · 生产端','2027-02-20','8.33'):
        assert expected in text


def test_process_cannot_use_post_cutoff_evidence(tmp_path):
    values=payloads()
    from test_industrial_selection import evidence
    extra=evidence()[0];extra.update(id='late:1',available_at='2026-11-22')
    values['INDUSTRY']['supplemental_evidence']=[extra]
    values['INDUSTRY']['supply_chains'][0]['production_inputs'][0]['evidence_ids']=['late:1']
    with pytest.raises(ValueError,match='产业过程.*不可得'):run_selector(tmp_path,values)


@pytest.mark.parametrize('where',['COMPANY','SKEPTIC'])
def test_insufficient_quarter_refs_do_not_veto_industrial_admission(tmp_path,where):
    values=payloads()
    from test_industrial_selection import evidence
    extra=evidence()[0];extra.update(id='late:quarter',available_at='2026-11-22')
    values[where].setdefault('supplemental_evidence',[]).append(extra)
    target=values[where]['candidates' if where=='COMPANY' else 'reviews'][0]
    target['quarter_outlook' if where=='COMPANY' else 'quarter_review']['evidence_ids']=['late:quarter']
    result,_=run_selector(tmp_path,values)
    assert len(result['selected_stocks'])==1


@pytest.mark.parametrize('mutation',['next_name','assumptions','role_coverage','insufficient_anchor'])
def test_saved_report_rejects_fields_that_cannot_be_rendered_truthfully(tmp_path,mutation):
    from src.research.desktop_report import validate_report
    values=payloads();scenario(values)
    result,_=run_selector(tmp_path,values)
    report=dict(result,stocks=result['selected_stocks'],ok=True,data_identity='real',report_kind='selection')
    row=report['stocks'][0]
    if mutation=='next_name':report['supply_chains'][0]['next_hotspots']=[{'name':42}]
    if mutation=='assumptions':row['quarter_outlook']['assumptions']=42
    if mutation=='role_coverage':row['hotspot_roles']=[]
    if mutation=='insufficient_anchor':row['quarter_outlook'].update(status='INSUFFICIENT_EVIDENCE',return_range_pct=None,price_range=None)
    with pytest.raises(ValueError):validate_report(report)


@pytest.mark.parametrize('field',['evidence_ids','review','graph_missing'])
def test_saved_v4_preserves_quarter_audit_and_graph_gap_structure(tmp_path,field):
    from src.research.desktop_report import validate_report
    values=payloads();scenario(values)
    result,_=run_selector(tmp_path,values)
    report=dict(result,stocks=result['selected_stocks'],ok=True,data_identity='real',report_kind='selection')
    if field=='graph_missing':report['supply_chains'][0]['missing_information']=42
    else:report['stocks'][0]['quarter_outlook'].pop(field)
    with pytest.raises(ValueError):validate_report(report)


def test_report_with_no_company_still_resolves_real_market_process_evidence(tmp_path):
    from src.research.desktop_report import validate_report
    from test_industrial_selection import snapshot
    values=payloads()
    values['INDUSTRY']['supply_chains'][0]['production_inputs'][0]['evidence_ids']=['market:1']
    values['COMPANY']['candidates']=[];values['SKEPTIC']['reviews']=[]
    result,_=run_selector(tmp_path,values)
    source=snapshot()
    report=dict(result,stocks=[],ok=True,data_identity='real',report_kind='selection',
                market=source['market'],news=source['news'],as_of=source['as_of'])
    validate_report(report)
