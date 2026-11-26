from types import SimpleNamespace
import pytest


def test_intraday_close_anchor_does_not_claim_remaining_upside():
    from src.research.forecast_reference import forecast_reference, bind_forecast
    ref=forecast_reference('2026-11-23',38.29,'2026-11-24T12:26:00+08:00','tushare.daily')
    result=bind_forecast({'predicted_return_pct':4.5,'range_pct':[2,7],'due_date':'2026-11-30'},ref)
    assert result['target_price']==pytest.approx(40.01305)
    assert result['return_from_analysis_pct'] is None
    assert result['reference']['date']=='2026-11-23'
    assert result['reference']['price']==38.29
    assert result['reference']['analysis_at']=='2026-11-24T12:26:00+08:00'
    assert result['reference']['status']=='CURRENT_QUOTE_UNAVAILABLE'


def test_report_displays_anchor_and_does_not_present_old_return_as_remaining():
    from src.qt.holding_report import holding_html
    from src.research.report_narratives import holding_markdown
    from test_holding_report_ui import stock
    row=stock(); row.update(last_bar_date='2026-11-23',reference_close=38.29)
    row['holding_analysis']['chart_path']='chart.png'
    html=holding_html(row);md='\n'.join(holding_markdown(row))
    for text in [html,md]:
        assert '2026-11-23' in text and '38.29' in text
        assert '不是从当前时点起的剩余涨幅' in text


def test_reference_validation_rejects_wrong_anchor():
    from src.research.forecast_reference import forecast_reference, validate_reference
    ref=forecast_reference('2026-11-23',38.29,'2026-11-24T12:26:00+08:00','tushare.daily')
    with pytest.raises(ValueError,match='基准'):
        validate_reference(dict(ref,price=42.12),ref)


def test_completed_close_is_explicit_not_an_intraday_quote():
    from src.research.forecast_reference import forecast_reference
    ref=forecast_reference('2026-11-24',40,'2026-11-24T17:00:00+08:00','tushare.daily')
    assert ref['kind']=='COMPLETED_DAILY_CLOSE'
    assert ref['status']=='CURRENT_QUOTE_UNAVAILABLE'


def test_holding_context_freezes_time_to_collected_evidence(tmp_path,monkeypatch):
    from src.research.holding_context import enrich_holding_context
    bars=SimpleNamespace(dates=['2026-11-20','2026-11-23'],close=[37.17,38.29],
                         open=[37.17,38.29],high=[37.17,38.29],low=[37.17,38.29],volume=[1,1])
    symbol='601138.SH'
    context={'as_of':'2026-11-24','stocks':{symbol:{'thesis_evidence_catalog':[]}}}
    evidence={'records':[],'coverage':{'to':'2026-11-24T12:17:00+08:00'},'sources':[]}
    enrich_holding_context(context,{symbol:set()},SimpleNamespace(bars={symbol:bars}),
        {symbol:{'holding_evidence':evidence,'source':'tushare_daily_adj_factor'}},{symbol:{}})
    assert context['as_of']=='2026-11-24T12:17:00+08:00'
    assert context['stocks'][symbol]['forecast_reference']['analysis_at']==context['as_of']
