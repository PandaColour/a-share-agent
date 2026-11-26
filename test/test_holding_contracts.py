import pytest
from src.research.holding_contracts import validate_holding_role


def test_month_point_requires_containing_interval_and_bars():
    row = {'evidence_ids':['bars:S'], 'final_conclusion':conclusion(),
           'forecast_month':{'predicted_return_pct':3, 'range_pct':[-2,5], 'reason':'原因', 'evidence_ids':['bars:S']}}
    validate_holding_role(row, 'PRICE', {'bars:S'}, {})
    row['forecast_month']['range_pct'] = [-4,2]
    with pytest.raises(ValueError, match='数值'):
        validate_holding_role(row, 'PRICE', {'bars:S'}, {})


def test_social_sample_cannot_become_historical_price_relationship():
    row = {'financial_events_analysis':'未发现资料', 'sentiment_price':{
        'status':'DESCRIPTIVE','reason':'只有一天', 'evidence_ids':['s1'],
        'optimism':'乐观','pessimism':'悲观','relationship':'同向'}}
    stock = {'holding_evidence':{'records':[{'id':'s1','kind':'social','published_at':'2026-11-20'}]},
             'historical_bars':{'dates':['2026-11-20']}}
    with pytest.raises(ValueError, match='五个'):
        validate_holding_role(row, 'FLOW', {'s1'}, stock)
    row['sentiment_price']['status'] = 'INSUFFICIENT'
    validate_holding_role(row, 'FLOW', {'s1'}, stock)


def test_price_runs_after_other_roles_with_verified_supplement_ids():
    from src.research.live_analysis import _research_roles
    import threading
    lock = threading.Lock()
    completed = set()
    class Agents:
        supplemental_evidence = {}
        def run_role(self, role, **kw):
            with lock:
                if role == 'PRICE':
                    assert completed == {'EVENT','FLOW','RISK'}
                    assert set(kw['context']['previous_research']) == completed
                completed.add(role)
            return {'S':{'conclusion':role}}
    context = {'holding_version':2,'as_of':'2026-11-21','stocks':{'S':{'thesis_evidence_catalog':[]}}}
    roles, errors = _research_roles(Agents(), context, ['S'], {'S':{'bars:S'}}, 'hold')
    assert not errors and set(roles) == {'EVENT','FLOW','PRICE','RISK'}


def test_business_validation_restarts_independent_session(tmp_path):
    from types import SimpleNamespace
    from src.research.live_agents import LiveResearchAgents
    tasks = []
    def execute(task, **kw):
        tasks.append(task)
        row = {'symbol':'000001.SZ','conclusion':'判断','direction':'UNCERTAIN','evidence_ids':[],
               'financial_events_analysis':'资金资料不足','sentiment_price':{
                   'status':'INSUFFICIENT','reason':'缺失','optimism':'缺失','pessimism':'缺失',
                   'relationship':'不能比较','evidence_ids':['invented'] if len(tasks)==1 else []}}
        return SimpleNamespace(status=SimpleNamespace(value='SUCCESS'), payload={'stocks':[row]})
    runner = LiveResearchAgents(tmp_path, runtime=SimpleNamespace(execute=execute))
    rows = runner.run_role('FLOW', context={'holding_version':2,'as_of':'2026-11-21','snapshot_id':'s',
        'stocks':{'000001.SZ':{}}}, symbols=['000001.SZ'], evidence_ids={'000001.SZ':set()})
    assert rows['000001.SZ']['sentiment_price']['evidence_ids'] == []
    assert len(tasks)==2 and tasks[0].task_id != tasks[1].task_id
    assert tasks[0].output_dir != tasks[1].output_dir
    assert all(t.timeout_seconds is None for t in tasks)


def conclusion(label='下探等待', position='LOW', trend='NO_UPTREND'):
    return {'label':label, 'reason':'已回落，等待放量突破', 'price_position':position,
            'position_reason':'相对近60个交易日价格区间判断，不按绝对股价',
            'trend_signal':trend, 'trend_reason':'价格与成交量尚未确认上行',
            'risk_reason':'核对估值、拥挤与回撤风险', 'evidence_ids':['bars:S'],
            'change_conditions':['放量突破关键位后重新评估']}


@pytest.mark.parametrize('label,position,trend', [
    ('下探等待','LOW','NO_UPTREND'), ('下探等待','UNKNOWN','UNKNOWN'),
    ('上升买入','LOW','RISING'), ('高点卖出','HIGH','NO_UPTREND'),
    ('高点卖出','OTHER','PEAK_REVERSAL')])
def test_accept_three_explicit_conclusions(label, position, trend):
    from src.research.holding_contracts import validate_final_conclusion
    validate_final_conclusion(conclusion(label,position,trend), {'bars:S'})


@pytest.mark.parametrize('label,position,trend', [
    ('买入','LOW','RISING'), ('上升买入','HIGH','RISING'),
    ('上升买入','LOW','NO_UPTREND'), ('高点卖出','LOW','NO_UPTREND'),
    ('下探等待','HIGH','PEAK_REVERSAL')])
def test_reject_conclusion_without_required_signal(label, position, trend):
    from src.research.holding_contracts import validate_final_conclusion
    with pytest.raises(ValueError):
        validate_final_conclusion(conclusion(label,position,trend), {'bars:S'})


def test_conclusion_needs_traceable_price_evidence_and_change_condition():
    from src.research.holding_contracts import validate_final_conclusion
    result = conclusion('上升买入','LOW','RISING')
    result['evidence_ids'] = ['invented']
    with pytest.raises(ValueError):
        validate_final_conclusion(result, {'bars:S'})
    result['evidence_ids'] = ['bars:S']; result['change_conditions'] = []
    with pytest.raises(ValueError):
        validate_final_conclusion(result, {'bars:S'})


def test_price_requires_final_conclusion_and_its_top_level_evidence():
    row = {'evidence_ids':[], 'final_conclusion':conclusion(),
           'forecast_month':{'predicted_return_pct':None,'range_pct':None,
                             'reason':'证据不足','evidence_ids':[]}}
    with pytest.raises(ValueError, match='证据引用无效'):
        validate_holding_role(row, 'PRICE', {'bars:S'}, {})
    row['evidence_ids'] = ['bars:S']
    validate_holding_role(row, 'PRICE', {'bars:S'}, {})
    row.pop('final_conclusion')
    with pytest.raises(ValueError, match='final_conclusion'):
        validate_holding_role(row, 'PRICE', {'bars:S'}, {})


def test_final_conclusion_reaches_prompt_skill_and_saved_holding_result(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from src.agents.skill_workspace import prepare_workspace
    from src.research.live_agents import LiveResearchAgents
    from src.research.holding_context import holding_result
    from src.research.holding_contracts import validate_holding_result
    symbol = '000001.SZ'
    final = conclusion('上升买入','LOW','RISING')
    final['evidence_ids'] = [f'bars:{symbol}']
    price = {'symbol':symbol,'conclusion':'综合理由','direction':'BULLISH',
             'missing_information':['缺少可校准的数值预测依据'],
             'evidence_ids':final['evidence_ids'], 'final_conclusion':final,
             'predicted_return_5d_pct':None,'forecast_range_5d_pct':None,'prediction_reason':'数值证据不足',
             'forecast_month':{'predicted_return_pct':None,'range_pct':None,
                               'reason':'数值证据不足','evidence_ids':[]}}
    seen = []
    def execute(task, *, message):
        staged = prepare_workspace(task.output_dir, prompt=message)
        rendered = (staged.prompt_dir/'prompt.md').read_text()
        for phrase in ('final_conclusion','下探等待','上升买入','高点卖出','position_reason','change_conditions'):
            assert phrase in rendered
        source = (staged.skills_dir/'holding-research/SKILL.md').read_text()
        assert 'LOW 和 RISING' in source
        assert (tmp_path/'agents/price/skills/holding-research/SKILL.md').read_text() == source
        seen.append(task)
        return SimpleNamespace(status=SimpleNamespace(value='SUCCESS'),payload={'stocks':[price]})
    agents = LiveResearchAgents(tmp_path, runtime=SimpleNamespace(execute=execute))
    result = agents.run_role('PRICE', context={'holding_version':2, 'snapshot_id':'snapshot',
        'as_of':'2026-11-21','stocks':{symbol:{}}}, symbols=[symbol], evidence_ids={symbol:set(final['evidence_ids'])})
    assert len(seen) == 1 and seen[0].timeout_seconds is None
    monkeypatch.setattr('src.research.holding_context.render_holding_chart', lambda *a, **kw:str(tmp_path/'chart.png'))
    roles = {role:{symbol:result[symbol] if role=='PRICE' else {}} for role in ('PRICE','EVENT','FLOW','RISK')}
    source_stock = {'quantitative':{'horizons':{},'anchor':{'date':'2026-11-20','price':10}},
        'holding_provenance':{'category':'BOUGHT'},'past_performance':{},
        'holding_evidence':{'coverage':{},'sources':{},'records':[]}}
    holding = holding_result(symbol, source_stock, roles, None, tmp_path)
    validate_holding_result({'holding_analysis':holding,'last_bar_date':'2026-11-20','reference_close':10})
    assert holding['version'] == 4 and holding['final_conclusion'] == final
