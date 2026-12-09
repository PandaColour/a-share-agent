import copy
import json
from pathlib import Path

import pytest

SYMBOL = '000001.SZ'


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
    return path


def report(task='p1', stamp='2026-11-19T16:00:00+08:00'):
    return {'ok': True, 'report_kind': 'prediction', 'data_identity': 'real',
            'task_id': task, 'generated_at': stamp, 'as_of': stamp[:10],
            'stocks': [{'symbol': SYMBOL, 'last_bar_date': stamp[:10], 'reference_close': 10,
                        'predicted_return_5d_pct': 1, 'forecast_range_5d_pct': [-1, 3],
                        'prediction_reason': '订单等待兑现', 'thesis': {'hypothesis': '历史观点'}}]}


def test_original_thesis_is_immutable_admission_archive(tmp_path):
    from src.research.holding_history import collect_holding_history
    original = {'symbol': SYMBOL, 'as_of': '2026-11-18', 'hypothesis': '首次订单增长逻辑'}
    write(tmp_path/'theses/first/v1.json', original)
    selected = {'first_selected_at': '2026-11-18T16:00:00+08:00',
                'analysis_tracking_started_at': '2026-11-19T09:00:00+08:00',
                'entry_origin': {'thesis_ref': 'theses/first/v1.json'},
                'thesis': {'hypothesis': '最新逻辑不可冒充首次'}}
    result = collect_holding_history(tmp_path, SYMBOL, '2026-11-21', selected)
    assert result['original_thesis'] == original
    assert result['original_thesis_status'] == 'RECORDED'
    assert result['tracked_since'] == selected['analysis_tracking_started_at']
    assert result['original_thesis_source_path'] == str(tmp_path/'theses/first/v1.json')
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize('reference', [None, 'theses/missing.json', '../outside.json'])
def test_missing_original_never_fabricated_from_latest(tmp_path, reference):
    from src.research.holding_history import collect_holding_history
    write(tmp_path.parent/'outside.json', {'symbol': SYMBOL, 'hypothesis': 'outside'})
    result = collect_holding_history(tmp_path, SYMBOL, '2026-11-21', {
        'first_selected_at': '2026-11-18', 'entry_origin': {'thesis_ref': reference},
        'thesis': {'as_of': '2026-11-18', 'hypothesis': 'latest'}})
    assert result['original_thesis'] is None
    assert result['original_thesis_status'] == 'UNKNOWN'
    assert result['tracked_since_source'] == 'first_selected_at_fallback'
    assert result['limitations']


def test_history_deduplicates_tasks_and_bounds_root_identity_time(tmp_path):
    from src.research.holding_history import read_holding_history
    first = report()
    write(tmp_path/SYMBOL/'2026-11-19.json', first)
    write(tmp_path/'history/old/full_analysis.json', first)
    write(tmp_path/'runs/p1/outcome.json', first)
    second = report('p2', '2026-11-20T16:00:00+08:00')
    write(tmp_path/'runs/p2/outcome.json', second)
    write(tmp_path/'runs/future/outcome.json', report('future', '2026-11-21T16:00:00+08:00'))
    for task, changes in [('mock', {'data_identity':'mock'}), ('failed', {'ok':False}),
                          ('selection', {'report_kind':'selection'}), ('missing_time', {'generated_at':None})]:
        write(tmp_path/'runs'/task/'outcome.json', dict(report(task), **changes))
    write(tmp_path/'verification/runs/bad/outcome.json', report('verification'))
    write(tmp_path/'runs/verification/child/outcome.json', report('nested-verification'))
    outside = write(tmp_path.parent/'outside-report.json', report('outside'))
    (tmp_path/SYMBOL/'2026-11-18.json').symlink_to(outside)
    found = read_holding_history(tmp_path, SYMBOL, '2026-11-21T10:00:00+08:00')
    assert [item['report']['task_id'] for item in found] == ['p1','p2']
    assert all(Path(item['path']).is_relative_to(tmp_path) for item in found)
    assert found[0]['row']['symbol'] == SYMBOL


def test_history_summaries_include_research_before_manual_watch_action(tmp_path):
    from src.research.holding_history import collect_holding_history
    write(tmp_path/'runs/old/outcome.json', report())
    write(tmp_path/'runs/new/outcome.json', report('new', '2026-11-20T16:00:00+08:00'))
    result = collect_holding_history(tmp_path, SYMBOL, '2026-11-21', {
        'first_selected_at': '2026-11-18', 'analysis_tracking_started_at': '2026-11-20T09:00:00+08:00'})
    assert len(result['previous_reports']) == 2
    row = result['previous_reports'][-1]
    assert row['source_path'].endswith('/runs/new/outcome.json')
    assert row['anchor'] == {'date':'2026-11-20', 'price':10}
    assert row['week']['predicted_return_pct'] == 1
    assert row['thesis']['hypothesis'] == '历史观点'


def test_legacy_watch_retains_prior_reports_without_inventing_entry_date(tmp_path):
    from src.research.holding_history import collect_holding_history
    write(tmp_path/'runs/morning/outcome.json', report('morning', '2026-11-23T09:53:00+08:00'))
    result = collect_holding_history(tmp_path, SYMBOL, '2026-11-24', {
        'analysis_tracking_started_at':'2026-11-23T10:45:00+08:00'})
    assert [r['task_id'] for r in result['previous_reports']] == ['morning']
    assert result['entered_at'] is None
    assert result['original_thesis_status'] == 'UNKNOWN'


def test_legacy_reason_uses_earliest_traceable_history_not_current_rewrite(tmp_path):
    from src.research.holding_history import collect_holding_history
    first = report('first', '2026-11-19T16:00:00+08:00')
    first['stocks'][0]['selection_reason'] = '最早记录：临床获批，跟踪产品商业化'
    write(tmp_path/'runs/first/outcome.json', first)
    later = report('later', '2026-11-20T16:00:00+08:00')
    later['stocks'][0]['selection_reason'] = '后续理由'
    write(tmp_path/'runs/later/outcome.json', later)
    result = collect_holding_history(tmp_path, SYMBOL, '2026-11-21', {
        'selection_reason':'当前改写理由', 'analysis_tracking_started_at':'2026-11-20T18:00:00+08:00'})
    record = result['selection_record']
    assert record['reason'] == first['stocks'][0]['selection_reason']
    assert record['source_path'] == str(tmp_path/'runs/first/outcome.json')
    assert record['recorded_at'] == first['generated_at']
    assert record['is_original_admission'] is False
    assert result['original_thesis'] is None and result['entered_at'] is None
    assert len(result['previous_reports']) == 2


def test_legacy_reason_falls_back_to_pool_with_explicit_unknown_time(tmp_path):
    from src.research.holding_history import collect_holding_history
    result = collect_holding_history(tmp_path, SYMBOL, '2026-11-21', {'selection_reason':'旧版理由'})
    assert result['selection_record']['reason'] == '旧版理由'
    assert result['selection_record']['source_type'] == 'POOL_RECORD'
    assert result['selection_record']['recorded_at'] is None


def test_legacy_reason_does_not_take_closed_cycle_or_future_history(tmp_path):
    from src.research.holding_history import collect_holding_history
    old = report('old')
    old['stocks'][0]['selection_reason'] = '旧周期'
    write(tmp_path/'runs/old/outcome.json', old)
    result = collect_holding_history(tmp_path, SYMBOL, '2026-11-21', {
        'first_selected_at':'2026-11-21T09:00:00+08:00', 'tracking_history':[{'buy_flag':'sell'}]})
    assert result['selection_record'] is None


def test_legacy_ui_merges_missing_origin_and_shows_known_reason():
    from src.qt.holding_report import holding_html
    from src.research.report_narratives import holding_markdown
    from test_holding_report_ui import stock
    row = stock()
    row['selection_reason'] = '旧版已保存的选股理由'
    analysis = row['holding_analysis']
    analysis['chart_path'] = 'chart.png'
    analysis['provenance'] = {'category':'WATCHING','entered_at':None,'hotspot_roles':[]}
    analysis['longitudinal'] = {'tracked_since':'2026-11-23T10:45:00+08:00',
        'original_thesis':None, 'original_thesis_source_path':None, 'previous_reports':[], 'limitations':[]}
    analysis['entry_review'] = {'status':'UNKNOWN', 'original_logic':'重复的原始档案缺失长文',
                              'changes_since_entry':'已存报告以来的实际变化'}
    for rendered in (holding_html(row), '\n'.join(holding_markdown(row))):
        assert '旧版已保存的选股理由' in rendered
        assert '2026-11-23T10:45:00+08:00' in rendered
        assert rendered.count('历史记录说明') == 1
        assert '原始逻辑来源' not in rendered
        assert '首次入池：资料不足' not in rendered
        assert '来源记录状态' not in rendered and '来源说明' not in rendered
        assert '重复的原始档案缺失长文' not in rendered
        assert '已存报告以来的实际变化' in rendered


def test_missing_reason_placeholder_does_not_hide_real_saved_reason(tmp_path):
    from src.research.holding_history import collect_holding_history
    first = report()
    first['stocks'][0]['selection_reason'] = '来自现有股票池，未提供大盘选股理由'
    write(tmp_path/'runs/first/outcome.json', first)
    result = collect_holding_history(tmp_path, SYMBOL, '2026-11-21', {'selection_reason':'确有保存的选择理由'})
    assert result['selection_record']['reason'] == '确有保存的选择理由'


def test_visible_history_keeps_predictions_sources_not_nested_missing_origin():
    from src.research.holding_origin_view import origin_sections
    row = {'holding_analysis':{'provenance':{}, 'longitudinal':{'previous_reports':[
        {'source_path':'previous.json', 'generated_at':'2026-11-20',
         'anchor':{'date':'2026-11-19','price':10},
         'week':{'predicted_return_pct':0, 'range_pct':[-1,1]},
         'entry_review':{'original_logic':'旧报告重复缺档提示'},
         'thesis':{'hypothesis':'不在概览重复整份旧档案'}}]}}}
    overview = dict(origin_sections(row))['历史研究对照']
    assert overview[0]['week']['predicted_return_pct'] == 0
    assert overview[0]['source_path'] == 'previous.json'
    assert 'entry_review' not in overview[0] and 'thesis' not in overview[0]


def test_reselected_after_sell_does_not_compare_old_cycle(tmp_path):
    from src.research.holding_history import collect_holding_history
    write(tmp_path/'runs/old/outcome.json', report('old', '2026-11-19T09:53:00+08:00'))
    write(tmp_path/'runs/new/outcome.json', report('new', '2026-11-23T09:53:00+08:00'))
    result = collect_holding_history(tmp_path, SYMBOL, '2026-11-24', {
        'first_selected_at':'2026-11-23T09:00:00+08:00',
        'analysis_tracking_started_at':'2026-11-23T10:45:00+08:00',
        'tracking_history':[{'sold_at':'2026-11-20T11:00:00+08:00'}]})
    assert [r['task_id'] for r in result['previous_reports']] == ['new']


def review(status='PENDING'):
    return {'status':status, 'original_logic':'首次订单增长逻辑', 'changes_since_entry':'新增订单资料待核验',
            'supporting_changes':[], 'contradicting_changes':[], 'next_checks':['核对实际订单'],
            'evidence_ids':[]}


def test_entry_review_requires_original_and_traceable_evidence():
    from src.research.holding_history import validate_entry_review
    stock = {'longitudinal': {'original_thesis_status':'RECORDED', 'original_thesis': {'hypothesis':'订单'}}}
    validate_entry_review(review(), {'news:1'}, stock)
    aligned = review('ALIGNED')
    with pytest.raises(ValueError, match='证据'):
        validate_entry_review(aligned, {'news:1'}, stock)
    aligned['evidence_ids'] = ['news:1']
    validate_entry_review(aligned, {'news:1'}, stock)
    with pytest.raises(ValueError, match='原始'):
        validate_entry_review(aligned, {'news:1'}, {'longitudinal': {'original_thesis':None}})
    for key, value in [('status','SUPPORTED'), ('original_logic',' '), ('supporting_changes','text'),
                       ('next_checks', []), ('evidence_ids', ['invented'])]:
        invalid = dict(review(), **{key:value})
        with pytest.raises(ValueError):
            validate_entry_review(invalid, {'news:1'}, stock)


def test_context_and_result_preserve_longitudinal_and_original_evidence(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from src.research.holding_context import enrich_holding_context, holding_result
    original = {'symbol': SYMBOL, 'hypothesis':'首次逻辑', 'evidence_catalog':[
        {'id':'original:1', 'symbol':SYMBOL, 'kind':'announcement', 'data_identity':'real',
         'available_at':'2026-11-18T09:00:00+08:00', 'title':'原始公告'}]}
    write(tmp_path/'theses/first/v1.json', original)
    pool = {SYMBOL:{'first_selected_at':'2026-11-21T10:00:00+08:00',
                    'entry_origin':{'thesis_ref':'theses/first/v1.json'}}}
    bars = SimpleNamespace(dates=['2026-11-19','2026-11-20'], close=[10,11],
                           open=[10,11], high=[10,11], low=[10,11], volume=[1,1])
    evidence = {'records':[], 'coverage':{}, 'sources':[]}
    context = {'as_of':'2026-11-21', 'stocks':{SYMBOL:{'thesis_evidence_catalog':[]}}}
    ids = {SYMBOL:{'bars:'+SYMBOL}}
    enrich_holding_context(context, ids, SimpleNamespace(bars={SYMBOL:bars}),
                           {SYMBOL:{'holding_evidence':evidence}}, pool, output_root=tmp_path)
    stock = context['stocks'][SYMBOL]
    assert stock['longitudinal']['original_thesis'] == original
    assert 'original:1' in ids[SYMBOL]
    assert stock['longitudinal']['after_entry_market']['status'] == 'NO_POST_ENTRY_BARS'
    assert stock['past_performance']['entry_return_pct'] is None
    entry_review = review()
    roles = {role:{SYMBOL:{}} for role in ('EVENT','FLOW','PRICE','RISK')}
    roles['EVENT'][SYMBOL]['entry_review'] = entry_review
    roles['PRICE'][SYMBOL] = {'final_conclusion':{'label':'下探等待'},
        'forecast_month':{'predicted_return_pct':None,'range_pct':None,'reason':'待验证'}, 'prediction_reason':'待验证'}
    monkeypatch.setattr('src.research.holding_context.render_holding_chart', lambda *a, **kw:'chart.png')
    result = holding_result(SYMBOL, stock, roles, bars, tmp_path)
    assert result['longitudinal'] == stock['longitudinal']
    assert result['entry_review'] == entry_review


def test_reports_show_original_logic_and_changes_without_executing_html():
    from src.research.report_narratives import holding_markdown
    from src.qt.holding_report import holding_html
    from test_holding_report_ui import stock
    row = stock()
    row['holding_analysis']['chart_path'] = 'chart.png'
    row['holding_analysis']['longitudinal'] = {
        'tracked_since':'2026-11-18', 'original_thesis_status':'RECORDED',
        'original_thesis_source_path':'/tmp/theses/first.json',
        'original_thesis':{'hypothesis':'首次逻辑<img src="file:///secret">'},
        'previous_reports':[{'source_path':'/tmp/previous.json', 'generated_at':'2026-11-19',
                             'anchor':{'date':'2026-11-19','price':10}}], 'limitations':['尚无新交易日']}
    row['holding_analysis']['entry_review'] = review()
    html = holding_html(row)
    markdown = '\n'.join(holding_markdown(row))
    for phrase in ('原始入池逻辑', '入池以来的变化', '历史研究对照', '首次订单增长逻辑',
                   '新增订单资料待核验', '2026-11-18', '/tmp/previous.json'):
        assert phrase in html and phrase in markdown
    assert '<img src="file:///secret">' not in html
    assert '&lt;img' in html


def test_history_rejects_future_intraday_research_time_and_internal_fixture_symlink(tmp_path):
    from src.research.holding_history import read_holding_history
    future_context = dict(report('future-context'), as_of='2026-11-21T15:00:00+08:00')
    write(tmp_path/'runs/future-context/outcome.json', future_context)
    fixture = write(tmp_path/'verification/fixture.json', report('fixture'))
    directory = tmp_path/SYMBOL
    directory.mkdir()
    (directory/'2026-11-19.json').symlink_to(fixture)
    assert read_holding_history(tmp_path, SYMBOL, '2026-11-21T10:00:00+08:00') == []


def test_after_entry_market_separates_admission_time_from_price_background():
    from types import SimpleNamespace
    from src.research.holding_history import after_entry_market
    bars = SimpleNamespace(dates=['2026-11-19','2026-11-20'])
    result = after_entry_market(bars, '2026-11-19T16:00:00+08:00')
    assert result['status'] == 'AVAILABLE' and result['bar_count'] == 1
    assert result['first_date'] == '2026-11-20'
    assert after_entry_market(bars, None)['status'] == 'UNKNOWN'


def test_history_reads_actual_date_organized_run_workspace(tmp_path):
    from src.research.holding_history import read_holding_history
    write(tmp_path/'2026-11-19/runs/p1/outcome.json', report())
    write(tmp_path/'verification/2026-11-19/runs/unwanted/outcome.json', report('fixture'))
    found = read_holding_history(tmp_path, SYMBOL, '2026-11-21')
    assert [item['report']['task_id'] for item in found] == ['p1']
    assert found[0]['path'].endswith('/2026-11-19/runs/p1/outcome.json')


@pytest.mark.parametrize('flag,entered,as_of,expected', [
    (None, '2026-11-21', '2026-11-21', 'NEW_TODAY'),
    ('unknown', '2026-11-18', '2026-11-21', 'WATCHING'),
    (None, '2026-11-20T18:00:00+00:00', '2026-11-21', 'NEW_TODAY'),
    ('watch', '2026-11-21T01:00:00+08:00', '2026-11-20T18:00:00+00:00', 'NEW_TODAY'),
    ('buy', '2026-11-21', '2026-11-21', 'BOUGHT'),
    (' BUY ', None, '2026-11-21', 'BOUGHT'),
    (True, None, '2026-11-21', 'BOUGHT'),
    (1, None, '2026-11-21', 'WATCHING'),
    (False, 'invalid', '2026-11-21', 'WATCHING'),
])
def test_categories_require_explicit_buy_and_use_shanghai_day(flag, entered, as_of, expected):
    from src.qt.holding_report import pool_category
    from src.research.holding_inputs import holding_provenance
    row = {'buy_flag':flag, 'first_selected_at':entered}
    assert pool_category(row, as_of) == expected
    assert holding_provenance(row, as_of)['category'] == expected


def archived_prediction(root, task, stamp, *, prediction_id=None, point=1):
    individual = report(task, stamp)
    artifact = root/'2026-11-19/runs'/task
    individual['research_artifacts'] = str(artifact)
    individual['stocks'][0].update(prediction_id=prediction_id, predicted_return_5d_pct=point,
                                   forecast_range_5d_pct=None if point is None else [-1,3])
    write(artifact/'outcome.json', individual)
    return individual


def aggregate_prediction(individual, stamp='2026-11-19T18:00:00+08:00'):
    aggregate = copy.deepcopy(individual)
    aggregate.update(task_id='holding-aggregate', generated_at=stamp,
                     research_artifacts='/unused/aggregate',
                     stock_runs={SYMBOL:{'ok':True, 'research_artifacts':individual['research_artifacts']}})
    return aggregate


@pytest.mark.parametrize('prediction_id,point', [('forecast-one',1), (None,None)])
def test_aggregate_does_not_duplicate_prediction_or_replace_its_generation(tmp_path, prediction_id, point):
    from src.research.holding_history import read_holding_history
    original = archived_prediction(tmp_path, 'prediction-original', '2026-11-19T16:00:00+08:00',
                                   prediction_id=prediction_id, point=point)
    write(tmp_path/'2026-11-19/runs/holding-aggregate/outcome.json', aggregate_prediction(original))
    found = read_holding_history(tmp_path, SYMBOL, '2026-11-21')
    assert len(found) == 1
    assert found[0]['report']['generated_at'] == original['generated_at']
    assert found[0]['path'].endswith('/prediction-original/outcome.json')


@pytest.mark.parametrize('prediction_id', ['f1', None])
def test_forecast_identity_deduplicates_republished_ids_not_identical_new_forecasts(tmp_path, prediction_id):
    from src.research.holding_history import read_holding_history
    first = archived_prediction(tmp_path, 'prediction-first', '2026-11-19T16:00:00+08:00', prediction_id=prediction_id)
    copy_report = dict(first, task_id='republished-wrapper', generated_at='2026-11-19T18:00:00+08:00')
    write(tmp_path/SYMBOL/'2026-11-19.json', copy_report)
    archived_prediction(tmp_path, 'prediction-second', '2026-11-19T17:00:00+08:00', prediction_id='f2')
    archived_prediction(tmp_path, 'prediction-null-one', '2026-11-20T16:00:00+08:00', point=None)
    archived_prediction(tmp_path, 'prediction-null-two', '2026-11-20T17:00:00+08:00', point=None)
    found = read_holding_history(tmp_path, SYMBOL, '2026-11-21')
    assert [item['report']['task_id'] for item in found] == [
        'prediction-first','prediction-second','prediction-null-one','prediction-null-two']


def test_aggregate_without_original_is_excluded_with_publication_limitation(tmp_path):
    from src.research.holding_history import read_holding_history, collect_holding_history
    original = report('prediction-missing')
    original['research_artifacts'] = str(tmp_path/'2026-11-19/runs/missing')
    write(tmp_path/'2026-11-19/runs/holding-aggregate/outcome.json', aggregate_prediction(original))
    assert read_holding_history(tmp_path, SYMBOL, '2026-11-21') == []
    history = collect_holding_history(tmp_path, SYMBOL, '2026-11-21', {})
    assert any('汇总' in note and '原始发布' in note for note in history['limitations'])

def test_entry_review_error_identifies_missing_reference():
    from src.research.holding_history import validate_entry_review
    value = {'status': 'PENDING', 'original_logic': '订单兑现', 'changes_since_entry': '待核验',
             'supporting_changes': [], 'contradicting_changes': [], 'next_checks': ['核验订单'],
             'evidence_ids': ['event:002074.SZ:0']}
    with pytest.raises(ValueError, match='event:002074.SZ:0'):
        validate_entry_review(value, {'event:002074.SZ:1'})
