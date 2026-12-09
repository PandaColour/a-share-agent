import pytest

from src.research.wechat_tracking import tracking_summary


def fixture():
    pool = {'symbol': '000001.SZ', 'analysis_tracking_started_at': '2026-11-23T10:45:00+08:00',
            'watch_started_at': '2026-11-27', 'watch_price': 99, 'cost': 80, 'buy_flag': 'buy'}
    report = {'snapshot_id': 's1', 'generated_at': '2026-12-01T08:00:00+08:00', 'stocks': [{
        'symbol': '000001.SZ', 'holding_analysis': {'forecast_reference': {
            'date': '2026-11-30', 'price': 11, 'source': 'tushare_daily_adj_factor'}}}]}
    snapshot = {'snapshot_id': 's1', 'data_identity': 'real', 'bars': {'000001.SZ': {
        'symbol': '000001.SZ', 'dates': ['2026-11-20', '2026-11-23', '2026-11-30'],
        'close': [10, 12, 11]}}}
    return pool, report, snapshot


def test_uses_first_tracking_and_same_series_not_watch_cost_or_entry_day_future_close():
    pool, report, snapshot = fixture()
    result = tracking_summary(pool, report, snapshot)
    assert result['start_date'] == '2026-11-23'
    assert result['baseline_date'] == '2026-11-20'
    assert result['baseline_price'] == 10
    assert result['return_pct'] == pytest.approx(10)
    assert result['quote_date'] == '2026-11-30'
    assert result['status'] == 'AVAILABLE'


@pytest.mark.parametrize('problem', ['missing_snapshot', 'wrong_snapshot', 'wrong_symbol', 'bad_price', 'missing_baseline', 'wrong_anchor', 'future_start'])
def test_missing_or_inconsistent_data_never_fabricates_return(problem):
    pool, report, snapshot = fixture()
    if problem == 'missing_snapshot': snapshot = None
    elif problem == 'wrong_snapshot': snapshot['snapshot_id'] = 'other'
    elif problem == 'wrong_symbol': snapshot['bars']['000001.SZ']['symbol'] = '000002.SZ'
    elif problem == 'bad_price': snapshot['bars']['000001.SZ']['close'][0] = 0
    elif problem == 'missing_baseline': pool['analysis_tracking_started_at'] = '2026-11-01'
    elif problem == 'wrong_anchor': report['stocks'][0]['holding_analysis']['forecast_reference']['price'] = 20
    else: pool['analysis_tracking_started_at'] = '2026-12-02'
    assert tracking_summary(pool, report, snapshot)['return_pct'] is None


def test_missing_start_is_not_replaced_with_watch_reset_date():
    pool, report, snapshot = fixture()
    del pool['analysis_tracking_started_at']
    assert tracking_summary(pool, report, snapshot)['start_date'] is None


def test_fallback_admission_and_closed_cycle_boundary():
    pool, report, snapshot = fixture()
    pool['first_selected_at'] = '2026-11-27T08:00:00+08:00'
    result = tracking_summary(pool, report, snapshot)
    assert result['start_date'] == '2026-11-27'
    assert result['baseline_date'] == '2026-11-23'


def test_docx_renders_host_values_preserves_metadata_and_ignores_agent_numbers(tmp_path):
    from test_wechat_cards import article
    from src.research.wechat_docx import build_article_docx, read_article_docx, article_preview
    report = article()
    metrics = tracking_summary(*fixture())
    report['inputs']['tracking_signals'] = [{'symbol': '000001.SZ', 'name': '测试股份',
        'conclusion': {'label': '下探等待'}, 'discovery_label': '历史跟踪', 'tracking_performance': metrics}]
    report['text']['tracking_signals'] = [{'symbol': '000001.SZ', 'reason': '等待需求验证', 'return_pct': 999}]
    path = tmp_path/'article.docx'
    path.write_bytes(build_article_docx(report))
    visible = article_preview(path)
    assert '2026-11-23' in visible and '+10.00%' in visible
    assert '999' not in visible
    assert read_article_docx(path)['inputs']['tracking_signals'][0]['tracking_performance'] == metrics
