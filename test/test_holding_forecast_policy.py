import pytest


@pytest.mark.parametrize('horizon,point,band', [('week',1,[-1,4]),('month',2,[-4,8]),('week',20,[18,22])])
def test_interval_is_width_not_return_cap(horizon,point,band):
    from src.research.forecast_policy import validate_interval_width
    validate_interval_width(point,band,horizon)


@pytest.mark.parametrize('horizon,point,band', [('week',0,[-2.51,2.5]),('month',0,[-6.01,6]),
    ('week',0,None),('week',None,[-1,1]),('week',2,[3,4]),('month',0,[float('nan'),1])])
def test_invalid_or_too_wide_interval_fails_without_clipping(horizon,point,band):
    from src.research.forecast_policy import validate_interval_width
    original = band[:] if isinstance(band,list) else band
    with pytest.raises(ValueError):
        validate_interval_width(point,band,horizon)
    assert band is None or band == original


def test_insufficient_evidence_can_omit_numbers():
    from src.research.forecast_policy import validate_interval_width
    validate_interval_width(None,None,'week')


def test_old_report_retains_original_wide_interval_new_report_rejects():
    import runpy
    from src.research.holding_contracts import validate_holding_result
    row = runpy.run_path('test/test_holding_report_ui.py')['stock_with_conclusion']()
    row['holding_analysis']['week']['range_pct'] = [-7.5,4.5]
    validate_holding_result(row)
    from src.qt.holding_report import holding_html
    assert '历史预测按原值保留' in holding_html(row)
    row['holding_analysis']['version'] = 4
    with pytest.raises(ValueError,match='宽度'):
        validate_holding_result(row)
